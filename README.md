# Arien-One

**The context layer for AI agents.**

![Five sources flow into an index, and the events journal feeds a separate facts store. SharePoint and SAP are in early access. Ada in HR, Ben in retail banking and a voice agent for one customer each receive the items and facts their access rules allow.](images/context-for-each-reader.gif)

AI should understand the business it serves, from the data the business already has. You can rent the intelligence. Own the context.

One program in place of complex infrastructure glue, delivering permission-aware answers from your documents and live databases, wherever your data lives. Fast enough for real-time voice agents, and deep enough for long-running research.

A relationship manager asks her agent, “Is Northwind Logistics still within its loan covenants?”

In this example, the credit agreement requires a debt service coverage ratio of at least 1.25 at the end of each quarter. Arien-One returns the clause and the bank’s figures in one response, with a source for each. Northwind reported 1.27 in Q2. The Q3 financials are missing, so the agent can confirm that Northwind met the Q2 requirement and explain what it needs to check Q3. The manager sees only clients in her portfolio.

## What you get

- **The right search for each question.** Arien-One decides how to look within the time you allow, from a few milliseconds to a few seconds. Nobody tunes it per feature.
- **Documents and live facts in one answer.** The contract clause and the spend so far. The loan covenant and the borrower’s quarterly debt service coverage. Each one cited, each one current at the moment of the question.
- **Each person sees only what they should.** Permissions apply inside the search, so restricted material never reaches the result. Two people can ask the same question and get two different, correct answers.
- **Your model sees only what it should.** A customer may see their balance while the hosted model writing the reply never receives it.
- **A record of what was known.** Every answer keeps its sources and their versions, so an authorized reviewer can see later exactly what the agent had in front of it.

## Built for the agents your people already use

MCP clients connect to Arien-One directly. Each person signs in through your identity provider and sees only what they're allowed to see. Revoke someone, and every server refuses them within seconds. Agents serving customers outside your directory send a short signed statement naming the person they act for.

[Set up permissions with Microsoft Entra ID](IDENTITY-GUIDE.md).

For multi-step research, your agent's model chooses each next step, and Arien-One answers each search within its time budget. The investigation stays fast, and every step is checked against the person's access.

## What makes it different

- **Hidden documents never shape your results.** Ranking is computed only from what each person can read, so restricted material can't shift a result or hint that it exists.
- **Fast and exact together.** A lookup by code across a million passages comes back in a few milliseconds and matches an exhaustive search exactly.
- **Load never changes the answer.** A busy server says so and asks the caller to retry, so a busy hour never quietly changes what an agent is told.
- **Your servers, your choice of model.** Arien-One runs on ordinary CPUs beside your data, with its own models for understanding documents and deciding how to search. Your agents can use any frontier model and switch whenever they like.

## Written answers are in preview

`POST /v1/ask` can return a cited answer, evidence alone or an abstention. Arien-One checks every claim against its cited source before delivering it. For multi-step questions, [let your agent retrieve each step](MULTI-HOP-GUIDE.md).

## Works with the data you already have

Arien-One connects to the systems you already run and keeps up as they change, with each system's own permissions carried across:

- **Files** in folders and S3-compatible buckets, including access lists already written for Kendra, Q Business or Bedrock. Arien-One reads PDF, DOCX, PPTX, XLSX, XLSM, XLS, ODS, CSV, TSV, HTML, Markdown, JSON, JSON Lines, XML, plain text, source code and EML email, alongside supported scans and photos.
- **Databases.** Postgres is built in. MySQL and MariaDB connect through a connector that follows the change log, so new rows arrive as they're committed.
- **Business systems.** SharePoint document libraries and SAP S/4HANA or ECC, each with permissions rebuilt from the source (early access).
- **Anything else.** Write a connector to the open connector contract, starting from one of ours, or push documents, records and events over HTTP.

At the interactive budget, Arien-One can search a live source in place. Instant searches skip live sources. The response names skipped sources in `not_searched`. Either way there is no second database to run, your data stays in your environment, and Arien-One picks up your organization's own names, product codes and acronyms as it goes.

