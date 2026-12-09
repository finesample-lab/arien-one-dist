# Arien-One

**The context engine for company data.**

Arien-One gives your AI agents the right context: the passages and the facts each person should see, fast enough for a live conversation, from one program you run where you choose.

A customer asks your assistant, "Why was my card declined yesterday?" A good answer needs the card policy, that customer's own declines as of this minute, and nothing that belongs to anyone else. Most teams assemble that from a search index, a database query, a permission filter and a log, then do it again for the next feature. Arien-One can retrieve the policy and the caller's configured account facts in one request.

## What you get

- **The right search for each question.** Arien-One decides how to look within the time you allow, from a few milliseconds to a few seconds. Nobody tunes it per feature.
- **Documents and live facts in one answer.** The contract clause and the spend so far. The policy and the account's declines. Each one cited and tied to the source version used.
- **Each person sees only what they should.** Permissions apply inside the search, so restricted material never reaches the result. Two people can ask the same question and get different results based on what they should see.
- **Your model sees only what it should.** Destination policy can let a customer see their balance while withholding it from the hosted model writing the reply.
- **A record of what was known.** The delivery audit records source versions and evidence identifiers for review.

## Works with the data you already have

Arien-One connects to the systems you already run and keeps up as they change, with each system's own permissions carried across:

- **Files** in folders and S3-compatible buckets, including access lists already written for Kendra, Q Business or Bedrock. Scans and photos are read alongside digital files.
- **Databases.** Postgres is built in. A separate MySQL and MariaDB connector can stream committed changes from the binary log.
- **Business systems.** Separate connectors for SharePoint document libraries and SAP S/4HANA or ECC rebuild access from the source. These connectors have been tested against stand-in services. Ask us about an early-access pilot.
- **Other sources.** Connect a service that implements the connector protocol or push documents, records and events over HTTP.

A connector that supports live search can search its source in place. Arien-One stores its own index and learns your organization's names, product codes and acronyms from connected sources. You choose where it runs and which configured external services can receive data.

## Measured on the reference server

These runs used an 8-vCPU Arm64 EC2 server, ordinary HTTP from a separate client, and durable audit for every request.

- **Under 12 ms p99 for warm identifier lookups.** Over one million synthetic chunks, keyword-only instant found the target in the top ten for all 500 identifier questions in each eight-caller pass.
- **89% recall@10 at one and eight callers.** An interactive EnronQA development run used 1,000 questions over 17,335 chunks from five mailboxes. The p99 to complete context was 51.4 ms at one caller and 156.1 ms at eight. This measured retrieval.
- **Same-plan continuation for interactive HTTP retrieval.** Admitted requests keep their plan. When a request needs more time, the caller can poll for the completed result. This behaviour was tested separately with a forced delay.
- **Zero passages, closest passages or facts returned across 24,000 denied controls** in the warm one-million-chunk comparison.

The default `instant` tier uses keyword search. Its natural-language lookup recall was 24.4% and 26.0% in the two eight-caller passes of the synthetic million-chunk test. The `interactive` tier also uses meaning search.

## Run it on your infrastructure

Arien-One ships as one container for Linux on x86_64 and ARM64. Give it a persistent volume, the owner token from your secret store, and a configuration file naming your sources and your identity provider. Put `arien.toml` and the public JWKS files it references in `./arien-config`. See the [HTTP guide](HTTP-GUIDE.md) for the configuration. Export `ARIEN_OWNER_TOKEN` from your secret store before starting the container.

```bash
docker run -d -p 127.0.0.1:7878:7878 \
  -e ARIEN_OWNER_TOKEN \
  -v arien-data:/var/lib/arien \
  --mount "type=bind,source=$PWD/arien-config,target=/etc/arien,readonly" \
  ghcr.io/finesample-lab/arien-one:v0.1.0-rc.3
```

Your agents then call it over HTTP or MCP, on behalf of the people they serve:

```bash
curl -s https://arien.acme.com/v1/retrieve \
  -H "Authorization: Bearer $AGENT_TOKEN" \
  -H "Arien-User-Statement: $STATEMENT" \
  -H 'Content-Type: application/json' \
  -d '{"query": "why was my card declined yesterday", "entity": {"type": "account", "id": "acc_51d0"}}'
```

The [HTTP guide](HTTP-GUIDE.md) covers configuration, the three ways a caller proves who it is, time budgets, behaviour under load, facts and the audit record. The public integration routes are described in [openapi.json](openapi.json).

## Try it on a laptop

