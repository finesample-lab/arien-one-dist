#!/bin/sh
# Arien-One quick install: v0.1.0-rc.7.1 for Linux (x86_64, ARM64) and macOS on Apple silicon.
#
# It downloads the release, checks fineSample's signed release manifest with the release key below,
# checks the executable and the model pack against that manifest, and installs both in ~/.local/bin.
# It needs curl, Python 3 and OpenSSL. Nothing is installed if a check fails.
# These are the same commands as "Verify and install rc.7.1" in INSTALL.md.
set -e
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

echo "Arien-One v0.1.0-rc.7.1 is installed in $HOME/.local/bin"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "Add it to your path:  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
echo "Next:  a-one --version"