## Fast, accurate, and the same under load

We measured retrieval on Linux ARM64. The rc.7 EnronQA figures are for retrieval without built-in OCR. The rc.7 latency figures include built-in OCR.

On rc.7, **the right email appeared in the top ten for 94.0% of 1,000 EnronQA questions** at both one and eight concurrent callers. The same questions scored 91.4% on rc.6. Both builds searched the same 17,335 passages from five mailboxes on one 8-vCPU r7gd.2xlarge node, using Interactive over HTTP from a separate client with durable audit and default workers. Each run had 200 warm-up requests and one measured cache hit.

With eight concurrent HTTP callers on one 8-vCPU Linux ARM64 node (r7gd.2xlarge), rc.7 Interactive retrieval took **160 ms at p99 on EnronQA** and **50 ms at p99 on the mixed services workload**. Both runs used durable audit, eight warm-ups and no result-cache hits. EnronQA used a separate client and 1,000 distinct questions over 17,335 passages. The services run used loopback HTTP, PostgreSQL and S3Mock on three documents. It measured 384 Interactive requests alongside 128 Instant requests.

On a separate held-out set of 500 questions from 19 other mailboxes, rc.7 with default retrieval scored **90.6% recall@10** against **92.4%** for a comparator with MiniLM reranking. This serial run on one r7gd.2xlarge node covered 102,803 passages. The paired difference was −1.80 percentage points (95% interval −4.81 to +0.99). The comparison established neither a statistically significant loss nor non-inferiority within two points. The respective nDCG@10 scores were 0.7837 and 0.7895.

For `instant` identifier lookups, **p99 was under 10 ms on the local NVMe reference configuration**. We ran the same 500 distinct questions over one million passages in four segments on each configuration. Each run used one 8-vCPU Linux ARM64 node, eight concurrent HTTP callers from a separate c6g.large in the same availability zone, production worker defaults and durable audit. We excluded eight warm-ups and recorded no result-cache hits.

| rc.7 configuration | HTTP p99 | Exact top ten |
|---|---:|---:|
| r7gd.2xlarge, local NVMe | 3.18 ms | 500/500 |
| r7g.2xlarge, encrypted gp3, 3,000 IOPS and 125 MiB/s | 12.35 ms | 500/500 |

Both runs stayed under 15 ms at p99. Every top ten matched exhaustive scoring, including score bits and tie order. The gp3 run used one initialized 120 GiB volume for the index, journal, jobs and audit log.

Other measurements on rc.6 used one node with 8 vCPUs, HTTP from a separate client and an audit record for every request:

- **The same answers at one caller and at eight.** The measured retrievals returned the same passages in the same order. Under interactive load, Arien-One queues an admitted request or hands back a continuation for the same plan.
- **Access applies to every result.** People without access receive no passages, near misses or facts.

Not everything is fast yet. At the `instant` budget, plain-language questions use keyword search only and find much less than they do at `interactive`. We publish the misses alongside the wins.

## Run it on your infrastructure

[What changed in rc.7.1](release-notes/v0.1.0-rc.7.1.md) · [Upgrade an existing deployment](UPGRADE-rc.7.1.md)

This Linux x86_64 or ARM64 example uses a load balancer on the same host to terminate HTTPS. Mount the owner token from your secret store and supply a configuration file naming your sources and identity provider.

```bash
docker run -d -p 127.0.0.1:7878:7878 \
  -e ARIEN_OWNER_TOKEN_FILE=/run/secrets/owner -e ARIEN_ALLOW_PLAIN_HTTP=1 \
  -v "$PWD/owner.token:/run/secrets/owner:ro" \
  -v arien-data:/var/lib/arien \
  -v "$PWD/arien.toml:/etc/arien/arien.toml:ro" \
  ghcr.io/finesample-lab/arien-one:v0.1.0-rc.7.1
```

`ARIEN_ALLOW_PLAIN_HTTP=1` serves plain HTTP inside the container for a load balancer in front that handles HTTPS. To serve HTTPS from the container instead, add a `[tls]` section with your certificate and key to `arien.toml` and leave the variable out.

