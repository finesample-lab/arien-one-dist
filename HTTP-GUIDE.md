# Running Arien-One behind your agents

For how the pieces fit together, see [ARCHITECTURE.md](ARCHITECTURE.md).

This guide covers the usual production shape: Arien-One running as a container on your own infrastructure, with agents and applications calling it over HTTP on behalf of the people they serve. The public integration interface is in [openapi.json](openapi.json).

## 1. The deployment

Arien-One is one container. It needs three things from its host:

- **A persistent volume** at `/var/lib/arien`. It holds the index, the facts and the audit record. Use fast local or block storage.
- **The owner token**, supplied from your secret store. Mount it as a file and name the file in `ARIEN_OWNER_TOKEN_FILE`, which keeps it out of the process environment; the environment variable `ARIEN_OWNER_TOKEN` works too, and setting both stops Arien-One. It must be 32 to 512 characters of letters, digits and `- _ + / =`. The owner is the operator's break-glass credential, and applications should never use it. Once an identity provider is configured, the owner token works on the `/v1/admin/` routes only, and the audit log records each use of it.
- **A configuration file** at `/etc/arien/arien.toml`. The image starts with `serve --config /etc/arien/arien.toml`, so mounting your own file there is all it takes.

Put it behind your load balancer, which terminates TLS, or give Arien-One a certificate in a `[tls]` section to serve HTTPS itself. Plain HTTP is served only on the loopback address unless you allow it with `allow_plain_http = true` or `ARIEN_ALLOW_PLAIN_HTTP=1`, so the load balancer setup below sets it. Point the load balancer's health check at `GET /readyz`, which answers without a credential once Arien-One is ready to serve. With live-only sources, readiness waits until each one's connectors have started, for up to `[limits] live_start_timeout_s` (30 seconds by default). A source whose connectors haven't started by then is listed with `unavailable` and the reason in `GET /v1/sources` and `GET /v1/admin/sources/status`, and Arien-One serves without it until they start. `GET /healthz` says only that the process is up.

