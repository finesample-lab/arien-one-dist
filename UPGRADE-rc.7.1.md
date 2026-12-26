# Upgrading to Arien-One v0.1.0-rc.7.1

Arien-One v0.1.0-rc.7.1 changes how deployments are reached and who can call them:

- Arien-One serves HTTPS itself.
- A listener on a non-loopback address refuses to start over plain HTTP unless you opt in.
- Each connector runs with only what its source declares.
- With an identity provider, agents read only for a person and the owner token works on the admin routes only.
- MCP clients' tokens are bound to this server's address.

Check each deployment against the sections below before you upgrade it.

## Listeners on a non-loopback address

Plain HTTP is served on a loopback address such as `127.0.0.1:7878` as before. On any other address, such as `0.0.0.0:7878`, Arien-One starts only when one of these holds:

- **It serves HTTPS.** Add a `[tls]` section with the certificate chain and private key in PEM files. A renewed certificate written to the same paths is picked up within a few seconds, without a restart. Add `client_ca` to require a client certificate signed by that CA, which is how the hop from a load balancer is authenticated.

  ```toml
  listen = "0.0.0.0:7878"

  [tls]
  cert = "/etc/arien/tls/fullchain.pem"
  key = "/etc/arien/tls/key.pem"
  # client_ca = "/etc/arien/tls/load-balancer-ca.pem"
  ```

- **A load balancer in front terminates TLS, and you opt in to plain HTTP behind it.** Set `ARIEN_ALLOW_PLAIN_HTTP=1` in the environment, or `allow_plain_http = true` in the configuration. A quickstart takes `--allow-plain-http` with `--folder` or `--bucket`:

  ```sh
  a-one serve --folder ./policies --listen 0.0.0.0:7878 --allow-plain-http
  ```

  Arien-One logs a warning at startup naming the opt-in it found. Use it only where the network between the load balancer and Arien-One is private to you.

Without either, startup stops with an error that names these fixes. `ARIEN_ALLOW_PLAIN_HTTP` accepts `1` or `0`. Any other value stops startup, so a misspelt opt-in is caught.

## Containers

The container image listens on `0.0.0.0:7878` inside the container, so it needs one of the two choices above. Behind a load balancer on the same host that terminates TLS, add the opt-in to the command you run today:

```sh
docker run -d -p 127.0.0.1:7878:7878 \
  -e ARIEN_OWNER_TOKEN \
  -e ARIEN_ALLOW_PLAIN_HTTP=1 \
  -v arien-data:/var/lib/arien \
  -v "$PWD/arien.toml:/etc/arien/arien.toml:ro" \
  ghcr.io/finesample-lab/arien-one:v0.1.0-rc.7.1
```

To serve HTTPS from the container instead, mount the certificate files read-only and name them in the `[tls]` section of the mounted `arien.toml`. Make sure the certificate's names cover the address your agents call.

## Connectors run isolated

Each connector now starts with only what its source declares, and the operating system enforces it before the connector's program runs:

- **Environment.** The connector receives `PATH`, `LANG`, `HOME`, a `TMPDIR` in its own working directory, and the variables its source lists in `env`. Arien-One's own `ARIEN_` variables, including the owner token, are never passed.
- **Files.** The connector reads system files, its program and the file arguments in `command`, the paths its source lists in `read_paths`, and its working directory under `data_dir/connectors/<source id>`, which is the only place it writes. It can't read Arien-One's data directory.
- **Network.** The connector reaches only the `host:port` destinations its source lists in `network`, with TLS hostname checks working as usual.

A connector that read a credential from Arien-One's environment, or a file outside these paths, needs its source updated:

```toml
[[source]]
id = "loan-servicing"
kind = "connector"
collection = "credit"
command = ["/opt/connectors/servicing", "--config", "/etc/arien/servicing.json"]
network = ["servicing-db.internal:5432"]
env = ["SERVICING_DB_PASSWORD"]
read_paths = ["/etc/arien/servicing-ca.pem"]
```

On Linux, isolation uses user, network and mount namespaces and Landlock, which need kernel 5.13 or later. In a container, run Arien-One with the connector seccomp profile and, on hosts with AppArmor, the connector AppArmor profile that ship with the release, because the container engine's default profiles block namespaces. [Run connectors in a container](INSTALL.md#run-connectors-in-a-container) shows how. On a Mac, the system sandbox applies the same limits.

