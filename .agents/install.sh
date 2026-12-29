#!/usr/bin/env bash
set -euo pipefail

BUN_VERSION="1.3.14"
BUN_INSTALL="${HOME}/.bun"
export BUN_INSTALL
export PATH="${BUN_INSTALL}/bin:${PATH}"

tmp_dir=""
tmp_rc=""
cleanup() {
  if [ -n "$tmp_dir" ] && [ -d "$tmp_dir" ]; then
    rm -rf "$tmp_dir"
  fi
  if [ -n "$tmp_rc" ] && [ -f "$tmp_rc" ]; then
    rm -f "$tmp_rc"
  fi
}
trap cleanup EXIT

# Install shells (required for syntax/PTY E2E suites) and unzip if missing on Debian/Ubuntu.
if command -v apt-get >/dev/null 2>&1; then
  set --
  command -v zsh >/dev/null 2>&1 || set -- "$@" zsh
  command -v fish >/dev/null 2>&1 || set -- "$@" fish
  command -v unzip >/dev/null 2>&1 || set -- "$@" unzip
  if [ "$#" -gt 0 ]; then
    if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then
      sudo env DEBIAN_FRONTEND=noninteractive apt-get update
      sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"
    else
      env DEBIAN_FRONTEND=noninteractive apt-get update
      env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"
    fi
  fi
fi

bun_release_info() {
  local os arch
  os="$(uname -s)"
  arch="$(uname -m)"

  case "${os}:${arch}" in
    Linux:x86_64)
      if grep -qiE '\bavx2\b' /proc/cpuinfo 2>/dev/null; then
        printf '%s %s\n' "bun-linux-x64.zip" "951ee2aee855f08595aeec6225226a298d3fea83a3dcd6465c09cbccdf7e848f"
      else
        printf '%s %s\n' "bun-linux-x64-baseline.zip" "a063908ae08b7852ca10939bbdc6ceed3ddabce8fb9402dce83d65d73b36e6c7"
      fi
      ;;
    Linux:aarch64 | Linux:arm64)
      printf '%s %s\n' "bun-linux-aarch64.zip" "a27ffb63a8310375836e0d6f668ae17fa8d8d18b88c37c821c65331973a19a3b"
      ;;
    Darwin:arm64)
      printf '%s %s\n' "bun-darwin-aarch64.zip" "d8b96221828ad6f97ac7ac0ab7e95872341af763001e8803e8267652c2652620"
      ;;
    Darwin:x86_64)
      if sysctl -n hw.optional.avx2_0 2>/dev/null | grep -qx "1"; then
        printf '%s %s\n' "bun-darwin-x64.zip" "4183df3374623e5bab315c547cfa0974533cd457d86b73b639f7a87974cd6633"
      else
        printf '%s %s\n' "bun-darwin-x64-baseline.zip" "3e35ad6f53971a9834bf9e6786e2adf72b5f1921cc9a9c5fde073d2972944076"
      fi
      ;;
    *)
      echo "Unsupported platform for pinned Bun ${BUN_VERSION} install: ${os}/${arch}" >&2
      return 1
      ;;
  esac
}

verify_sha256() {
  local file="$1"
  local expected="$2"
  local actual=""

  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$file" | awk '{print $1}')"
  elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "$file" | awk '{print $1}')"
  else
    echo "Neither sha256sum nor shasum is available to verify ${file}" >&2
    return 1
  fi

  if [ "$actual" != "$expected" ]; then
    echo "Checksum mismatch for ${file}: expected ${expected}, got ${actual}" >&2
    return 1
  fi
}

# Install the pinned Bun release from a checksum-verified GitHub release archive.
if [ "$(bun -v 2>/dev/null || true)" != "$BUN_VERSION" ]; then
  release_info="$(bun_release_info)"
  read -r asset expected_sha <<< "$release_info"
  url="https://github.com/oven-sh/bun/releases/download/bun-v${BUN_VERSION}/${asset}"
  tmp_dir="$(mktemp -d "${TMPDIR:-/tmp}/prefaix-bun.XXXXXX")"

  curl -fsSL --proto '=https' --tlsv1.2 -o "${tmp_dir}/${asset}" "$url"
  verify_sha256 "${tmp_dir}/${asset}" "$expected_sha"

  unzip -qo "${tmp_dir}/${asset}" -d "${tmp_dir}/extract"
  mkdir -p "${BUN_INSTALL}/bin"
  install -m 0755 "${tmp_dir}/extract/${asset%.zip}/bun" "${BUN_INSTALL}/bin/bun"
  ln -sfn bun "${BUN_INSTALL}/bin/bunx"
  hash -r
fi

actual_bun="$(bun -v 2>/dev/null || true)"
if [ "$actual_bun" != "$BUN_VERSION" ]; then
  echo "Expected bun ${BUN_VERSION} on PATH, found '${actual_bun:-none}'" >&2
  exit 1
fi

resolve_path() {
  local p="$1" link dir depth=0
  while [ -L "$p" ]; do
    if [ "$depth" -ge 40 ]; then
      echo "Too many levels of symbolic links: $1" >&2
      return 1
    fi
    link="$(readlink "$p")"
    case "$link" in
      /*) p="$link" ;;
      *)
        dir="$(dirname "$p")"
        p="${dir}/${link}"
        ;;
    esac
    depth=$((depth + 1))
  done
  printf '%s\n' "$p"
}

# Prepend PATH exports before any non-interactive guard in ~/.bashrc atomically
# without replacing symlinks, altering permissions, or removing existing settings.
if [ -x "${BUN_INSTALL}/bin/bun" ]; then
  bashrc="${HOME}/.bashrc"
  marker="# prefaix agent environment: bun"
  if [ ! -f "$bashrc" ] || ! grep -qxF "$marker" "$bashrc"; then
    target="$(resolve_path "$bashrc")"
    target_dir="$(dirname "$target")"
    tmp_rc="$(mktemp "${target_dir}/.bashrc.prefaix.XXXXXX")"
    if [ -f "$target" ]; then
      cp -p "$target" "$tmp_rc"
    else
      chmod 0644 "$tmp_rc"
    fi
    {
      printf '%s\n' "$marker"
      printf 'export BUN_INSTALL="$HOME/.bun"\n'
      printf 'export PATH="$BUN_INSTALL/bin:$PATH"\n'
      if [ -f "$target" ]; then
        printf '\n'
        cat "$target"
      fi
    } > "$tmp_rc"
    mv -f "$tmp_rc" "$target"
    tmp_rc=""
  fi
fi

bun install --frozen-lockfile
bun run build
