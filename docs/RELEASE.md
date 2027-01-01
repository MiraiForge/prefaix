# Prefaix 0.1.0 release gate

M3 implementation does not authorize publishing. `package.json` stays private
until Allan explicitly approves the release after all gates below have current
evidence.

| Gate | Evidence required |
|---|---|
| Code quality | Full check, >=95% coverage in every metric, contract suite |
| Shell compatibility | DESIGN scenarios 1–9 and 11–12 across all three shells on macOS and Linux, including the supported versions |
| Stability | <1% failures over 50 reruns per CI matrix entry |
| Performance | Every DESIGN §9 budget passes on the M-series Mac and Linux CI, including post-burst idle RSS; S8 records the startup-runtime comparison |
| Daily-driver doctor | Clean result after removing Forge from the invoking shell |
| Daily use | Allan's three-day trial on at least two shells; no tty corruption or lost typeahead |
| Documentation | Allan's fresh-machine walkthrough using only the README |
| Required checks | `M3 required checks` enforced for `main` through a branch rule |
| Publishing approval | Allan's explicit go for the exact release version |

On 2026-10-08, after Allan's approval and green exact-head CI at `d2de470`,
`main` was protected with strict **`M3 required checks`**, bound to GitHub
Actions and enforced for administrators; force pushes and deletion are blocked.
The API read-back is recorded in the [acceptance evidence](VALIDATION.md#green-exact-head-ci-and-main-protection-2026-10-08).
Future changes use PRs and must satisfy the check. This completes the required-
checks gate, not human acceptance or publishing approval. Earlier unprotected-
main observations are historical.

The `prefaix.dev` landing page lives in `site/`. Open `site/index.html` locally
to preview it. The page links to the README and needs no build or external
assets. The shell examples are illustrative and never contact a model.
The site is configured in `cloudflare.config.ts` for
[Cloudflare Workers Static Assets](https://developers.cloudflare.com/workers/static-assets/)
(`cf deploy site`), serving `prefaix.dev` and `www.prefaix.dev` with
`workers.dev` and preview URLs disabled. It is deployed behind a Cloudflare
Access application (`Prefaix — Private preview`) restricted to Allan; removing
the Access gate for public launch still needs approval before release.

Allan explicitly allowlisted Node major 26 for daemon idle RSS. Its measured
overrun of the <60 MB target (60,000,000 bytes, or 57.22MiB) is now an approved
exception, not a release blocker. The performance report retains every RSS
sample and labels overruns `idleMemoryBudget.status = "allowlisted"`. Timing,
throughput, valid measurements, and the original memory budget on every other
Node major remain enforced. This exception does not approve publishing or
satisfy the other release gates.

## Publishing mechanism (GitHub Releases — two channels)

Prefaix ships standalone native Blood `0.0.26` archives (`linux-x86_64`,
`linux-arm64`, `macos-arm64`) plus `SHA256SUMS.txt` via GitHub Releases, built
by the reusable workflow `.github/workflows/build-release-assets.yml` after
`.github/workflows/ci.yml` (`M3 required checks` + real `pi 1.0.4` no-model
smoke) passes.

### 1. Stable and beta versioned releases (`.github/workflows/release.yml`)

- Triggered intentionally via **Actions → Release → Run workflow**
  (`workflow_dispatch`, from `main` with `version` such as `0.1.0-beta.1` or
  `0.1.0`) or by pushing a `v*` semver tag.
- Enforces three release safety gates before building or publishing:
  - Explicit admin approval: the repository variable `APPROVED_RELEASE_VERSION`
    must match the exact release version (verified in both `plan` and
    `publish-release`; delete/clear the variable after publishing).
  - Branch integrity: the target commit must be reachable from `main`
    (`identical` or `ahead` when comparing `target_sha...main`).
  - SemVer immutability: refuses to overwrite an existing tag or GitHub Release.
- Stamps `VERSION` in `app/prefaix/main.blood` during the CI build so
  `prefaix --version` reports the exact release version, creates the release as
  a draft with all archives + `SHA256SUMS.txt` attached, and publishes
  atomically (`--draft=false`, `--prerelease` for hyphenated versions like
  `v0.1.0-beta.1`, `--latest` for stable `vX.Y.Z`) so an interrupted upload
  never leaves an orphan tag or partial public release.
- Used by default by `scripts/install.sh` and `scripts/install.ps1` (which
  prefer `/releases/latest` and fall back to the newest versioned `v*` release,
  skipping `canary`).

### 2. Canary nightlies (`.github/workflows/canary.yml`)

- Runs nightly at `05:00 UTC` (and via `workflow_dispatch`, with an optional
  `force` flag) from `main`.
- Automatically skips only when `main` has no new commits since the previous
  `canary` tag **and** all 4 expected release assets are present on the
  `canary` release.
- Runs full CI, stamps `VERSION` as `<base>-canary.YYYYMMDD+<short-sha>`,
  updates the rolling `canary` GitHub prerelease in place (uploading tarballs
  before `SHA256SUMS.txt`), and advances the `canary` tag only after every
  upload and metadata update succeeds.
- Opt-in via `scripts/install.sh --canary` (`--channel canary`) or
  `scripts/install.ps1 -Canary` (`PREFAIX_CHANNEL=canary`).

*(Historical note: prior to the Blood native port in PR #24, Prefaix targeted
npm publishing with OIDC trusted publishing. Release binaries now ship directly
via GitHub Releases with zero runtime dependencies.)*
