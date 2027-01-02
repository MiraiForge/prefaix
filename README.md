# prefaix

Prefix your prompt with `:` and keep working in your shell. Prefaix connects
zsh, fish, and bash to [pi](https://pi.dev), streams its
answer below your prompt, and returns your terminal when the turn ends.

Prefaix compiles to a single standalone native binary written in **Blood `0.0.26`**
(zero runtime dependencies, pure Blood runtime packages with zero C FFI).
Prebuilt release archives (`linux-x86_64`, `linux-arm64`, `macos-arm64`) are
published to [GitHub Releases](https://github.com/MiraiForge/prefaix/releases)
across two channels — versioned stable/beta releases and rolling nightly
`canary` builds; see the [release guide](docs/RELEASE.md), [design](docs/DESIGN.md),
and [roadmap](docs/ROADMAP.md).

## Native Blood build & validation snapshot

| Metric / Gate | Measured result (`--release`) |
|---|---|
| Standalone binary (`build/prefaix`, Linux `x86_64`) | **2.90 MiB**, zero runtime dependencies |
| Cold CLI startup (`--version` / `init zsh` / `classify`) | **2.55 ms** / **2.52 ms** / **2.68 ms** median |
| Idle daemon RSS (`VmRSS`) | **3.52 MiB** (`3,520 kB`, down from ~56 MiB on Node) |
| Warm turn client+daemon overhead | **~5.5 ms** |
| `blood check && blood lint` | Zero errors, zero warnings, zero lint findings |
| `blood test` (unit + 11 recorded `pi 1.0.4` fixtures + live zsh/fish/bash PTY E2E) | **52 passed, 0 failed** on Linux (`ubuntu-latest`) & macOS (`macos-latest`) |
| Real `pi 1.0.4` no-model RPC & bridge smoke | Verified on CI (zero model requests) |

All automated validation uses `FakeAgent`, recorded fixtures, or no-model `pi`
RPC probes (**no paid model requests**). Full methods and evidence limits are in
[the validation guide](docs/VALIDATION.md).

## Install

Full interception requires **zsh 5.8+**, **fish 3.6+**, or **bash 4.4+**.
macOS `/bin/bash` 3.2 provides the `pfx` fallback.

### Quick install

**macOS & Linux:**

```sh
curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh
```

**Windows (PowerShell — installs into WSL):**

```powershell
irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1 | iex
```

The installer downloads the latest SHA-256-verified stable/beta release binary
(`linux-x86_64`, `linux-arm64`, or `macos-arm64`) into `~/.local/bin`, skipping
rolling `canary` nightlies unless explicitly requested. On platforms without a
prebuilt archive (or if no versioned release exists yet), it falls back to
building from source (bootstrapping a temporary SHA-256-verified Blood `0.0.26`
toolchain if needed; requires `clang` and `git`). The prebuilt Linux binaries
need glibc 2.34 or newer (Ubuntu 22.04, Debian 12, Fedora 35, or later); musl
distributions such as Alpine are not supported yet. On Windows, Prefaix runs
inside WSL (zsh, fish, or bash); `install.ps1` detects your WSL distribution and
delegates installation there.

Optional flags and environment overrides:

```sh
# Install rolling canary nightly builds from main:
curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh -s -- --canary

# Install a specific release tag, custom directory, or run shell setup automatically:
curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh -s -- --version v0.1.0-beta.1
curl -fsSL https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.sh | sh -s -- --dir /usr/local/bin --setup

# Or run locally from a checkout:
./scripts/install.sh --canary
./scripts/install.sh v0.1.0-beta.1
PREFAIX_INSTALL_DIR=/usr/local/bin ./scripts/install.sh --from-source
```

```powershell
# Windows PowerShell options (canary nightly, specific WSL distro, or run setup):
$env:PREFAIX_CHANNEL = 'canary'; irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1 | iex
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/MiraiForge/prefaix/main/scripts/install.ps1))) -Distro Ubuntu -Setup
```

### Updating

Update an existing installation in place (SHA-256 verified, atomic binary swap):

```sh
prefaix update                  # update on your current channel (stable or canary)
prefaix update --check          # check for an update without installing
prefaix update --canary         # switch to (or update on) the canary channel
prefaix update --channel stable # switch back to the stable/beta channel
```

Prefaix automatically infers your subscribed channel from the installed binary's
version (`-canary.` vs stable/beta), or you can pin it in
`~/.config/prefaix/config.toml` under `[update] channel = "canary"` (or
`PREFAIX_UPDATE_CHANNEL`). After updating, open a new shell (or run `exec $SHELL`)
to reload the shell integration.

### Build from source

Requires [Blood `0.0.26`](https://github.com/anomalyco/blood) and `clang`:

```sh
git clone https://github.com/MiraiForge/prefaix.git
cd prefaix
blood pkg fetch
mkdir -p build
blood build --release prefaix.main -o build/prefaix
install -m 0755 build/prefaix /usr/local/bin/prefaix
```

Install and configure pi using its [installation instructions](https://github.com/earendil-works/pi#getting-started).
The minimum supported pi is 0.87.1; current native lifecycle/bridge evidence
uses pi 1.0.4. Authenticate with your preferred provider and choose a model in
pi before your first real prompt.

Add **one** line to your shell's rc file, then open a new shell:

| Shell | Rc file | Line |
|---|---|---|
| zsh | `~/.zshrc` (or `$ZDOTDIR/.zshrc`) | `eval "$(prefaix init zsh)"` |
| fish | `~/.config/fish/config.fish` | `prefaix init fish \| source` |
| bash | `~/.bashrc` | `eval "$(prefaix init bash)"` |

Or run `prefaix setup --shell zsh` (also `fish` / `bash`). It previews the rc
change, asks before writing, and saves a backup. If no `PATH` entry has
`prefaix`, the block also adds the directory it is installed in. `--dry-run`
only previews; `--yes` applies without a prompt. Repeating setup is safe.
`prefaix uninstall --shell zsh` removes its managed block while retaining other
settings, conversations, and pi.

Bash login shells (including many macOS terminal sessions) read a login profile
instead of `~/.bashrc`. Add this line to the first existing file among
`~/.bash_profile`, `~/.bash_login`, and `~/.profile`, or create `~/.bash_profile`
if none exists:

```sh
[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"
```

Setup prints this guidance and only edits `~/.bashrc`.

Remove the Forge plugin line first: both intercept Enter and `:`. Load Prefaix
before zsh-syntax-highlighting. ble.sh is unsupported. On bash 3.2 use
`pfx 'explain this repo'`, or `pfx` for a readline prompt. Install a newer bash
with `brew install bash` for interception and typeahead restoration.

## Five things to try

```text
: explain how this repository starts
:new investigate the failing auth test
:model
:think high
:info
```

`: <text>` continues the active conversation. `:c` opens the conversation
picker, and `:c -` toggles back. Pickers use fzf when available, or a builtin
keyboard list; `PREFAIX_UI_PICKER=builtin` forces the latter.

Esc or Ctrl+C aborts a turn. Text typed during a turn returns in the next prompt
buffer and waits for Enter. Restoring text never executes it.

Fish 3.6 uses a history-merge compatibility fallback: a short turn can take up
to about one extra second to return to the prompt so ↑ immediately recalls the
exact prompt. Streaming starts immediately; fish 4.x does not need this delay.

Normal commands still run in your shell. Bare `:`, `: >file`, and `: ${X:=1}`
remain shell builtins. A leading space (` : ...`) or escaped colon (`\: ...`)
bypasses Prefaix. Quotes, dollar signs, globs, and pipes in prompts are literal
text sent to the agent.
Keep the space after `:` for a prompt. A tight name such as `:model` is a
command; an unknown tight name reports suggestions rather than prompting a model.

## Commands and coming from Forge

| Intent / Forge command | Prefaix |
|---|---|
| Ask in the current conversation | `: <text>` |
| Start fresh (`:new`, `:n`) | `:new [text]`, `:n [text]` |
| Switch (`:conversation`, `:c`) | `:c [query]`; `:c -` toggles back |
| Choose a model (`:model`, `:m`) | `:m [query]` |
| Set reasoning (`:think`) | `:think [level]`; levels come from the backend |
| Inspect context (`:info`, `:i`) | Model, thinking, root, usage, backend, daemon |
| Copy the answer (`:copy`) | `:copy` via pbcopy, wl-copy, xclip, or terminal OSC 52 |
| Read-only answer or plan | `:ask <question>`, `:plan <task>` |
| Execute the completed plan | `:go` in the same conversation and workspace |
| Custom persona | `:<name> <text>` from `[personas.<name>]` |
| Help (`:help`, `:?`) | `:help`; agent commands are included when connected |
| Diagnose the installation | `:doctor` or `prefaix doctor` |
| Run a pi command or skill | `:/command [args]`, e.g. `:/skill:review` |
| Suggest a shell command without executing | `:suggest <want>`, `:s <want>`; review/edit the returned buffer, then press Enter |
| Draft a commit from staged changes | `:commit [hint]`; review/edit the buffer, then press Enter; `:commit --run [hint]` commits directly |
| Background a running turn | Ctrl+Z; `:attach` replays/follows the current conversation; `:abort` stops its detached turn |
| TUI handoff | Planned for M4 |

## Detach and attach

Press **Ctrl+Z during a normal turn** to return to the shell while the daemon
continues working. This is acknowledged detachment, not a stopped shell job.
Typed-ahead text returns to the editable buffer without executing. You can run
ordinary commands such as `ls`, then use `:attach` to replay the current
conversation's output and follow it live. Ctrl+Z can detach the attached stream
again; Esc or Ctrl+C aborts it instead. Use `:abort` from the shell to stop the
current conversation's **detached** turn; it cannot steal another foreground
client's turn.

The prompt cache shows `⟳ running`, `✓ done`, or `✗ error`. Existing zsh/fish
right-prompt hooks and the bash PS1 fallback read it using shell builtins on the
**next prompt draw**, with no watcher or polling subprocess. Completion does
not force an idle prompt to redraw. Only the most recently detached turn for a
shell may update its background status.

Replay is a bounded, in-memory event ring, not a persistent transcript viewer.
Older output can be evicted; `:attach` warns about gaps and suppresses duplicate
sequence numbers. Esc/Ctrl+C also cancels a finished replay locally, and Ctrl+Z
stops that replay after the daemon confirms there is no live work to detach. Rings disappear when the daemon exits. Running `:suggest`
and `:commit` edit turns cannot detach or be followed from another client.
Completed edit replay still requires review and Enter, and is restricted to its
original shell so quoting cannot change meaning. Detaching cancels pending and
new extension dialogs rather than leaving an invisible question blocked.

This slice is covered by fake/scripted unit tests and local zsh/fish/bash PTY
flows. Native pi behavior and exact-artifact Linux/macOS CI remain separate
validation work; it does not satisfy the M3 human or release gates.

## Commit drafting

`:commit [hint]` reads **only the staged diff** in the invoking directory and
returns an editable `git commit -m …` command. It does not stage files or commit
unless you press Enter. An empty stage produces a clear error without a model
request. The staged content is sent to your configured model; review sensitive
changes before using this command. External diff drivers and text conversion
are disabled.

```toml
[commands.commit]
max_diff_bytes = 100000
style = "Conventional Commits: type(scope): subject; optional explanatory body."
```

Diffs above the cap produce a truncation warning; the message may omit changes
outside the retained prefix. The default style is a short imperative subject
with non-obvious rationale in the body. The model proposes **message text**, not
shell code; prefaix quotes it for zsh, fish, or bash.

Use `:commit --run [hint]` only when you want to commit without reviewing the
buffer. It executes Git with a literal message argument after successful draft
finalization, and checks that the staged diff still matches the captured
snapshot. If the stage changed, or Git/hooks fail, it reports the error and
never retries automatically. This is a pre-execution check, not an index lock;
concurrent staging after that check and changes made by Git hooks remain normal
Git behavior. Hooks and signing programs cannot read stdin in `--run` mode;
complete any interactive authentication beforehand, or review the returned
buffer and run it with Enter instead. If a hook stalls, Esc/Ctrl+C cancels the
foreground Git process; no short timeout is imposed on legitimate long hooks.
Use `:commit -- --run …` to treat `--run` as hint text.

## Command suggestions

`:suggest <want>` (or `:s <want>`) generates a command for the invoking
zsh, fish, or bash shell and places it in the **editable prompt buffer**. It
does not run the command. Inspect or edit it, cancel with Ctrl+C, or press
Enter yourself to execute it.

The pi bridge exposes only its structured `propose_command` tool during
this turn and restores the previous tool set afterward. A missing bridge,
malformed/duplicate proposal, failed or aborted turn, or failed finalization
does not return a generated buffer. There is no prose-scraping fallback.
The saved persona and conversation model remain unchanged.

Optionally select a fast model for these turns:

```toml
[commands.suggest]
model = "provider/model-id"
```

The model must be available in the backend. Its previous model/thinking
selection is restored before the outcome is recorded; restoration failure
discards the proposal and evicts the child. Suggestions still need human
review: this tool restriction is **not a sandbox** for third-party extensions.
[Implementation validation and controlled native evidence](docs/spikes/M4-suggest.md)
are separate from M3 human acceptance and release approval.

## Personas

`:ask <question>` uses read-only tools to answer, and `:plan <task>` produces a
numbered plan without modifying files. The selected persona belongs to the
conversation: ordinary `: <text>` prompts keep it, including after the child
is evicted or restarted. `:info` shows the active persona.

After a successful, nonempty planning answer, `:go` sends an execution prompt
with the backend's normal tools in **the same conversation and workspace**.
It takes no arguments and refuses missing, failed, already-executed, or
cross-workspace plans. To refine a plan before executing, send another prompt;
to leave a persona without executing a plan, start a fresh `:new` conversation.

Add custom personas in `~/.config/prefaix/config.toml`:

```toml
[personas.audit]
tools = ["read", "grep", "find", "ls"]
guideline = "Audit dependencies and report risks. Do not modify files."
```

Then use `:audit inspect the dependencies`. Custom entries retain the built-in
personas; explicitly defining `[personas.ask]` or `[personas.plan]` replaces
that entry completely. Omitted `tools` means the backend's normal tool set;
`tools = []` requests no tools. Use command-shaped names
(`[A-Za-z][A-Za-z0-9_-]*`); built-in commands and aliases take precedence over
colliding custom persona names. A bare persona name asks for a prompt, and
unknown tight names suggest configured personas as well as commands.

Pi switches tools in place when the bridge loads. Without it, persona changes
resume the native conversation in a replacement child with spawn-time tools.
**Personas are a convenience, not a sandbox or security boundary.** User
overrides and backend extensions can change their behavior.

## Prompt integration

`prefaix_prompt_info` prints cached status using shell builtins, without
spawning `prefaix` or contacting the daemon on prompt draw.

- zsh: `[ui] rprompt = "on"` opts into the right prompt; `auto` respects an
  existing theme, and `off` disables it.
- fish: wraps the existing `fish_right_prompt`, retaining its output.
- bash: add the cached variable to a single-quoted prompt, for example
  `PS1='${PREFAIX_STATUS} \w \$ '`. The precmd hook refreshes it with builtins.

Starship users can use the native zsh/fish right prompt without external
processes. The optional custom module below launches commands through
Starship, so it is outside Prefaix's zero-process prompt budget. In a zsh
`precmd` hook, set `export PREFAIX_STARSHIP_STATUS=$PREFAIX_STATUS`, then add:

```toml
[custom.prefaix]
when = 'test -n "$PREFAIX_STARSHIP_STATUS"'
command = 'printf "%s" "$PREFAIX_STARSHIP_STATUS"'
format = '[$output]($style) '
```

## Configuration and troubleshooting

The generated [configuration reference](docs/CONFIGURATION.md) lists every
setting and environment override. Run `prefaix config check` after editing
`~/.config/prefaix/config.toml`.

```toml
[ui]
picker = "builtin"

[workspace]
cwd_policy = "split" # pi resumes in the original session cwd; split is safe across roots.
```

A conversation is rooted at a project directory. **`split` is the default**
and selects a separate conversation per root; `stay` keeps the original root.
`follow` requires backend support. Pi 1.0.4 restores its original session cwd,
so the adapter refuses cross-root resume rather than silently running tools in
the wrong directory. Same-root resume, including canonical/symlink aliases,
remains supported.

| Symptom | Action |
|---|---|
| `:` does nothing | Run doctor, check the rc line, and restart the shell. bash 3.2 uses `pfx`. |
| Forge / ble.sh conflict | Remove the conflicting plugin line, then open a new shell. |
| pi missing or old | Install/upgrade pi and run doctor again. |
| Invalid config | `prefaix config check` names the invalid key or TOML location. |
| Daemon unavailable after a crash | Try another prompt (autospawn recovers); inspect startup with `prefaix daemon --foreground`. |
| Runtime permissions rejected | Your runtime directory must be owned by you and mode 0700; its socket must be mode 0600. |
| Turn context cannot reach the pi bridge | Restore access to the runtime turns directory and retry. The prompt was not sent; persona restrictions never fall back to prose alone. |
| Clipboard unavailable | Install `wl-clipboard` (Wayland) or `xclip` (X11), or enable OSC 52 clipboard support in your terminal. |
| Empty model picker | Configure provider credentials in pi. |

Doctor prints ✓/⚠/✗ with fixes and never prints environment values. It does not
edit your rc or send a model request. `prefaix conversations ls`,
`prefaix conversations show <id>`, and `prefaix debug tap <id>` inspect local
state.

## Development

Requires [Blood `0.0.26`](https://github.com/anomalyco/blood), `clang`, and
`zsh`/`fish`/`bash` for the PTY suite:

```sh
blood check
blood lint
mkdir -p build
blood build --release prefaix.main -o build/prefaix
blood test
```

`blood test` runs unit tests across all packages, the 11 recorded `pi 1.0.4`
fixture replays, and the native zsh/fish/bash PTY end-to-end suite. To probe a
local `pi` installation without sending a model request:

```sh
PREFAIX_PI_SMOKE=1 BLOOD_NO_VERDICT_CACHE=1 blood test 'prefaix.agents.pi no-model RPC and bridge smoke'
```

Live model requests require `PREFAIX_LIVE_PROVIDER` and `PREFAIX_LIVE_MODEL`
and must pass `./scripts/live-guard.sh`, which refuses Anthropic/OpenAI
providers (including OpenRouter `anthropic/*` and `openai/*` slugs).

For a no-cost demo, export `PREFAIX_BACKEND=fake` and optionally
`PREFAIX_FAKE_SCENARIO=long` before opening the shell. Unset these and stop the
demo daemon (`prefaix daemon stop`) before returning to `pi`.

See the [validation guide](docs/VALIDATION.md) and [release gate](docs/RELEASE.md)
for release criteria. Publishing requires explicit approval, separate from
implementation.

## License

Apache-2.0