Your agents then call it over HTTP or MCP, on behalf of the people they serve:

```bash
curl -s https://arien.acme.com/v1/retrieve \
  -H "Authorization: Bearer $AGENT_TOKEN" \
  -H "Arien-User-Statement: $STATEMENT" \
  -d '{"query": "Is Northwind Logistics still within its loan covenants?", "entity": {"type": "borrower", "id": "northwind-logistics"}}'
```

The [HTTP guide](HTTP-GUIDE.md) covers configuration, the three ways a caller proves who it is, time budgets, behaviour under load, facts and the audit record. The public integration interface is described in [openapi.json](openapi.json).

How it works, from sources to audit record: [Architecture](ARCHITECTURE.md).

See [Security](SECURITY.md) for vulnerability reporting and how Arien-One protects your data.

## Try it on a laptop

Install it. This takes about a minute on Linux x86_64, Linux ARM64 or macOS on Apple silicon:

```bash
curl -fsSL https://raw.githubusercontent.com/finesample-lab/arien-one-dist/main/quick-install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
```

Or hand the whole setup to your coding agent with this prompt:

> Read https://raw.githubusercontent.com/finesample-lab/arien-one-dist/main/skills/arien-one-setup/SKILL.md and set up Arien-One for me.

Make a small folder with one restricted file and one open file, then serve it, saying who reads what:

```bash
mkdir -p demo/hr demo/public
printf '# Pay dates\n\nSalary is paid on the 25th of each month.\n' > demo/hr/payroll.md
printf '# Office\n\nThe office opens at 8am on weekdays.\n' > demo/public/office.md
a-one serve --folder ./demo --readers 'hr/**=group:hr' --readers 'public/**=group:everyone'
```

Wait for `a-one is listening on`. In a second terminal, try the preview as the owner, then as Ada, who is in `everyone` but not in `hr`:

```bash
curl -s localhost:7878/v1/ask -H "Authorization: Bearer $(cat arien-data/owner.token)" \
  -d '{"query": "when is salary paid"}'

a-one dev-user ada --groups everyone
curl -s localhost:7878/v1/ask -H "Authorization: Bearer $(cat arien-data/dev/ada.token)" \
  -d '{"query": "when is salary paid"}'
```

The owner gets the pay date, with a citation to `hr/payroll.md`. Ada gets no answer, and no hint that a payroll file exists. Same question, different person, nothing leaked.

Follow the [installation guide](INSTALL.md) to verify your download. The macOS binary is signed with fineSample’s release key and is not notarized by Apple. The guide also covers the first launch through Gatekeeper.

## Who it is for

Organisations that keep their data in place and put agents in front of many people: customers, members, citizens and staff. Banks, insurers and payment companies, power utilities, government departments and software platforms are among the first.

## Licence

Arien-One is free to evaluate for 31 days under the PolyForm Free Trial licence. For a longer evaluation, a pilot or production use, contact hello@finesample.com.

See [LICENSE.md](LICENSE.md) for the licence terms. The open-source components and models it includes are listed with their licences in `THIRD_PARTY_NOTICES`.

## Verify a release download

Use the [rc.7.1 installation guide](INSTALL.md#verify-and-install-rc71) to check the fineSample public key, verify the signed manifest and match the executable and scan model pack to it. The [security policy](SECURITY.md#verifying-releases) lists the key fingerprint. For older downloads, follow the [rc.6 verification instructions](https://github.com/finesample-lab/arien-one-dist/blob/v0.1.0-rc.6/INSTALL.md).

## Verify the registry image

Use the verified [release key](arien-release.pem) and the signed manifest from the same release. Confirm the manifest tag is `v0.1.0-rc.7.1` before you use its image digest. With Cosign, jq and Docker installed, run these commands from the directory containing both files.

```sh
(
  set -eu
  image=$(jq -er 'select(.tag == "v0.1.0-rc.7.1") | .image.repository + "@" + .image.digest' release-manifest.json)
  cosign verify --key arien-release.pem "$image"
  docker pull "$image"
)
```

For connectors in containers, use the [connector profiles](SECURITY.md#connector-profiles).
