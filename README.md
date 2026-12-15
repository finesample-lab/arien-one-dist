# Arien-One

**The context engine for company data.**

![Five sources flow into an index, and the events journal feeds a separate facts store. SharePoint and SAP are in early access. Ada in HR, Ben in retail banking and a voice agent for one customer each receive the items and facts their access rules allow.](images/context-for-each-reader.gif)

Arien-One gives your AI agents the right context: the passages and the facts each person should see, fast enough for a live conversation, from one program you run where you choose.

A customer asks your assistant, "Why was my card declined yesterday?" A good answer needs the card policy, that customer's own declines as of this minute, and nothing that belongs to anyone else. Most teams assemble that from a search index, a database query, a permission filter and a log, then do it again for the next feature. Arien-One does it in one request.

## What you get

- **The right search for each question.** Arien-One decides how to look within the time you allow, from a few milliseconds to a few seconds. Nobody tunes it per feature.
- **Documents and live facts in one answer.** The contract clause and the spend so far. The policy and the account's declines. Each one cited, each one current at the moment of the question.
- **Each person sees only what they should.** Permissions apply inside the search, so restricted material never reaches the result. Two people can ask the same question and get two different, correct answers.
- **Your model sees only what it should.** A customer may see their balance while the hosted model writing the reply never receives it.
- **A record of what was known.** Every answer keeps its sources and their versions, so an authorized reviewer can see later exactly what the agent had in front of it.

## Works with the data you already have

Arien-One connects to the systems you already run and keeps up as they change, with each system's own permissions carried across:

- **Files** in folders and S3-compatible buckets, including access lists already written for Kendra, Q Business or Bedrock. Arien-One reads PDF, DOCX, PPTX, XLSX, XLSM, XLS, ODS, CSV, TSV, HTML, Markdown, JSON, JSON Lines, XML, plain text, source code and EML email, alongside supported scans and photos.
- **Databases.** Postgres is built in. MySQL and MariaDB connect through a connector that follows the change log, so new rows arrive as they're committed.
- **Business systems.** SharePoint document libraries and SAP S/4HANA or ECC, each with permissions rebuilt from the source (early access).
- **Anything else.** Write a connector to the open connector contract, starting from one of ours, or push documents, records and events over HTTP.

A source connected through a live-query connector is searched in place when a question arrives. Either way there is no second database to run, your data stays in your environment, and Arien-One picks up your organization's own names, product codes and acronyms as it goes.

## Fast, accurate, and the same under load

Measured on rc.6 on one 8-vCPU server, over ordinary HTTP from a separate client machine, with the audit record written for every request:

- **Under 10 ms at p99 for `instant` identifier lookups across a million passages**, with eight callers at once, and the right passage in the top ten every time.
- **The right email in the top ten for 91.4% of questions** on EnronQA, a public question set over real company email. Interactive retrieval took around 50 ms at p99 for one caller and under 200 ms for eight.
- **The same answers at one caller and at eight.** The measured retrievals returned the same passages in the same order. Under interactive load, Arien-One queues an admitted request or hands back a continuation for the same plan.
- **No leaks across 24,000 requests from people without access.** Every request from someone without access came back with no passages, no near misses and no facts.

Not everything is fast yet. At the `instant` budget, plain-language questions use keyword search only and find much less than they do at `interactive`. We publish the misses alongside the wins.

## Run it on your infrastructure

Arien-One ships as one container for Linux on x86_64 and ARM64. Give it a persistent volume, the owner token from your secret store, and a configuration file naming your sources and your identity provider:

```bash
docker run -d -p 7878:7878 \
  -e ARIEN_OWNER_TOKEN \
  -v arien-data:/var/lib/arien \
  -v "$PWD/arien.toml:/etc/arien/arien.toml:ro" \
  ghcr.io/finesample-lab/arien-one:v0.1.0-rc.6
```

Your agents then call it over HTTP or MCP, on behalf of the people they serve:

```bash
curl -s https://arien.acme.com/v1/retrieve \
  -H "Authorization: Bearer $AGENT_TOKEN" \
  -H "Arien-User-Statement: $STATEMENT" \
  -d '{"query": "why was my card declined yesterday", "entity": {"type": "account", "id": "acc_51d0"}}'
```

