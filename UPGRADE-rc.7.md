# Upgrading to Arien-One v0.1.0-rc.7

Use this guide if you deleted a document with no passages or republished an earlier version after an intervening change. The [release notes](release-notes/v0.1.0-rc.7.md) describe both defects. The upgrade prevents new occurrences. Compare the affected collection with the source of record before restoring any document.

## Preserve the collection before inspection

If either pattern applies, take the suspected collection out of normal service. Pause writes, folder polling, automatic reconciliation and merging for that collection. Preserve its current revision and relevant receipts under your retention rules. A document can disappear from the current document list while later passages still answer searches. Reconciliation might then submit another copy before you can inspect the remaining passages.

## Identify the affected records

1. Look for deleted zero-passage documents and repeated versions. Compare the source inventory, permissions and publication order with prior receipts. Check the full affected batch or collection if the neighbour is unknown.
2. Record the tenant, collection, source, document ID and expected current revision. Operators and validators can check a prior request with `GET /v1/admin/audit/why/{plan_id}` on the issuing node. Keep request and plan IDs, citations, document versions and the collection revisions from `plan.data_versions` under your retention and erasure rules. A repeated document version alone cannot distinguish two publications.
3. As an operator, check `GET /v1/documents/{id}?collection={collection}`. Encode the ID as one URL path component, including any slashes. Record `status.updated_ms` and `status.manifest_version`. Compare `status.source`, `status.version`, `status.chunks` and `status.stage` with the source. This is the ingestion record. A successful stage can outlast a later merge, and a missing status or a single search miss cannot establish deletion.

**Stop if only part of a document is missing, a withdrawn passage still appears, or the intended current state is uncertain.** Keep that collection isolated. A second copy can leave stale passages searchable. Arrange a reviewed rebuild in separate storage from approved source records, including required history. Reconcile every subsequent deletion, erasure and access change before returning it to service. Keep the original evidence subject to retention rules. Never clear deletion marks, replace the live index with an old snapshot, or delete a document to force a refresh.

## Restore a confirmed missing current document

Use a build with both corrections verified on every writer and merge worker. Proceed in place only when the current publication is entirely absent, the source owner confirms it should be available now and no conflicting write is in flight. Recover only that publication. Leave intentional deletions in force.

**Folder sources.** Confirm the entire folder is readable, intended deletions are reflected there, and the approved file has its original relative path. An incomplete mount can trigger further deletions. Check the resulting permissions with `a-one preview --config "$CONFIG" --source "$SOURCE_ID"` with the deployed settings. Ordinary polling can skip unchanged files. Once the entire source has been checked, allow that source to run a full content reconciliation in isolation. The schedule uses `[limits] reconcile_interval_s` (default 86,400 seconds). As an operator, check `GET /v1/admin/sources/status` for a new `last_reconciliation.at_ms` on that source. Its counts cover the whole source.

**Direct pushes.** Use the original authorized connector or service identity for the same tenant and configured push collection. Recreate the approved request from the source, with the same `collection`, `id`, filename in `name`, title, and exactly one of `content` or `content_base64`. Supply the current `allow`, `deny`, `data_class`, `compartments`, `subject` and `attrs` as applicable, including `attrs.effective_from` for dated versions. An empty or omitted `allow` uses the configured default or, if none exists, the connector identity. Set `wait_until` to `searchable`. Send the reviewed file using a fresh idempotency key for this repair. Reuse that key only to retry this same request.

```sh
curl -fsSi "$ARIEN_URL/v1/documents" \
  -H "Authorization: Bearer $WRITER_TOKEN" \
  -H "Idempotency-Key: $REPAIR_KEY" \
  -H 'Content-Type: application/json' \
  --data-binary @approved-document.json
```

HTTP 202 acknowledges acceptance. Poll the document status on the ingest node. Confirm a fresh update, a newer manifest and the expected version at `keyword` or `vector`. A previous publication can have the same version and stage. Investigate a held, pending, protected, failed or deleted status before proceeding. The operator reparse endpoint requires a current indexed version and cannot recreate a missing publication.

## Verify delivery

As an ordinary reader who should see the document, send `POST /v1/retrieve` with a distinctive phrase, the relevant collection and the numeric `status.manifest_version` from the completed publication. Omit historical dates when checking current content.

```json
{
  "query": "How soon must I submit travel receipts?",
  "collections": ["policies"],
  "budget": "instant",
  "min_version": {"policies": 42},
  "include": ["plan", "latency"]
}
```

`min_version` sets a lower bound. Confirm the actual collection revision in `plan.data_versions` and look for `miss` or `off` in `latency_ms.result_cache`. Inspect `evidence` and `closest` for the source, document ID, version, citation ID and text. Use phrases from the first passage and from later passages in separate queries. Repeat as a reader who should have no access. Verify withdrawn items remain absent. Check historical questions separately if the source retains effective dates. Repeat after a controlled merge. Return the collection to normal service and resume other writers only after the content and access checks pass.

Keep the new receipts separately. Earlier requests remain tied to the collection revisions they read. Re-ingesting current content cannot reconstruct missing audit evidence, historical versions or expired replay snapshots.
