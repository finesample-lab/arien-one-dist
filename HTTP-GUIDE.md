# Running Arien-One behind your agents

This guide covers the usual production shape: Arien-One running as a container on your own infrastructure, with agents and applications calling it over HTTP on behalf of the people they serve. The public integration routes are described in [openapi.json](openapi.json).

## 1. The deployment

Arien-One is one container. It needs three things from its host:

- **A persistent volume** at `/var/lib/arien`. It holds the index, the facts and the audit record. Use fast local or block storage.
- **The owner token** in the environment variable `ARIEN_OWNER_TOKEN`, supplied from your secret store. It must be 32 to 512 characters of letters, digits and `- _ + / =`. The owner is the operator's break-glass credential, and applications should never use it.
- **A configuration file** at `/etc/arien/arien.toml`. The image starts with `serve --config /etc/arien/arien.toml`, so mounting your own file there is all it takes.

Put it behind your load balancer, which terminates TLS. Point the load balancer's health check at `GET /readyz`, which answers without a credential once Arien-One is ready to serve. `GET /healthz` says only that the process is up.

For instant retrieval, start with about one concurrent caller per vCPU per node. With search admission enabled, a full queue returns `503` with a `Retry-After` header.

## 2. A minimal configuration

This one reads an S3 bucket, trusts your identity provider for people, and registers one agent:

```toml
listen = "0.0.0.0:7878"
data_dir = "/var/lib/arien"

[[source]]
id = "policies"
kind = "s3"
collection = "docs"
bucket = "acme-docs"
acl_files = "aws"            # reuse access lists written for Kendra, Q Business or Bedrock
default_access = ["group:staff"]

[identity_provider]
issuer = "https://login.acme.com/"
audience = "arien-one"
jwks_file = "/etc/arien/jwks.json"
groups_claim = "groups"
operator_group = "arien-operators"

[[identity]]
id = "support-agent"
kind = "agent"
```

Supply bucket credentials through the deployment's AWS credential chain. Mount the identity provider's public JWKS at `/etc/arien/jwks.json` as a read-only file. Each folder, Postgres table sync or external connector has its own `[[source]]` entry and source-specific settings.

## 3. Who is calling

Every request carries `Authorization: Bearer <token>`. What the token is depends on who is calling.

**A person, through your identity provider.** Your application passes on the person's access token from your identity provider. Their groups become labels such as `group:finance`, and those labels decide what they can read.

**A service or agent with its own credential.** Each `[[identity]]` in the configuration gets a token, written to `identities/<id>.token` in the data volume on first start. Move it to your secret store. `POST /v1/admin/credentials/{id}/rotate` issues a new one and stops the old one at once.

**An agent acting for one of many people.** A support or voice agent serves thousands of customers who are not in your identity provider. Your own system already knows who is on the call, so it signs a short statement and the agent sends it with each request:

```
Authorization: Bearer <support-agent token>
Arien-User-Statement: <signed JWT>
```

The statement is a JWT signed with your key, issued to this agent (`agent`), naming the person (`sub`), with their `groups` or `labels`, and expiring within five minutes. Arien-One uses the person's authorized view for that request. The configured grant limits which labels the statement can supply. Mount the app signer's public JWKS at `/etc/arien/app-signer.json` when you enable statements.

```toml
[user_statements]
issuer = "https://app.acme.com/"
audience = "arien-one"
jwks_file = "/etc/arien/app-signer.json"

[[user_statements.agent]]
id = "support-agent"
may_grant = ["group:retail", "customer:*"]
```

## 4. Asking for context

`POST /v1/retrieve` returns ranked, cited passages. `POST /v1/ask` returns an answer written from them, with citations. Both take the same body:

```bash
curl -s https://arien.acme.com/v1/retrieve \
  -H "Authorization: Bearer $TOKEN" \
  -H "Arien-User-Statement: $STATEMENT" \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "why was my card declined yesterday",
    "budget": "interactive",
    "entity": {"type": "account", "id": "acc_51d0"}
  }'
```

Each passage in `evidence` carries its text, its document and version, its section headings, a calibrated `score` and an `id` you can cite. Facts about the named entity arrive in `facts`, each with its source or the reason it could not be worked out. When the evidence is too weak to answer from, the response has `"abstained": true`. Treat abstention as a successful response indicating insufficient evidence.

**The budget** is how long the caller can wait. Arien-One plans the search to fit it:

| Budget | Target | Typical use |
|---|---|---|
| `instant` | 10 ms | Lookups by identifier, autocomplete, each turn of a voice call |
| `interactive` | 300 ms | Questions in a chat or a voice reply. The default |
| `thorough` | 5 s | Multi-step questions where accuracy matters more than speed |
| `background` | 5 min | Reports and batch work. Returns `202` with a `job` to poll |

Ask for more detail with `"include": ["plan", "latency", "scores"]`. The delivery audit records the plan independently of these response options.

## 5. When the server is busy

Interactive HTTP retrieval keeps the plan for an admitted request.

- **It refuses at the door.** When its queue is full, it answers `503` with error code `busy` and a `Retry-After` header. Retry after that interval.
- **It hands back a continuation.** An `interactive` request that cannot finish in time returns what it has so far, with `"completed": false` and a `continuation` job ID. Poll `GET /v1/jobs/{id}` with the same credential to get the finished result of the same search. Permissions are checked again when you collect it.

If your caller would rather have an error than a partial result, send `"on_miss": "fail"`.

## 6. Facts

Facts are exact values worked out from your records at the moment of the question, such as declines in the last 24 hours, spend against a contract, or open incidents this week. They come from events and state you push into a journal with `POST /v1/journals/{journal}/rows`, or that Arien-One syncs from Postgres. You define each fact once, with who may read it, using the `/v1/admin/facts/definitions/` operations: validate, then publish, then activate.

`POST /v1/facts` returns the facts about one entity on their own. More often you name the entity in a retrieve or ask request, as above, and get passages and facts in one response.

## 7. Checking what happened

- **`POST /v1/explain`** takes the same body as retrieve and returns the plan and every permission decision without reading any data. Send it with a person's credential to see what they could reach.
- **`GET /v1/admin/audit/why/{plan_id}`** shows a reviewer the recorded plan, policy decisions and delivery record for a request. Use the `plan_id` from the retrieve or ask response.
- **`GET /v1/admin/audit/verify`** walks the audit chain and reports anything altered or missing.
- **`GET /v1/admin/sources/status`** shows each source's sync lag, and `GET /v1/admin/sources/{id}/access` shows who can read what in a folder or bucket.

## 8. Errors

Every error has one shape:

```json
{"error": {"type": "...", "code": "...", "message": "...", "request_id": "...", "doc_url": "..."}}
```

Branch on `code`. The common ones are `credential_missing` and `credential_invalid` (401), `statement_invalid` (403), `busy` (503) and `rate_limited` (429), the last two with `Retry-After`. Quote `request_id` in any support request.

## 9. MCP

Agents that speak MCP can use `POST /mcp` instead of the HTTP routes, with the same credentials and headers. It offers six tools by default: `search`, `ask`, `state`, `explain_route`, `list_sources` and `document_status`, plus `get_facts` when facts are enabled.

Questions: hello@finesample.com
