# ============================================================================
# Shared assembly for build-* scripts.
#
# Source this (do not execute) after defining:
#   MODEL_NAME   router model name (the preset section, and what clients request)
#   BASE_MODEL   GGUF filename under $GGUF_DIR
#   LOAD         array of "<llama-server key> = <value>" per-model load params
#   PARAMS       optional, and normally absent. The shared sampler baseline is
#                in server.ini's [*] section. A builder that defines PARAMS gets
#                them in its own section, which overrides [*].
#
# Writes models/<name>/{system.txt,prompt.txt,preset.ini}. The Makefile joins
# every preset.ini with server.ini into models/models.ini for `make serve`.
# ============================================================================

AI_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GGUF_DIR="${GGUF_DIR:-$HOME/models/gguf}"
MODEL_FILE="$GGUF_DIR/$BASE_MODEL"

# Preflight: fail loudly if the GGUF isn't there. Without this the script writes a
# preset pointing at nothing, and the failure only surfaces when the router tries
# to load the model — leaving artifacts that look like a successful build.
if [ ! -f "$MODEL_FILE" ]; then
  echo "ERROR: GGUF for '$MODEL_NAME' not found: $MODEL_FILE" >&2
  echo "  Stage it there, set GGUF_DIR, or edit BASE_MODEL in $(basename "$0")" >&2
  echo "  Present in $GGUF_DIR:" >&2
  find "$GGUF_DIR" -maxdepth 1 -name '*.gguf' -printf '    %f\n' >&2
  exit 1
fi

# Projectors and separate draft weights are optional until LOAD names them.
for setting in "${LOAD[@]}"; do
  if [[ $setting =~ ^[[:space:]]*(mmproj|spec-draft-model)[[:space:]]*=[[:space:]]*(.*)$ ]]; then
    key=${BASH_REMATCH[1]}
    file=${BASH_REMATCH[2]}
    if [[ ! -f $file ]]; then
      echo "ERROR: $key for '$MODEL_NAME' not found: $file" >&2
      exit 1
    fi
  fi
done

if [[ ${1:-} == --check-files ]]; then
  exit 0
fi

# Preflight: the personal context files are gitignored, so a fresh clone has the
# `*.example.md` templates and nothing else. Assembling anyway would build a model
# whose User Profile section is simply absent — the persona suite would then score
# rules against context the model never received, which reads as model failure.
if ! compgen -G "$AI_ROOT/memory/*.md" >/dev/null \
   || [ -z "$(find "$AI_ROOT/memory" -name '*.md' ! -name '*.example.md' -print -quit)" ]; then
  echo "ERROR: no personal context in memory/ — only templates." >&2
  echo "  Seed it:  cp memory/user.example.md memory/user.md" >&2
  echo "            cp memory/learning-profile.example.md memory/learning-profile.md" >&2
  echo "  Then edit both with your own details (they stay gitignored)." >&2
  exit 1
fi

# The shared sampler baseline lives in server.ini's [*] section, with its reasons.
# Before 2026-10-09 it was a default PARAMS array here, copied into every
# model's section of models.ini. A builder that defines PARAMS opts out: its
# values go in its own section and override [*].
[ -n "${PARAMS+x}" ] || PARAMS=()

OUT_DIR="$AI_ROOT/models/$MODEL_NAME"
SYSTEM_FILE="$OUT_DIR/system.txt"
PROMPT_FILE="$OUT_DIR/prompt.txt"
PRESET_FILE="$OUT_DIR/preset.ini"
STAMP="$OUT_DIR/.built"
mkdir -p "$OUT_DIR"

# Keep the same file selection and ordering for the fingerprint and prompt.
stack_files() {
  local dir
  for dir in "$AI_ROOT/memory" "$AI_ROOT/prompts"; do
    find "$dir" -type f -name '*.md' ! -name '*.example.md' -size -100k -print0 | sort -z
  done
}

# Hash names and contents, never the weights themselves. NUL separators keep
# spaces and newlines in file names unambiguous. A legacy empty stamp misses.
fingerprint=$(
  {
    printf '%s\0' "$GGUF_DIR"
    sha256sum --zero -- "$0" "${BASH_SOURCE[0]}"
    stack_files | xargs -0 -r sha256sum --zero --
  } | sha256sum
)
if [[ ! $fingerprint =~ ^[0-9a-f]{64}[[:space:]]+-$ ]]; then
  echo "ERROR: invalid build fingerprint for '$MODEL_NAME'" >&2
  exit 1
fi
if [[ ${1:-} == --if-changed && -f $STAMP && ! $0 -nt $STAMP &&
      -f $SYSTEM_FILE && -f $PROMPT_FILE && -f $PRESET_FILE ]] &&
    grep -Fxq -- "$fingerprint" "$STAMP"; then
  exit 0
fi

# Prepare the entire model before publishing any of its files.
stage=$(mktemp -d "$OUT_DIR/.build.XXXXXXXX")
[[ -d $stage ]]
cleanup_stage() {
  local path
  for path in "$stage"/{system.txt,prompt.txt,preset.ini,.built,previous}; do
    if [[ -f $path ]]; then rm -- "$path"; fi
  done
  rmdir -- "$stage"
}
trap cleanup_stage EXIT
trap 'exit 1' HUP INT TERM

{
  echo "=== SYSTEM METADATA ==="
  echo "Model: $MODEL_NAME"
  echo "Base:  $BASE_MODEL"
  echo "Built: $(date -u +'%Y-%m-%dT%H:%M:%SZ')"
  echo

  stack_files | while IFS= read -r -d '' f; do
    rel="${f#"$AI_ROOT/"}"
    echo "--- START FILE: $rel ---"
    awk 1 "$f"   # Keep the END marker on its own line.
    echo "--- END FILE: $rel ---"
    echo
  done
} > "$stage/system.txt"

# llama-server has no baked-in system prompt, so clients send prompt.txt as the
# system message on every request. Strip per-file provenance markers from what the
# model receives — it recites them ("Constraints from prompts/..."); they exist
# only for human debugging in system.txt. Markdown headers in each file preserve
# section structure.
grep -vE '^--- (START|END) FILE: .* ---$' "$stage/system.txt" > "$stage/prompt.txt"

{
  echo "[$MODEL_NAME]"
  echo "model = $MODEL_FILE"
  for p in "${PARAMS[@]}"; do echo "$p"; done
  for l in "${LOAD[@]}"; do echo "$l"; done
  echo
} > "$stage/preset.ini"
printf '%s\n' "$fingerprint" > "$stage/.built"

for file in system.txt prompt.txt preset.ini .built; do
  if [[ -f $OUT_DIR/$file ]]; then
    chmod --reference="$OUT_DIR/$file" "$stage/$file"
  fi
done

# Invalidate the old stamp before the first rename. If a rename fails, the
# missing stamp forces the next build to finish the set.
if [[ -f $STAMP ]]; then
  mv -T -- "$STAMP" "$stage/previous"
fi
for file in system.txt prompt.txt preset.ini .built; do
  mv -T -- "$stage/$file" "$OUT_DIR/$file"
done

echo
echo "✓ Built $MODEL_NAME from $BASE_MODEL"
echo "  System prompt: $(wc -l < "$PROMPT_FILE") lines, $(wc -w < "$PROMPT_FILE") words"
echo "  Preset:        $PRESET_FILE"
