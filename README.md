# Arien-One releases

Download signed Arien-One binaries for Linux x86_64, Linux ARM64, and macOS ARM64. The release assets also include an OCI image archive for both Linux architectures, SHA-256 checksums, and software bills of materials. [Releases](https://github.com/finesample-lab/arien-one-dist/releases)

The public signing workflow uses the Sigstore certificate identity below. The macOS binary carries a Sigstore signature. Gatekeeper can require local approval for a browser download because the binary has no Apple Developer ID signature or notarization. [Apple Gatekeeper guidance](https://support.apple.com/en-us/102445)

## Verify a release download

Install Cosign from Sigstore, then download `release-manifest.json`, `release-manifest.json.sigstore.json`, your executable, and its matching `.sigstore.json` bundle from the same release. You can verify the OCI archive with the same command by setting `artifact=arien-one.oci.tar`. [Cosign installation](https://docs.sigstore.dev/cosign/system_config/installation/)

```sh
signer='https://github.com/finesample-lab/arien-one-dist/.github/workflows/sign-release.yml@refs/heads/main'
issuer='https://token.actions.githubusercontent.com'
artifact='a-one-linux-amd64'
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
