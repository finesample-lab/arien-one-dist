# Connector contract, version 1

This contract defines how Arien-One communicates with connectors. A connector is a separate
program in any language. Arien-One starts it, talks to it over its standard input and
output, and stops it; the connector never calls Arien-One. Messages are JSON-RPC 2.0,
one JSON object per line. Arien-One sends requests; the connector answers each with a
`result` or an `error`. Anything the connector writes to standard error is logged.

Arien-One owns retries, backoff, cursor storage and rate limits. A connector keeps no
state of its own: everything it needs to resume is in the cursor it returned.

## Rate limits

When the source system tells a connector to slow down, the connector answers the call
with the error `{"code": -32029, "message": "...", "data": {"retry_after_ms": 2000}}` and
does not wait or retry itself. Arien-One waits that long (or, when no wait is named,
one second, doubling each time, up to five minutes), then sends the same call again, up
to eight times before it ends the session and restarts the connector with backoff. An
operator can also cap the calls sent to a connector with `calls_per_second` on the source.

## Calls

| Call | Required | Purpose |
|---|---|---|
| `describe` | yes | name, version, contract version and capabilities |
| `snapshot` | yes | every item in the source, a page at a time |
| `fetch` | yes | the content of one item |
| `changes` | if supported | a resumable stream of upserts, deletes and permission changes |
| `principals` | optional | users, groups and identity links, for the directory |
| `check` | optional | the source's own answer to "may this principal read this item?" |
| `query` | optional | a search run inside the source, with the caller's permissions applied there |

### `describe`

Result: `{"name": "...", "version": "...", "contract": 1, "capabilities": ["snapshot", "fetch", "changes", "principals", "check"], "problems": ["..."]}`.

`problems` is optional: sentences an operator can act on, saying what stops the connector
working fully, for example why it can't stream changes and what to change. Arien-One
shows them on the source's status (`GET /v1/admin/sources/status`, under `connector`)
and the conformance kit prints them.

### `snapshot`

Params: `{"cursor": null | "..."}`. Result: `{"items": [Item], "next_cursor": "...", "done": true | false}`.
Call again with `next_cursor` until `done` is true. The same cursor must always return
the same page.

The last page of a snapshot may also carry `changes_cursor`: where `changes` should
start so that nothing changed while the snapshot was being read is missed. Arien-One
stores it with the last page of the first copy and sends it with the first `changes`
call. Without it, the first `changes` call has a null cursor and starts
from "now".

An `Item` is:

```json
{
  "id": "stable identifier within the source",
  "version": "changes whenever content or permissions change",
  "name": "file name or other hint for choosing a parser",
  "title": "optional",
  "permissions": { "allow": ["group:hr", "user:ada"], "deny": [] },
  "attrs": { "effective_from": "2026-01-01", "subject": "user:ada", "data_class": "confidential" },
  "content_base64": "optional: inline content; otherwise Arien-One calls fetch"
}
```

`permissions` is required. An item delivered with `null` or missing permissions, or with
an empty `allow` list, is held and never published. Labels are `kind:value`; identities
of the source system (for example `sharepoint:user-guid`) are linked to principals in
the directory, and an unlinked identity grants nothing.

### `fetch`

Params: `{"id": "...", "version": "..."}`. Result: `{"content_base64": "...", "name": "..."}`.

### `changes`

Params: `{"cursor": "..."}`. Result: `{"events": [Event], "next_cursor": "..."}`. An
empty `events` list means nothing has changed yet. Events must be in the order they
happened. An `Event` is one of:

```json
{ "kind": "upsert", "item": Item }
{ "kind": "delete", "id": "..." }
{ "kind": "permissions", "id": "...", "version": "...", "permissions": { "allow": [], "deny": [] } }
```

### `principals`

Params: `{"cursor": null | "..."}`. Result: `{"users": [{"id": "ada", "groups": ["hr"], "identities": ["sharepoint:guid"]}], "next_cursor": "...", "done": true}`.

### `check`

Params: `{"principal": {"id": "ada", "labels": ["user:ada", "group:hr"]}, "ids": ["..."]}`.
Result: `{"allowed": ["ids the source itself would let this principal read"]}`. The
conformance kit uses it to confirm that the permissions a connector reports match the
source system's own decisions.

### `query`

Params: `{"text": "...", "k": 10, "principal": {"id": "ada", "labels": ["user:ada", "group:hr"]}}`.
Result: `{"items": [Item plus "text" (the matching passage) and "score"]}`. Used for
live-only sources, which are searched in place and never copied, and for overflow
stores. A connector offers `query` only if it applies the principal's permissions inside
its own search. One that cannot must not list it, and Arien-One then leaves that source
out of every plan. What comes back is checked again against the reported permissions
and, where `check` is implemented, against the source's own decision.

## Conformance

`a-one connector-test -- <command> [args]` runs the conformance kit against a connector:
`describe` is valid, `snapshot` pages to the end with stable pages and unique ids, items
carry permissions (items without any are counted and named, since Arien-One holds them,
and the kit fails only when no item has permissions), `fetch` returns content, a
restarted connector resumes from a cursor without losing or repeating items,
`changes` cursors move forward, and, where
`check` is implemented, reported permissions match the source's own decisions. A
connector is listed as supported only after it passes.

## Network sandbox

A connector source configured with `sandbox = true` runs in a network sandbox enforced by
the operating system. It gets only what `network` lists, as `host:port`:

```toml
[[source]]
id = "tickets"
kind = "connector"
collection = "support"
command = ["python3", "tickets_connector.py"]
sandbox = true
network = ["api.tickets.example:443"]
```

- With `network` empty the connector has no network at all.
- Declared destinations are reached through a proxy inside Arien-One, named in the
  connector's `HTTPS_PROXY`, `HTTP_PROXY` and `ALL_PROXY` environment variables. The proxy
  accepts `CONNECT host:port` for declared destinations and refuses everything else, so
  the connector's HTTP client must honour those variables. Name resolution happens in the
  proxy; the connector cannot look names up itself.
- A client that isn't HTTP, such as a database driver, opens a tunnel: it connects to
  the address in `ARIEN_CONNECT_PROXY` (`127.0.0.1:<port>`), sends
  `CONNECT host:port HTTP/1.1` and a blank line, waits for `200`, then speaks its own
  protocol over that connection. The MySQL connector does this.
- If the sandbox cannot be set up, the connector is not started.
- macOS uses `sandbox-exec`. Linux uses a new network namespace (`unshare --user --net`),
  which has no route to the proxy: on Linux only `network = []` can be enforced, and a
  source that declares destinations is refused. Windows has no sandbox yet.
- Only the network is restricted. The connector still has the files and environment of
  the account Arien-One runs under.
