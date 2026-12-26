# Install Arien-One

Arien-One runs on Linux x86_64, Linux ARM64 and macOS on Apple silicon. Installing takes about a minute. The commands below put the executable and the scan model pack together in one directory. For Docker, see [Run it on your infrastructure](README.md#run-it-on-your-infrastructure).

## Quick install

```sh
curl -fsSL https://raw.githubusercontent.com/finesample-lab/arien-one-dist/main/quick-install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
a-one --version
```

The installer needs `curl`, Python 3 and OpenSSL. It checks every file against fineSample's signed release manifest before it installs anything, then puts `a-one` and its model pack in `~/.local/bin`.

Next, follow the [laptop quickstart](README.md#try-it-on-a-laptop) to serve a folder and make your first request.

**Handing this to an agent?** Give your coding agent this prompt:

> Read https://raw.githubusercontent.com/finesample-lab/arien-one-dist/main/skills/arien-one-setup/SKILL.md and set up Arien-One for me.

## Verify and install rc.7.1

The quick installer runs exactly these commands.

Use `curl`, Python 3 and OpenSSL. These commands verify the release manifest with fineSample’s AWS KMS public key, then check the size and SHA-256 of the executable and model pack against that signed manifest. They install both files in `$HOME/.local/bin`.

Before you start, compare the SHA-256 of the PEM file below with the fingerprint in fineSample’s independent DNS TXT record (`dig +short TXT _arien-release-key.finesample.com`). For rc.7.1 it is `ded9b6180eb00c5fe60edbe936e207ccc703e3b765526f48c7e83f586c20fa11`. Stop if they differ. For releases through rc.6, use the [rc.6 verification instructions](https://github.com/finesample-lab/arien-one-dist/blob/v0.1.0-rc.6/INSTALL.md).

```sh
(
  set -eu
  tag=v0.1.0-rc.7.1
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
  if [ "$binary" = a-one-macos-arm64 ]; then
    mv -f "$binary" "$dest/a-one"
  else
    cat > a-one <<'LAUNCHER'
#!/bin/sh
# Keep the verified executable next to its scan pack. Allow an operator override.
self=$(readlink -f -- "$0") || exit 1
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX-4}"
exec "${self%/*}/a-one.bin" "$@"
LAUNCHER
    chmod 755 a-one
    mv -fT "$binary" "$dest/a-one.bin"
    mv -fT a-one "$dest/a-one"
  fi
)
```

Add the install directory to your path and check that the executable starts.

```sh
export PATH="$HOME/.local/bin:$PATH"
a-one --version
```

Follow the [laptop quickstart](README.md#try-it-on-a-laptop) to serve a folder and make your first request. Keep `a-one-models.pack` beside the executable if you move it.

On Linux, Arien-One runs with MALLOC_ARENA_MAX=4, which keeps memory lower while documents are indexed. Indexing under search load is about a fifth slower with it. Remove the setting if indexing speed matters more to you than memory.

The Linux installer keeps the verified executable as `a-one.bin` beside the `a-one` launcher and model pack. Run `a-one.bin` directly to skip the launcher setting, or pass `-e MALLOC_ARENA_MAX=` to Docker to clear the image default.

## Run connectors in a container

Download `connector-seccomp.json` and, on hosts with AppArmor, `connector-apparmor` from the same release. Verify the signed manifest and tag as above. Compare each file’s byte count and SHA-256 with its entry in `artifacts`. Stop if either differs. See [what the profiles allow](SECURITY.md#connector-profiles).

Each isolated connector runs in its own user, network and mount namespaces. Container engines' default security profiles refuse these, so a container whose connectors run isolated needs the two profiles that ship with the release: `connector-seccomp.json` and, on hosts that use AppArmor, `connector-apparmor`. Containers without connectors need neither.

### Docker

On a host with AppArmor, such as Debian or Ubuntu, install the AppArmor profile and load it. Installed in `/etc/apparmor.d`, it is loaded again at every boot.

```sh
sudo install -m 0644 connector-apparmor /etc/apparmor.d/arien-connector
sudo apparmor_parser -r -W /etc/apparmor.d/arien-connector
```

Then run the container with both profiles:

```sh
docker run -d -p 7878:7878 \
  --security-opt seccomp=connector-seccomp.json \
  --security-opt apparmor=arien-connector \
  -e ARIEN_OWNER_TOKEN_FILE=/run/secrets/arien-owner-token \
  -v "$PWD/owner.token:/run/secrets/arien-owner-token:ro" \
  -e ARIEN_ALLOW_PLAIN_HTTP=1 \
  -v arien-data:/var/lib/arien \
  -v "$PWD/arien.toml:/etc/arien/arien.toml:ro" \
  ghcr.io/finesample-lab/arien-one:v0.1.0-rc.7.1
```

On a host without AppArmor, such as Amazon Linux, Fedora or Red Hat Enterprise Linux, leave out `--security-opt apparmor=arien-connector`.

The AppArmor profile needs AppArmor 4.0 or later, as in Debian 13 and Ubuntu 24.04. Debian 12 and Ubuntu 22.04 have AppArmor 3, which doesn't restrict user namespaces: there, change the profile's `abi <abi/4.0>,` line to `abi <abi/3.0>,` and delete the four lines marked `AppArmor 4.0` before loading it.

### Kubernetes

Load the AppArmor profile on every node that runs Arien-One, for example from your node image or a DaemonSet, and put `connector-seccomp.json` in each node's kubelet seccomp directory, `/var/lib/kubelet/seccomp/` by default. Then set both profiles in the Arien-One container's `securityContext` (Kubernetes 1.30 or later):

```yaml
securityContext:
  seccompProfile:
    type: Localhost
    localhostProfile: connector-seccomp.json
  appArmorProfile:
    type: Localhost
    localhostProfile: arien-connector
```

On earlier Kubernetes versions, set the AppArmor profile with the pod annotation `container.apparmor.security.beta.kubernetes.io/<container name>: localhost/arien-connector`.

### Ubuntu 24.04 without a container

Ubuntu 23.10 and later refuse user namespaces to programs without an AppArmor profile that allows them (`kernel.apparmor_restrict_unprivileged_userns = 1`). Give `a-one` such a profile, naming the path you installed it to:

```sh
sudo tee /etc/apparmor.d/a-one >/dev/null <<EOF
abi <abi/4.0>,
include <tunables/global>

profile a-one $HOME/.local/bin/a-one flags=(unconfined) {
  userns,
  include if exists <local/a-one>
}
EOF
sudo apparmor_parser -r /etc/apparmor.d/a-one
```

Inside a container on Ubuntu 24.04, the container's own profile applies instead, so follow the Docker or Kubernetes steps above.

## Storage for low latency

For latency-sensitive deployments, put the data directory and audit log on local NVMe or provision storage with comparably fast durable writes. Arien-One waits for the audit record to reach durable storage before sending a response. A slow write or a queue of earlier writes can delay even a lookup that scores just one passage.

In the rc.7 run on one Linux ARM64 r7g.2xlarge with a shared encrypted gp3 volume at 3,000 IOPS and 125 MiB/s, audit took 6.02 ms of the 12.35 ms request at p99. That run used eight concurrent HTTP callers, 500 distinct Instant identifier lookups over one million passages, eight excluded warm-ups and no result-cache hits. [Compare both storage configurations](ARCHITECTURE.md). Measure durable write latency under your expected load and plan for recovery if the node’s local storage is lost.

## Browser downloads on macOS

The Apple silicon executable is not notarized. If macOS blocks a browser download when you first open it, verify the file against the signed release manifest. Then go to **System Settings > Privacy & Security**, click **Open Anyway** for that file and confirm. [Apple's instructions](https://support.apple.com/en-us/102445) explain when this option appears.
