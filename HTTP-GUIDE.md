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

`POST /v1/retrieve` returns ranked, cited passages. `POST /v1/ask` returns an answer written from them, with citations. Both take the same body:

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
| `instant` | 10 ms | Lookups by identifier, autocomplete, each turn of a voice call |
| `interactive` | 300 ms | Questions in a chat or a voice reply. The default |
| `thorough` | 5 s | Multi-step questions where accuracy matters more than speed |
| `background` | 5 min | Reports and batch work. Returns `202` with a `job` to poll |

Ask for more detail with `"include": ["plan", "latency", "scores"]`. The full executed plan is kept in the delivery audit either way.

## 5. When the server is busy

Arien-One keeps the plan for admitted requests over HTTP and MCP. It handles load in two ways:

- **It refuses at the door.** When the node has no admission capacity, it answers `503` with error code `busy`. Instant has no waiting slot. The body gives the wait in `retry_after_ms` and the `Retry-After` header rounds it up to seconds.
- **It hands back a continuation.** An admitted `interactive` or `thorough` request that cannot finish in time returns what it has so far, with `"completed": false` and a `continuation` job ID. A stream carries the continuation in its final event. Poll `GET /v1/jobs/{id}` over HTTP or call `get_job` over MCP with the same credential to get the finished result of the same search. Permissions are checked again when you collect it.

If your caller would rather have an error than a partial result, send `"on_miss": "fail"`.

![A request passes admission or is refused with a retry hint before search starts. An admitted request runs its full plan and either completes or returns a partial result with a continuation that collects the same search.](images/full-plan-or-a-continuation.png)

The rc.6 reference run used one 8-vCPU server, a separate HTTP client and durable audit. Warm `instant` identifier lookups across a million passages took under 10 ms at p99 with eight callers. Interactive retrieval on EnronQA reached 91.4% recall@10, with p99 around 50 ms for one caller and under 200 ms for eight. The ordered evidence matched at both loads. Across 24,000 requests from people without access, no passages, closest passages or facts were returned.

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

Questions: hello@finesample.com
