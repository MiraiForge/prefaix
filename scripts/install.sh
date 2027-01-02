#!/usr/bin/env sh
# Cross-platform installer for prefaix (macOS & Linux; invoked inside WSL on Windows).
#
# Quick install:
#   curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh
#
# Examples:
#   ./scripts/install.sh
#   ./scripts/install.sh --canary
#   ./scripts/install.sh v0.1.0-beta.1
#   curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh -s -- --setup
#   PREFAIX_INSTALL_DIR=/usr/local/bin ./scripts/install.sh --from-source
set -eu

BLOOD_VERSION="0.0.26"
REPO="${PREFAIX_REPO:-MiraiForge/prefaix}"
INSTALL_DIR="${PREFAIX_INSTALL_DIR:-}"
CHANNEL="${PREFAIX_CHANNEL:-stable}"
VERSION="${PREFAIX_VERSION:-}"
GIT_REF="${PREFAIX_GIT_REF:-}"
SOURCE_DIR="${PREFAIX_SOURCE_DIR:-}"
FROM_SOURCE="${PREFAIX_FROM_SOURCE:-0}"
RUN_SETUP="${PREFAIX_SETUP:-0}"
AUTO_YES="${PREFAIX_YES:-0}"

TMP_DIR=""
STAGE_BIN=""

usage() {
  cat <<'EOF'
prefaix installer (macOS & Linux)

Usage:
  install.sh [version] [options]
  curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh
  curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh -s -- [options]

Options:
  --channel <name>      Release channel: stable (default) or canary (nightly)
  --canary              Shorthand for --channel canary (installs rolling nightly)
  --version <tag>       Install a specific release tag (e.g. v0.1.0-beta.1 or canary)
  --dir <path>          Install directory (default: ~/.local/bin)
  --from-source         Build from source instead of downloading a release binary
  --ref <git-ref>       Git branch, tag, or commit when building from source (default: main)
  --source-dir <path>   Build from an existing local prefaix checkout
  --repo <owner/name>   GitHub repository (default: MiraiForge/prefaix)
  --setup               Run `prefaix setup` after installation
  -y, --yes             Pass `--yes` to `prefaix setup` (requires --setup)
  -h, --help            Show this help text

Environment overrides:
  PREFAIX_CHANNEL, PREFAIX_VERSION, PREFAIX_INSTALL_DIR, PREFAIX_FROM_SOURCE,
  PREFAIX_GIT_REF, PREFAIX_SOURCE_DIR, PREFAIX_REPO, PREFAIX_SETUP, PREFAIX_YES
EOF
}

info() {
  printf '==> %s\n' "$*"
}

warn() {
  printf 'Warning: %s\n' "$*" >&2
}

die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

is_truthy() {
  case "${1:-}" in
    1|true|TRUE|True|yes|YES|Yes) return 0 ;;
    *) return 1 ;;
  esac
}

cleanup() {
  if [ -n "$STAGE_BIN" ] && [ -e "$STAGE_BIN" ]; then
    rm -f "$STAGE_BIN" 2>/dev/null || true
  fi
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    if [ -d "${TMP_DIR}/blood/std-store" ]; then
      find -P "${TMP_DIR}/blood/std-store" -type d -exec chmod u+w {} + 2>/dev/null \
        || chmod -R u+w "${TMP_DIR}/blood/std-store" 2>/dev/null || true
    fi
    rm -rf "$TMP_DIR" 2>/dev/null || true
  fi
}

trap cleanup EXIT
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM

parse_args() {
  while [ "$#" -gt 0 ]; do
    case "$1" in
      -h|--help)
        usage
        exit 0
        ;;
      --channel)
        [ "$#" -ge 2 ] || { printf 'Error: --channel requires a value\n' >&2; exit 2; }
        CHANNEL="$2"
        shift 2
        ;;
      --channel=*)
        CHANNEL="${1#*=}"
        shift
        ;;
      --canary)
        CHANNEL="canary"
        shift
        ;;
      --version)
        [ "$#" -ge 2 ] || { printf 'Error: --version requires a value\n' >&2; exit 2; }
        VERSION="$2"
        shift 2
        ;;
      --version=*)
        VERSION="${1#*=}"
        shift
        ;;
      --dir)
        [ "$#" -ge 2 ] || { printf 'Error: --dir requires a value\n' >&2; exit 2; }
        INSTALL_DIR="$2"
        shift 2
        ;;
      --dir=*)
        INSTALL_DIR="${1#*=}"
        shift
        ;;
      --from-source)
        FROM_SOURCE="1"
        shift
        ;;
      --ref)
        [ "$#" -ge 2 ] || { printf 'Error: --ref requires a value\n' >&2; exit 2; }
        GIT_REF="$2"
        shift 2
        ;;
      --ref=*)
        GIT_REF="${1#*=}"
        shift
        ;;
      --source-dir)
        [ "$#" -ge 2 ] || { printf 'Error: --source-dir requires a value\n' >&2; exit 2; }
        SOURCE_DIR="$2"
        FROM_SOURCE="1"
        shift 2
        ;;
      --source-dir=*)
        SOURCE_DIR="${1#*=}"
        FROM_SOURCE="1"
        shift
        ;;
      --repo)
        [ "$#" -ge 2 ] || { printf 'Error: --repo requires a value\n' >&2; exit 2; }
        REPO="$2"
        shift 2
        ;;
      --repo=*)
        REPO="${1#*=}"
        shift
        ;;
      --setup)
        RUN_SETUP="1"
        shift
        ;;
      -y|--yes)
        AUTO_YES="1"
        shift
        ;;
      --)
        shift
        break
        ;;
      -*)
        printf 'Error: unknown option: %s\n' "$1" >&2
        printf 'Run with --help for usage.\n' >&2
        exit 2
        ;;
      *)
        if [ -z "$VERSION" ]; then
          VERSION="$1"
          shift
        else
          printf 'Error: unexpected argument: %s\n' "$1" >&2
          printf 'Run with --help for usage.\n' >&2
          exit 2
        fi
        ;;
    esac
  done
}

validate_inputs() {
  if [ -z "$INSTALL_DIR" ]; then
    [ -n "${HOME:-}" ] || die "HOME is not set; pass --dir <path> explicitly."
    INSTALL_DIR="${HOME}/.local/bin"
  fi

  case "$REPO" in
    */*)
      _owner="${REPO%%/*}"
      _name="${REPO#*/}"
      case "$_name" in
        */*) die "Invalid repository name: ${REPO}" ;;
      esac
      if ! printf '%s' "$_owner" | grep -Eq '^[A-Za-z0-9._-]+$' || \
         ! printf '%s' "$_name" | grep -Eq '^[A-Za-z0-9._-]+$' || \
         [ "$_owner" = "." ] || [ "$_owner" = ".." ] || \
         [ "$_name" = "." ] || [ "$_name" = ".." ]; then
        die "Invalid repository name: ${REPO}"
      fi
      ;;
    *)
      die "Invalid repository name (expected owner/repo): ${REPO}"
      ;;
  esac

  CHANNEL="$(printf '%s' "$CHANNEL" | tr 'A-Z' 'a-z')"
  case "$CHANNEL" in
    stable|canary) ;;
    *)
      die "Invalid release channel: ${CHANNEL} (expected 'stable' or 'canary')"
      ;;
  esac

  if [ -n "$VERSION" ]; then
    case "$VERSION" in
      */*|*..*|*" "*|*"	"*) die "Invalid version tag: ${VERSION}" ;;
    esac
    if [ "$CHANNEL" = "canary" ]; then
      case "$VERSION" in
        canary|canary-*) ;;
        *) die "Cannot combine --canary / --channel canary with --version ${VERSION}." ;;
      esac
    fi
  fi

  if [ -z "$INSTALL_DIR" ]; then
    die "Install directory cannot be empty"
  fi
}

require_downloader() {
  if command -v curl >/dev/null 2>&1; then
    DOWNLOADER="curl"
  elif command -v wget >/dev/null 2>&1; then
    DOWNLOADER="wget"
    if wget --help 2>&1 | grep -q -- '--https-only'; then
      WGET_TLS_FLAGS="1"
    else
      WGET_TLS_FLAGS="0"
    fi
  else
    die "Either curl or wget is required to download prefaix."
  fi
}

download_file() {
  _url="$1"
  _dest="$2"
  if [ "$DOWNLOADER" = "curl" ]; then
    curl -fsSL --proto '=https' --tlsv1.2 \
      -H "User-Agent: prefaix-installer" \
      -o "$_dest" "$_url"
  else
    if [ "$WGET_TLS_FLAGS" = "1" ]; then
      wget -q --https-only --secure-protocol=TLSv1_2 \
        --user-agent="prefaix-installer" \
        -O "$_dest" "$_url"
    else
      wget -q -O "$_dest" "$_url"
    fi
  fi
}