If the system can't apply them, the connector isn't started and the log says why. `isolation = false` on a source runs that connector without these limits, as before, and Arien-One logs a warning each time it starts one that way.

**Readiness waits for live-only sources.** `GET /readyz` answers `503` until each live-only source's connectors have started, for up to `[limits] live_start_timeout_s` (30 seconds by default). After that Arien-One is ready, and a source whose connectors haven't started is listed with `unavailable` and the reason in `GET /v1/sources` and `GET /v1/admin/sources/status` until they do. Give your load balancer's health check a start period at least that long.

**The SharePoint connector names people by their Entra object ID.** Its directory now keys each person by object ID instead of user principal name, so a person keeps their memberships when their user name changes. With an identity provider, set `user_claim = "oid"` and `group_prefix = "entra:"` under `[identity_provider]` so tokens match it.

## Deployments with an identity provider

With `[identity_provider]` configured, Arien-One serves many people, each signed in as themselves:

- **`public_url` is required.** Startup stops without it. MCP clients' tokens are bound to this address, so it never comes from a request's `Host` or forwarding headers.
- **Tokens at `/mcp` are issued for this server.** A provider token used at `/mcp` should name `{public_url}/mcp`, or `public_url`, in its audience. MCP clients ask the provider for this when they sign in. If your provider can't issue a token for that address, set `mcp_audience` to the audience it does issue. Arien-One then accepts that audience at `/mcp` and logs a warning at every start. The HTTP routes keep using `audience`.
- **Agents read for a person.** An agent or service credential at `/v1/retrieve`, `/v1/ask`, `/mcp` and the other routes that return content should carry a user statement or name a registered delegation. On its own it gets `403` with `user_statement_required`. Connector credentials push documents and journal rows as before.
- **The owner token works on the admin routes only.** It is refused at `/mcp` and on the routes that return content, and the audit log records each use of it, allowed or refused. Operators sign in through the provider, in the `operator_group`, to read.
- **People can be revoked.** `POST /v1/admin/identities/{user}/revoke`, with the person's `user_claim` value, refuses every token and user statement for that person issued before it, at once on the node that received it, and within about three seconds on every other node. Token introspection with your provider is available as an option. With introspection on, a call is refused when the provider says no or doesn't answer.
- **Tokens are checked for their start time.** A token whose `nbf` is still in the future is refused.
- **Signing keys can be fetched.** `jwks_uri` names the address of your provider's published keys. Arien-One fetches them at start, every hour, and when a token names a new key, at most once every five minutes. `jwks_file` and `jwks` work as before for hosts without outbound network.
- **The person can come from another claim.** `user_claim` (default `sub`) names the claim that identifies the person, such as `oid` with Microsoft Entra, so tokens match the people a synced SharePoint directory holds. `group_prefix` (default empty) is put before each token group, so `entra:` gives `group:entra:<id>`. Existing configurations are unchanged.
- **Refused tokens say why.** The log names the failed check and the token's `iss`, `aud` and `kid` for each refused provider token, at most once a minute for the same check, issuer and key, and warns when a provider left a person's groups out of their token. `POST /v1/admin/identity/check` with an operator credential tells you whether a token is accepted and which labels it gives. [Who is calling](HTTP-GUIDE.md#3-who-is-calling) shows the settings.

MCP clients signing in through Arien-One's own sign-in pages, without an identity provider, should now send `resource` on both the authorization and the token requests, as the MCP specification requires. Clients that follow the specification already do. On every deployment, `/mcp` refuses requests from web pages on other sites unless their origin is listed in `[mcp] allowed_origins`.

## Owner token

The owner token can now come from a file named in `ARIEN_OWNER_TOKEN_FILE`, such as a mounted secret, which is the recommended way to supply it; setting both `ARIEN_OWNER_TOKEN` and `ARIEN_OWNER_TOKEN_FILE` stops startup.

## Collection access

- `min_version` naming a collection the caller can't read, or one that doesn't exist, returns 409 after the three-second wait.
- A push to a collection with no source the caller can write to returns 403. Some cases returned 400.
- `GET /v1/documents/{id}` returns 404 to a connector or service that can neither write to the collection nor read it.
- `input_versions` lists a person's private page space only in that person's responses.