Download the executable for your operating system and CPU from [v0.1.0-rc.3](https://github.com/finesample-lab/arien-one-dist/releases/tag/v0.1.0-rc.3).

| Platform | Download |
| --- | --- |
| Linux x86_64 | [a-one-linux-amd64](https://github.com/finesample-lab/arien-one-dist/releases/download/v0.1.0-rc.3/a-one-linux-amd64) |
| Linux ARM64 | [a-one-linux-arm64](https://github.com/finesample-lab/arien-one-dist/releases/download/v0.1.0-rc.3/a-one-linux-arm64) |
| macOS Apple silicon | [a-one-macos-arm64](https://github.com/finesample-lab/arien-one-dist/releases/download/v0.1.0-rc.3/a-one-macos-arm64) |

[Verify the download](#verify-a-release-download) before running it. The following example assumes you chose the Linux x86_64 file. Use the filename you downloaded on either of the other platforms. On macOS, Gatekeeper can require local approval for a browser download. The macOS binary carries a Sigstore signature and has no Apple Developer ID signature or notarization. [Apple Gatekeeper guidance](https://support.apple.com/en-us/102445)

```sh
mv a-one-linux-amd64 a-one
chmod +x a-one
mkdir -p demo
printf '# Office hours\n\nThe office opens at 8am on weekdays.\n' > demo/office.md
./a-one serve --folder ./demo
```

Use any folder you choose in place of `./demo`. Leave the server running and wait for it to report ready. In a second terminal in the same directory, search the folder. The local owner credential is read from its file.

```sh
curl -fsS http://127.0.0.1:7878/readyz
curl -fsS http://127.0.0.1:7878/v1/retrieve \
  -H "Authorization: Bearer $(cat arien-data/owner.token)" \
  -H 'Content-Type: application/json' \
  -d '{"query":"When does the office open?","collections":["docs"]}'
```

If the server is ready and still indexing the folder, repeat the search once the file is indexed. The response contains a passage from `office.md` and its citation ID. Use `/v1/ask` with the same request to receive a written answer with citations.

### Try two readers

Stop the first server. Make a small folder with one restricted file and one open file, then serve it with a separate data directory.

```bash
mkdir -p readers/hr readers/public
printf '# Pay dates\n\nSalary is paid on the 25th of each month.\n' > readers/hr/payroll.md
printf '# Office\n\nThe office opens at 8am on weekdays.\n' > readers/public/office.md
./a-one serve --folder ./readers --data-dir ./reader-data \
  --readers 'hr/**=group:hr' --readers 'public/**=group:everyone'
```

In a second terminal, ask as the owner, then as Ada, who has the `everyone` label.

```bash
curl -fsS http://127.0.0.1:7878/v1/ask \
  -H "Authorization: Bearer $(cat reader-data/owner.token)" \
  -H 'Content-Type: application/json' -d '{"query": "when is salary paid"}'

./a-one dev-user ada --data-dir ./reader-data --groups everyone
curl -fsS http://127.0.0.1:7878/v1/ask \
  -H "Authorization: Bearer $(cat reader-data/dev/ada.token)" \
  -H 'Content-Type: application/json' -d '{"query": "when is salary paid"}'
```

The owner can read the pay date and its citation. Ada should receive no payroll text or citation.

### Run the container

Stop the laptop server first or choose another host port. Load `ARIEN_OWNER_TOKEN` from your secret store into the environment and export it before starting Docker. Pass the variable name to Docker and keep its value in your secret store. The bind mount shares the example folder read-only, and the named volume stores the runtime's data between starts.

```sh
: "${ARIEN_OWNER_TOKEN:?Load the owner token from your secret store}"
export ARIEN_OWNER_TOKEN
docker run --rm --name arien-one \
  -p 127.0.0.1:7878:7878 \
  -e ARIEN_OWNER_TOKEN \
  --mount type=volume,source=arien-data,target=/var/lib/arien \
  --mount "type=bind,source=$PWD/demo,target=/documents,readonly" \
  ghcr.io/finesample-lab/arien-one:v0.1.0-rc.3 \
  serve --folder /documents --data-dir /var/lib/arien --listen 0.0.0.0:7878
```

After `/readyz` reports ready, use the same first-search request with `Authorization: Bearer $ARIEN_OWNER_TOKEN`. Keep the named volume to reopen the index. [HTTP guide](HTTP-GUIDE.md) · [OpenAPI description](openapi.json)

## Who it is for

Arien-One fits organizations that run their own infrastructure, keep their data in place, and are putting agents in front of many people: customers, members, staff across departments. Banking, payments, insurance and procurement are the first uses we designed for.

## Licence and notices

[Evaluation licence](LICENSE.md) · [Third-party notices for rc.3](https://github.com/finesample-lab/arien-one-dist/releases/download/v0.1.0-rc.3/THIRD-PARTY-NOTICES.txt)

Questions about evaluation or a pilot can go to hello@finesample.com.

## Verify a release download

Install Cosign from Sigstore, then download `release-manifest.json`, `release-manifest.json.sigstore.json`, your executable, and its matching `.sigstore.json` bundle from the same release. You can verify the OCI archive with the same command by setting `artifact=arien-one.oci.tar`. [Cosign installation](https://docs.sigstore.dev/cosign/system_config/installation/)

```sh
signer='https://github.com/finesample-lab/arien-one-dist/.github/workflows/sign-release.yml@refs/heads/main'
issuer='https://token.actions.githubusercontent.com'
artifact='a-one-linux-amd64'
release='https://github.com/finesample-lab/arien-one-dist/releases/download/v0.1.0-rc.3'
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
