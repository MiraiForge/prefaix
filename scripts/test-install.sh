#!/usr/bin/env sh
# Unit and CLI validation tests for scripts/install.sh (no network requests).
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
INSTALL_SH="${SCRIPT_DIR}/install.sh"

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

assert_eq() {
  _got="$1"
  _want="$2"
  _msg="$3"
  if [ "$_got" != "$_want" ]; then
    fail "${_msg}: expected '${_want}', got '${_got}'"
  fi
}

# 1. POSIX syntax check
sh -n "$INSTALL_SH"

# 2. Help flag succeeds and mentions channels
_help="$(sh "$INSTALL_SH" --help)"
printf '%s\n' "$_help" | grep -q -- '--channel' || fail "--help missing --channel"
printf '%s\n' "$_help" | grep -q -- '--canary' || fail "--help missing --canary"

# 3. Invalid arguments are rejected without touching the network
if sh "$INSTALL_SH" --channel bogus >/dev/null 2>&1; then
  fail "expected --channel bogus to fail"
fi
if sh "$INSTALL_SH" --canary --version v0.1.0-beta.1 >/dev/null 2>&1; then
  fail "expected --canary --version v0.1.0-beta.1 to fail"
fi
if sh "$INSTALL_SH" --repo ../bad >/dev/null 2>&1; then
  fail "expected invalid --repo to fail"
fi
if sh "$INSTALL_SH" --version '../v0.1.0' >/dev/null 2>&1; then
  fail "expected path-traversal --version to fail"
fi

# 4. Source library functions and test channel/version/checksum helpers
PREFAIX_INSTALL_LIB_ONLY=1
# shellcheck source=scripts/install.sh
. "$INSTALL_SH"

assert_eq "$(normalize_version "0.1.0-beta.1")" "v0.1.0-beta.1" "normalize semver without v"
assert_eq "$(normalize_version "0.1.0-rc-1")" "v0.1.0-rc-1" "normalize semver with hyphenated prerelease"
assert_eq "$(normalize_version "v0.1.0")" "v0.1.0" "normalize semver with v"
assert_eq "$(normalize_version "canary")" "canary" "normalize canary tag verbatim"
assert_eq "$(normalize_version "canary-20270101-9b608b2")" "canary-20270101-9b608b2" "normalize immutable canary tag verbatim"

# Stable channel selection skips canary and draft releases (both compact and pretty JSON)
_json_canary_first='[{"tag_name":"canary","draft":false,"prerelease":true},{"tag_name":"v0.1.0-beta.1","draft":false,"prerelease":true}]'
assert_eq "$(printf '%s\n' "$_json_canary_first" | pick_stable_release_tag)" "v0.1.0-beta.1" "skip canary when canary is newest"

_json_compact_draft_first='[{"tag_name":"v0.2.0","draft":true,"prerelease":false},{"tag_name":"canary","draft":false,"prerelease":true},{"tag_name":"v0.1.0-beta.1","draft":false,"prerelease":true}]'
assert_eq "$(printf '%s\n' "$_json_compact_draft_first" | pick_stable_release_tag)" "v0.1.0-beta.1" "skip draft and canary in compact single-line JSON"

_json_draft_first='[
  {
    "tag_name": "v0.2.0",
    "draft": true,
    "prerelease": false
  },
  {
    "tag_name": "canary",
    "draft": false,
    "prerelease": true
  },
  {
    "tag_name": "v0.1.0-beta.2",
    "draft": false,
    "prerelease": true
  },
  {
    "tag_name": "v0.1.0-beta.1",
    "draft": false,
    "prerelease": true
  }
]'
assert_eq "$(printf '%s\n' "$_json_draft_first" | pick_stable_release_tag)" "v0.1.0-beta.2" "skip drafts and canary in multiline JSON"

