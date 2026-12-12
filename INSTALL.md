# Install Arien-One

Arien-One runs on Linux x86_64, Linux ARM64 and macOS on Apple silicon. The release installer puts the executable and the scan model pack together in one directory. For Docker, see [Run it on your infrastructure](README.md#run-it-on-your-infrastructure).

## Install the executable

Install `curl`, Python 3 and [Cosign](https://docs.sigstore.dev/cosign/system_config/installation/). The commands below download the release installer, verify its bytes against the signed manifest, then run it. Set `tag` to the release you want from [Releases](https://github.com/finesample-lab/arien-one-dist/releases).

```sh
(
  set -eu
  tag=v0.1.0-rc.5
  release="https://github.com/finesample-lab/arien-one-dist/releases/download/$tag"
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  cd "$work"
  for asset in install.sh release-manifest.json release-manifest.json.sigstore.json; do
    curl --proto '=https' --proto-redir '=https' -fsSLo "$asset" "$release/$asset"
  done
  cosign verify-blob --bundle release-manifest.json.sigstore.json \
    --certificate-identity 'https://github.com/finesample-lab/arien-one-dist/.github/workflows/sign-release.yml@refs/heads/main' \
    --certificate-oidc-issuer 'https://token.actions.githubusercontent.com' \
    release-manifest.json
  python3 - "$tag" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

manifest = json.loads(Path("release-manifest.json").read_bytes())
record = manifest["artifacts"]["install.sh"]
installer = Path("install.sh").read_bytes()
if (manifest["tag"] != sys.argv[1]
        or len(installer) != record["bytes"]
        or hashlib.sha256(installer).hexdigest() != record["sha256"]):
    sys.exit("Installer does not match the signed manifest for this release.")
PY
  sh install.sh "$tag" "$HOME/.local/bin"
)
```

Add the install directory to your path and check that the executable starts.

```sh
export PATH="$HOME/.local/bin:$PATH"
a-one --version
```

Follow the [laptop quickstart](README.md#try-it-on-a-laptop) to serve a folder and make your first request. Keep `a-one-models.pack` beside the executable if you move it.
