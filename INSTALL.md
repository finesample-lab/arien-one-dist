# Install Arien-One

Arien-One runs on Linux x86_64, Linux ARM64 and macOS on Apple silicon. The commands below put the executable and the scan model pack together in one directory. For Docker, see [Run it on your infrastructure](README.md#run-it-on-your-infrastructure).

## Verify and install rc.7

Use `curl`, Python 3 and OpenSSL. These commands verify the release manifest with fineSample’s AWS KMS public key, then check the size and SHA-256 of the executable and model pack against that signed manifest. They install both files in `$HOME/.local/bin`.

Before you start, compare the SHA-256 of the PEM file below with the fingerprint in fineSample’s independent DNS TXT record (`dig +short TXT _arien-release-key.finesample.com`). For rc.7 it is `ded9b6180eb00c5fe60edbe936e207ccc703e3b765526f48c7e83f586c20fa11`. Stop if they differ. For releases through rc.6, use the [rc.6 verification instructions](https://github.com/finesample-lab/arien-one-dist/blob/v0.1.0-rc.6/INSTALL.md).

```sh
(
  set -eu
  tag=v0.1.0-rc.7
  release="https://github.com/finesample-lab/arien-one-dist/releases/download/$tag"
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)  binary=a-one-linux-amd64 ;;
    Linux-aarch64) binary=a-one-linux-arm64 ;;
    Darwin-arm64)  binary=a-one-macos-arm64 ;;
    *) echo "Unsupported platform" >&2; exit 1 ;;
  esac
  dest="$HOME/.local/bin"
  mkdir -p "$dest"
  work=$(mktemp -d "$dest/.arien-install.XXXXXXXX")
  trap 'rm -rf "$work"' EXIT
  cd "$work"
  cat > arien-release.pem <<'KEY'
-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEJR1anxSBYoa/FDCNWvbKJY9/s/Ro
2rUjxvgVXVkeUp5PVV99ginidtoOmsOPLb0UfBuQdYMfV9WVMoQyivuKhg==
-----END PUBLIC KEY-----
KEY
  download() {
    curl --proto '=https' --proto-redir '=https' -fsSL -o "$1" "$release/$1"
  }
  download release-manifest.json
  download release-manifest.json.sigstore.json
  python3 - <<'PY'
import base64, hashlib, json
from pathlib import Path

key = Path("arien-release.pem").read_bytes()
if hashlib.sha256(key).hexdigest() != "ded9b6180eb00c5fe60edbe936e207ccc703e3b765526f48c7e83f586c20fa11":
    raise SystemExit("Unexpected fineSample release key")
bundle = json.loads(Path("release-manifest.json.sigstore.json").read_bytes())
signature = base64.b64decode(bundle["messageSignature"]["signature"], validate=True)
Path("manifest.sig").write_bytes(signature)
PY
  openssl dgst -sha256 -verify arien-release.pem -signature manifest.sig release-manifest.json
  download "$binary"
  download a-one-models.pack
  python3 - "$tag" "$binary" <<'PY'
import hashlib, json, sys
from pathlib import Path

manifest = json.loads(Path("release-manifest.json").read_bytes())
if manifest["schema"] != "arien-release-manifest/1" or manifest["tag"] != sys.argv[1]:
    raise SystemExit("Unexpected release")
for name in (sys.argv[2], "a-one-models.pack"):
    entry = manifest["artifacts"][name]
    digest = hashlib.sha256()
    with Path(name).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
        if f.tell() != entry["bytes"] or digest.hexdigest() != entry["sha256"]:
            raise SystemExit("Verification failed for " + name)
PY
  chmod 755 "$binary"
  chmod 644 a-one-models.pack
  mv -f a-one-models.pack "$dest/a-one-models.pack"
  mv -f "$binary" "$dest/a-one"
)
```

Add the install directory to your path and check that the executable starts.

```sh
export PATH="$HOME/.local/bin:$PATH"
a-one --version
```

Follow the [laptop quickstart](README.md#try-it-on-a-laptop) to serve a folder and make your first request. Keep `a-one-models.pack` beside the executable if you move it.

## Storage for low latency

For latency-sensitive deployments, put the data directory and audit log on local NVMe or provision storage with comparably fast durable writes. Arien-One waits for the audit record to reach durable storage before sending a response. A slow write or a queue of earlier writes can delay even a lookup that scores just one passage.

On one Linux ARM64 r7g.2xlarge with a shared encrypted gp3 volume at 3,000 IOPS and 125 MiB/s, audit took 6.02 ms of the 12.35 ms request at p99. That run used eight concurrent HTTP callers, 500 distinct Instant identifier lookups over one million passages, eight excluded warm-ups and no result-cache hits. [Compare both storage configurations](ARCHITECTURE.md). Measure durable write latency under your expected load and plan for recovery if the node’s local storage is lost.

## Browser downloads on macOS

The Apple silicon executable is not notarized. If macOS blocks a browser download when you first open it, verify the file against the signed release manifest. Then go to **System Settings > Privacy & Security**, click **Open Anyway** for that file and confirm. [Apple's instructions](https://support.apple.com/en-us/102445) explain when this option appears.
