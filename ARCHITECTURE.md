# Arien-One architecture

Arien-One sits between your agents and your data. An application sends a question and says who it is asking for. Arien-One decides where to look, searches what that person may read, computes any facts the question needs, checks where the result may go and records what it delivered, then returns cited evidence or a cited answer.

The index, the fact engine, the permission model, the audit log and the models ship together and run on infrastructure you choose, reaching out only to the sources, storage and model endpoints you configure. A first deployment can be as small as one folder and an identity provider, with more sources connected later.

```mermaid
flowchart LR
    subgraph sources["Your systems"]
        files["Folders and buckets"]
        db["Postgres, MySQL"]
        biz["SharePoint, SAP, your sync connectors"]
        events["Business events and records"]
        live["Live query connector"]
    end
    idp["Identity provider<br/>or your signing service"]
    app["Application or agent<br/>HTTP or MCP"]

    subgraph arien["Arien-One, on your infrastructure"]
        sync["Sync and parsing"]
        ocr["OCR worker<br/>separate process"]
        index["Passage index<br/>per collection"]
        journal["Fact journal"]
        handler["Request handler<br/>plan, permissions, facts"]
        gate["Delivery gate"]
        audit["Audit log<br/>hash chain"]
    end

    store["Durable storage<br/>local disk, S3, GCS or Azure"]
    model["External model<br/>optional, cleared only"]

    files --> sync
    db --> sync
    biz --> sync
    sync <--> ocr
    sync --> index
    events --> journal
    idp -. "who is asking" .-> app
    app -->|"question + credential"| handler
    index --> handler
    journal --> handler
    live <-->|"live search in place"| gate
    handler --> gate
    gate -->|"cleared passages only"| model
    gate -->|"cited result or abstention"| app
    handler --> audit
    index <--> store
    audit --> store
```

## What runs where

- **One executable.** `a-one` runs ingestion, indexing, search, facts and serving. It ships for Linux on x86_64 and ARM64 and for macOS on Apple silicon, and as a container image for both Linux architectures.
- **Models included.** The models for meaning search and for reading scans and images ship in the release archives and container image and run locally. Their licences are listed in THIRD_PARTY_NOTICES. With no external model configured, ask writes extractive answers from cited sentences, inside Arien-One.
- **Isolated parsing.** Documents are parsed in a child process, so a malformed file that crashes the parser leaves the process answering questions running. `serve --folder` and `serve --bucket` start the bundled OCR worker automatically. A configuration-file deployment declares its OCR worker.
- **Isolated connectors.** Each external connector runs in isolation by default. You choose which files it can read, which credentials it receives and which destinations it can reach. If Arien-One cannot provide that isolation, the connector stays stopped.
- **No outbound calls by default.** Arien-One can run with outbound networking disabled. It reaches out only to the sources, identity provider keys, storage and model endpoints you configure.
- **External models are optional.** You can register OpenAI-compatible endpoints (OpenAI, Azure OpenAI, Vertex AI, Bedrock, local servers) or Anthropic's API for writing answers and for model-assisted search steps. Each one receives only what its clearance allows, as described below.

## Where the data lives

Your source systems remain the source of truth. You choose where Arien-One runs, where it keeps its index, and which connections it uses. Each connection has a defined scope: a folder, a bucket prefix, selected tables or selected SharePoint sites.

| Path | What Arien-One keeps | When a change reaches a result |
| --- | --- | --- |
| Synced documents | A searchable copy of the passages, their source versions and their access rules. Each tenant's collection has its own index. | When the query node loads the newly published index version. |
| Business facts | A journal of the events and state changes you supply or sync, and your definitions of facts such as posted spend. | On the next computation, which names the journal position it read. |
| Live sources | Audit references for passages delivered on each request. A live-query connector searches in place using the caller's identity and effective labels. | When the question arrives. |

**Sources supported today:** folders, S3 and S3-compatible buckets (including access lists written for Kendra, Q Business or Bedrock), Postgres, MySQL and MariaDB (through a separate connector process), SharePoint document libraries and SAP S/4HANA or ECC (early access), and documents, records and events pushed over HTTP. On AWS, S3 Access Grants work with configured IAM Identity Center directory grantees. SharePoint and SAP connectors are early access and haven't yet been proven against production systems. You can write a connector to the open connector contract.