fetch_url() {
  _url="$1"
  if [ "$DOWNLOADER" = "curl" ]; then
    curl -fsSL --proto '=https' --tlsv1.2 \
      -H "User-Agent: prefaix-installer" \
      "$_url"
  else
    if [ "$WGET_TLS_FLAGS" = "1" ]; then
      wget -q --https-only --secure-protocol=TLSv1_2 \
        --user-agent="prefaix-installer" \
        -O - "$_url"
    else
      wget -q -O - "$_url"
    fi
  fi
}

fetch_api() {
  _url="$1"
  if [ "$DOWNLOADER" = "curl" ]; then
    curl -fsSL --proto '=https' --tlsv1.2 \
      -H "Accept: application/vnd.github+json" \
      -H "User-Agent: prefaix-installer" \
      "$_url"
  else
    if [ "$WGET_TLS_FLAGS" = "1" ]; then
      wget -q --https-only --secure-protocol=TLSv1_2 \
        --header="Accept: application/vnd.github+json" \
        --user-agent="prefaix-installer" \
        -O - "$_url"
    else
      wget -q -O - "$_url"
    fi
  fi
}

sha256_file() {
  _file="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$_file" | awk '{print tolower($1)}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$_file" | awk '{print tolower($1)}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 "$_file" | awk '{print tolower($NF)}'
  else
    die "Neither sha256sum, shasum, nor openssl is available to verify ${_file}."
  fi
}

verify_sha256() {
  _file="$1"
  _expected="$(printf '%s' "$2" | tr 'A-F' 'a-f')"
  if ! printf '%s' "$_expected" | grep -Eq '^[0-9a-f]{64}$'; then
    die "Invalid SHA-256 checksum format for ${_file}: ${_expected}"
  fi
  _actual="$(sha256_file "$_file")"
  if [ "$_actual" != "$_expected" ]; then
    die "SHA-256 mismatch for ${_file}: expected ${_expected}, got ${_actual}"
  fi
}

extract_checksum() {
  _sums_file="$1"
  _archive_name="$2"
  awk -v name="$_archive_name" '
    {
      f = $2
      sub(/^\*/, "", f)
      sub(/^\.\//, "", f)
      if (f == name) {
        print tolower($1)
        exit
      }
    }
  ' "$_sums_file"
}

detect_platform() {
  PLATFORM_OS="$(uname -s)"
  PLATFORM_ARCH="$(uname -m)"
  case "${PLATFORM_OS}:${PLATFORM_ARCH}" in
    Linux:x86_64) PREBUILT_TARGET="linux-x86_64" ;;
    Linux:aarch64|Linux:arm64) PREBUILT_TARGET="linux-arm64" ;;
    Darwin:arm64) PREBUILT_TARGET="macos-arm64" ;;
    *) PREBUILT_TARGET="" ;;
  esac
}

normalize_version() {
  case "$1" in
    canary|canary-*) printf '%s\n' "$1" ;;
    v*) printf '%s\n' "$1" ;;
    *) printf 'v%s\n' "$1" ;;
  esac
}

is_versioned_release_tag() {
  printf '%s' "$1" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.+-]+)?$'
}

