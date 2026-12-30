#!/usr/bin/env bash
# Checksum-verified installer for prebuilt prefaix release binaries.
# Usage:
#   ./scripts/install.sh [version]
# Examples:
#   ./scripts/install.sh v0.1.0-beta.1
#   PREFAIX_INSTALL_DIR=/usr/local/bin ./scripts/install.sh v0.1.0-beta.1
set -euo pipefail

REPO="${PREFAIX_REPO:-MiraiForge/prefaix}"
INSTALL_DIR="${PREFAIX_INSTALL_DIR:-${HOME}/.local/bin}"
VERSION="${1:-${PREFAIX_VERSION:-}}"

if [ -z "$VERSION" ]; then
  echo "Usage: $0 <tag> (for example: v0.1.0-beta.1)" >&2
  echo "See https://github.com/${REPO}/releases for available versions." >&2
  exit 2
fi

case "$VERSION" in
  v*) ;;
  *) VERSION="v${VERSION}" ;;
esac

os="$(uname -s)"
arch="$(uname -m)"
case "${os}:${arch}" in
  Linux:x86_64) target="linux-x86_64" ;;
  Linux:aarch64 | Linux:arm64) target="linux-arm64" ;;
  Darwin:arm64) target="macos-arm64" ;;
  *)
    echo "Unsupported platform for prebuilt prefaix binaries: ${os}/${arch}" >&2
    echo "Build from source instead (see README.md)." >&2
    exit 1
    ;;
esac

archive="prefaix-${VERSION}-${target}.tar.gz"
base_url="https://github.com/${REPO}/releases/download/${VERSION}"

tmp_dir="$(mktemp -d)"
cleanup() {
  rm -rf "$tmp_dir"
}
trap cleanup EXIT

curl -fsSL --proto '=https' --tlsv1.2 -o "${tmp_dir}/${archive}" "${base_url}/${archive}"
curl -fsSL --proto '=https' --tlsv1.2 -o "${tmp_dir}/SHA256SUMS.txt" "${base_url}/SHA256SUMS.txt"

expected="$(awk -v name="$archive" '$2 == name { print $1 }' "${tmp_dir}/SHA256SUMS.txt")"
if [ -z "$expected" ]; then
  echo "Could not find checksum for ${archive} in SHA256SUMS.txt" >&2
  exit 1
fi

if command -v sha256sum >/dev/null 2>&1; then
  actual="$(sha256sum "${tmp_dir}/${archive}" | awk '{print $1}')"
elif command -v shasum >/dev/null 2>&1; then
  actual="$(shasum -a 256 "${tmp_dir}/${archive}" | awk '{print $1}')"
else
  echo "Neither sha256sum nor shasum is available to verify ${archive}" >&2
  exit 1
fi

if [ "$actual" != "$expected" ]; then
  echo "SHA-256 mismatch for ${archive}: expected ${expected}, got ${actual}" >&2
  exit 1
fi

tar -xzf "${tmp_dir}/${archive}" -C "$tmp_dir"
if [ ! -x "${tmp_dir}/prefaix" ]; then
  echo "Release archive ${archive} did not contain an executable prefaix binary" >&2
  exit 1
fi

mkdir -p "$INSTALL_DIR"
install -m 0755 "${tmp_dir}/prefaix" "${INSTALL_DIR}/prefaix"
echo "Installed prefaix ${VERSION} to ${INSTALL_DIR}/prefaix"
"${INSTALL_DIR}/prefaix" --version
