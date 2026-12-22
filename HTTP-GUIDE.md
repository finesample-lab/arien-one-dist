# Running Arien-One behind your agents

For how the pieces fit together, see [ARCHITECTURE.md](ARCHITECTURE.md).

This guide covers the usual production shape: Arien-One running as a container on your own infrastructure, with agents and applications calling it over HTTP on behalf of the people they serve. The public integration interface is in [openapi.json](openapi.json).

## 1. The deployment

Arien-One is one container. It needs three things from its host:

- **A persistent volume** at `/var/lib/arien`. It holds the index, the facts and the audit record. Use fast local or block storage.
- **The owner token** in the environment variable `ARIEN_OWNER_TOKEN`, supplied from your secret store. It must be 32 to 512 characters of letters, digits and `- _ + / =`. The owner is the operator's break-glass credential, and applications should never use it.
- **A configuration file** at `/etc/arien/arien.toml`. The image starts with `serve --config /etc/arien/arien.toml`, so mounting your own file there is all it takes.

Put it behind your load balancer, which terminates TLS. Point the load balancer's health check at `GET /readyz`, which answers without a credential once Arien-One is ready to serve. `GET /healthz` says only that the process is up.

Size it at about one vCPU per concurrent caller you expect at peak. When the admission queue is full, Arien-One answers `503` with `Retry-After` rather than letting every answer slow down.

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

The container's role or instance profile supplies the AWS credentials for the bucket. Folders, Postgres tables, SharePoint, SAP and your own connectors are configured the same way, each as a `[[source]]`.

## 3. Who is calling

Every authenticated request carries `Authorization: Bearer <token>`. What the token is depends on who is calling.

**A person, through your identity provider.** Your application passes on the person's access token from your identity provider. Their groups become labels such as `group:finance`, and those labels decide what they can read.

**A service or agent with its own credential.** Each `[[identity]]` in the configuration gets a token, written to `identities/<id>.token` in the data volume on first start. Move it to your secret store. `POST /v1/admin/credentials/{id}/rotate` issues a new one and stops the old one at once.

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

## 4. Asking for context

`POST /v1/retrieve` returns ranked, cited passages. `POST /v1/ask` **(preview)** writes an answer from those passages with citations. It can also return evidence alone or abstain. Arien-One checks every claim against its cited source before delivering it. It can return only part of the evidence without telling you that it cannot fully answer the question. For decisions, use `POST /v1/retrieve` and give the evidence to your own model. For multi-step questions, [use a separate retrieval for each step](MULTI-HOP-GUIDE.md).

Both endpoints take the same request body.

```bash
curl -s https://arien.acme.com/v1/retrieve \
  -H "Authorization: Bearer $TOKEN" \
  -H "Arien-User-Statement: $STATEMENT" \
  -d '{
    "query": "why was my card declined yesterday",
    "budget": "interactive",
    "entity": {"type": "account", "id": "acc_51d0"}
  }'
```

Each passage in `evidence` carries its text, its document and version, its section headings, a calibrated `score` and an `id` you can cite. Facts about the named entity arrive in `facts`, each with its source or the reason it could not be worked out. When the evidence is too weak to answer from, the response has `"abstained": true`. That is a successful answer, not an error, and your agent should say it doesn't know.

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

In a separate reference run on the r7gd.2xlarge with local NVMe, eight concurrent HTTP callers issued 1,000 distinct identifier lookups over the same million passages. After eight excluded warm-ups, with durable audit and no cache hits, p99 was 4.01 ms and the correct passage appeared in the top ten for every lookup. The denied caller received no passages, closest passages or facts in 24,000 requests.

With eight concurrent HTTP callers on one 8-vCPU Linux ARM64 node (r7gd.2xlarge), rc.7 Interactive retrieval took **160 ms at p99 on EnronQA** and **50 ms at p99 on the mixed services workload**. Both runs used durable audit, eight warm-ups and no result-cache hits. EnronQA used a separate client and 1,000 distinct questions over 17,335 passages. The services run used loopback HTTP, PostgreSQL and S3Mock on three documents. It measured 384 Interactive requests alongside 128 Instant requests.

## 6. Facts

Facts are exact values worked out from your records at the moment of the question, such as declines in the last 24 hours, spend against a contract, or open incidents this week. They come from events and state you push into a journal with `POST /v1/journals/{journal}/rows`, or that Arien-One syncs from Postgres. You define each fact once, with who may read it, using the `/v1/admin/facts/definitions/` operations: validate, then publish, then activate.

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

Agents that speak MCP can use `POST /mcp` instead of the HTTP routes, with the same credentials and headers. It offers seven tools by default: `search`, `ask`, `get_job`, `state`, `explain_route`, `list_sources` and `document_status`, plus `get_facts` when facts are enabled. Call `get_job` with the job ID and the same credential that requested it.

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

Questions: hello@finesample.com
