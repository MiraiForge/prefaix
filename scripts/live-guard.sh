#!/usr/bin/env bash
# Live-model cost guard (DESIGN §12.4).
# Every development spike or live probe must pass through this script before
# sending a model request. Refuses Anthropic and OpenAI providers/models.
set -euo pipefail

provider="${PREFAIX_LIVE_PROVIDER:-}"
model="${PREFAIX_LIVE_MODEL:-}"

refuse() {
  echo "LiveGuardError: $1. Refusing to send a model request. Use a fake backend, a fixture replay, or a no-model probe instead." >&2
  exit 1
}

provider_trimmed="$(printf '%s' "$provider" | xargs)"
model_trimmed="$(printf '%s' "$model" | xargs)"

if [ -z "$provider_trimmed" ] || [ -z "$model_trimmed" ]; then
  refuse "Both PREFAIX_LIVE_PROVIDER and PREFAIX_LIVE_MODEL must be set (got PREFAIX_LIVE_PROVIDER=${provider} PREFAIX_LIVE_MODEL=${model})"
fi

provider_lower="$(printf '%s' "$provider_trimmed" | tr '[:upper:]' '[:lower:]')"
case "$provider_lower" in
  anthropic* | openai* | openai-codex*)
    refuse "PREFAIX_LIVE_PROVIDER \"${provider_trimmed}\" is not allowed"
    ;;
esac

model_lower="$(printf '%s' "$model_trimmed" | tr '[:upper:]' '[:lower:]')"
case "$model_lower" in
  */*) ;;
  *)
    refuse "model \"${model_trimmed}\" has no provider prefix, so the default would be used instead"
    ;;
esac

IFS='/' read -r -a segments <<< "$model_lower"
for seg in "${segments[@]}"; do
  case "$seg" in
    anthropic* | openai* | openai-codex*)
      refuse "model \"${model_trimmed}\" is not allowed"
      ;;
  esac
done

printf -- '--provider %s --model %s\n' "$provider_trimmed" "$model_trimmed"