For [built-in HTTPS](UPGRADE-rc.7.1.md#listeners-on-a-non-loopback-address), set `tls.cert` and `tls.key` to PEM file paths. Arien-One reloads renewed certificates without a restart. Set `tls.client_ca` to require client certificates. External connectors start in isolation by default. Declare their destinations, files and credentials in the [source configuration](CONNECTOR-CONTRACT.md#connector-isolation).

Size it at about one vCPU per concurrent caller you expect at peak. When the admission queue is full, Arien-One answers `503` with `Retry-After` rather than letting every answer slow down.

## 2. A minimal configuration

This one reads an S3 bucket, trusts your identity provider for people, and registers one agent:

```toml
listen = "0.0.0.0:7878"
allow_plain_http = true      # the load balancer in front serves HTTPS
data_dir = "/var/lib/arien"
public_url = "https://arien.acme.com"   # required with an identity provider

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

The container's role or instance profile supplies the AWS credentials for the bucket. Folders, Postgres tables, SharePoint, SAP and your own connectors are configured the same way, each as a `[[source]]`.

Set `poll_seconds` to at least twice the time one poll of the table takes. If polls run longer, Arien-One can't confirm the table's permissions in time and leaves its rows out of search until the next poll completes.

### Indexing and live searches

Arien-One reserves cores for questions and uses the remaining cores for indexing, within the memory available to the embedding model. To leave more capacity for other work, set `passage_workers` under `[embedding]`. For example, `passage_workers = 4` caps indexing at four embedding workers.

Each live source starts a pool of two connector processes with the server. Set `live_pool` on that source’s `[[source]]` entry to change how many searches it can serve at once. When all its processes are busy, a search waits only as long as its budget allows.

## 3. Who is calling

Every authenticated request carries `Authorization: Bearer <token>`. What the token is depends on who is calling.

**A person, through your identity provider.** Your application passes on the person's access token from your identity provider. Their groups become labels such as `group:finance`, and those labels decide what they can read. At `/mcp`, the token should be issued for this server's MCP address, `https://arien.acme.com/mcp`, which MCP clients ask the provider for when they sign in. If your provider can't issue a token for that address, name the audience it does issue in `mcp_audience` under `[identity_provider]`.

Arien-One checks each token against your provider's signing keys. `jwks_uri` names the address your provider publishes them at; Arien-One fetches them at start, every hour, and again when a token names a key it hasn't seen, at most once every five minutes, so key rollover needs no restart. On a host with no outbound network, keep the keys in a file named by `jwks_file` instead, and Arien-One reads it again when it changes.

`user_claim` names the claim that identifies the person, `sub` by default. Choose the claim your synced directory knows people by: with Microsoft Entra and the SharePoint connector that is `oid`, the person's object ID, which version 1 and version 2 tokens both carry and which stays the same when their user name changes. Entra's `sub` differs for each application. A value from any claim other than `sub` is compared in lower case. `group_prefix` is put before each group in the token, so with `group_prefix = "entra:"` an Entra group ID becomes `group:entra:<id>`, the label the SharePoint connector writes. `operator_group` names the group as the token carries it, without the prefix.

For the app registration, group claims and sign-in checks, see [Setting up permissions with Microsoft Entra ID](IDENTITY-GUIDE.md).

```toml
[identity_provider]
issuer = "https://login.microsoftonline.com/<tenant id>/v2.0"
audience = "<application (client) ID>"
mcp_audience = "<application (client) ID>"
jwks_uri = "https://login.microsoftonline.com/<tenant id>/discovery/v2.0/keys"
user_claim = "oid"
group_prefix = "entra:"
operator_group = "<object ID of the Arien operators group>"
```

When a person is in too many groups for the token to hold them, the provider leaves the groups out (in Entra's tokens, `_claim_names` or `hasgroups`). Arien-One then logs a warning naming the person, at most once an hour for each. Groups from a synced directory still apply to the people it holds; anyone else gets no group labels from that token. In Entra, set the app registration to emit only the groups assigned to the application.

Arien-One logs each refused token with the check it failed (`unknown_key`, `signature`, `issuer`, `audience`, `expired`, `not_yet_valid`) and the token's own `iss`, `aud` and `kid`, at most once a minute for the same check, issuer and key. The token itself is never logged. To check one token yourself, send it to `POST /v1/admin/identity/check` with an operator credential:

```bash
curl -sS https://arien.acme.com/v1/admin/identity/check \
  -H "Authorization: Bearer $OPERATOR_TOKEN" \
  -H 'Content-Type: application/json' \
  --data-binary @- <<EOF
{"token":"$PERSON_TOKEN"}
EOF
```

The answer is `"result": "accepted"` with the person, the labels they would read with and any warning, or `"result": "refused"` with the check that failed and the token's `iss`, `aud` and `kid`. Add `"mcp": true` to check a token as `/mcp` would. The token is not echoed.

**A service or agent with its own credential.** Each `[[identity]]` in the configuration gets a token, written to `identities/<id>.token` in the data volume on first start. Move it to your secret store. `POST /v1/admin/credentials/{id}/rotate` issues a new one and stops the old one at once. Once an identity provider is configured, an agent or service credential reads only for a person, with a user statement or a registered delegation, and on its own it gets `403` with `user_statement_required`. Connector credentials push documents as before.

**An agent acting for one of many people.** A support or voice agent serves thousands of customers who are not in your identity provider. Your own system already knows who is on the call, so it signs a short statement and the agent sends it with each request:

```
Authorization: Bearer <support-agent token>
Arien-User-Statement: <signed JWT>
```

The statement is a JWT signed with your key, issued to this agent (`agent`), naming the person (`sub`), with their `groups` or `labels`, and expiring within five minutes. While it lasts, the agent reads exactly what that person may read and nothing of its own. The configuration limits what any statement can grant each agent, so a leaked signing key cannot hand out arbitrary access:

```toml
[user_statements]
issuer = "https://app.acme.com/"
audience = "arien-one"
jwks_file = "/etc/arien/app-signer.json"

[[user_statements.agent]]
id = "support-agent"
may_grant = ["group:retail", "customer:*"]
```

**When someone leaves.** Remove them in your identity provider, then revoke them in Arien-One with `POST /v1/admin/identities/{user}/revoke`, using the value of their `user_claim`: the `sub` your provider puts in their tokens by default, or their Entra object ID with `user_claim = "oid"`. Arien-One then refuses each token and user statement for them that was issued before the revocation, at once on the node that received it, and within about three seconds on every other node. Tokens your provider issues to them afterwards work again. To have Arien-One ask your provider about every token on every call instead, set `introspection_endpoint` and `introspection_client_id` under `[identity_provider]`, with the client secret in the environment variable named by `introspection_secret_env`. With introspection on, a call is refused when the provider says no or doesn't answer.

## 4. Asking for context

`POST /v1/retrieve` returns ranked, cited passages. `POST /v1/ask` **(preview)** writes an answer from those passages with citations. It can also return evidence alone or abstain. Arien-One checks every claim against its cited source before delivering it. It can return only part of the evidence without telling you that it cannot fully answer the question. For decisions, use `POST /v1/retrieve` and give the evidence to your own model. For multi-step questions, [use a separate retrieval for each step](MULTI-HOP-GUIDE.md).

Both endpoints take the same request body.

```bash
curl -s https://arien.acme.com/v1/retrieve \
  -H "Authorization: Bearer $TOKEN" \
  -H "Arien-User-Statement: $STATEMENT" \
  -d '{
    "query": "Is Northwind Logistics still within its loan covenants?",
    "budget": "interactive",
    "entity": {"type": "account", "id": "acc_51d0"}
  }'
```

Each passage in `evidence` carries its text, its document and version, its section headings, a calibrated `score` and an `id` you can cite. Facts about the named entity arrive in `facts`, each with its source or the reason it could not be worked out. When the evidence is too weak to answer from, the response has `"abstained": true`. That is a successful answer, not an error, and your agent should say it doesn't know.

Check `not_searched` before treating a search as complete. Each entry gives the live source, collection and reason. Instant skips live queries, including identifier lookups. At Interactive, a source that runs out of time appears with reason `deadline`. A skipped source could still hold a match. Check this field on a polled result too.

**The budget** is how long the caller can wait. Arien-One plans the search to fit it:

| Budget | Target | Typical use |
|---|---|---|
| `instant` | 10 ms on the local NVMe reference node | Lookups by identifier, autocomplete, each turn of a voice call |
| `interactive` | 300 ms | The default for chat, voice replies and each step of a [multi-step question](MULTI-HOP-GUIDE.md) |
| `thorough` | 5 s | A wider search for a single question when you can wait longer |
| `background` | 5 min | Reports and batch work. Returns `202` with a `job` to poll |

Ask for more detail with `"include": ["plan", "latency", "scores"]`. The full executed plan is kept in the delivery audit either way.

## 5. When the server is busy

Arien-One keeps the plan for admitted requests over HTTP and MCP. It handles load in two ways:

- **It refuses at the door.** When the node has no admission capacity, it answers `503` with error code `busy`. Instant has no waiting slot. The body gives the wait in `retry_after_ms` and the `Retry-After` header rounds it up to seconds.
- **It hands back a continuation.** An admitted `interactive` or `thorough` request that cannot finish in time returns what it has so far, with `"completed": false` and a `continuation` job ID. A stream carries the continuation in its final event. Poll `GET /v1/jobs/{id}` over HTTP or call `get_job` over MCP with the same credential to get the finished result of the same search. Permissions are checked again when you collect it.

Arien-One saves the audit receipt before sending the partial result. It saves the continuation job afterward. An immediate poll can wait for that write. If the node crashes in between, polling can return `404 not_found`. A job interrupted after the write can return `failed`. When the message asks you to resubmit, send the original request again. Use a new `Idempotency-Key` if you supplied one. Repeating the poll cannot recover a lost job.

If your caller would rather have an error than a partial result, send `"on_miss": "fail"`.

![A request passes admission or is refused with a retry hint before search starts. An admitted request runs its full plan and either completes or returns a partial result with a continuation that collects the same search.](images/full-plan-or-a-continuation.png)

For `instant` identifier lookups, **p99 was under 10 ms on the local NVMe reference configuration**. We ran the same 500 distinct questions over one million passages in four segments on each configuration. Each run used one 8-vCPU Linux ARM64 node, eight concurrent HTTP callers from a separate c6g.large in the same availability zone, production worker defaults and durable audit. We excluded eight warm-ups and recorded no result-cache hits.

| rc.7 configuration | HTTP p99 | Exact top ten |
|---|---:|---:|
| r7gd.2xlarge, local NVMe | 3.18 ms | 500/500 |
| r7g.2xlarge, encrypted gp3, 3,000 IOPS and 125 MiB/s | 12.35 ms | 500/500 |

Both runs stayed under 15 ms at p99. Every top ten matched exhaustive scoring, including score bits and tie order. The gp3 run used one initialized 120 GiB volume for the index, journal, jobs and audit log.

In a separate reference run on the r7gd.2xlarge with local NVMe, eight concurrent HTTP callers issued 1,000 distinct identifier lookups over the same million passages. After eight excluded warm-ups, with durable audit and no cache hits, p99 was 4.01 ms and the correct passage appeared in the top ten for every lookup.

With eight concurrent HTTP callers on one 8-vCPU Linux ARM64 node (r7gd.2xlarge), rc.7 Interactive retrieval took **160 ms at p99 on EnronQA** and **50 ms at p99 on the mixed services workload**. Both runs used durable audit, eight warm-ups and no result-cache hits. EnronQA used a separate client and 1,000 distinct questions over 17,335 passages. The services run used loopback HTTP, PostgreSQL and S3Mock on three documents. It measured 384 Interactive requests alongside 128 Instant requests.

## 6. Facts

Facts are exact values worked out from your records at the moment of the question, such as overdue invoices this week, spend against a contract, or open incidents this week. They come from events and state you push into a journal with `POST /v1/journals/{journal}/rows`, or that Arien-One syncs from Postgres. You define each fact once, with who should read it, using the `/v1/admin/facts/definitions/` operations: validate, then publish, then activate.

`POST /v1/facts` returns the facts about one entity on their own. More often you name the entity in a retrieve or ask request, as above, and get passages and facts in one response.

## 7. Checking what happened

- **`POST /v1/explain`** takes the same body as retrieve and returns the plan and every permission decision without reading any data. Send it with a person's credential to see what they could reach.
- **`GET /v1/admin/audit/why/{plan_id}`** returns the recorded plan, permission decisions, and evidence references for a past request. Retrieve and ask responses carry their `plan_id`.
- **`GET /v1/admin/audit/verify`** walks the audit chain and reports anything altered or missing.
- **`GET /v1/admin/sources/status`** shows each source's sync lag, and `GET /v1/admin/sources/{id}/access` shows who can read what in a folder or bucket.

## 8. Errors

HTTP errors and MCP tool errors carry the same fields.

```json
{"error": {"type": "unavailable", "code": "busy", "message": "search is busy; try again shortly", "request_id": "req_example", "doc_url": "https://docs.arien.one/errors#busy", "retryable": true, "retry_after_ms": 37}}
```

Branch on `code`. The `retryable` flag is true for `busy`, `rate_limited`, `not_ready`, `version_not_reached` and `idempotency_in_progress`. Retry only operations that are safe to repeat. `busy` (503) and `rate_limited` (429) carry the wait in `retry_after_ms`. HTTP sends `Retry-After` rounded up to whole seconds. The Python and TypeScript clients use the millisecond hint. Quote `request_id` in any support request.

## 9. MCP

Point the client at `https://arien.acme.com/mcp`. An unauthenticated call returns `401` with a `WWW-Authenticate` header pointing to protected resource metadata. The client uses that metadata to sign the person in through your configured provider and request a token for this server.

Use `POST /mcp` to call the server. It offers seven tools by default: `search`, `ask`, `get_job`, `state`, `explain_route`, `list_sources` and `document_status`, plus `get_facts` when facts are enabled. Call `get_job` with the job ID and the same credential that requested it.

A request to `/mcp` from a web page on another site is refused. Requests from this server's `public_url` or a loopback address are served, and so are clients that send no `Origin`, as desktop and server clients do. To let a web application's pages call `/mcp` directly, list its origin:

```toml
[mcp]
allowed_origins = ["https://assistant.acme.com"]
```

MCP clients are told to ask your identity provider for no particular scope, so they get its default scopes. If your provider needs one, list it in `mcp_scopes` under `[identity_provider]`. Arien-One serves MCP protocol versions 2025-06-18, 2025-11-25 and 2026-07-28.

## 10. Recording a decision your application made

Arien-One supplies facts and cited passages. Your application makes the decision and reports the outcome. The receipt links that report to the exact state your application received. It records your attribution and makes no judgment about the outcome.

### Request state for reporting

Send `POST /v1/state` with your bearer credential and `Content-Type: application/json`. This example assumes a contracts collection and a published supplier spend fact. Use your own collection, fact and entity names.

```json
{
  "use_for": "report",
  "state": {
    "entity": {"type": "supplier", "id": "S-1042"},
    "query": "What annual spending limit applies to supplier S-1042 under the signed agreement?",
    "collections": ["contracts"],
    "facts": [{"fact_set": "supplier_spend", "facts": ["year_to_date"]}],
    "budget": "interactive"
  },
  "questions": [
    {
      "id": "review",
      "text": "Would another $25,000 order take us over the annual limit?",
      "schema": {"type": "yes_no"}
    }
  ]
}
```

Reporting requires permission and 1 to 64 questions with unique IDs. Omitting `use_for` requests read-only state. Omit `questions` for a read-only request.

Keep `issuance`, `state_hash` and `expires_ms` from the response. Inspect `state.incomplete`, `state.issues`, `state.facts` and `state.passages` before acting. Even a complete response can lack the clause you need. Check the agreement, currency and dates against the spend period. If your application cannot decide, it can report an abstention.

### Record the outcome

Send `POST /v1/decisions`. Use the same tenant, caller, application, delegation and access scope. Replace the two placeholders with the exact response fields. Use the actual model or rule name and a fixed revision. In this example the application found that the extra order would exceed the limit.

```json
{
  "operation": "report",
  "issuance": "<issuance>",
  "state_hash": "<state_hash>",
  "operation_key": "order-2917-review-1",
  "model": "purchase-review",
  "model_revision": "purchase-review@3.2.1",
  "outcomes": [
    {"question_id": "review", "status": "answered", "value": true}
  ]
}
```

Send exactly one outcome per question. For `answered`, send a Boolean for `yes_no`, a listed option for `choice`, or an allowed number for `score`. Use decimal strings for scores and probabilities when exact digits matter. For `abstained` or `refused`, omit both `value` and `probabilities`. Arien-One rejects an invalid report as a whole.

A successful report returns HTTP 200. Save both IDs with your order.

```json
{
  "api_version": "1",
  "receipt": {
    "issuance": "<issuance>",
    "decision": "<decision>",
    "attribution": "caller_reported"
  }
}
```

### Expiry and retries

`expires_ms` is a Unix timestamp in milliseconds. The reporting window lasts at most 15 minutes and ends sooner if your authority expires. Arien-One rechecks permission and the versions used for the state on each report and retry. A changed permission, source snapshot, fact definition or journal position can invalidate the issuance early.

If the response is lost, repeat the same body with the same `operation_key` (1 to 128 UTF-8 bytes). A valid retry returns the same receipt. The `Idempotency-Key` header has no effect on either operation. A new state request creates a new issuance.

| HTTP status and error code | What to do |
|---|---|
| 400 `request_invalid` | Check the state hash, question IDs, outcome values and model revision. |
| 403 `operation_denied` | Check reporting permission when requesting state. |
| 404 `not_found` | Check the caller and the original issuance. If the issuance is unavailable, request fresh state and reassess the decision. |
| 409 `conflict` | The same issuance and key already identify a different valid report. Check the original report before retrying. |

### What can be checked later

Arien-One writes an audit record before returning the state and before acknowledging a new report. Erasure protects the audit details encrypted with a person's key.

An authorized operator can reconstruct the evidence state and confirm its hash, and replay never reruns the caller's decision.

### Limits

- Send reports and retries to the node that issued the state. Another node can lack the original receipt.
- After a restore, the original receipt can be unavailable.
- Replay depends on retained evidence. There is no guaranteed minimum retention period for all replay inputs. Keep your own decision record if you need a specific period.
- A change to permissions on another node while you report can interrupt the request.

## 11. Cluster deployment

A cluster is several Arien-One nodes sharing one object store: one writer, two or more query nodes and an optional warm standby. The nodes coordinate through conditional writes to that store.

### Roles

Each node lists its roles in `[cluster] roles`. A node that leaves the setting out plays `query`, `ingest` and `worker`.

| Role | What the node does |
|---|---|
| `ingest` | Runs the configured sources and writes fact journals, each under a lease one node holds at a time |
| `worker` | Runs the configured `[[worker]]` document preparation |
| `query` | Counts as a serving node and publishes its queue wait, which drives standby promotion |
| `standby` | Loads everything a query node loads and serves reads only while promoted. It must be the node's only role |

Give the writer `roles = ["ingest", "worker"]`, each query node `roles = ["query"]` and the standby `roles = ["standby"]`. Each node keeps its own persistent volume, which holds its node identity and its audit chain. A node refuses an audit directory that belongs to another node, so restart every node on its own volume. Each node issues its own token for each `[[identity]]` into `identities/<id>.token` on its volume and accepts only the tokens it issued. Callers that reach several nodes through the load balancer should use identity provider tokens, which every node with the same `[identity_provider]` accepts.

### Shared storage, keys and tenant

Every node of one cluster uses the same `tenant`, bucket and `[storage] prefix`. Leases, journals, membership records and sealed keys are all stored under that prefix, so clusters that share a bucket each need their own prefix.

```toml
tenant = "northwind"

[storage]
kind = "s3"
bucket = "northwind-arien"
prefix = "prod"
region = "eu-west-1"

[cluster]
enabled = true
shared_journals = true
roles = ["query"]        # the writer: ["ingest", "worker"]; the standby: ["standby"]
lease_ms = 6000          # an ingest lease lapses this long after its last renewal
refresh_ms = 500         # how often a node picks up what other nodes published
```

The first node that needs a shared journal or audit key creates it with a conditional write, and every other node reads the same key. The built-in sealed store keeps these keys in object storage under the master key, so every node needs the same `ARIEN_MASTER_KEY`: 32 random bytes in base64, such as the output of `openssl rand -base64 32`, supplied from your secret store. A node without it generates its own `master.key` and cannot read keys another node created. With `[secrets] provider = "vault"`, point every node at the same `address` and `mount`.

### Shared journals

`shared_journals = true` requires `enabled = true` and durable object storage, which is any `[storage] kind` except `memory`. With it, each committed group of fact journal rows and audit records is written to object storage, encrypted and fenced by its writer's lease epoch, before it is acknowledged. Every node applies the committed groups in order and serves facts from them, and a lost node's audit chain can be rebuilt from storage. Without it, only the node holding a journal's lease serves that journal's facts. The standby requires shared journals on every node.

Turn it on for nodes with an empty audit log: a node with existing local audit records refuses to start until they are migrated. A node that has used shared journals cannot open them without the setting. A shared journal's declaration cannot change, and `[facts] journal_retention_days` must stay at `0`.

### Standby promotion windows

The standby needs `shared_journals = true`, a `[cluster.standby] nodes` count above 0 and `lazy_namespaces = false`, which is the default. Put the same `[cluster.standby]` table on every node:

```toml
# Example values: choose yours from the queue wait your query nodes report.
[cluster.standby]
nodes = 1                    # warm standby nodes wanted, 0 to 2
promote_threshold_ms = 5     # promote when the serving nodes' queue wait stays above this
promote_window_ms = 1500     # for this long
demote_threshold_ms = 1      # return to standby when it stays at or below this
demote_window_ms = 5000      # for this long
```

Both windows default to `0`, and a window of `0` never fires, so a standby left at the defaults is never promoted. The queue wait is the longest one any serving node reports for search admission, and for direct fact requests when `[limits] facts_max_in_flight` is above 0. Choose thresholds from `arien_search_admission_wait_seconds` in `GET /v1/admin/metrics` on the query nodes. A standby is promotable once it has the same release, policies, model and limits as a serving node and has followed its data and permissions at least as far. Give it the same CPU allocation as the query nodes or set the same `[limits]` explicitly. One standby is promoted at a time. When it returns to standby it stops admitting requests, finishes the ones in hand and confirms its audit records are in object storage. Your platform starts standby machines: `arien_standby_needed` above 0 says one is needed.

### Readiness routing

Point the load balancer's health check at `GET /readyz` on every node and route only to nodes that answer `200`.

- The writer and query nodes answer `200` with `{"status": "ready", "release": "<id>"}` once started, and with shared journals only while their shared audit is confirmed. A node whose shared audit write fails answers `503` until it is restarted.
- A parked standby answers `503` with `{"status": "standby", "promotable": true}` once it has caught up, `"promotable": false` before that, and `"status": "draining"` while it returns to standby. A promoted standby answers `200`.
- A promoted standby serves `/v1/retrieve`, `/v1/ask`, `/v1/facts`, `/v1/explain` and `/v1/sources`, and answers `503` on every other path. Route only those paths to the read backend that includes it.

### A separate writer backend

Send `POST /v1/journals/{journal}/rows` and `POST /v1/documents` to a backend that holds only the writer, with its own `/readyz` check and with retries and redispatch to other servers turned off. While the writer holds a journal's lease, another node answers its rows with `409` and `lease_held_elsewhere`. A journal push that reaches a query node after the lease has lapsed makes that node the journal's writer, so keep writes off the read backend.

### Restarting the sole writer

This release has no automatic writer failover. While the writer is down, query nodes keep serving reads and writes fail. A standby never takes the writer's lease.

1. Restart the writer on its own volume with the same configuration. The same node takes its leases back at once. A writer on a new volume waits up to `lease_ms` for them to lapse.
2. Wait until `GET /readyz` on the writer answers `200`.
3. Check journal catch-up separately, because readiness does not wait for fact journals. `GET /v1/admin/journals`, with an operator credential, lists each journal's `position`, `held_rows` and `gaps` on the node that answers. Ask the writer directly and confirm each `position` is at least the last position a write acknowledged before the fault, then ask a query node directly and confirm it reaches the same position within a refresh.
4. Reconcile the writes that failed during the outage, as below, then send new writes again.

If the restart fails with an audit error such as `audit chain integrity check failed`, leave the node's `audit` directory in `/var/lib/arien` exactly as it is. Copy it byte for byte before changing anything else and send the copy with the error to support for byte-level verification. Deleting or editing it destroys the records the check needs.

### Reconciling uncertain writes by event ID

A timeout, `502`, `503` or `504` on a write leaves its outcome unknown. Each event row carries the event ID field its journal source declares, and the journal stores an event ID once. Send the same rows again to the writer backend, with the same event IDs and content:

```json
{"journal": "shipments", "position": 4182, "rows": [{"stored": 4182}, {"already_stored": true}]}
```

`{"stored": <position>}` means the retry stored the row. `{"already_stored": true}` means an earlier attempt did. A row whose event ID is stored with different content is refused with an error naming the event, and the stored event stays. The event ID makes the retry safe. If a retry with the original `Idempotency-Key` answers `409 idempotency_in_progress` after a writer restart, the stopped process left that key claimed: send the same rows with a new key. Repeat a document push with the same `id` and content, which is stored once, and check it with `GET /v1/documents/{id}?collection=<collection>`. Afterwards, confirm on the writer with `GET /v1/admin/journals` that each journal's `position` covers every retried event.

Questions: hello@finesample.com