The [HTTP guide](HTTP-GUIDE.md) covers configuration, the three ways a caller proves who it is, time budgets, behaviour under load, facts and the audit record. The public integration interface is described in [openapi.json](openapi.json).

How it works, from sources to audit record: [Architecture](ARCHITECTURE.md).

See [Security](SECURITY.md) for vulnerability reporting and how Arien-One protects your data.

## Try it on a laptop

Follow the [installation guide](INSTALL.md) to put `a-one` on your `PATH`. Builds are available for Linux x86_64, Linux ARM64 and macOS on Apple silicon.

Make a small folder with one restricted file and one open file, then serve it, saying who reads what:

```bash
mkdir -p demo/hr demo/public
printf '# Pay dates\n\nSalary is paid on the 25th of each month.\n' > demo/hr/payroll.md
printf '# Office\n\nThe office opens at 8am on weekdays.\n' > demo/public/office.md
a-one serve --folder ./demo --readers 'hr/**=group:hr' --readers 'public/**=group:everyone'
```

In a second terminal, ask as the owner, then as Ada, who is in `everyone` but not in `hr`:

```bash
curl -s localhost:7878/v1/ask -H "Authorization: Bearer $(cat arien-data/owner.token)" \
  -d '{"query": "when is salary paid"}'

a-one dev-user ada --groups everyone
curl -s localhost:7878/v1/ask -H "Authorization: Bearer $(cat arien-data/dev/ada.token)" \
  -d '{"query": "when is salary paid"}'
```

The owner gets the pay date, with a citation to `hr/payroll.md`. Ada gets no answer, and no hint that a payroll file exists. Same question, different person, nothing leaked.

Every release is signed, and the steps to verify a download are at the end of this page. On macOS, Gatekeeper may ask you to approve `a-one` the first time you run a downloaded copy, because the macOS build carries a Sigstore signature but not yet an Apple Developer ID.

## Who it is for

Arien-One fits organizations that run their own infrastructure, keep their data in place, and are putting agents in front of many people: customers, members, staff across departments. Banking, payments, insurance and procurement are the first uses we designed for.

## Licence

Arien-One is free to evaluate for 31 days under the PolyForm Free Trial licence. For a longer evaluation, a pilot or production use, contact hello@finesample.com.

See [LICENSE.md](LICENSE.md) for the licence terms. The open-source components and models it includes are listed with their licences in `THIRD_PARTY_NOTICES`.

## Verify a release download

Install Cosign from Sigstore, then download `release-manifest.json`, `release-manifest.json.sigstore.json`, your executable, and its matching `.sigstore.json` bundle from the same release. You can verify the OCI archive with the same command by setting `artifact=arien-one.oci.tar`. [Cosign installation](https://docs.sigstore.dev/cosign/system_config/installation/)

```sh
signer='https://github.com/finesample-lab/arien-one-dist/.github/workflows/sign-release.yml@refs/heads/main'
issuer='https://token.actions.githubusercontent.com'
artifact='a-one-linux-amd64'
release='https://github.com/finesample-lab/arien-one-dist/releases/download/v0.1.0-rc.6'
curl -fsSLO "$release/release-manifest.json"
curl -fsSLO "$release/release-manifest.json.sigstore.json"
curl -fsSLO "$release/$artifact.sigstore.json"
cosign verify-blob --bundle release-manifest.json.sigstore.json \
  --certificate-identity "$signer" --certificate-oidc-issuer "$issuer" release-manifest.json
cosign verify-blob --bundle "$artifact.sigstore.json" \
  --certificate-identity "$signer" --certificate-oidc-issuer "$issuer" "$artifact"
```

The authenticated manifest records the byte counts and SHA-256 digests for the binaries, their inventories, and the OCI archive. It also records the index digest for the container. Compare the manifest's tag with the release you selected.

## Verify the registry image

Use the exact digest in the signed manifest to verify and pull the image. Docker selects the platform from the two-architecture index.

```sh
image=$(jq -r '.image.repository + "@" + .image.digest' release-manifest.json)
cosign verify --certificate-identity "$signer" --certificate-oidc-issuer "$issuer" "$image"
docker pull "$image"
```