_json_only_canary='[{"tag_name":"canary-20270101-9b608b2","draft":false,"prerelease":true,"body":"Example \\\"tag_name\\\":\\\"v9.9.9\\\" in notes"},{"tag_name":"canary","draft":false,"prerelease":true}]'
assert_eq "$(printf '%s\n' "$_json_only_canary" | pick_stable_release_tag)" "" "return empty when only canary releases exist (ignoring escaped quotes in body)"

# Canary channel selection picks newest non-draft immutable canary-* or legacy canary
_json_canary_mix='[
  {"tag_name":"canary-20270102-aaaaaaa","draft":true,"prerelease":true},
  {"tag_name":"v0.1.0-beta.2","draft":false,"prerelease":true},
  {"tag_name":"canary-20270101-9b608b2","draft":false,"prerelease":true},
  {"tag_name":"canary","draft":false,"prerelease":true}
]'
assert_eq "$(printf '%s\n' "$_json_canary_mix" | pick_canary_release_tag)" "canary-20270101-9b608b2" "pick newest non-draft immutable canary tag"
assert_eq "$(printf '%s\n' "$_json_canary_mix" | pick_stable_release_tag)" "v0.1.0-beta.2" "stable skips immutable canary tags"

_json_legacy_canary='[{"tag_name":"v0.1.0-beta.1","draft":false,"prerelease":true},{"tag_name":"canary","draft":false,"prerelease":true}]'
assert_eq "$(printf '%s\n' "$_json_legacy_canary" | pick_canary_release_tag)" "canary" "fall back to legacy canary tag when no dated canary exists"

_json_no_canary='[{"tag_name":"v0.1.0-beta.1","draft":false,"prerelease":true,"body":"See \\\"tag_name\\\":\\\"canary-20270101-9b608b2\\\""}]'
assert_eq "$(printf '%s\n' "$_json_no_canary" | pick_canary_release_tag)" "" "return empty when no canary release exists"

# Checksum extraction and verification
_tmp="$(mktemp -d "${TMPDIR:-/tmp}/prefaix-install-test.XXXXXX")"
trap 'rm -rf "$_tmp"' EXIT INT TERM

printf 'prefaix-binary-fixture\n' > "${_tmp}/prefaix-v0.1.0-beta.1-linux-x86_64.tar.gz"
_sha="$(sha256_file "${_tmp}/prefaix-v0.1.0-beta.1-linux-x86_64.tar.gz")"
cat > "${_tmp}/SHA256SUMS.txt" <<EOF
0000000000000000000000000000000000000000000000000000000000000000  prefaix-v0.1.0-beta.1-macos-arm64.tar.gz
${_sha}  *./prefaix-v0.1.0-beta.1-linux-x86_64.tar.gz
EOF

_got_sha="$(extract_checksum "${_tmp}/SHA256SUMS.txt" "prefaix-v0.1.0-beta.1-linux-x86_64.tar.gz")"
assert_eq "$_got_sha" "$_sha" "extract checksum with binary marker and ./ prefix"
verify_sha256 "${_tmp}/prefaix-v0.1.0-beta.1-linux-x86_64.tar.gz" "$_got_sha"

if ( verify_sha256 "${_tmp}/prefaix-v0.1.0-beta.1-linux-x86_64.tar.gz" "0000000000000000000000000000000000000000000000000000000000000000" ) >/dev/null 2>&1; then
  fail "expected verify_sha256 to reject mismatched digest"
fi

# Source-build version stamping updates app/prefaix/main.blood cleanly
mkdir -p "${_tmp}/src/app/prefaix"
cat > "${_tmp}/src/app/prefaix/main.blood" <<'EOF'
namespace prefaix

pub const VERSION: str = "0.1.0"
EOF
stamp_source_version "${_tmp}/src" "v0.1.0-beta.1"
_stamped_line="$(grep '^pub const VERSION:' "${_tmp}/src/app/prefaix/main.blood")"
assert_eq "$_stamped_line" 'pub const VERSION: str = "0.1.0-beta.1"' "stamp_source_version updates VERSION constant"

printf 'ok: scripts/install.sh checks passed\n'