# Picks the newest non-draft versioned (vX.Y.Z...) release tag from a GitHub
# /releases JSON array, skipping rolling tags such as `canary`.
pick_stable_release_tag() {
  awk '
    {
      line = $0
      while (match(line, /(^|[[:space:],{])("tag_name"[[:space:]]*:[[:space:]]*"[^"]*"|"draft"[[:space:]]*:[[:space:]]*(true|false))/)) {
        tok = substr(line, RSTART, RLENGTH)
        line = substr(line, RSTART + RLENGTH)
        sub(/^[[:space:],{]+/, "", tok)
        if (tok ~ /^"tag_name"/) {
          sub(/^"tag_name"[[:space:]]*:[[:space:]]*"/, "", tok)
          sub(/"$/, "", tok)
          if (cur_tag != "" && cur_draft != "true" && cur_tag ~ /^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.+-]+)?$/) {
            print cur_tag
            found = 1
            exit
          }
          cur_tag = tok
          cur_draft = "false"
        } else {
          sub(/^"draft"[[:space:]]*:[[:space:]]*/, "", tok)
          cur_draft = tok
        }
      }
    }
    END {
      if (!found && cur_tag != "" && cur_draft != "true" && cur_tag ~ /^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.+-]+)?$/) {
        print cur_tag
      }
    }
  '
}

# Extracts the first matching release tag from GitHub's public releases.atom
# feed (which lists published non-draft releases without API rate limits).
pick_atom_release_tag() {
  _mode="$1"
  awk -v mode="$_mode" '
    {
      line = $0
      while (match(line, /<link[^>]*href="https:\/\/github\.com\/[^"\/]+\/[^"\/]+\/releases\/tag\/[^"]+"/)) {
        tok = substr(line, RSTART, RLENGTH)
        line = substr(line, RSTART + RLENGTH)
        sub(/^.*\/releases\/tag\//, "", tok)
        sub(/"$/, "", tok)
        if (mode == "stable" && tok ~ /^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.+-]+)?$/) {
          print tok
          exit
        }
        if (mode == "canary" && tok ~ /^canary(-[0-9]+-[0-9a-f]+(-[0-9]+)?)?$/) {
          print tok
          exit
        }
      }
    }
  '
}

resolve_stable_tag() {
  _tag=""

  # 1. Prefer redirect resolution on github.com/releases/latest (zero API rate limit).
  if [ "$DOWNLOADER" = "curl" ]; then
    _eff_url="$(curl -fsSL -o /dev/null -w '%{url_effective}' \
      --proto '=https' --tlsv1.2 \
      -H "User-Agent: prefaix-installer" \
      "https://github.com/${REPO}/releases/latest" 2>/dev/null || true)"
    case "$_eff_url" in
      */releases/tag/*)
        _cand="${_eff_url##*/releases/tag/}"
        _cand="${_cand%%\?*}"
        _cand="${_cand%%#*}"
        if is_versioned_release_tag "$_cand"; then
          _tag="$_cand"
        fi
        ;;
    esac
  fi

  # 2. Check GitHub's public releases.atom feed (zero API rate limit; includes prereleases).
  if [ -z "$_tag" ]; then
    _atom_xml="$(fetch_url "https://github.com/${REPO}/releases.atom" 2>/dev/null || true)"
    if [ -n "$_atom_xml" ]; then
      _tag="$(printf '%s\n' "$_atom_xml" | pick_atom_release_tag stable | head -n 1)"
    fi
  fi

  # 3. Paginate the GitHub Releases API (up to 1,000 releases) so nightly canary
  # builds never crowd an existing beta/RC versioned release off page 1.
  if [ -z "$_tag" ]; then
    _page=1
    while [ "$_page" -le 10 ]; do
      _api_json="$(fetch_api "https://api.github.com/repos/${REPO}/releases?per_page=100&page=${_page}" 2>/dev/null || true)"
      [ -n "$_api_json" ] || break
      _tag="$(printf '%s\n' "$_api_json" | pick_stable_release_tag | head -n 1)"
      [ -z "$_tag" ] || break
      if ! printf '%s' "$_api_json" | grep -q '"tag_name"'; then
        break
      fi
      _page=$((_page + 1))
    done
  fi

  case "$_tag" in
    ""|*/*|*..*|*" "*) return 1 ;;
  esac

  printf '%s\n' "$_tag"
}

# Picks the newest non-draft canary release tag (immutable `canary-YYYYMMDD-<sha>`
# or legacy `canary`) from a GitHub /releases JSON array.
pick_canary_release_tag() {
  awk '
    {
      line = $0
      while (match(line, /(^|[[:space:],{])("tag_name"[[:space:]]*:[[:space:]]*"[^"]*"|"draft"[[:space:]]*:[[:space:]]*(true|false))/)) {
        tok = substr(line, RSTART, RLENGTH)
        line = substr(line, RSTART + RLENGTH)
        sub(/^[[:space:],{]+/, "", tok)
        if (tok ~ /^"tag_name"/) {
          sub(/^"tag_name"[[:space:]]*:[[:space:]]*"/, "", tok)
          sub(/"$/, "", tok)
          if (cur_tag != "" && cur_draft != "true" && cur_tag ~ /^canary(-[0-9]+-[0-9a-f]+(-[0-9]+)?)?$/) {
            print cur_tag
            found = 1
            exit
          }
          cur_tag = tok
          cur_draft = "false"
        } else {
          sub(/^"draft"[[:space:]]*:[[:space:]]*/, "", tok)
          cur_draft = tok
        }
      }
    }
    END {
      if (!found && cur_tag != "" && cur_draft != "true" && cur_tag ~ /^canary(-[0-9]+-[0-9a-f]+(-[0-9]+)?)?$/) {
        print cur_tag
      }
    }
  '
}