**Durable storage** is a local folder or object storage on S3, Google Cloud Storage or Azure Blob Storage. A query node keeps a local cache and reloads missing segments from storage.

## Who is asking

Protected requests carry a credential. Arien-One never takes identity or permissions from the request body.

- **People** sign in through your identity provider. Their groups become labels such as `group:finance`, and a verified email can become a label too. Operator and validator rights come from named groups, and by default one person cannot hold both.
- **Services and connectors** have their own credentials, issued and rotated by the operator.
- **Agents acting for many people**, such as a voice agent serving a bank's customers, present their own credential plus a short-lived statement signed by your system that names the person and their labels. While it lasts, the agent reads as that person under the applicable policy. The operator caps the labels and groups that may be granted to each agent.
- **MCP clients** let each person sign in through your identity provider. The same access rules apply whether they ask through an agent or your application.

With an identity provider configured, the owner token works only on admin routes. Services and agents need a signed user statement or a registered delegation to read on someone’s behalf.

When you revoke someone in Arien-One, the server that receives the request refuses their existing credentials on the next call. The other nodes follow within seconds.

## Who may read what

Permissions are enforced inside the index.

![An index split into four access partitions, group:hr, customer:4471, group:retail and public, each with its own row set and ranking statistics. Ben, labelled group:retail and public, searches only the two partitions that match his labels.](images/permissions-inside-the-index.png)

- **Every item carries access rules.** A rule lists the labels that may read and the labels that are denied. A deny always wins.
- **Rules come from the source when configured:** file-system permissions, bucket access lists, S3 Access Grants, a permission column in a table, SharePoint and SAP authorizations, or what a connector reports. Where a source has none, your path rules and default access apply.
- **Unknown readers.** An item whose readers cannot be established can be held out of search or restricted to its owner, according to the source policy.
- **Results are ranked within what the caller should see.** Items with the same rules form a partition with its own row set and its own ranking statistics. Only visible rows can enter the ranked results. A person who can read 1% of a collection gets results ranked within that 1%.
- **Hidden items.** Unreadable document passages stay out of search. Fact reader rules suppress values the caller should not see. Names and identifiers the caller cannot see do not influence local query expansion.
- **Derived material inherits.** A summary of several documents is readable only by someone who can read all of them. A page an agent writes from a recorded session carries the permissions of its sources. The optional answer cache keys entries by the caller’s permission context and the cited evidence versions.

