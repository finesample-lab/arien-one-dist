# Arien-One

**The context engine for company data.**

Arien-One gives your AI agents the right context: the passages and the facts each person should see, fast enough for a live conversation, from one program you run where you choose.

A teammate asks your assistant, "Are we still within this supplier's contract limit?" A good answer needs the contract clause and the current spend that teammate should see. Arien-One can return both in one request, with the source of each.

## What you get

- **The right search for each question.** Arien-One decides how to look within the time you allow, from a few milliseconds to a few seconds. Nobody tunes it per feature.
- **Documents and live facts in one answer.** The contract clause and the spend so far, each cited and tied to the version used.
- **Each person sees only what they should.** Permissions apply inside the search, so restricted material never reaches the result. Two people can ask the same question and get two different, correct answers.
- **Your model sees only what it should.** A caller can read a value that the hosted reply model is restricted from receiving.
- **A record of what was known.** Every answer keeps its sources and their versions, so an authorized reviewer can see later exactly what the agent had in front of it.

It indexes documents from folders and S3, extracts text from scans and photos, and syncs configured records from Postgres. Arien-One keeps its index on the infrastructure you choose and learns names, product codes and acronyms from your sources.

## Measured on the reference server

The measurements below used an 8-vCPU Arm64 EC2 server, a separate client, ordinary HTTP and durable audit.

- An earlier candidate using keyword-only instant retrieval found the target in the top ten for all measured warm identifier lookups at eight callers over one million chunks. Its two paired p99 measurements were 11.2 ms and 10.3 ms.
- On a separate development run with 17,335 chunks from five EnronQA mailboxes, interactive recall@10 was 89.0% at both one and eight callers. The p99 to complete context was 51.4 ms and 156.1 ms respectively.
- The warm one-million-chunk comparison returned no passages, closest passages or facts on its 24,000 denied controls.

The current instant default uses keyword search. Interactive also uses meaning search.

## Quickstart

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

The response contains a passage from `office.md` and its citation ID. Use `/v1/ask` with the same request to receive a written answer with citations.

### Try two readers

Create a folder with an HR note and an office note. Stop the first server before starting this one, and use a separate data directory for this example.

```sh
mkdir -p readers/hr readers/public
printf '# Pay dates\n\nSalary is paid on the 25th of each month.\n' > readers/hr/payroll.md
printf '# Office\n\nThe office opens at 8am on weekdays.\n' > readers/public/office.md
./a-one serve --folder ./readers --data-dir ./reader-data \
  --readers 'hr/**=group:hr' --readers 'public/**=group:everyone'
```

In a second terminal, ask as the owner, then as Ada, a development user with the `everyone` label.

```sh
curl -fsS http://127.0.0.1:7878/v1/ask \
  -H "Authorization: Bearer $(cat reader-data/owner.token)" \
  -H 'Content-Type: application/json' -d '{"query":"When is salary paid?"}'
./a-one dev-user ada --data-dir ./reader-data --groups everyone
curl -fsS http://127.0.0.1:7878/v1/ask \
  -H "Authorization: Bearer $(cat reader-data/dev/ada.token)" \
  -H 'Content-Type: application/json' -d '{"query":"When is salary paid?"}'
```

The owner can read the payroll note and gets its citation. Ada should receive no payroll text or citation. For an integration, use your configured identity provider or an agent credential.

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

Arien-One fits organizations that run their own infrastructure and give agents access to documents and records on behalf of customers, members, or staff across departments.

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