resolve_canary_tag() {
  _tag=""
  _api_failed="0"

  # 1. Prefer GitHub's public releases.atom feed (zero API rate limit).
  _atom_xml="$(fetch_url "https://github.com/${REPO}/releases.atom" 2>/dev/null || true)"
  if [ -n "$_atom_xml" ]; then
    _tag="$(printf '%s\n' "$_atom_xml" | pick_atom_release_tag canary | head -n 1)"
  fi

  # 2. Fall back to paginated GitHub Releases API when no canary is in the newest Atom entries.
  if [ -z "$_tag" ]; then
    _page=1
    while [ "$_page" -le 10 ]; do
      if ! _api_json="$(fetch_api "https://api.github.com/repos/${REPO}/releases?per_page=100&page=${_page}" 2>/dev/null)"; then
        _api_failed="1"
        break
      fi
      _tag="$(printf '%s\n' "$_api_json" | pick_canary_release_tag | head -n 1)"
      [ -z "$_tag" ] || break
      if ! printf '%s' "$_api_json" | grep -q '"tag_name"'; then
        break
      fi
      _page=$((_page + 1))
    done
  fi

  case "$_tag" in
    ""|*/*|*..*|*" "*)
      if [ "$_api_failed" = "1" ]; then
        return 2
      fi
      return 1
      ;;
  esac

  printf '%s\n' "$_tag"
}

# A verified download can still be unable to start here: the Linux builds need
# glibc 2.34 or newer. Checked from the install directory, since the temporary
# one may not allow execution, and before replacing a working install.
check_binary_runs() {
  if _run_error="$("$1" --version 2>&1)"; then
    return 0
  fi
  if [ "$PLATFORM_OS" = "Linux" ] && ls /lib/ld-musl-*.so.1 >/dev/null 2>&1; then
    die "The prebuilt prefaix binary cannot run on this system. It needs glibc, and this distribution uses musl (Alpine and similar are not supported yet). Nothing was installed."
  fi
  case "$_run_error" in
    *GLIBC_*)
      die "The prebuilt prefaix binary cannot run on this system. It needs glibc 2.34 or newer (Ubuntu 22.04, Debian 12, Fedora 35, or later). Nothing was installed."
      ;;
  esac
  die "The prebuilt prefaix binary cannot run from ${INSTALL_DIR}. Nothing was installed. The system reported: ${_run_error:-no error message}"
}

install_binary() {
  _src_bin="$1"
  [ -f "$_src_bin" ] || die "Expected binary at ${_src_bin}"
  chmod 0755 "$_src_bin"

  if ! mkdir -p "$INSTALL_DIR" 2>/dev/null; then
    die "Could not create ${INSTALL_DIR}. Re-run with sudo or pass --dir \"\$HOME/.local/bin\"."
  fi

  STAGE_BIN="${INSTALL_DIR}/.prefaix.install.$$"
  if ! cp -f "$_src_bin" "$STAGE_BIN" 2>/dev/null; then
    die "Permission denied writing to ${INSTALL_DIR}. Re-run with sudo or pass --dir \"\$HOME/.local/bin\"."
  fi
  chmod 0755 "$STAGE_BIN"
  if [ "${2:-}" = "prebuilt" ]; then
    check_binary_runs "$STAGE_BIN"
  fi
  mv -f "$STAGE_BIN" "${INSTALL_DIR}/prefaix"
  STAGE_BIN=""
}

install_from_release() {
  _tag="$1"
  _strict="$2"
  _archive="prefaix-${_tag}-${PREBUILT_TARGET}.tar.gz"
  _base_url="https://github.com/${REPO}/releases/download/${_tag}"

  info "Downloading prefaix ${_tag} (${PREBUILT_TARGET})..."
  if ! download_file "${_base_url}/SHA256SUMS.txt" "${TMP_DIR}/SHA256SUMS.txt" 2>/dev/null; then
    if [ "$_strict" = "1" ]; then
      die "Could not download SHA256SUMS.txt for release ${_tag} from ${_base_url}."
    fi
    return 1
  fi

  _expected="$(extract_checksum "${TMP_DIR}/SHA256SUMS.txt" "$_archive")"
  if [ -z "$_expected" ]; then
    if [ "$_strict" = "1" ]; then
      die "Could not find checksum for ${_archive} in SHA256SUMS.txt."
    fi
    return 1
  fi

  if ! download_file "${_base_url}/${_archive}" "${TMP_DIR}/${_archive}"; then
    if [ "$_strict" = "1" ]; then
      die "Could not download ${_archive} from ${_base_url}."
    fi
    return 1
  fi

  info "Verifying SHA-256 checksum..."
  verify_sha256 "${TMP_DIR}/${_archive}" "$_expected"

  mkdir -p "${TMP_DIR}/extract"
  tar -xzf "${TMP_DIR}/${_archive}" -C "${TMP_DIR}/extract"
  if [ ! -f "${TMP_DIR}/extract/prefaix" ]; then
    die "Release archive ${_archive} did not contain a prefaix binary."
  fi

  install_binary "${TMP_DIR}/extract/prefaix" prebuilt
  INSTALLED_SOURCE="release ${_tag}"
  return 0
}

missing_build_tool_hint() {
  _tool="$1"
  case "$PLATFORM_OS" in
    Darwin)
      printf 'Install Xcode Command Line Tools (`xcode-select --install`) and re-run.\n' >&2
      ;;
    Linux)
      if command -v apt-get >/dev/null 2>&1; then
        printf 'Install it with: sudo apt-get update && sudo apt-get install -y %s\n' "$_tool" >&2
      elif command -v dnf >/dev/null 2>&1; then
        printf 'Install it with: sudo dnf install -y %s\n' "$_tool" >&2
      elif command -v pacman >/dev/null 2>&1; then
        printf 'Install it with: sudo pacman -S --needed %s\n' "$_tool" >&2
      elif command -v apk >/dev/null 2>&1; then
        printf 'Install it with: sudo apk add %s\n' "$_tool" >&2
      fi
      ;;
  esac
}

blood_release_asset_and_sha() {
  case "${PLATFORM_OS}:${PLATFORM_ARCH}" in
    Linux:x86_64)
      BLOOD_ASSET="blood-${BLOOD_VERSION}-linux-x86_64.tar.gz"
      BLOOD_SHA="48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6"
      ;;
    Linux:aarch64|Linux:arm64)
      BLOOD_ASSET="blood-${BLOOD_VERSION}-linux-arm64.tar.gz"
      BLOOD_SHA="5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870"
      ;;
    Darwin:arm64)
      BLOOD_ASSET="blood-${BLOOD_VERSION}-macos-arm64.tar.gz"
      BLOOD_SHA="d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028"
      ;;
    *)
      BLOOD_ASSET=""
      BLOOD_SHA=""
      ;;
  esac
}

ensure_blood() {
  for _cand in "$(command -v blood 2>/dev/null || true)" "${HOME:-}/.local/blood/blood" "${HOME:-}/.blood/bin/blood"; do
    if [ -n "$_cand" ] && [ -x "$_cand" ]; then
      _ver="$("$_cand" --version 2>/dev/null || true)"
      case "$_ver" in
        "blood ${BLOOD_VERSION} "*)
          BLOOD_BIN="$_cand"
          return 0
          ;;
      esac
    fi
  done

  require_downloader
  blood_release_asset_and_sha
  if [ -z "$BLOOD_ASSET" ]; then
    die "No prebuilt Blood ${BLOOD_VERSION} toolchain is available for ${PLATFORM_OS}/${PLATFORM_ARCH}. Install Blood ${BLOOD_VERSION} manually (https://github.com/anomalyco/blood/releases/tag/v${BLOOD_VERSION}) and re-run."
  fi

  _blood_url="https://github.com/anomalyco/blood/releases/download/v${BLOOD_VERSION}/${BLOOD_ASSET}"
  info "Bootstrapping Blood ${BLOOD_VERSION} (temporary build toolchain)..."
  download_file "$_blood_url" "${TMP_DIR}/${BLOOD_ASSET}"
  verify_sha256 "${TMP_DIR}/${BLOOD_ASSET}" "$BLOOD_SHA"

  mkdir -p "${TMP_DIR}/blood"
  tar -xzf "${TMP_DIR}/${BLOOD_ASSET}" -C "${TMP_DIR}/blood"
  if [ ! -x "${TMP_DIR}/blood/blood" ] || [ ! -s "${TMP_DIR}/blood/std-store/sysroot.k2" ]; then
    die "Downloaded Blood archive ${BLOOD_ASSET} is missing blood or std-store/sysroot.k2."
  fi
  BLOOD_BIN="${TMP_DIR}/blood/blood"
}

stamp_source_version() {
  _src_root="$1"
  _ver_raw="$2"
  _ver="${_ver_raw#v}"
  _main_file="${_src_root}/app/prefaix/main.blood"
  [ -f "$_main_file" ] || return 0
  if ! printf '%s' "$_ver" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.+-]+)?$'; then
    return 0
  fi
  _stamped="${_main_file}.stamp.$$"
  awk -v ver="$_ver" '
    !done && /^pub const VERSION: str = "[^"]*"$/ {
      print "pub const VERSION: str = \"" ver "\""
      done = 1
      next
    }
    { print }
  ' "$_main_file" > "$_stamped"
  mv -f "$_stamped" "$_main_file"
}

install_from_source() {
  if ! command -v clang >/dev/null 2>&1; then
    printf 'Error: clang is required to build prefaix from source.\n' >&2
    missing_build_tool_hint clang
    exit 1
  fi
  if ! command -v git >/dev/null 2>&1; then
    printf 'Error: git is required to build prefaix from source.\n' >&2
    missing_build_tool_hint git
    exit 1
  fi

  ensure_blood

  if [ -n "$SOURCE_DIR" ]; then
    [ -f "${SOURCE_DIR}/workspace.blood" ] || die "Not a prefaix workspace: ${SOURCE_DIR}"
    _build_dir="$SOURCE_DIR"
    _source_label="local source (${SOURCE_DIR})"
  else
    _ref="${GIT_REF:-}"
    if [ -z "$_ref" ]; then
      if [ -n "$VERSION" ] && [ "$VERSION" != "canary" ]; then
        _ref="$(normalize_version "$VERSION")"
      else
        _ref="main"
      fi
    fi
    _build_dir="${TMP_DIR}/src"
    _repo_url="https://github.com/${REPO}.git"
    info "Cloning ${REPO} (${_ref})..."
    if ! git clone --depth 1 --branch "$_ref" "$_repo_url" "$_build_dir" 2>/dev/null; then
      mkdir -p "$_build_dir"
      (
        cd "$_build_dir"
        git init -q
        git remote add origin "$_repo_url"
        git fetch --depth 1 origin "$_ref"
        git checkout -q FETCH_HEAD
      )
    fi
    _source_label="source (${REPO}@${_ref})"
    if [ -n "$VERSION" ] && [ "$VERSION" != "canary" ]; then
      stamp_source_version "$_build_dir" "$VERSION"
    fi
  fi

  _blood_dir="$(dirname "$BLOOD_BIN")"
  info "Fetching Blood packages and building prefaix (--release)..."
  (
    cd "$_build_dir"
    PATH="${_blood_dir}:${PATH}" "$BLOOD_BIN" pkg fetch
    PATH="${_blood_dir}:${PATH}" "$BLOOD_BIN" build --release prefaix.main -o "${TMP_DIR}/prefaix"
  )

  install_binary "${TMP_DIR}/prefaix"
  INSTALLED_SOURCE="$_source_label"
}

dir_in_path() {
  _target="${1%/}"
  [ -n "$_target" ] || _target="/"
  _old_ifs="$IFS"
  IFS=':'
  for _entry in ${PATH:-}; do
    _entry="${_entry%/}"
    [ -n "$_entry" ] || _entry="/"
    if [ "$_entry" = "$_target" ]; then
      IFS="$_old_ifs"
      return 0
    fi
  done
  IFS="$_old_ifs"
  return 1
}

format_path_dir() {
  if [ -n "${HOME:-}" ]; then
    case "$1" in
      "${HOME}") printf '$HOME'; return ;;
      "${HOME}/"*) printf '$HOME/%s' "${1#"${HOME}/"}"; return ;;
    esac
  fi
  printf '%s' "$1"
}

print_path_hint() {
  _display_dir="$(format_path_dir "$INSTALL_DIR")"
  _shell_name="$(basename "${SHELL:-sh}")"
  printf '\n'
  warn "${INSTALL_DIR} is not currently on your PATH."
  case "$_shell_name" in
    fish)
      printf '  Add it to fish:  fish_add_path %s\n' "$_display_dir"
      ;;
    zsh)
      printf '  Add it to zsh:   echo '\''export PATH="%s:$PATH"'\'' >> ~/.zshrc\n' "$_display_dir"
      ;;
    bash)
      printf '  Add it to bash:  echo '\''export PATH="%s:$PATH"'\'' >> ~/.bashrc\n' "$_display_dir"
      ;;
    *)
      printf '  Add to your shell profile:  export PATH="%s:$PATH"\n' "$_display_dir"
      ;;
  esac
}

maybe_run_setup() {
  _bin="${INSTALL_DIR}/prefaix"
  if is_truthy "$AUTO_YES"; then
    info "Running prefaix setup --yes..."
    "$_bin" setup --yes
  elif [ -t 0 ]; then
    info "Running prefaix setup..."
    "$_bin" setup
  elif [ -r /dev/tty ]; then
    info "Running prefaix setup..."
    "$_bin" setup </dev/tty
  else
    warn "No interactive TTY available for --setup; run \`${_bin} setup\` (or pass --yes)."
  fi
}

main() {
  parse_args "$@"
  validate_inputs
  detect_platform

  TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/prefaix-install.XXXXXX")"
  INSTALLED_SOURCE=""

  if is_truthy "$FROM_SOURCE"; then
    install_from_source
  elif [ -n "$VERSION" ] && [ "$VERSION" != "canary" ]; then
    _tag="$(normalize_version "$VERSION")"
    if [ -z "$PREBUILT_TARGET" ]; then
      die "No prebuilt prefaix binary is available for ${PLATFORM_OS}/${PLATFORM_ARCH}. Re-run with --from-source to build locally."
    fi
    require_downloader
    install_from_release "$_tag" "1"
  elif [ "$CHANNEL" = "canary" ] || [ "$VERSION" = "canary" ]; then
    if [ -z "$PREBUILT_TARGET" ]; then
      die "No prebuilt canary binary is available for ${PLATFORM_OS}/${PLATFORM_ARCH}. Re-run with --from-source to build locally."
    fi
    require_downloader
    _canary_rc=0
    _canary_tag="$(resolve_canary_tag)" || _canary_rc=$?
    if [ -z "$_canary_tag" ]; then
      if [ "$_canary_rc" -eq 2 ]; then
        die "Could not resolve the latest canary release for ${REPO} (GitHub API lookup failed or was rate-limited). Pass --version canary-YYYYMMDD-<sha> directly."
      fi
      die "Could not find a published canary release for ${REPO}."
    fi
    install_from_release "$_canary_tag" "1"
  else
    require_downloader
    _installed_prebuilt="0"
    if [ -n "$PREBUILT_TARGET" ]; then
      _latest_tag="$(resolve_stable_tag || true)"
      if [ -n "$_latest_tag" ]; then
        if install_from_release "$_latest_tag" "0"; then
          _installed_prebuilt="1"
        else
          warn "Release ${_latest_tag} does not include a prebuilt binary for ${PREBUILT_TARGET}; building from source instead."
        fi
      else
        info "No prebuilt GitHub release found for ${REPO}; building from source..."
      fi
    else
      info "No prebuilt binary target for ${PLATFORM_OS}/${PLATFORM_ARCH}; building from source..."
    fi

    if [ "$_installed_prebuilt" != "1" ]; then
      install_from_source
    fi
  fi

  _bin="${INSTALL_DIR}/prefaix"
  _installed_ver="$("$_bin" --version)"
  info "Installed prefaix ${_installed_ver} (${INSTALLED_SOURCE}) to ${_bin}"

  if ! dir_in_path "$INSTALL_DIR"; then
    print_path_hint
  fi

  if ! command -v pi >/dev/null 2>&1; then
    printf '\n'
    printf 'Note: `pi` was not found on PATH. Install and configure pi before your first prompt:\n'
    printf '  https://github.com/earendil-works/pi#getting-started\n'
  fi

  if is_truthy "$RUN_SETUP"; then
    printf '\n'
    maybe_run_setup
  else
    printf '\n'
    printf 'Next steps:\n'
    if dir_in_path "$INSTALL_DIR"; then
      printf '  1. Connect your shell:  prefaix setup\n'
      printf '  2. Open a new shell and verify:  prefaix doctor\n'
    else
      printf '  1. Add %s to your PATH (see above) or open a new shell\n' "$(format_path_dir "$INSTALL_DIR")"
      printf '  2. Connect your shell:  %s setup\n' "$_bin"
      printf '  3. Open a new shell and verify:  prefaix doctor\n'
    fi
  fi
}

if [ "${PREFAIX_INSTALL_LIB_ONLY:-0}" != "1" ]; then
  main "$@"
fi
