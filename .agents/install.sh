#!/usr/bin/env bash
set -euo pipefail

BLOOD_VERSION="0.0.26"
BLOOD_DIR="${HOME}/.local/blood"

export PATH="${BLOOD_DIR}:${PATH}"

tmp_dir=""
tmp_rc=""
cleanup() {
  if [ -n "$tmp_dir" ] && [ -d "$tmp_dir" ]; then
    if [ -d "${tmp_dir}/install/std-store" ]; then
      find -P "${tmp_dir}/install/std-store" -type d -exec chmod u+w {} + 2>/dev/null || true
    fi
    rm -rf "$tmp_dir"
  fi
  if [ -n "$tmp_rc" ] && [ -f "$tmp_rc" ]; then
    rm -f "$tmp_rc"
  fi
}
trap cleanup EXIT

# Install shells (required for PTY E2E tests) and clang (required by Blood) if missing on Debian/Ubuntu.
if command -v apt-get >/dev/null 2>&1; then
  set --
  command -v zsh >/dev/null 2>&1 || set -- "$@" zsh
  command -v fish >/dev/null 2>&1 || set -- "$@" fish
  command -v clang >/dev/null 2>&1 || set -- "$@" clang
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

prepend_bashrc_block() {
  local marker="$1"
  shift
  local bashrc="${HOME}/.bashrc"
  local target target_dir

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
      for line in "$@"; do
        printf '%s\n' "$line"
      done
      if [ -f "$target" ]; then
        printf '\n'
        cat "$target"
      fi
    } > "$tmp_rc"
    mv -f "$tmp_rc" "$target"
    tmp_rc=""
  fi
}

blood_release_info() {
  local os arch
  os="$(uname -s)"
  arch="$(uname -m)"

  case "${os}:${arch}" in
    Linux:x86_64)
      printf '%s %s\n' "blood-${BLOOD_VERSION}-linux-x86_64.tar.gz" "48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6"
      ;;
    Linux:aarch64 | Linux:arm64)
      printf '%s %s\n' "blood-${BLOOD_VERSION}-linux-arm64.tar.gz" "5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870"
      ;;
    Darwin:arm64)
      printf '%s %s\n' "blood-${BLOOD_VERSION}-macos-arm64.tar.gz" "d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028"
      ;;
    *)
      echo "Unsupported platform for pinned Blood ${BLOOD_VERSION} install: ${os}/${arch}" >&2
      return 1
      ;;
  esac
}

# Install pinned Blood toolchain from a checksum-verified GitHub release archive.
blood_version_line="$(blood --version 2>/dev/null || true)"
case "$blood_version_line" in
  "blood ${BLOOD_VERSION} "*) ;;
  *)
    release_info="$(blood_release_info)"
    read -r asset expected_sha <<< "$release_info"
    url="https://github.com/anomalyco/blood/releases/download/v${BLOOD_VERSION}/${asset}"
    mkdir -p "${HOME}/.local"
    tmp_dir="$(mktemp -d "${HOME}/.local/blood.XXXXXX")"

    curl -fsSL --proto '=https' --tlsv1.2 -o "${tmp_dir}/${asset}" "$url"
    verify_sha256 "${tmp_dir}/${asset}" "$expected_sha"

    mkdir -m 0755 "${tmp_dir}/install"
    tar -xzf "${tmp_dir}/${asset}" -C "${tmp_dir}/install"
    if [ ! -x "${tmp_dir}/install/blood" ] || [ ! -s "${tmp_dir}/install/std-store/sysroot.k2" ]; then
      echo "Expected blood binary and std-store/sysroot.k2 in ${asset}" >&2
      exit 1
    fi
    if [ -e "$BLOOD_DIR" ] || [ -L "$BLOOD_DIR" ]; then
      if [ -d "${BLOOD_DIR}/std-store" ]; then
        find -P "${BLOOD_DIR}/std-store" -type d -exec chmod u+w {} + 2>/dev/null || true
      fi
      rm -rf "$BLOOD_DIR"
    fi
    mv -f "${tmp_dir}/install" "$BLOOD_DIR"
    rm -rf "$tmp_dir"
    tmp_dir=""
    hash -r
    ;;
esac

actual_blood="$(blood --version 2>/dev/null || true)"
case "$actual_blood" in
  "blood ${BLOOD_VERSION} "*) ;;
  *)
    echo "Expected blood ${BLOOD_VERSION} on PATH, found '${actual_blood:-none}'" >&2
    exit 1
    ;;
esac

if [ -x "${BLOOD_DIR}/blood" ]; then
  prepend_bashrc_block "# prefaix agent environment: blood" \
    'export PATH="$HOME/.local/blood:$PATH"'
fi

if [ -f "workspace.blood" ]; then
  blood pkg fetch
  mkdir -p build
  blood build prefaix.main -o build/prefaix
fi