![Two top-10 lists for a caller who can read 1% of a collection. Filtering after ranking leaves 2 useful results; ranking inside the caller's visible rows gives 10.](images/ranking-inside-what-you-can-read.png)

`POST /v1/explain` takes the same body as a search and previews the plan and its permission decisions without retrieving passages. `GET /v1/admin/sources/{id}/access` lets operators inspect who can read what in a folder or bucket from its paths and permissions.

## How a document becomes searchable

1. **Parse.** PDF, Word (`.docx`), PowerPoint (`.pptx`), spreadsheets (`.xlsx`, `.xlsm`, `.xls`, `.ods`), CSV, TSV, HTML, Markdown, JSON, XML, plain text, code and email (`.eml`). The built-in OCR worker handles scans and PNG, JPEG, TIFF, BMP and WebP images. Legacy Word (`.doc`) requires a converter and Outlook (`.msg`, `.pst`) requires a layout worker. Extracted documents use typed blocks in reading order, with position anchors, page numbers where available, and headings, lists and tables where the parser recovers them. A file that cannot be parsed is reported with its reason, not silently skipped.
2. **Split and label.** The document is split into passages that follow its sections, and each passage keeps its headings, its source version and its access rules. Table rows stay with their headers.
3. **Index.** Arien-One reserves capacity for questions and uses every core it can spare to index passages, within the memory available. You can cap this work with `embedding.passage_workers`. Passages are written into immutable segments with a keyword index and vectors for meaning search. A manifest then publishes the set of segments that belong together, so a query always sees a complete version of a document. During a contract update, a reader gets either the old contract or the new one, each with its own citation.
4. **Publish in stages.** A new document appears in keyword search as soon as its text is indexed, and in meaning search once its vectors are ready.
5. **Learn the vocabulary.** As data syncs, Arien-One builds dictionaries of your customer names, product codes, account identifiers and house terms, so a question in your own language finds the right records.

Folder and bucket listings are sorted before ingest, and ranking ties are broken by passage identity, so the same folder indexed with its files in a different order produces the same searchable content.

![The same five files in two different orders build indexes that return the same ranked results.](images/same-input-same-index-after.png)

## What happens when a question arrives

**1. Identify the caller** and work out the labels they read with.

**2. Understand the question.** Built-in rules, with no model call, find entities from your dictionaries, identifiers, the kind of question, and dates. Dates resolve in the tenant’s calendar and fiscal year, so “last quarter” means your last quarter, and the resolved day is recorded so a replay reads the same dates. The built-in rules repeat their interpretation with the same release, calendar, date and visible vocabulary.

**3. Plan the search.** The plan is built from the question, the caller and their permissions, the release, and index statistics such as how many rows the caller can see. At `instant` the built-in release uses keyword search. At longer budgets it combines:

- **keyword search**, for identifiers, codes and exact words;
- **meaning search** with the bundled embedding model, for questions worded differently from their source;
- **a fusion of both**, the usual choice for plain-language questions;
- **parent expansion**, which brings back the surrounding section of a passage when the caller can read it.

A release can add more: reranking of the top candidates, section navigation, rewriting a follow-up into a standalone question, alternative phrasings, splitting a question into parts, and bounded multi-step research at `thorough`. Model-assisted steps run only when a cleared model is bound to them in the release. Add `"include": ["plan"]` to retrieve or ask to see the steps and their reasons.

![The question "What's our spending limit with North Quay Supply this quarter?" with North Quay Supply marked as an entity and this quarter as a date. The plan runs keyword search, meaning search and fusion, skips section navigation and parent expansion, and uses the interactive budget.](images/one-question-one-plan.png)

**4. Search and work out facts.** At startup, Arien-One opens a pool of connectors for each live source. A live search uses one of them to query the source on the caller’s behalf. Only rows the caller should see enter the ranked results. When the request names an entity and facts are configured, the facts are computed in the same request (see Facts below).

**5. Shape the evidence.** Each passage carries its text, document, version, section path and a relevance score. Passages also carry their linked **qualifiers**, such as exceptions, amendments, definitions and notes that change what they mean, and a **precedence** note when a lower-scoring passage is placed first because it governs, such as a later amendment. Text in a document that is addressed to a model is flagged.

**6. Clear delivery and record it.** The delivery gate checks every destination. Arien-One writes a durable audit record, then returns the result.

`POST /v1/retrieve` returns the evidence. `POST /v1/ask` returns an answer written from it. `POST /v1/facts` returns facts alone.

## Time budgets and load

The caller picks how long it can wait. Arien-One plans the work to fit.

| Budget | Target | Typical use |
| --- | --- | --- |
| `instant` | 10 ms goal on local NVMe. At one million warm passages and eight callers, Instant has targets of 15 ms p99 and 25 ms maximum. | Identifier lookups, autocomplete, each turn of a voice call |
| `interactive` | 300 ms | Chat and voice replies. The default |
| `thorough` | 5 s | Multi-step questions where accuracy matters more than speed |
| `background` | 5 min | Reports and batch work, collected as a job |

`instant` skips live sources, even for an exact lookup. At longer budgets, the time spent waiting for a free connector and for the source to reply counts against the same budget. If Arien-One skips a source or runs out of time, `not_searched` names the source, its collection and the reason. The caller can tell which sources still need checking even when the search returns no matches.

Arien-One manages load with admission, and every response says whether its plan was reduced or will continue as a job.

- **Admission.** Each node admits requests up to a limit sized from its hardware. Instant requests get an admission decision immediately. Interactive and Thorough requests can wait briefly in arrival order. A request that cannot be admitted in time gets `503` with code `busy` and a retry hint, before any planning.
- **Continuation.** An admitted `interactive` or `thorough` request using the default `on_miss` behavior can return `"completed": false` and a `continuation` job when its plan needs more time, over HTTP or MCP, including streams. The job runs that same plan. Collection checks current permissions again.

The audit receipt is durable when a partial result goes out. The node then saves the continuation job. A crash in between can lose the job. In that case the poll tells the caller to resubmit the original request.

![A request passes admission or is refused with a retry hint before search starts. An admitted request runs its full plan and either completes or returns a partial result with a continuation that collects the same search. Interactive recall@10 is 91.4% at both 1 and 8 callers, with the same ordered evidence.](images/full-plan-or-a-continuation.png)

The rc.6 reference run measured non-streaming Instant and Interactive retrieval over HTTP.

**Sizing:** plan on about one vCPU per concurrent `instant` caller at peak.

For `instant` identifier lookups, **p99 was under 10 ms on the local NVMe reference configuration**. We ran the same 500 distinct questions over one million passages in four segments on each configuration. Each run used one 8-vCPU Linux ARM64 node, eight concurrent HTTP callers from a separate c6g.large in the same availability zone, production worker defaults and durable audit. We excluded eight warm-ups and recorded no result-cache hits.

| rc.7 configuration | HTTP p99 | Exact top ten |
|---|---:|---:|
| r7gd.2xlarge, local NVMe | 3.18 ms | 500/500 |
| r7g.2xlarge, encrypted gp3, 3,000 IOPS and 125 MiB/s | 12.35 ms | 500/500 |

Both runs stayed under 15 ms at p99. Every top ten matched exhaustive scoring, including score bits and tie order. The gp3 run used one initialized 120 GiB volume for the index, journal, jobs and audit log.

In a separate reference run on the r7gd.2xlarge with local NVMe, eight concurrent HTTP callers issued 1,000 distinct identifier lookups over the same million passages. After eight excluded warm-ups, with durable audit and no cache hits, p99 was 4.01 ms and the correct passage appeared in the top ten for every lookup.

With eight concurrent HTTP callers on one 8-vCPU Linux ARM64 node (r7gd.2xlarge), rc.7 Interactive retrieval took **160 ms at p99 on EnronQA** and **50 ms at p99 on the mixed services workload**. Both runs used durable audit, eight warm-ups and no result-cache hits. EnronQA used a separate client and 1,000 distinct questions over 17,335 passages. The services run used loopback HTTP, PostgreSQL and S3Mock on three documents. It measured 384 Interactive requests alongside 128 Instant requests.

## Facts

Facts are exact values worked out at the moment of the question: declines in the last 24 hours, spend against a contract this quarter, open incidents this week.

- **Records in.** Events and state come from tables Arien-One syncs or rows you push into a journal. Those records are committed to the journal before the write is acknowledged.
- **Defined once.** Each fact set is declared, validated, published as an immutable version and then activated. A definition says which records count, how to calculate the value, and who may read it.
- **Cited.** Every value cites its definition version, the journal position it read and the time it used. A known gap in the records produces an issue in place of a misleading total.
- **One request.** Name an entity in a search and the facts defined for it arrive beside the passages.

## Answers

`ask` writes only from evidence retrieved for that request under the caller's permissions. The evidence is passed to the writer as quoted data, separate from the instructions. Every citation must use an identifier issued for that request, and the cited source is checked for support in the way the answer route specifies. Unsupported claims are removed or withheld, and an answer left with no support becomes an abstention.

An abstention is a successful response with `"abstained": true`. Retrieval can still return the closest passages separately, so the application can show what was found without presenting it as an answer.

When several models are allowed, Arien-One chooses among those the caller can use and that are cleared for the data, cheapest first among equals, and records usage and estimated model cost.

## Destinations and personal data

The delivery gate classifies query and ingestion payloads sent to the calling application, a model, a worker or a live connector. A combination takes the highest class and all the compartments of its parts. Sending to a model, worker or connector requires a cleared payload, and the code that sends cannot be built without the check.

In a bank deployment with separate application and model clearances, for example, a customer sees their balance in the application while the hosted model writing the reply receives the policy passages without the figure.

**Personal data** is handled per source, set in configuration and never by a request:

| Mode | What is stored | Who sees the real value |
| --- | --- | --- |
| `off` | The text as it is | Anyone who may read the document |
| `view` | A redacted view, plus the original for named readers | Named readers who can also read the document |
| `tokenize` | Reversible tokens, with values in a sealed store | Callers cleared to see them |
| `ingest` | Indexed text with detected values removed | Values are omitted from the index |

Detection covers checksum-validated numbers such as cards and IBANs, structured values such as emails and phone numbers, and names taken from your own synced tables.

## The audit record

Retrieve and ask deliveries record the plan as executed, permission decisions, evidence identifiers and versions, destination and outcome. The records keep references to the evidence and seal fields derived from the question. Streaming and continuations can record separate stages.

- **Durable before delivery.** The record is synced to local disk before the response leaves. Audit backup to configured object storage defaults to a 60-second interval. In shared-journal mode, the shared audit record is also committed before delivery.
- **Tamper-evident.** Records form a hash chain for each tenant on each serving node. Shared-journal mode replicates each node's chain to shared storage. `GET /v1/admin/audit/verify` checks the entries and their links. A known anchor also detects a missing tail.
- **Explainable.** `GET /v1/admin/audit/why/{plan_id}` looks up a recorded request. Retrieve and ask results carry their `plan_id`.
- **Replayable.** A recorded request can be checked against retained, versioned release and index inputs. Replay reports when inputs cannot be reproduced, and hosted answers can be limited to retrieval replay. Facts have a separate replay operation for their recorded definition and journal position.
- **Erasable.** Operator-requested erasure covers subject-tagged documents and attributable fact rows in Arien-One-managed stores. It invalidates affected caches and destroys the key for audit fields sealed for that person. Those fields become unreadable while the chain still verifies.

![Five hash-linked audit records, each holding the plan, permission decisions and evidence versions. In the fourth, the person's permission fields are unreadable after erasure. The plan and evidence versions remain readable, and the chain still verifies.](images/a-record-of-every-answer.png)

## Releases: how behaviour changes

Live traffic runs only on a frozen release: an immutable, content-addressed set of routes, models and settings. The executable ships with a built-in release that serves until another is promoted.

To change behaviour, an operator creates a candidate, freezes it, evaluates it against datasets and recorded traffic, and promotes it through rollout stages, with named approval where required. Rollback reactivates the previous release. Validators can read releases, evaluations and audit records, and replay requests, through a role without release-writing authority.

Retrieve and ask results name the release that served them.

## One request, two kinds of evidence

A buyer asks, **"What's our spending limit with North Quay Supply this quarter, and how much have we posted against it?"** The purchasing app already knows North Quay's supplier ID and sends it with the question, on the buyer's behalf. It is Q4 2026, and procurement has activated a fact that sums each supplier's posted invoices for the accounting period.

```json
{
  "query": "What's our spending limit with North Quay Supply this quarter, and how much have we posted against it?",
  "entity": { "type": "supplier", "id": "S-1042" },
  "budget": "interactive"
}
```

The passage citation points to section 4.2 of the signed contract, version 3, which sets a CAD 100,000 limit. The fact citation accompanies a posted total of CAD 92,000, with the definition version and journal position it read. The buyer can compare the two before placing an order.

An invoice arriving tomorrow changes the next total, and the original citation still identifies exactly what the first figure was based on. A reviewer can look up the request by its plan ID, see the contract version and fact definition delivered, verify the audit chain, and recompute the fact from the retained journal.

![One request about North Quay Supply returns a contract passage from section 4.2, version 3, setting a CAD 100,000 limit, and a fact of CAD 92,000 posted this quarter, with its definition version and journal position.](images/a-passage-and-a-fact-in-one-answer.png)

## Running on one node or several

A single node ingests, indexes and serves with persistent local storage. In a cluster, nodes share the durable index and divide ingestion, serving and background work. One writer publishes changes for each tenant and collection, and query nodes refresh independently, so they can briefly serve different published versions. After a write, a non-streaming `POST /v1/retrieve` can name `min_version`, and a node that cannot reach that version in time answers `version_not_reached`.

With shared journals, nodes also follow committed fact and audit records in shared storage. An operator-provisioned warm standby joins the serving nodes when requests keep queuing, once it has caught up on data and permissions, and returns to standby when the pressure passes.

## Interfaces

- **HTTP** for applications and operators. Arien-One can serve the API and MCP over HTTPS and pick up renewed certificates without a restart. Your load balancer can also handle TLS. The [OpenAPI specification](openapi.json) describes the public interface.
- **MCP** at `/mcp` for agents, with OAuth sign-in. The default tools are `search`, `ask`, `get_job`, `state`, `explain_route`, `list_sources` and `document_status`, plus `get_facts` when facts are enabled.
- **Clients** for Python and TypeScript, generated from the same specification, which retry `busy` responses to retrieve and ask automatically.

For credentials, configuration and your first request, see the [HTTP guide](HTTP-GUIDE.md).
