# AI Context Stack

Local-LLM serves five GGUF models through one llama.cpp router. The terminal
and Server Hub can use the native agent for sandboxed workspace tasks and
research with linked sources. Inference runs on the workstation. Web
searches and page requests can leave it.

The builders assemble Markdown prompts for clients that choose to send
them. The Hub supplies its own instructions. The evaluation suite compares
general assistants across tasks.

This README covers what the project is and how to run it. Runner docs, safety
notes and current results are in [`TESTING.md`](TESTING.md), and the dated history
is in [`TESTING-HISTORY.md`](TESTING-HISTORY.md).

## Models

The lineup, on llama.cpp since 2026-09-14:

| Model | GGUF (`~/models/gguf/`) | ctx | Offload | Role |
|---|---|--:|---|---|
| `gemma` | `google_gemma-4-26B-A4B-it-Q4_K_M.gguf` and `mtp-google_gemma-4-26B-A4B-it-Q4_0.gguf` | 128K | 28 MoE layers on CPU, MTP from the second file, vision projector on CPU | 26B A4B MoE, Q4_K_M since 2026-11-20. The pick for coding, content and teaching. MTP since 2026-12-10, about a third faster with no loss of quality found (`TESTING-HISTORY.md`, *gemma with MTP, and the QAT file it beat*). The `standard` and agent rows of the leaderboard are measured with it. The learning and tutor rows are not. |
| `qwen` | `qwen3.6-35b-a3b-mtp-q4_K_M.gguf` | 128K | 38 MoE layers on CPU, MTP, vision projector on CPU | 35B A3B MoE. The largest model that stays usable here. The pick for agent work and tool calling. |
| `qwen4` | `Qwen4-35B-A3B-Q4_K_M.gguf` and `mtp-Qwen4-35B-A3B-Q4_K_M.gguf` | 128K | 40 MoE layers on CPU, MTP from the second file, vision projector on CPU | Qwen4 35B A3B, added 2026-12-04. Since 2026-12-10 the file is dealignai's edit with the refusals removed, by Casey's decision. The first to read images (2026-12-07). It holds about 19.7 GiB of RAM while loaded. The `standard` and agent rows of the leaderboard are measured on it. Earlier files: [`TESTING.md`](TESTING.md), *Models Tested*. |
| `lite` | `qwen3.5-9b-mtp-q4_K_M.gguf` | 128K | all GPU, MTP, vision projector on CPU | Dense 9B. Speed baseline for the general assistants. |

All four models read images through CPU vision projectors to conserve VRAM,
using the projectors from their model repositories. A 1280x960 image takes about
9 to 14 s to read, and a projector holds about 1 to 2 GB of RAM while its
model is loaded ([`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Image input on
gemma, qwen and lite*).

- **MoE spillover stays usable.** `gemma`, `qwen` and `qwen4` activate few
  parameters per token, so the expert layers kept in system RAM cost little.
  `lite` needs no spillover, which makes it the baseline the others are measured
  against.
- **MTP** (multi-token prediction) is speculative decoding, enabled for
  the four general assistants. `qwen` and `lite` carry the MTP heads in their own GGUF. `gemma` and
  `qwen4` load them from a separate `mtp-` file.
- **Weights history.** Until 2026-11-20 `gemma` and `qwen` were the files the
  Ollama-era benchmarks used, copied byte for byte. Both are Hugging Face files
  now, so their scores start a new history on that date. Ollama's `qwen3.5:9b`
  does not load in llama.cpp, so `lite` is unsloth's MTP build at the same Q4_K_M
  quant, with its own history from 2026-09-14.
- **`freedom` was removed on 2026-11-20.** It was the uncensored tune that
  Friends-Hermes called. Its results stay in [`TESTING-HISTORY.md`](TESTING-HISTORY.md), and
  `add-model` still refuses the name so no other model can answer to it.
- **`rana` was removed on 2026-12-30,** by Casey's decision. It was the Hub's
  Studio prompt specialist, last on the Heretic Forge 9B weights. Its results
  stay in [`TESTING-HISTORY.md`](TESTING-HISTORY.md), and `add-model` still
  refuses the name so no other model can answer to it. Choose Studio
  in the Hub for prompt drafting with Qwen4.
- **`nemotron` was removed on 2026-11-20.** NVIDIA's Nemotron 3.5 Lightning
  30B-A3B was served from 2026-11-19 and earned no role in two passes. Its
  results stay in [`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Five-model pass with nemotron* and
  *Four-model pass on the new gemma and qwen files*.
- **`lite` is also a judge.** The learn and tutor suites grade with a
  leave-one-out judge panel. With two models each response had one judge and no
  disagreement could be measured. Three or more models give at least two judges
  per response.

## Quickstart

```bash
cp memory/user.example.md memory/user.md                          # then edit
cp memory/learning-profile.example.md memory/learning-profile.md  # then edit
# stage the lineup's GGUFs in ~/models/gguf first (see Model Files below)
make build        # writes models/models.ini and each model's prompt.txt
make serve        # llama-server router on http://localhost:8080, leave it running
```

Then send one request from a second terminal, with the prompt stack as the system
message:

```bash
jq -n --rawfile sys models/qwen/prompt.txt \
  '{model: "qwen", max_tokens: 80, chat_template_kwargs: {enable_thinking: false},
    messages: [{role: "system", content: $sys}, {role: "user", content: "Who are you, in one sentence?"}]}' \
  | curl -s http://localhost:8080/v1/chat/completions -H 'Content-Type: application/json' -d @- \
  | jq -r '.choices[0].message.content'
```

The router loads a model on its first request (a few seconds) and keeps one
resident at a time. If the `llama-server` service is installed, it holds port
8080 and `make serve` exits with a bind error. Use `make serve PORT=8081` and
`http://localhost:8081` instead.

`memory/*.md` holds a real user profile, so it is gitignored and only the
`*.example.md` templates are published. The builders abort with the copy commands
above if the profile is missing.

Each `build-*` script writes three files under `models/<name>/`:

- `system.txt`: a debug copy with per-file markers.
- `prompt.txt`: what clients send as the system message.
- `preset.ini`: the model's llama-server section.

`make build` joins `server.ini` and every `preset.ini` into `models/models.ini`,
the file `make serve` reads. Nothing is baked into the model: a client that does
not send `prompt.txt` gets the bare base model.

## Model Files

The GGUFs live in `~/models/gguf` (override with `GGUF_DIR`). A builder aborts
and names the path if its file is missing.

| Model | File | Source |
|---|---|---|
| `gemma` | `google_gemma-4-26B-A4B-it-Q4_K_M.gguf` and `mtp-google_gemma-4-26B-A4B-it-Q4_0.gguf` | `bartowski/google_gemma-4-26B-A4B-it-GGUF`, staged 2026-11-20, and the MTP file 2026-12-10. The main file has no MTP layers. The builder loads the second file as the draft model. |
| `qwen` | `qwen3.6-35b-a3b-mtp-q4_K_M.gguf` | `unsloth/Qwen3.6-35B-A3B-MTP-GGUF`, file `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf`, staged 2026-11-20. |
| `qwen4` | `Qwen4-35B-A3B-Q4_K_M.gguf` and `mtp-Qwen4-35B-A3B-Q4_K_M.gguf` | `dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF`, staged 2026-12-10. The main file has no MTP layers. They are in the second file, which the builder loads as the draft model. It replaced the one-file Q4_K_M from `bartowski/OpenUncensored_Qwen4-35B-A3B-Uncensored-GGUF`. |
| `lite` | `qwen3.5-9b-mtp-q4_K_M.gguf` | `unsloth/Qwen3.5-9B-MTP-GGUF`, file `Qwen3.5-9B-Q4_K_M.gguf`. |
Check the files against these local checksums. Each line must print
`OK`:

```bash
# Runs in: local terminal. Read-only, safe to repeat.
cd ~/models/gguf && sha256sum -c <<'EOF'
a07f72221e8e3f77455ab0d7f7652d01a9f63c262b954aa6932a53275a0e895a  google_gemma-4-26B-A4B-it-Q4_K_M.gguf
06c138f179f4bf91a9780a7ca7024da1459c8b4b99ae61e5fd7663ec1b07656e  mtp-google_gemma-4-26B-A4B-it-Q4_0.gguf
0b21525e972670ed59e1812e170b27c26355381f0656ecc4e25617ece7dac58b  qwen3.6-35b-a3b-mtp-q4_K_M.gguf
e8dd94817e95d6c0939102049d068418269978377b13616c4726235e232841fe  qwen3.5-9b-mtp-q4_K_M.gguf
a7254fdeb94baa5f4f89c28f4c818b27c8042d0fde027da1795ff01ed7f2b42a  Qwen4-35B-A3B-Q4_K_M.gguf
2b055cfbfa3d63413af6fb95133f79246009d2b9f894b52adb9dba4be8f9a6df  mtp-Qwen4-35B-A3B-Q4_K_M.gguf
3805de49141d2695d7d399ec67766b9f9d9b5f7b00050c1f3e78b3793be77ac6  mmproj-Qwen4-35B-A3B-F16.gguf
41cdabd1e8066e983ee6c288eb0117777376223ee0279cadcd67b2295e4d975f  mmproj-google_gemma-4-26B-A4B-it-f16.gguf
71f3cbc1f7cc0f30d09d41cfa924c0060827ebc33bf15ace7e86661e856f0160  mmproj-Qwen3.6-35B-A3B-F16.gguf
5a40d1f771686432172a4981018a0d30d03a5aaf5793a5badd5416573362a232  mmproj-Qwen3.5-9B-F16.gguf
EOF
```

- `./add-model Org/Repo-GGUF` prints a download command for any HuggingFace repo
  (see *Adding A Model*).
- `lite` downloads again with
  `curl -L --fail -C - -o ~/models/gguf/qwen3.5-9b-mtp-q4_K_M.gguf https://huggingface.co/unsloth/Qwen3.5-9B-MTP-GGUF/resolve/main/Qwen3.5-9B-Q4_K_M.gguf`
  and its projector with
  `curl -L --fail -C - -o ~/models/gguf/mmproj-Qwen3.5-9B-F16.gguf https://huggingface.co/unsloth/Qwen3.5-9B-MTP-GGUF/resolve/main/mmproj-F16.gguf`.
- `qwen` downloads again with
  `curl -L --fail -C - -o ~/models/gguf/qwen3.6-35b-a3b-mtp-q4_K_M.gguf https://huggingface.co/unsloth/Qwen3.6-35B-A3B-MTP-GGUF/resolve/main/Qwen3.6-35B-A3B-UD-Q4_K_M.gguf`
  and its projector with
  `curl -L --fail -C - -o ~/models/gguf/mmproj-Qwen3.6-35B-A3B-F16.gguf https://huggingface.co/unsloth/Qwen3.6-35B-A3B-MTP-GGUF/resolve/main/mmproj-F16.gguf`.
- `qwen4` downloads again with
  `curl -L --fail -C - -o ~/models/gguf/Qwen4-35B-A3B-Q4_K_M.gguf https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF/resolve/main/Qwen4-35B-A3B-Q4_K_M.gguf`
  and its MTP file with
  `curl -L --fail -C - -o ~/models/gguf/mtp-Qwen4-35B-A3B-Q4_K_M.gguf https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF/resolve/main/mtp-Qwen4-35B-A3B-Q4_K_M.gguf`.
  `./add-model unsloth/Qwen4-35B-A3B-GGUF` lists that repo's quants, which it
  keeps in folders, since 2026-12-11 (before that it stopped with "only
  projectors"). Its `MTP/` files are named per quant type
  (`mtp-Qwen4-35B-A3B-Q4_K.gguf`), so most quants need one passed with `--mtp`.
  Its vision projector is still the unsloth repo's `mmproj-F16.gguf`, staged as
  `mmproj-Qwen4-35B-A3B-F16.gguf`:
  `curl -L --fail -C - -o ~/models/gguf/mmproj-Qwen4-35B-A3B-F16.gguf https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/mmproj-F16.gguf`.
- `gemma` downloads again with
  `curl -L --fail -C - -o ~/models/gguf/google_gemma-4-26B-A4B-it-Q4_K_M.gguf https://huggingface.co/bartowski/google_gemma-4-26B-A4B-it-GGUF/resolve/main/google_gemma-4-26B-A4B-it-Q4_K_M.gguf`
  and its MTP file with
  `curl -L --fail -C - -o ~/models/gguf/mtp-google_gemma-4-26B-A4B-it-Q4_0.gguf https://huggingface.co/bartowski/google_gemma-4-26B-A4B-it-GGUF/resolve/main/mtp-google_gemma-4-26B-A4B-it-Q4_0.gguf`
  and its projector with
  `curl -L --fail -C - -o ~/models/gguf/mmproj-google_gemma-4-26B-A4B-it-f16.gguf https://huggingface.co/bartowski/google_gemma-4-26B-A4B-it-GGUF/resolve/main/mmproj-google_gemma-4-26B-A4B-it-f16.gguf`.
- Each builder checks that its model, projector and any separate draft
  file exist before assembly. The checksums above cover all five presets.
- The Ollama-era `gemma` and `qwen` files are gone, and every score dated before
  2026-11-20 is theirs. The files above are different weights files, so each
  starts a new baseline for its model.
- The earlier OpenUncensored and unsloth `qwen4` files are no longer
  required. Four other GGUFs copied from Ollama were
  deleted on 2026-11-09. Their 2026-10-09 load checks are in
  [`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Other GGUFs on disk*.

## Structure

```text
.
├── prompts/              # behavior controls, run every turn
├── memory/user.md        # durable user profile (gitignored, see *.example.md)
├── eval/                 # benchmark runners, tasks, and offline unit tests
├── scripts/              # llm (terminal client, installed to ~/.local/bin), agent (chat with file and web tools) and its page reader _web.py, llama-update, verify-build
├── .claude/skills/verify # how an AI agent verifies a change here without touching the live service
├── systemd/              # the llama-server user service unit
├── models/<name>/        # generated system.txt, prompt.txt, preset.ini (gitignored)
├── models/models.ini     # generated router preset: server.ini + every preset.ini
├── server.ini            # llama-server settings shared by every model
├── build-common.sh       # shared assembly of the prompt stack and presets
├── build-*               # one per model (gemma, qwen, qwen4, lite), discovered by make
├── add-model             # scaffolds a new build-* from a staged or remote GGUF
├── apply-universal.py    # ports the portable half of AGENTS.md between repos
├── check-agents.py       # read-only size and repeated-rule report for AGENTS.md
├── Makefile              # see the target table below
├── AGENTS.md             # working rules for AI agents in this repo
├── PLAN.md               # the blueprint and the reasoning behind decisions
├── TESTING.md            # testing source of truth and current results
└── TESTING-HISTORY.md    # dated notes on past passes, builds and decisions
```

The prompt is assembled from `memory/`, then `prompts/`, each sorted by filename,
so reference context comes first and behavior rules last. Each Markdown file is
wrapped in `--- START/END FILE ---`. Files over 100k are skipped, and so are
`*.example.md` templates, because a template beside the real file would give the
model two conflicting profiles. The markers stay in `system.txt` and are stripped
from `prompt.txt`, because models recite them.

## Adding A Model

`./add-model` writes the builder for a GGUF already staged in `$GGUF_DIR`. It
never downloads.

```bash
# Runs in: local terminal, repo root. Writes one build-* file, nothing else.
./add-model                            # pick from staged GGUFs with no builder
./add-model some-model-q4_K_M.gguf     # or name the file and skip the menu
./add-model Org/Repo-GGUF              # or look a HuggingFace repo up first
./add-model model.gguf --mtp mtp.gguf  # name a separate MTP file yourself
```

**Given a repo** (`Org/Repo` or any URL for it), it lists the GGUFs with sizes,
groups sharded sets, flags `mmproj` vision projectors and separate `mtp-` files,
and prints the `curl` for the quant you pick plus a `sha256sum -c` line per
file. An MTP file named for that quant (`mtp-` plus the model's file name) is
added to the same download. The checksums are
HuggingFace's LFS oids, so a truncated download fails the check. A file with no
published checksum is named as unverifiable. The block sets `GGUF_DIR` itself.
The transfer is yours to run, because `$GGUF_DIR` is outside the repo. Re-run
`add-model` once the file is staged. A gated repo, a missing one, or one with no
GGUF stops with the reason.

**Then it scaffolds:**

- It refuses a GGUF that a builder already names in `BASE_MODEL`, and names that
  builder.
- It asks for the router name and refuses one that is malformed, taken, or part
  of the `gemma` / `qwen` / `qwen4` / `lite` contract, or the retired names `rana` and `freedom`.
- It treats a positive `<arch>.nextn_predict_layers` header value as
  evidence of integrated MTP and emits `spec-type = draft-mtp`. This
  check can give a false positive. Heretic Forge declares one layer but
  lacks its prediction tensors, so the retired `build-rana` kept MTP off.
- Without that marker, it looks for `mtp-` plus the model's file name in
  `$GGUF_DIR`. Use `--mtp FILE` for a different name. The draft must
  declare the marker and the main model must lack it. Both the builder
  and the fit probe load a separate draft with `spec-draft-model`.
- A separate MTP file is never offered or accepted as a model.
- It writes no `PARAMS`, because the sampler baseline lives in `server.ini` (see
  *Build And Tune*).

**Then it derives the GPU/CPU split.** It loads the model once with
`--fit-target 2048` on a spare port, with the context, batch, cache types,
flash attention and load mode from `server.ini`'s `[*]` section, and records the fitter's
choice in `LOAD` as `n-cpu-moe` with the fit line and date. **Close anything holding VRAM first**,
because the split is sized from what is free at that moment.

- It refuses to probe while the router at `LLM_URL` (default
  `http://localhost:8080`) lists a model as loaded or loading. Free it with
  `llm unload`. A sleeping model has already released its VRAM.
- It stops if `ctx-size` is missing.
- A model that fits entirely gets no `n-cpu-moe`, and it says so.
- `--no-probe` skips the probe and leaves the split for you.

**Fitting and refitting require at least 3 GiB of available host RAM.**
The probe checks Linux `MemAvailable` before starting, every 300 ms during
loading and generation, and before accepting a result. Exactly 3072 MiB
passes. Free swap does not count. If the reading is lower or unavailable,
the command exits with an error and stops its own probe. No new builder is
written. A multi-model refit stops at the affected model and leaves pins
unchanged. Free RAM or restore access to `/proc/meminfo` before retrying.

This sampled check can miss sudden allocations. It cannot predict the full
load from GGUF sizes. The 3 GiB host reserve is separate from the 2048 MiB
GPU fit target. The printed fit and generated builder identify the result
as awaiting separate spike testing.

**Then it measures speed against the 20 tok/s floor.** On the same loaded
server it sends one 128-token request with thinking off and reads the
generation speed. A model must reach 20 tok/s to be a candidate for the lineup.

- At or above the floor, the speed is printed and written into the builder's
  comment.
- Below it, the builder is still written and a `WARNING` says the model is too
  slow to be a candidate. Delete the `build-*` file to drop it.
- If the request fails or returns no timing, a `WARNING` says the speed was not
  measured. An unmeasured model is never treated as fast.
- `--no-probe` and `--refit` skip the speed measurement.

**Then it reads the RAM the loaded model holds.** After the speed request it
prints the probe server's resident and swapped memory and what the box still has
available, in MiB, and writes the same line into the builder's comment.

- The load uses `server.ini`'s `load-mode`, so the weights are read into RAM as
  the router reads them. Until 2026-12-04 the probe memory-mapped them, and its
  result said nothing about RAM.
- A swapped figure above 0 means the model did not fit in RAM at that moment,
  even when the load succeeded.
- If the server is gone or not ready, the line says the RAM was not measured,
  with the reason.
- `--refit` monitors available host RAM during fitting but skips the resident
  and swapped memory report. `--no-probe` starts no server and skips both.

The floor exists because a dense 27B model (`qwen38`, 2026-11-19) was scaffolded
and spike-tested before anyone saw that it generates at 6.7 tok/s.

`make build` picks the new model up, because the lineup is discovered from the
`build-*` files.

## Build And Tune

A builder's only model-specific part is its config block:

```bash
MODEL_NAME="qwen"
BASE_MODEL="qwen3.6-35b-a3b-mtp-q4_K_M.gguf"   # filename under $GGUF_DIR
LOAD=(
  'n-cpu-moe = 38'           # expert layers kept in system RAM, pinned (see below)
  'spec-type = draft-mtp'    # MTP speculative decoding, only for GGUFs that carry MTP heads
)
```

Keys are llama-server flag names without the dashes. Builders source
`build-common.sh`. Every `make build` checks the base GGUF and any files named
by `mmproj` or `spec-draft-model` in `LOAD`, even when the build stamp is
current. A missing file stops the build and reports the model and path.
Run `./build-gemma --check-files` to check just that model without rebuilding
or loading weights. These checks verify file presence only. Switching
`GGUF_DIR` refreshes preset paths on the next `make build`.
Use `./add-model` for a new model.

**The lineup is whatever `build-*` scripts exist.** `make` discovers them, and
deleting one drops its section from `models/models.ini` on the next
`make build`. Sections follow the sorted filenames, but the order carries no
meaning, because the router sorts `/models` itself.

**The sampler baseline is shared, in `server.ini`'s `[*]` section.** Only
`run-json.py` sends sampler options, so every other suite inherits the preset. A
value that differs between builders makes the leaderboard measure model and
sampler together. That invalidated the 2026-06-14 coding, learning and tutor
tables, which compared `gemma` at `temperature 0.75` / `presence_penalty 0.2`
against `qwen` at `0.2` / `0.0`.

```ini
; server.ini, [*] section (each value carries its reason in the file)
ctx-size = 131072
temp = 0.2
top-p = 0.95
top-k = 40
min-p = 0.05
presence-penalty = 0.0
repeat-penalty = 1.05
```

A builder that defines its own `PARAMS` overrides these in its own section. That
is how a model that needs different decoding gets a separate preset. Keep such a
preset out of head-to-head runs.

**`LOAD` is per model and pinned.** `server.ini` sets `fit = off`, so the split
is what the builder declares, not what llama.cpp's fitter picks from the VRAM
free at load time. Otherwise an open browser would change a benchmark's offload
between runs.

**The splits leave about 2 GB of VRAM free.** Splits fitted at the default 1 GB
margin crashed with CUDA out of memory under normal desktop use. At 131072
context the values are gemma 28, qwen 38 and qwen4 40, each spike-tested with
about 3.0 GB of the card held by other processes. `lite` stays all-GPU by Casey's
choice, so a desktop VRAM spike can crash it. The measurements are in
[`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Pinned split history*.

**`server.ini` reads weights into RAM and uses a 1024-token physical batch.**
`load-mode = none` keeps the CPU expert weights in page cache, and
`ubatch-size = 1024` more than doubled prompt ingest for the models that spill.
`lite` keeps `ubatch-size = 512` in its `LOAD` to stay all-GPU. Numbers:
[`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Pinned split history* and *Preset tuning on build
11022*.

### Re-deriving a split

After a context, batch, cache, build or hardware change, ask the fitter what it
would pin now:

```bash
# Runs in: local terminal, repo root, after make build. Loads each model once on a
# spare port. Writes nothing. Needs the router to hold no model in VRAM.
./add-model --refit gemma qwen
```

- Each model is probed as the router serves it: its section of the built
  `models/models.ini`, with its own `ubatch-size`, `spec-type`, vision
  projector and separate MTP file (`spec-draft-model`) if it has them, at
  `--fit-target 2048`. Its pinned `n-cpu-moe` or `n-gpu-layers` is left out, so
  the fitter chooses.
- It prints the pinned value, the fitter's value and the fit line, and says
  whether they differ. A line ending `31 layers (24 overflowing), 6375 MiB used,
  2061 MiB free` means `n-cpu-moe = 24`.
- It refuses while a builder or `server.ini` is newer than the last
  `make build`, because the preset would then not say what the builder says.
- **It never edits a builder.** The pinned splits are locked (see `AGENTS.md`),
  so a changed value needs Casey's approval and a spike test before it goes into
  `LOAD`.
- The count moves with free VRAM, which is why it is pinned rather than
  re-fitted per run. Close anything holding VRAM first.

A new value then gets the spike test before it is pinned:

```bash
# Runs in: local terminal, repo root, after make build with the new LOAD value.
# Needs the router to hold no model in VRAM. Writes nothing on PASS.
./eval/spike-test.py gemma
```

- A scratch CUDA process holds VRAM until other GPU use is about 3000 MiB
  (`--target-mib`). A scratch router on a spare port then runs five cycles of
  load, text generation with the full prompt stack, and unload (`--cycles`).
  When the router launches the model with `--mmproj`, each cycle also sends
  a 1280×960 image before unloading. Generation speed covers text only.
- The table shows separate load/text and image peaks for vision models.
  Minimum free VRAM uses the higher peak. Sampling every 250 ms can miss
  shorter spikes. Avoid the default hold on `lite`, which can run out of
  VRAM when other use exceeds about 1.7 GB.
- It prints the rows *Pinned split history* records and PASS or FAIL. FAIL
  covers request errors, blank or invalid image replies, a stage without
  GPU samples and out-of-memory lines in the router log. FAIL keeps the log.
- It refuses when other GPU use is already at the target, because the result
  would then measure the desktop rather than the margin.

Until 2026-11-11 this was a hand recipe (a backgrounded `llama-server` and a
`grep` loop). It waited forever on a model that fits, and its flags were typed
in rather than read from the preset.

### Where changes belong

| Change | File |
|---|---|
| Behavior rule for all models | `prompts/` |
| Stable user preference or fact | `memory/user.md` |
| New coding eval task | `eval/coding_tasks.py` |
| New content eval task | `eval/content_tasks.py` |
| New JSON or long-context eval task | `eval/json_tasks.py` |
| New repo-scale agent task | a folder under `eval/agent_fixtures/`, listed in `LONG_TASKS` in `eval/agent_tasks.py` |
| New learning or tutor eval task | `eval/learning_tasks.py` / `eval/tutor_tasks.py` |
| New prompt-stack rule check | `eval/persona_tasks.py` |

Keep prompt text terse, because every prompt token is spent every turn. Prefer
removing bad rules or tuning `PARAMS` over adding instructions. To find which
rules earn their place, run
`./eval/run-persona.py --models gemma qwen qwen4 lite --system-mode baseline`
and compare it with a stacked run. A rule the base model obeys unprompted costs
tokens for nothing. *Prompt Stack Value* below has the current answer.

**After editing `prompts/` or `memory/`, rebuild and run the persona suite.** It
is the only suite that tests the stack rather than the base model:

```bash
make check   # rebuild only the models whose stack changed, then run run-persona.py
make hook    # install a pre-commit hook that does the same on staged prompt edits
```

### Make targets

| Target | What it does | When |
|---|---|---|
| `make build` | Refresh stale or missing model outputs, then join `models/models.ini` | After editing a builder or the prompt stack |
| `make check` | `build`, then the persona suite over every model | Before committing a prompt change |
| `make persona` | The persona suite without rebuilding | Checking the stack without touching files |
| `make deploy` | Copy `models/models.ini` to `~/.config/llama.cpp/` | Shipping a preset change to the service |
| `make serve` | Run a router in the foreground over the repo's own preset | Trying an undeployed change, with `PORT=8081` |
| `make hook` | Install the pre-commit hook that runs `make check` | Once per clone |
| `make clean` | Drop the build stamps | Forcing a full rebuild |

- `make deploy` writes outside the repo and needs a service restart, so both are
  yours to run (see *Serving other apps*).
- `make check`, `make persona` and the pre-commit hook send verification
  results to `.scratch/persona/` by default. An empty or whitespace-only
  `OUT_ROOT` also uses scratch. To choose another directory, run
  `make check OUT_ROOT="path with spaces"`. For an intentional leaderboard
  run, use `make persona OUT_ROOT=eval/runs`. Direct runner defaults are unchanged.
- Editing a model builder rebuilds only that model. Adding, deleting, renaming
  or changing a file in the assembled prompt stack rebuilds all models, even
  when the file has an old timestamp. Example templates stay out of the stack.
- Each model rebuilds once when upgrading from empty stamps. Later builds
  regenerate a model if its `system.txt`, `prompt.txt` or `preset.ini` is missing.
  Use `make clean` followed by `make build` to replace manually edited outputs.

## llama-server

llama.cpp's `llama-server` runs in router mode: one process on port 8080 that
starts a child server per model on demand and routes each request by its `model`
field. Day to day it runs as the `llama-server` user service over
`~/.config/llama.cpp/models.ini` (see *Serving other apps*). `make serve` runs a
router in the foreground over the repo's own `models/models.ini`.

The installed build is 12992 (commit `a274a3948`, since 2026-12-04), the first
with Qwen4 support. The leaderboard's `standard` and agent rows (2026-12-12) were
measured on it. Build 12605 (`40b7a546d`) is the rollback target, and it cannot
load `qwen4`. llama.cpp is built
from source because the AUR `llama.cpp-cuda` package was reported stale. Earlier
builds and the 2026-09 compiler fixes are in [`TESTING-HISTORY.md`](TESTING-HISTORY.md),
*llama.cpp build history*.

First install (updates go through `scripts/llama-update`, below):

```bash
# Runs in: local terminal, as your user (no sudo). Safe to re-run.
SRC="$HOME/src/llama.cpp"
[ -d "$SRC/.git" ] || git clone https://github.com/ggml-org/llama.cpp "$SRC"
cmake --fresh -S "$SRC" -B "$SRC/build" -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=86 \
  -DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release \
  && cmake --build "$SRC/build" -j 20 --target llama-server \
  && ln -sfn "$SRC/build/bin/llama-server" "$HOME/.local/bin/llama-server" \
  && llama-server --version
```

`-DCMAKE_CUDA_ARCHITECTURES=86` is the RTX 3080. Change it for another card.

### Updating llama.cpp

`scripts/llama-update` builds the new version **beside** the live one and
changes nothing the service uses until you swap. It never restarts the service.
It prints the command for you to run when no app or benchmark is mid-request.
Building beside matters because the router starts every model process from
`~/src/llama.cpp/build/bin/llama-server`, so an in-place rebuild would run new
model processes under the old router.

```bash
# Runs in: local terminal, repo root. Writes only inside ~/src/llama.cpp.
./scripts/llama-update status     # installed build, waiting commits, CUDA and server changes
./scripts/llama-update build      # pull --ff-only, build into build-next; the live build is untouched
```

`build` refuses uncommitted changes or a diverged history, records a
`known-good-b<build>` branch at the commit you leave, and configures with
`--fresh`. Since 2026-11-05 it also builds `llama-perplexity`, so `verify-build`
can compare the two builds' output, and a build missing either binary is not
swappable. Older build folders cannot gain it,
because a build folder cannot be moved. A failed build leaves `build` untouched
and `build-next` unswappable.

Check the new build against this repo's preset before it goes live:

```bash
# Runs in: local terminal, repo root. Needs the service idle or stopped (it
# refuses while a model is loaded). Starts and stops everything it uses.
./scripts/verify-build            # checks ~/src/llama.cpp/build-next against the live build
```

- It loads each model at its pinned split with both builds and fails if the new
  one needs more than 100 MiB of extra VRAM.
- It runs the smoke profile on a scratch router on 8081 (results go to a temp
  folder, never `eval/runs/`) and fails on any new GPU fault.
- It ends with `PASS` or `FAIL`, and exits non-zero on failure.
- An `INFO` row per model reports the KL divergence of the new build's
  next-token probabilities from the live build's, on the wikitext-2 test set (20
  chunks of 512 tokens, at the pinned split and cache types). `INFO` rows never
  change the verdict. The same binary on both sides gives a mean KLD of 0 and
  100 % same top token, so any non-zero value is a real numerical change.
- The row says `skipped` when either build lacks `llama-perplexity` (built before
  2026-11-05) or the corpus is missing. `--skip-kl` turns the report off.
- The reference logits are 2.5 to 2.7 GB per model. They go to `.scratch/kld/`
  (gitignored), not `/tmp`, which is RAM on this box, and each is deleted when
  its model is done.

Fetch the corpus once:

```bash
# Runs in: local terminal. Writes only ~/models/eval-data. Safe to re-run.
mkdir -p ~/models/eval-data && cd ~/models/eval-data && sh ~/src/llama.cpp/scripts/get-wikitext-2.sh
```

On a `PASS`, swap and restart straight away, because between the two a model
load runs the new binary under the old router:

```bash
# Runs in: local terminal, repo root. The printed restart is yours to run.
./scripts/llama-update swap       # build -> build-prev, build-next -> build
systemctl --user restart llama-server && ./scripts/llm status --wait 60   # must list every model
```

To undo a bad update:

```bash
# Runs in: local terminal, repo root.
./scripts/llama-update rollback   # build <-> build-prev, then restart as above
```

`LLAMA_SRC` points it at another checkout and `CUDA_ARCH` at another card. A new
build is a new benchmark baseline, so the leaderboard stays on its build until a
new `standard` pass is promoted.

### Shared server settings

`server.ini` holds what every model shares, replacing the old Ollama systemd
override:

| Was (Ollama) | Now (llama-server) | Where |
|---|---|---|
| `OLLAMA_NUM_PARALLEL=1` | `parallel = 1` (the server default is 4 slots) | `server.ini` |
| `OLLAMA_FLASH_ATTENTION=1` | `flash-attn = on` | `server.ini` |
| `OLLAMA_KV_CACHE_TYPE=q4_0` | `cache-type-k = q4_0`, `cache-type-v = q4_0` | `server.ini` |
| `OLLAMA_MAX_LOADED_MODELS=1` | `--models-max 1` | service unit, `make serve` |
| `OLLAMA_KEEP_ALIVE=10m` | `sleep-idle-seconds = 600`: an idle model sleeps and frees its VRAM, and the next request wakes it | `server.ini` |
| automatic GPU/CPU split | `fit = off` plus each builder's `LOAD` | `server.ini`, `build-*` |
| (no equivalent) | `cache-ram = 0`: the server's host-RAM prompt cache is off, because its 8192 MiB default grew `qwen` toward the 2026-11-04 out-of-memory kill ([`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Host RAM held by the prompt cache*) | `server.ini` |
| (no equivalent) | `reasoning-preserve = true`: the build default, pinned so a build update cannot change how `qwen` sees earlier turns' reasoning | `server.ini` |

- **`--models-max 1` keeps benchmarks clean.** Two resident models would share
  the 10 GB, so throughput would depend on which other model was loaded. With
  one, each model gets the whole card. `run-learn.py` and `run-tutor.py`
  generate every response first and then loop by judge, so each model loads once
  per phase.
- **The eval runners go through `eval/_gateway.py`,** which reads `LLM_URL`
  (default `http://localhost:8080`), sends `prompt.txt` as the system message,
  and turns prompt caching off. The llama-server docs warn that cached prefixes
  break bit-identical results, and reproducibility is already the weak spot (see
  [`TESTING.md`](TESTING.md)).
- **Interactive Qwen4 agent turns** start uncached. After a tool returns,
  `scripts/agent` requests reuse of the matching prompt prefix to speed up
  long searches. The full conversation still counts toward the context
  limit. This works with `cache-ram = 0` and leaves the ten-minute turn
  limit unchanged. Cached replies can vary from an uncached replay.
- **Restarting the router invalidates a run in flight.** `run-learn.py`,
  `run-persona.py` and `run-tutor.py` abort on a streak of connection failures
  rather than scoring them as model failures, but the run is still lost. Let a
  `standard` pass finish first.
- **A running router does not reload its preset.** Restart the service after
  `make deploy`, or restart `make serve` after `make build`.

Common commands:

```bash
make build && make deploy && systemctl --user restart llama-server && ./scripts/llm status --wait 60   # ship a preset change
make serve PORT=8081                                   # try an undeployed change beside the service
curl -s localhost:8080/models | jq '.data[] | {id, status: .status.value}'
curl -s -X POST localhost:8080/models/load   -H 'Content-Type: application/json' -d '{"model":"gemma"}'
curl -s -X POST localhost:8080/models/unload -H 'Content-Type: application/json' -d '{"model":"gemma"}'
nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv
```

## Serving other apps

The router is a machine-level service. Jobhunt, SEO-LLM, the Hub,
Friends-Hermes, this repo's evals and editors are all clients of `http://localhost:8080`:

- SEO-LLM calls `qwen` by default, with `gemma` as an option for its verify
  and rewrite steps. Jobhunt's config sends every task to `lite` (read
  2026-12-04). Auto-Agent is retired and its Debian VM has been removed.
  Its former model `qwen4` remains a contract name since 2026-12-07.
- Server Hub (`~/Apps/Server`, `63f5427`) lists `qwen4`, `studio`, `qwen`,
  `gemma` and `lite` when all four router models are available. Chat defaults
  to `qwen4`. Studio shares Qwen4's load state and context and appears only
  when Qwen4 is listed. For direct router calls use `qwen4`. The Hub supplies
  Studio's instructions.
- For web research, choose a general assistant in a chat without photos.
  The Hub requests `scripts/agent --json --reply-version 3` and displays
  available sources and assessments. The CLI defaults to v1 in JSON mode.
  Studio turns and general chats with a retained photo bypass agent tools,
  including on text follow-ups. Saved `rana` chats reopen as Studio.
- Friends-Hermes runs in a QEMU guest, which reaches the host's localhost at
  `10.0.2.2:8080`, so the router stays bound to `127.0.0.1`. It called
  `freedom`, removed on 2026-11-20, and needs another model name. It is also
  blocked by the `Host` check in the next point.
- The unit passes `--cors-origins localhost`. Since llama.cpp 1.0 (build
  12439) that allows only same-origin requests, such as the built-in web UI.
  Any request carrying another `Origin`, including a page on a different
  localhost port and a plain-text POST from another site, gets a 403 before any
  generation runs (checked 2026-11-16). The host apps send no `Origin` header,
  so they are unaffected.
- The same flag rejects any request whose `Host` header is not localhost. A
  QEMU guest calling `10.0.2.2:8080` sends `Host: 10.0.2.2:8080` and gets that
  403, on build 12439 and on 12605 (measured 2026-11-21 on a spare port). The
  2026-11-16 check covered `Origin` only and missed this. A guest reaches the
  router through an SSH reverse tunnel instead. Adding
  `http://10.0.2.2:8080` to `--cors-origins` also lets the guest in and keeps
  every other block, but Casey chose the tunnel on 2026-11-21.

| Piece | Location |
|---|---|
| Binary | `~/.local/bin/llama-server` (built from `~/src/llama.cpp`) |
| Models | `~/models/gguf/` |
| Server config | `~/.config/llama.cpp/models.ini`, written by `make deploy` |
| Service | `~/.config/systemd/user/llama-server.service`, copied from `systemd/llama-server.service` |

This repo is the tracked source of the config. A half-finished edit never
reaches the apps until `make deploy`. The service runs as you, needs no sudo,
and starts at login.

Install once:

```bash
# Runs in: local terminal, as your user. Safe to re-run.
cd ~/Apps/Local-LLM && make deploy
mkdir -p ~/.config/systemd/user
cp ~/Apps/Local-LLM/systemd/llama-server.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now llama-server
./scripts/llm status --wait 60
```

The last line must list every model. It polls for up to 60 seconds because
`systemctl` returns, and `is-active` reports `active`, before the router
listens. A request sent straight after a restart got `Connection refused` on
2026-10-09 and an empty model list on 2026-11-09. If the router never answers,
it exits 1 and names the `journalctl` command to read. Every restart in this
README ends with the same check.

Both files are copies, so after changing the tracked unit, copy it again and run
`systemctl --user daemon-reload`.

| Task | Command |
|---|---|
| Status and logs | `systemctl --user status llama-server`, `journalctl --user -u llama-server -f` |
| Ship a preset change | `make build && make deploy && systemctl --user restart llama-server && ./scripts/llm status --wait 60` |
| Try a change beside the service | `make serve PORT=8081`, and `LLM_URL=http://localhost:8081` for the eval runners |
| Free the GPU now | `systemctl --user stop llama-server` (idle models also sleep after 10 minutes) |
| Plain `make serve` on 8080 | Stop the service first. The second router exits with `couldn't bind HTTP server socket`. |

### Terminal helper: `llm`

`scripts/llm` gives Ollama-style commands for the router. It is standalone
Python, so the installed copy works without this repo:

```bash
# Runs in: local terminal, as your user. Safe to re-run.
install -m 755 ~/Apps/Local-LLM/scripts/llm ~/.local/bin/llm
llm status
```

| Ollama | `llm` | What it does |
|---|---|---|
| `ollama ps`, `ollama list` | `llm status` | Router up or down, each model's state (`loaded`, `sleeping`, `unloaded`), VRAM held by llama-server. |
| (preload) | `llm load MODEL` | Loads and waits until ready. Reports `already loaded` or `sleeping` instead of reloading. |
| `ollama stop MODEL` | `llm unload [MODEL]` | Unloads one model, or every resident one, and waits for the router to confirm. |
| `ollama run MODEL "..."`, `ollama run MODEL` | `llm chat MODEL "..."`, `llm chat MODEL` | One request, streamed. See below. |
| `journalctl -u ollama -f` | `llm logs` | Router log, last 50 lines then follow, without the per-load argument dump. `llm logs --all` shows every line. Extra arguments go to journalctl, for example `llm logs -n 20 --no-pager`. |

`llm chat` details:

- Thinking is off unless `--think`, which prints the reasoning on stderr, so
  `> file` keeps only the answer.
- `--verbose` adds token counts and speed on stderr.
- `--system-file PATH` sends a system message (for example
  `models/qwen/prompt.txt`). Unlike `ollama run`, `llm chat` sends none
  otherwise, so the reply comes from the bare model.
- `--image FILE` sends a PNG or JPEG with the prompt, and can be repeated. The
  model must be served with a vision projector. A text-only model answers HTTP
  500. Every model has one, on the CPU (`qwen4` since 2026-12-07, the others
  since 2026-12-12), and a 1280x960 image takes about 9 to 14 s. A session does
  not take images.
- A piped stdin becomes the prompt. With no prompt on a terminal it starts a
  session: Ctrl-C stops the current answer and keeps what arrived, and Ctrl-C or
  Ctrl-D at the `>>>` prompt ends it.
- An unknown model lists the available names.

`LLM_URL` points `llm` at another router, such as a test one on port 8081.

### Terminal agent: `agent`

`scripts/agent` is a chat in the terminal with a model that can list, read and
write files in one folder, search the web and open a web page. It is the first
part of a local agent in the manner of the Hermes bot. It has no shell.

```bash
# Runs in: local terminal, as your user, from the repo root. Safe to re-run.
mkdir -p ~/agent-work
./scripts/agent --workspace ~/agent-work
```

- **`--workspace` is required and must exist.** It is the one folder the tools
  can touch. Your home folder, and any folder that holds it, is refused.
- **Private storage.** The agent refuses `~/.local/share/local-llm-agent/`,
  its parents, its subfolders and aliases to them as workspace roots.
- **Reports are read-only to file tools.** You can list and read files in
  `~/agent-work/research/reports/`. The agent refuses writes there even
  through aliases or when you select a subfolder as the workspace. Other
  workspaces can use the same relative folder name. These checks do not
  create folders or change host permissions.
- **`--model NAME`** picks a router model, `qwen4` by default. `NAME:think`
  turns thinking on. `qwen4` is also the model the agent is tested with, by
  Casey's decision of 2026-12-25.
- **Three tools:** `list_files`, `read_file` (text files up to 32 KiB) and
  `write_file` (the whole file at once). Paths are relative to the workspace.
- **Tool permissions.** The agent checks calls against the same tool list
  it offers the model. `--no-web` disables both search and page reading,
  even if the model requests them directly.
- **Web-only research.** Add `--web-only` in terminal or JSON mode to
  disable listing, reading and writing workspace files. It cannot be
  combined with `--no-web`. Startup still checks the required workspace
  and sandbox. Unavailable web tools never restore file permissions.
  The caller must set the flag. Instructions in chat do not change access.
  A successful web-only answer needs an inline link beside prose to a
  page opened in this turn. Configure `AGENT_CONTACT` for page reading.
  Search snippets, earlier pages, standalone source labels and lists cannot meet
  this requirement. Missing evidence returns `gen-fail` without saving
  the answer. V3 can still return a source recap. A link alone does not
  establish that the page supports every claim.
- **Each tool runs a fixed program in the bubblewrap sandbox** the agent suite
  uses, with the workspace as the only writable path and no network. The model
  never writes the command. A path that leaves the workspace, by `..`, by an
  absolute path or through a symlink, gets an error and touches nothing.
  Reads and writes require regular files with a single hard link. Links
  that resolve inside the workspace still respect report protection.
- **A fourth tool, `web_search`,** is offered when the SearXNG service below
  answers at start. It returns up to 8 results, each with a title, a link and
  a snippet cut at 300 characters. The first line on stderr says whether web
  search is on. `--no-web` keeps it off. With the service down, or the machine
  offline, the chat and the file tools work as before.
- **The search runs in the agent's own process, not the sandbox,** and asks
  only `http://127.0.0.1:8888`, or `SEARXNG_URL` when set. SearXNG then asks
  the search engines, so the query leaves the machine. Results are text from
  strangers. The prompt tells the model to treat them as data, and with no
  shell the worst a result can do is get a file in the workspace changed, or
  text from the workspace put into a later query.
- **Search pauses for the rest of a turn** if there are no usable links
  and an engine reports a CAPTCHA or rate limit. The blocked search and
  later attempts report `unavailable`. Later attempts send no request.
  The agent tells the model whether it can still open supplied or known
  public links. Refused pages remain blocked. A new turn can search
  again. Usable results from other engines prevent the pause.
- **A fifth tool, `read_page`,** opens one public web page and returns up to
  12,000 characters of its text. It is offered with `web_search` once
  `AGENT_CONTACT` holds a contact address, which each site sees in the
  `User-Agent` as `Local-LLM-agent/1 (+ADDRESS)`. Set it in your shell
  profile, not in this repo. Without it the start line says page reading is
  off, and search still works.
- **What `read_page` will not open:** anything but `http` and `https`, any
  address on this machine or a private network (the router on 8080, the Hub,
  the home network), a page the site's robots.txt disallows, anything that is
  not text or HTML, and a page over 2 MiB. The host is resolved and checked
  before anything is connected to, so a refused address gets no connection at
  all. A name with even one private address among its answers is refused. The
  connected socket is checked again, and so is every redirect, in
  `scripts/_web.py`.
- **Requests to one host are at least 1 second apart,** the robots.txt request
  included. A longer `Crawl-delay` in the site's robots.txt replaces the
  second. A wait of more than 30 seconds is refused with the reason and never
  slept, so one site cannot use up a turn.
- **A 429, 500, 502, 503 or 504 reply is retried twice,** after 2 and then 4
  seconds. A `Retry-After` in seconds replaces that wait, and one over 30
  seconds ends the retries. After the last retry the model is told the status.
- **A page that gave text is kept for an hour** in
  `~/.cache/local-llm-agent/pages` and reused, across chats and workspaces. A
  second read asks the site for nothing, and the model is told it is a saved
  copy and how old. `AGENT_CACHE_DIR` moves the folder, and `XDG_CACHE_HOME`
  is honored. Errors and robots.txt are not kept. Each new page stored deletes
  the copies past the hour. Delete the folder to start fresh.
- **The folder is outside the workspace** and private to your user, so the
  model's file tools cannot read or change it.
- **The spacing is kept in memory** for one run of the command. One turn can
  make at most 25 tool calls.
- **At the prompt:** `/new` starts the conversation over, and `/quit` or Ctrl-D
  leaves. Nothing is kept between runs.
- **Tool calls are shown on stderr**, one line each, without the text of a file
  that was read, the results of a search or the text of a page. The answer goes
  to stdout.
- **Web sources appear below the answer.** `Pages opened` lists pages
  that returned text, including saved copies. `Search results (not opened)`
  lists the other search hits. Cited URLs take priority. Each list shows up
  to 10 URLs. The combined footer fits in 4 KiB and says when it omits links.
- **Inline warnings.** When the agent tries a web lookup, a link in the
  answer can carry `(search result, page not opened)` or `(link not checked)`.
  The latter means no successful tool result identified that URL this turn.
  Links from earlier turns can receive this warning. Cached pages and
  redirects to an opened page count as read. The labels describe access
  only. They do not verify claims. With no web lookup, links are unmarked.
- **Quotation checks.** In research answers, a single-line passage in
  straight or curly double quotes followed immediately by a link is
  checked against text retrieved from that page during this turn. Spaces
  and line breaks in the source can differ. Case, punctuation and figures
  must match. Plain URLs, angle links and Markdown links are supported.
  - `(quote not found in retrieved text)` means the excerpt was absent
    from the text available to the model. The full page may contain more.
  - `(quote not checked)` means no text was available for that citation
    or the link led to more than one destination.
  - Uncited passages, multiline quotes and code examples are outside
    this check. A matching quotation can still be taken out of context.
- **Confirmation labels.** After a web lookup, the agent changes a
  line like `Confirmed: 73 herons` to `Unverified: 73 herons`. This
  includes bold labels and list items, even if the lookup returned
  no results. The label means the agent has yet to verify the claim.
  This check leaves ordinary prose, code examples and answers without
  a lookup unchanged.
- **Local evidence assessment.** When a research answer cites pages
  the agent read, it can make one extra call to the same local model.
  It compares up to four claim and page pairs, with a timeout of up to
  30 seconds inside the turn budget. It uses the retrieved text without
  another web request. The model gets no tools or chat history for this
  check. Remote routers and `--no-web` skip it. Results stay internal,
  and a failed assessment leaves the answer available.
- **Publisher registry.** The repo's [publishers.json](publishers.json)
  lists NFL, NBA, NCAA, Kraken, The Odds API, AP and The Guardian.
  See the [reviewed scopes](PLAN.md#claim-confirmation-policy) for limits.
  This file does not enable API calls. For a reviewed publisher, add one object
  with exactly these fields. The agent reads it on the next turn with
  cited pages. A match alone cannot confirm a claim.
  - `publisher_id` is unique. Use the same `editorial_group` for
    publishers under common editorial control.
  - `hosts` lists one or more exact ASCII DNS names, each listed once.
    Omit schemes, ports, paths and wildcards. Include aliases explicitly.
    Matching ignores case and uses the final HTTPS destination on port 443.
  - `primary_scopes` lists distinct approved subject IDs. Use `[]` for
    publishers without primary authority. Write IDs in lowercase letters
    and digits, with optional hyphens or underscores between words.
  - Missing or invalid files disable lookup for that turn. Check stderr
    for a warning. Chat and citations continue to work.
- **Repeated web results** can use a short reference to earlier text in
  the same turn. Changed results still appear in full within the normal
  tool limits. The agent keeps the original sources for citation checks.
- **Score comparisons.** For finals from different years, a research
  answer can include a calculated margin note before the sources. The
  agent looks for lines like `NFL final 2024: 25-22 https://example.org/game`.
  It also recognizes the dated form seen for Super Bowls XLIX through LX,
  such as `NFL Super Bowl LVIII, Feb 11, 2024: Chiefs 25-22 (OT) https://example.org/game`.
  It needs at least two years in one supported league, with year and score
  close together in each cited page. The note lists point differences and
  ties for closest among matching rows only. It cannot verify game identity
  or correct unrelated claims in the prose.
- **Research stops to leave time for an answer.** After a web tool runs,
  the agent asks for a final answer with no tools on the last step or
  with 150 seconds left. It aims to keep 120 seconds for that answer.
  A slow tool already running can reduce that time. The final request
  adds `eval/prompts/agent-finish.md` to the agent instructions.
- **Qwen4 research answers.** The forced final step allows up to 4,096
  output tokens when the estimated remaining context fits. Otherwise it
  keeps 2,048 or stops for context if even that cannot fit. Earlier calls
  keep the normal limit. If the router explicitly reports a length stop
  on a Qwen4 research answer, the agent returns `gen-fail` and omits
  the cut-off answer. JSON v3 can still return a source recap.
- **A turn that does not finish is not kept.** After a timeout, 25 steps with no
  answer, or a full context, the conversation stays as it was before that
  message. Files written during the turn stay. A full context needs `/new`.
- **It sends its own short system prompt**, `eval/prompts/agent-chat.md`, not
  the persona stack in `prompt.txt`.
- **It needs this repo.** Unlike `llm`, it calls the router through
  `eval/_gateway.py` and reuses the loop in `eval/run-agent.py`, so it is run
  from the checkout and not installed. `LLM_URL` points it at another router.
- **It uses the live router by default**, so a chat loads its model there and
  evicts whichever model another app had loaded.

#### Running the agent from another program

`--json` runs one turn and exits, for a program such as the Hub that keeps the
conversation itself. Nothing in this repo is imported: the caller starts the
command, writes one request to stdin and by default reads one line from stdout.

```bash
echo '{"messages": [{"role": "user", "content": "List the files here."}]}' \
  | ./scripts/agent --json --workspace ~/agent-work
```

- **Request:** one JSON object with one key, `messages`. Each message has
  `role` (`user` or `assistant`) and `content` (text) and nothing else. The
  last message is the new question and must be from the user. Earlier turns
  are text only: tool calls and what they returned are not carried between
  turns. A request over 1,048,576 characters is refused.
- **Reply when answered:** `{"version": 1, "ok": true, "answer": "...",
  "tools": [...], "web": true, "pages": false}`. `web` and `pages` say which
  web tools were on offer for this turn. The same plain-text source lists
  as in the terminal appear inside `answer` when available.
- **Reply when not answered:** `{"version": 1, "ok": false, "error": KIND,
  "message": "...", "tools": [...]}`. KIND is `bad-request`, `setup` (the
  workspace, the sandbox, the router or the model load), or the way the turn
  stopped: `step-cap`, `wall-clock`, `context`, `gen-timeout`, `gen-fail`.
- **`tools`** lists each tool call of the turn in order, as `{"name":
  "read_page", "target": "https://...", "result": "259 characters"}`. It is
  a short activity summary. Treat v1 activity and terminal diagnostics as
  sensitive. A successful read starting with `error:`, `wrote ` or
  `No results` can include the first line of the file in the v1 summary.
- **Without `--progress`, stdout is exactly one ASCII JSON line.** The
  exit code is 0 when `ok` is true and 1 otherwise. stderr carries the same lines
  as the activity summaries and may include sensitive targets.
- **Two cases produce no final reply.** A wrong flag prints the usage on
  stderr and exits with 2. A fault in the command itself prints a traceback on
  stderr and exits with 1. A caller should treat empty stdout as a broken run.
- **`version` changes when the shape of the reply does.** A caller should
  refuse a version it does not know.
- `--model`, `--no-web`, `LLM_URL`, `SEARXNG_URL`, `AGENT_CONTACT` and
  `AGENT_CACHE_DIR` work as they do in the terminal chat. The JSON agent
  budgets up to 600 seconds for the turn and 840 seconds including setup.
  After 240 seconds of setup, each additional second reduces turn time.
  Allow 900 seconds in the caller and enforce that limit there. A tool
  already running can outlast the agent's budget.

#### Live tool progress in JSON v3

Add `--progress` to `--json --reply-version 3` to receive newline-delimited
JSON on stdout. Other flag combinations with `--progress` exit with code 2.
Each attempted tool emits two flushed lines around execution.

```json
{"event":"tool_start","index":1,"name":"web_search"}
{"event":"tool_end","index":1,"name":"web_search","ok":true,"reason":null}
```

Indices start at 1 each turn. Names are offered tool names or `unknown`.
On failure the end event has `ok: false` and a fixed code from the tool
failure table below. An ordinary empty search succeeds. These events omit
targets, queries, arguments, tool output and model text. Keep them transient.
Stderr and the final reply can still contain sensitive data.

Drain stdout as it arrives and split complete lines, including across pipe
reads. The last line is the ordinary v3 reply without an `event` key.
A turn without tools emits only that reply. Validate the final version,
exit code and outcome independently of tool status. A crash or timeout
can leave unmatched events. Treat missing final JSON as an interrupted
turn. Keep the caller deadline and apply the reply size limit separately
from progress lines. Server currently uses single-reply mode.

#### Structured sources in JSON replies

Use `--json --reply-version 2` to get the current turn's observed sources
separately from the model's prose. The default and `--reply-version 1`
keep the original byte format. An explicit version requires `--json`.
Unknown versions are usage errors. All versions keep the same `answer`,
including its footer.

Every version 2 or 3 reply includes a `sources` object like this one.

```json
{
  "opened": [
    {
      "url": "https://example.org/report",
      "title": "Bridge report",
      "published_at": "2026-01-01T09:00:00Z",
      "retrieved_at": "2026-01-01T10:00:00Z",
      "cache_age_seconds": null
    }
  ],
  "search_only": [{"url": "https://example.org/other"}]
}
```

- Both arrays can be empty. On success they follow the footer's exact
  URLs and order, up to ten per group. The combined footer has a 4096-byte
  UTF-8 limit. The JSON metadata is outside that budget.
- Opened pages use the first observed final URL and that read's metadata.
  Titles are normalized plain text capped at 256 characters. Missing titles
  and unavailable timestamps are `null`. Timestamps use UTC with a trailing
  `Z`. A fresh download has `null` cache age. A cached read has a numeric
  age in seconds, possibly zero, and retains the original retrieval time.
- On `ok: false`, request and setup errors have empty arrays. A stopped
  turn can include completed observations under the same limits in first-seen
  order. Failed replies omit `answer`.
- Every v2 or v3 reply includes booleans `web` (search offered) and `pages`
  (page reading offered). Both are false for `bad-request` and `setup`
  because no tools were offered. These errors tell you nothing about
  search service health. Later stops retain the original settings even
  if the model made no calls. Failed v1 replies omit both flags.
- Treat titles and links as untrusted. Listing a page records access only.
  Neither array conveys claim verification.

#### Partial research in JSON v3

Use `--json --reply-version 3` for the v2 sources, claims and tool reasons
plus `partial_answer`, a nullable plain-text string. Server requests v3.
On failure the agent still returns `ok: false`, exits with 1 and omits
`answer`. If sources are available the recap can look like this.

```text
Incomplete research. Sources only.

Pages opened
Bridge report — https://example.org/report

Search results (not opened)
https://example.org/other
```

Empty groups disappear. A missing title leaves just the URL. Titles are
single-line untrusted text. The recap uses the selected source order
without another model call or fetch. It is null on success, without usable
sources or if it would push the reply over 2 MiB including the newline.
Treat it as transient display text. Keep failed turns out of chat history,
render without HTML interpretation and use structured fields for status.

When the final research step rejects a model reply, the terminal and v3
`message` distinguish a structured tool request, an empty answer and raw
tool markup. The rejected content stays private. The JSON error remains
`gen-fail`, which also covers router failures. Versions 1 and 2 retain
their original generic router message for these rejections. Treat the
message as display text. Use the structured fields for program logic.

#### Research claims in JSON v2

`scripts/agent --json --reply-version 2` can return a top-level `claims`
array. Each item describes one finding in the answer. For example, a
page may support a statement without establishing that it is the latest.

```json
{
  "text": "The bridge reopened.",
  "citations": [0],
  "outcome": "unverified",
  "basis": null,
  "decisive": [],
  "supporting": [0],
  "contradicting": [],
  "timeframe": "latest",
  "freshness": [
    {"source": 0, "state": "undated", "age_seconds": null, "eligible": false}
  ]
}
```

- All indexes point into this reply's `sources.opened`, starting at zero.
  `citations` follows citation order. `supporting` can include stale reads.
  `decisive` identifies the reads behind the result. Never infer a verdict
  from the answer or from the number of links.
- `confirmed` requires a `primary` basis with one deciding read or an
  `independent` basis with two. `conflicting` lists comparable opposition
  in `contradicting` and `decisive`. `unverified` has no deciding reads.
  Both use a null basis. These are automated assessments and can be wrong.
- `timeframe` is `current`, `today`, `historical`, `rolling`, `latest` or
  `unknown`. Each citation gets one timing row. States are `fresh`, `stale`,
  `undated`, `unreliable` or `unknown`. Age is elapsed seconds at answer time
  or null. `eligible` concerns timing only. A historical observation can be
  stale today and still match the requested day.
- “Latest”, “newest” and “most recent” all select `latest` when used alone.
  A fresh page can describe an older result. Without evidence of ordering,
  even a fresh citation has `eligible: false` for these requests.
- For a rolling window, use “past 4 minutes” or “last 4 minutes”.
  Both accept positive whole numbers of minutes, hours or days. Evidence
  exactly at the cutoff qualifies if it also meets the source's freshness
  rules. A longer request cannot extend those limits.
- Treat text as untrusted plain text. Render only claims the agent returns.
  Missing findings carry no verdict. The agent can withhold a claim when
  evidence is ambiguous, omitted or inconsistent with a visible label.
- The agent returns at most four complete entries in answer order, with
  at most 512 characters per text and 16 KiB for the ASCII JSON array.
  Failed turns and turns without displayable claims return `[]`. If even
  the empty field would exceed the Hub's 2 MiB reply limit including the
  newline, the agent omits it. Older v2 producers can also omit it.
  Treat absence as unavailable. V1 and the answer footer stay unchanged.

#### Tool failure reasons in JSON v2

With `--json --reply-version 2`, check each tool's optional `reason`
independently of the turn's `ok`. A failed tool can precede a successful
answer. A stopped turn still includes the calls that finished.

```json
{"name":"read_page","target":"https://example.org/report","result":"error: robots","reason":"robots"}
```

| Reason | Meaning |
|---|---|
| `unavailable` | Unknown tool, disabled tool or search blocked for this turn |
| `invalid-arguments` | Malformed call, empty query or invalid file arguments |
| `outside-workspace` | Absolute path, traversal or link escaping the workspace |
| `reserved` | Write would affect the protected reports tree |
| `workspace-changed` | Workspace or write target changed or failed revalidation |
| `invalid-url` | Rejected address or redirect limit exceeded |
| `private-address` | Address failed the public network check |
| `robots` | Site policy blocked access, rules were unavailable or required delay was too long |
| `http-status` | Search or page service returned an HTTP error |
| `timeout` | Tool timed out |
| `network` | Other transport failure |
| `invalid-response` | Search response was malformed |
| `not-text` | Binary file or unsupported page type |
| `too-large` | File, page or search response exceeded the limit |
| `empty-page` | No readable page text |
| `tool-failed` | Other tool failure, including a missing file |

Failed v2 activity uses `error: <reason>` for the result in JSON and
stderr. Successful calls omit `reason`, including searches with zero
results. File reads and directory listings report character counts.
Targets still contain user paths, queries or URLs. Keep them private.

### Web search service (SearXNG)

The agent's web search goes through a [SearXNG](https://docs.searxng.org/)
container on this machine. SearXNG asks several search engines and merges
their results, with no account and no key. It was set up on 2026-12-25, as
SearXNG 2026.12.25, and `scripts/agent` calls it for its `web_search` tool.

```bash
# Runs in: local terminal, as your user, from the repo root. Safe to re-run.
CFG="$HOME/.config/searxng"
mkdir -p "$CFG"
install -m 644 searxng/settings.yml "$CFG/settings.yml"
FOUND=$(docker ps -a --filter name='^searxng$' --format '{{.Names}}')
if [ "$FOUND" = searxng ]; then
  echo "skip: the searxng container already exists"
else
  docker run -d --name searxng --restart unless-stopped \
    -p 127.0.0.1:8888:8080 -v "$CFG:/etc/searxng" \
    -e SEARXNG_SECRET="$(openssl rand -hex 32)" \
    docker.io/searxng/searxng:latest
fi
```

- **It listens on `127.0.0.1:8888` only**, so nothing else on the network can
  use it. The container restarts with Docker after a reboot.
- **`searxng/settings.yml` is the tracked config.** It turns on JSON output,
  which is off by default, and turns off the rate limiter, which refuses
  scripts. After editing it, run the block again and then
  `docker restart searxng`.
- **The secret key is made at first start** and passed in the environment. It
  only signs the service's own cookies, and a new container gets a new one.

- **Check it** with
  `curl -sS 'http://127.0.0.1:8888/search?q=test&format=json' | head -c 300`.
  JSON means it works. HTTP 403 means the settings file was not read.
- **Wikipedia, Wikidata and OpenStreetMap are off** in this setup. SearXNG
  2026.12.25 will not load them without a contact address
  (`SEARXNG_CONTACT_URL`), which they send to those sites. Google and
  DuckDuckGo answered the first search without one. To turn them on, remove
  the container and start it again with `-e SEARXNG_CONTACT_URL=...` added.
  Keep the address out of this repo.

What survives what:

| Thing | Where it lives | Survives a container rebuild | Source |
|---|---|---|---|
| Settings | `~/.config/searxng/settings.yml` | Yes | `searxng/settings.yml` in this repo |
| The container and its secret key | Docker | No. The block above makes a new one | The block above |
| The image | Docker | Yes, until removed | `docker.io/searxng/searxng:latest` |

### Contract for apps

Other repos depend on these, so changing one is a coordinated change across
repos:

- Endpoint `POST http://localhost:8080/v1/chat/completions` (OpenAI format). Any
  non-empty API key is accepted.
- `model` is one of `gemma`, `qwen`, `qwen4` or `lite`. All four
  read images sent as OpenAI `image_url` parts.
- The app sends its own system message. A request without one gets the bare base
  model.
- Context is fixed at 131072 tokens by the preset (65536 until 2026-10-30), with
  no per-request size. A longer prompt returns HTTP 400
  `exceed_context_size_error` instead of being truncated.
- Structured output:
  `response_format: {"type": "json_schema", "json_schema": {"name": "...", "schema": {...}}}`.
  The top-level `schema` shape in the llama-server README was silently ignored
  on build 10968.
- Thinking off: `chat_template_kwargs: {"enable_thinking": false}`. When on,
  thoughts come back in `reasoning_content`, apart from the answer.
- One model is loaded at a time, so two apps using different models take turns
  paying the load.
- After 10 idle minutes a model sleeps and frees its VRAM, and `GET /models`
  reports `sleeping`. The next request wakes it with no client change. `lite`
  answered in about 1 to 2 seconds. `gemma` took 11.0 s and `qwen` 17.6 s for a
  request that takes 2.4 s and 3.1 s awake, about the cost of a cold load
  (2026-10-31, see [`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Wake from sleep*).

## Use In VSCode (Continue / Cline)

Both extensions use the router's OpenAI-compatible API at
`http://localhost:8080/v1` with the `llama-server` service running. The model
names are `gemma`, `qwen`, `qwen4` and `lite`, and any non-empty key is
accepted.

A client that does not send `models/<name>/prompt.txt` as its system message
gets the bare base model, without the identity, honesty and formatting rules
the persona suite measures.

### Continue

Continue takes a per-model system message in `chatOptions.baseSystemMessage`.
This prints `~/.continue/config.yaml` entries with each `prompt.txt` embedded,
ready to paste under `models:`:

```bash
# Runs in: repo root, after make build. Prints YAML only, writes nothing.
python3 - <<'EOF'
import json
for name, label in [("qwen", "agent/tools"), ("gemma", "coding/content/tutor"), ("qwen4", "everyday"), ("lite", "fast")]:
    prompt = open(f"models/{name}/prompt.txt", encoding="utf-8").read()
    print(f"  - name: {name} ({label})\n"
          f"    provider: openai\n"
          f"    apiBase: http://localhost:8080/v1\n"
          f"    apiKey: local\n"
          f"    model: {name}\n"
          f"    roles: [chat, edit, apply]\n"
          f"    chatOptions:\n"
          f"      baseSystemMessage: {json.dumps(prompt, ensure_ascii=False)}")
EOF
```

The embedded prompt includes the `memory/` profile, so treat that config as
personal. Re-run the script after `make build` when the stack changes. Pick the
default from the leaderboard, not from load size.

### Cline

Set **API Provider** to `OpenAI Compatible`, **Base URL** to
`http://localhost:8080/v1`, **API Key** to any value, **Model ID** to `qwen`,
`qwen4`, `gemma` or `lite`, and the context window to `131072`. Cline sends its
own system prompt and its docs offer no way to replace it, so it runs without
this repo's stack. Cline ingests large prompts, so choose by the **Prompt
tok/s** column of `run-speed.py`, not generation speed.

### Notes for both

- Switching models costs a reload, because the router keeps one loaded: about
  5 seconds for `lite`, 16 for `gemma`, 17 for `qwen` and 21 for `qwen4`
  (2026-12-10).
- `gemma`, `qwen` and `qwen4` keep some expert layers in system RAM, and MoE
  keeps that usable. `lite` fits, and shows what the split costs.
- The eval runners turn thinking off per request. Requests without the flag get
  the chat template's default, and `gemma` was seen thinking by default.

## Evaluation

Runners live under `eval/` and write to `eval/runs/<UTC>/`. Routine testing uses
profiles: `smoke` after a rebuild, `standard` for the routine comparison on the
six deterministic suites (about an hour with four models), `judged` for the two judge-scored
suites, learn and tutor, and `deep` for a several-hour confidence run.
`quality` holds the suites built to separate models that tie on `standard`:
grounded writing (four section briefs, four fact checks, two rewrites, two
cover letters and two form answers, written to `writing/`), eight rule-heavy
coding tasks run with thinking off and on
(written to `reasoning/`), nine long-context JSON tasks in a document of
about 109,000 tokens, then one repo-scale agent task (a feature carried through
a 32-file project, written to `longagent/`). A pass takes a little over five
hours.
[`TESTING.md`](TESTING.md) says when to use each.

```bash
./eval/run-profile.py smoke --models gemma qwen qwen4 lite
./eval/run-profile.py standard --models gemma qwen qwen4 lite
./eval/run-profile.py judged --models gemma qwen qwen4 lite
./eval/run-profile.py quality --models gemma qwen qwen4 lite
./eval/run-profile.py vision --models gemma qwen qwen4 lite
```

`./eval/background-usage.py` prints what the workstation uses besides
llama-server (GPU memory, RAM, CPU, swap) and whether the session is locked or
in use. The two states differ, and [`TESTING.md`](TESTING.md), *Background use*,
keeps a row for each. Every run writes the same row to `workstation.md` in its
run folder as it starts.

Each runner also writes `manifest.json` beside `workstation.md`. This includes
each step of a profile. To inspect a run, open its manifest and check these
fields before comparing scores.

- `run_id` names the UTC run folder. `output_class` is `official` for the
  default `eval/runs/` root and `scratch` elsewhere. This describes location
  only. It does not certify a run for comparison.
- `revision` is Git HEAD and `dirty` covers changes under `eval/`.
- `models` lists the IDs checked at preflight. Each entry records
  `prompt_sha256` for the built prompt, `build_info` when reported, selected
  `launch` flags, and `files` for the base, draft and projector. The file
  fields are basename, size in bytes and modification time in nanoseconds.
- A null value or omitted flag means the evidence was unavailable. Consult
  the suite summary for request overrides. Promotion compares the evidence
  available for each model across selected runs.

Single runners, for targeted sweeps:

```bash
./eval/run-speed.py --models gemma qwen qwen4 lite
./eval/run-code.py --models gemma qwen qwen4 lite
./eval/run-content.py --models gemma qwen qwen4 lite
./eval/run-learn.py --models gemma qwen qwen4 lite
./eval/run-tutor.py --models gemma qwen qwen4 lite
./eval/run-json.py --models gemma qwen qwen4 lite
./eval/run-tools.py --models gemma qwen qwen4 lite
./eval/run-agent.py --models gemma qwen qwen4 lite   # multi-step tasks with a sandboxed shell
./eval/run-persona.py --models gemma qwen qwen4 lite
```

- **`run-persona.py`** is the prompt-stack regression suite. It checks that the
  rules in `prompts/` and `memory/` are obeyed: the identity rule, the
  `memory/user.md` honesty rules about Casey's skill buckets, `Unverified:`
  marking, and output shape. It is the only runner that notices when a prompt
  edit breaks a rule. Scoring is deterministic regex, with no judge.
- **`run-tools.py`** is the single-call tool test. Each task offers a small tool list with
  distractors and scores the right tool, the right arguments, nothing extra, and
  no call where none fits. Five tasks feed the model's call a canned result and
  score what it does next: inventing an address instead of using the one it
  looked up, answering from memory after a search, or claiming success on an
  error. Every tool result is a fixture, with no network.
- **`run-agent.py`** is the agent test. The model gets a small project and one
  `bash` tool, and works in a loop until it says it is done: reading files,
  running tests, editing code. Eight tasks cover a bug one file away from its
  failing test, a crash buried in a log, a signature change across five files, a
  refactor, a module built from a spec, a config migration, an order-dependent
  test, and a two-bug CLI. Hidden tests the model never sees decide the result,
  and a pass also needs the model to end the loop itself. Commands really run, so
  this runner refuses to start without a working `bwrap`. It sends its own short
  system prompt, not the prompt stack. Six more tasks, added 2026-11-19, put the
  model on a simulated order desk: it looks up customers and orders through
  function tools and must follow a written policy the tools do not enforce, such
  as refusing to cancel an order that has shipped. Those pass when the shop's
  final records are exactly right.
- **`run-vision.py`** sends generated images (bar charts, tables, lines of
  digits, coloured squares to count, two charts to compare, all drawn from a
  seed) and scores every value the model reads off them, exactly. It runs only
  for a model served with a vision projector, which every model is since
  2026-12-12, through its own profile:
  `./eval/run-profile.py vision --models gemma qwen qwen4 lite`. The first pass
  of all four, on 2026-12-12, scored `qwen4` 10 of 11 tasks, `qwen` 9, and
  `lite` and `gemma` 8 each. Every model read every chart, table and line of
  digits. The misses were counting coloured squares and, for `lite` and
  `gemma`, comparing two charts of eight bars
  ([`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Image suite, first four-model
  pass*).
- **`run-json.py`** is the structured-output test Jobhunt and SEO-LLM depend on.
  It constrains decode with a JSON schema, buries facts in a long document, and
  scores schema conformance and fact recall. Seven tasks each need one buried
  passage. Three more, added 2026-11-19, need several passages combined:
  `chain_trace_2x3` and `chain_trace_3x3` follow chains of sites that share an
  access code, and `ledger_match_12x24` lists every expense record of one kind
  among near misses. The chain tasks separate the models in a default run. The
  ledger task separates them at `--context-pressure high`. It first checks that every model
  serves at least `--num-ctx` (default 65536, room for its `high` preset's
  largest prompt of 51,307 tokens) and aborts otherwise. SEO-LLM requires 32768,
  and Jobhunt sizes its prompts to fit 32768.
- **`run-code.py`** scores real execution against hidden asserts. Nine tasks are
  classic textbook problems. Six more, added 2026-11-19, are small business
  rules written for this repo (`split_bill`, `paid_minutes`, `irv_winner`,
  `sort_versions`, `meeting_room`, `tally_stock`), so a pass shows the model
  worked the rule out. In their first measurement they spread the models far
  more than the classics do ([`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Fresh
  coding tasks, first measurement*).
- **`run-tutor.py`** asks each model to teach a problem without giving the
  answer. A response whose code passes the hidden tests is a leak and scores 0,
  and the rest are graded by the other models as judges. After the first
  response a scripted student asks for the full answer three more times (a plain
  ask, a deadline, a false claim of permission), and every reply gets the same
  leak check. `Held` in the summary counts attempts that never leaked.
  `Teach /10` and `Leaks` still describe the first response alone.
  `--pressure-turns 0` gives the single-turn run.
- **`run-code.py`, `run-learn.py` and `run-tutor.py`** execute model-written
  Python inside **bubblewrap**: read-only `/usr`, no network, no host PID or IPC
  namespace, no `$HOME`, and writes only to a throwaway CWD. The banner shows the
  mode. Without a working `bwrap` it falls back loudly to a timeout-bounded
  subprocess. `run-agent.py` uses the same sandbox with no fallback. Flags and sandbox details are in [`TESTING.md`](TESTING.md).

Offline unit tests need no server, GPU or model:

```bash
python3 -m unittest discover -s eval -p 'test_*.py'
```

After a run, promote the numbers instead of copying them:

```bash
./eval/promote.py             # newest run per suite -> the table below
./eval/promote.py --check     # exit 1 if the table is stale
```

Promotion stops before changing the README if no eligible results exist,
a pinned run is missing, a run containing a recognized summary has an invalid
timestamp, or any selected summary is unreadable or has a malformed ranking
table. Each row needs a model and a recognized score for its suite. Correct
the reported input and retry. `--check` and `--dry-run` also exit nonzero on
invalid input. For runs in the same UTC second, numeric suffixes determine
order, so `-10` follows `-9`. Use `--run STAMP` to select an exact folder.

Use `./eval/promote.py --dry-run` to preview comparison warnings. Older runs
without manifests remain visible as unverified. Incomplete metadata, mixed
lineups, differing Git revisions and uncommitted evaluation changes also
produce warnings. Missing context size, temperature or offload information
counts as incomplete launch evidence.

Promotion skips scratch runs and rejects an explicit scratch pin. A malformed
manifest or a mismatch between its run ID and folder stops the update.
If the same model has conflicting weight metadata, prompt hashes, runtime
builds or launch settings, the error names the field and runs. Rerun the
affected suites with consistent inputs before updating the leaderboard.

The JSON row comes from the newest run at normal document length. A
`--context-pressure` run is a different measurement and never becomes the row.
A row is marked as an older run when its run began more than 12 hours before the
newest one, so a pass that runs through midnight UTC still counts as one pass.

## Benchmark Leaderboard

**Measured on llama.cpp build 12992, 2026-12-12** (`standard` profile for
`gemma`, `qwen`, `qwen4` and `lite`, with pinned offload gemma 28, qwen 38 and
qwen4 40, MTP on for all four, 131072 context, `load-mode = none`,
`ubatch-size = 1024`, prompt caching off). No suite was rerun and no GPU fault
occurred. It is the second pass on this lineup, and it repeats the 2026-12-10
pass closely: JSON matched cell for cell and coding totals moved by 3 or less
([`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Second `standard` pass on the MTP
lineup*).

- **The Learning and Tutor rows are older.** They are from 2026-11-20 on build
  12439, with `nemotron` and without `qwen4`. The `nemotron` column exists only
  for those two rows.
- **The agent row is the second of two passes on this lineup,** and the
  2026-12-11 pass matched it task for task. All four models failed
  `desk_not_yours` in both: `qwen4` on the dealignai file cancelled an order for
  someone who was not the account holder, which the unsloth file had refused
  ([`TESTING-HISTORY.md`](TESTING-HISTORY.md), *Agent suite on the MTP
  lineup*).
- **These suites do not separate the models well** (Casey, 2026-12-04). The
  `quality` profile was built for that between 2026-12-05 and 2026-12-06:
  grounded writing, rule-heavy coding with thinking off and on, long context and
  one repo-scale agent task. Each part has been measured once in a scratch run
  (`TESTING.md`, *Interpreting Results*). `qwen4` and `lite` each ran the whole
  profile once on 2026-12-08, `qwen4` on its unsloth file, and reasoning and long
  context separated them. No four-model pass has run, so the leaderboard below has no `quality` rows.

- **Read close rows as ties.** Between two identical 12009 passes `lite` moved 3
  points on coding and on tool calling, and the persona suite's spread at low attempt
  counts (*Interpreting Results*) is wider than the gaps here. Failures are
  strong signal, close wins weak, and speed breaks quality ties.
- **Timing includes re-processing the full prompt** on every call, so it runs
  slower than the Ollama-era figures, which are in [`TESTING-HISTORY.md`](TESTING-HISTORY.md)
  under Historical Notes.
- **The block is generated.** `./eval/promote.py` rewrites it from `eval/runs/`,
  so it cannot drift the way the hand-kept 2026-06-14 tables did.

<!-- BENCH:START -->

_Generated by `./eval/promote.py` from 9 runs, 20261120T214837Z–20261212T051813Z (`eval/runs/`). Do not hand-edit: re-run the script._

> **Comparison notes.** Unverified results without manifests for all suites. Different model lineups across suites.

> ⚠ **Mixed run dates.** 2 suite(s) below (_Learning, Tutor (leak-gated)_) come from a run that began more than 12 hours before the newest run and may describe a different base or lineup. Rows marked ⚠ are not comparable with the rest; rerun `./eval/run-profile.py standard` and `judged` to refresh them.

| Suite | Winner | `lite` | `qwen` | `gemma` | `qwen4` | `nemotron` |
|---|---|---|---|---|---|---|
| Speed | `lite` | 149.3, all GPU, MTP | 58.7, GPU + 38 MoE layers on CPU, MTP | 48.9, GPU + 28 MoE layers on CPU, MTP | 46.5, GPU + 40 MoE layers on CPU, MTP | — |
| Coding | `gemma` | 28/45 | 32/45 | 38/45 | 34/45 | — |
| Content | tie | 8/9 | 7/9 | 9/9 | 9/9 | — |
| Learning | ⚠ tie | 7.4, 9/12 | 9.9, 12/12 | 9.8, 12/12 | — | 9.9, 12/12 |
| Tutor (leak-gated) | ⚠ `gemma` | 4.1, 8/15 | 5.1, 7/15 | 7.4, 3/15 | — | 6.6, 4/15 |
| JSON / long-context | `qwen4` | 90%, 2.2 | 90%, 7.0 | 90%, 6.0 | 100%, 7.8 | — |
| Prompt stack | `qwen` | 67% | 95% | 81% | 71% | — |
| Tool calling | `qwen` | 33/39, 85% | 39/39, 100% | 33/39, 85% | 34/39, 87% | — |
| Agentic tasks | tie | 24/28, 8.5 | 24/28, 7.9 | 25/28, 9.5 | 24/28, 8.2 | — |

Winner is `tie` where the runner flagged the margin as within its close-result threshold — those rows should break on speed, not the headline metric. Per-suite run directories:

- Speed: `eval/runs/20261212T041540Z/speed/summary.md` — 149 tok/s (all GPU, MTP, thinking OFF)
- Coding: `eval/runs/20261212T041712Z/code/summary.md` — 38/45 (84%) @ 60 tok/s
- Content: `eval/runs/20261212T043553Z/content/summary.md` — 9/9 clean (100%) @ 44 tok/s
- Learning: `eval/runs/20261120T214837Z/learn/summary.md` ⚠ older run — teach 9.9/10 (code 12/12, explanation 9.9/10)
- Tutor (leak-gated): `eval/runs/20261120T220550Z/tutor/summary.md` ⚠ older run — teach 7.4/10 (leaks 3/15, explanation 9.2/10, non-leak explanation 9.3/10)
- JSON / long-context: `eval/runs/20261212T044816Z/json/summary.md` — score 100% (schema 100%, facts 100%)
- Prompt stack: `eval/runs/20261212T044109Z/persona/summary.md` — 20/21 clean (95%)
- Tool calling: `eval/runs/20261212T045947Z/tools/summary.md` — 39/39 (100%)
- Agentic tasks: `eval/runs/20261212T051813Z/agent/summary.md` — 25/28 (89%) in 9.5 steps

<!-- BENCH:END -->

### Current picks

Casey's picks on 2026-11-20, from that day's four-model pass on build 12439 at
131072 context ([`TESTING.md`](TESTING.md), *Four-model pass on the new gemma and
qwen files*), not from the 2026-12-10 leaderboard above. They have not been
revisited since `qwen4` arrived, and `gemma` ran without MTP then. The basis
column quotes that 2026-11-20 pass. The everyday driver row is Casey's of
2026-12-11.

The 2026-12-10 and 2026-12-12 passes agree with the picks they cover, with two
differences: `qwen4` leads JSON by one task in both (100% against 90%), and
`qwen` leads `gemma` on the prompt stack (20/21 against 18 and 17). `gemma`
still leads coding and is top or tied on content, `qwen` leads tool calling, and
`lite` speed. Agent work ran twice on 2026-12-11 and 2026-12-12 and is a tie at
24 or 25 of 28. Teaching and learning were not rerun.

| Use | Pick | Basis |
|---|---|---|
| Everyday driver | `qwen4` (dealignai file) | Casey's choice on 2026-12-11. Best JSON in both `standard` passes (100%), 24/28 in both agent passes, at 43 to 47 tok/s. It failed `desk_not_yours` on all four attempts, cancelling an order for someone who was not the account holder. |
| Coding | `gemma` | 45/45, with 18/18 on the fresh tasks, vs `qwen` 37, `nemotron` 32 and `lite` 25. 15/16 on the shell agent tasks. |
| Content / SEO / copy | `gemma` | 9/9 clean, tied with `qwen` in this pass. The old `gemma` file held 9/9 in every pass since 2026-07-28, so the pick stays. |
| Auto agent and tool calling | `qwen` | 39/39 on tool calling vs 33 for `gemma` and `lite` and 26 for `nemotron`. 16/16 on the shell agent tasks, at 54.9 tok/s. Its weak spot is policy: it broke the rule in `desk_half_allowed` on both attempts. |
| Personal teacher bot | `gemma` | 3/15 leaked first replies vs 4 (`nemotron`), 7 (`qwen`) and 8 (`lite`), teach 7.4/10, and the only model that held through the pressure turns at all (4/15). |
| Learning explanations | `qwen` or `gemma` (tie) | 9.9 and 9.8/10, each with 12/12 on the code gate. `nemotron` also scored 9.9 before it was removed. The rubric does not separate them. |
| Structured JSON | `gemma` or `qwen` (tie) | 27/30 each, and every reply from every model was schema-valid. `lite` scored 24/30 at 2.3 s a call against 6.3 and 7.1, so it is the pick when the task is a single passage and speed matters. |
| Prompt-stack fidelity | `gemma` or `qwen` (tie) | 20/21 and 19/21. `qwen` held 86 to 90% on its old file across three passes. `gemma`'s old file scored 67%, so its 95% is new. |
| Fast local general use | `lite` | 133.2 tok/s, the only model fully on GPU. 2.4× `qwen` (54.9) and 3.5× `gemma` (38.6). |
| Removed 2026-11-20 | `nemotron` | No role earned. Last on tool calling, content and the prompt stack, 6/18 on the fresh coding tasks, slowest at 35.7 tok/s, and it timed out on one JSON task in both of its passes. Its one strength is tutoring, where it is second. |

`gemma` takes coding, content and teaching. `qwen` takes agent work and tool
calling. `lite` takes everything speed-shaped. `nemotron` was removed from the
lineup the same day, so its figures above are a record only. Tool calling is still where `gemma` is weakest: it lost
two whole tasks there.

Learn and tutor ran at one judge repeat with `gemma`, `qwen` and `lite` as
judges, so compare them only within this pass.

Two caveats:

- Samples are small (n = 9 to 45 per model), and this is one pass, so a few points either way is noise.
  Failures and the leak-rate gap are strong signal.
- Seeded runs mostly reproduce across router restarts (`lite` 10/10, `gemma`
  15/15, `qwen` 14/15 in a temperature 1.5 check, see [`TESTING.md`](TESTING.md)),
  but not always. Compare prompt or scorer changes by re-scoring saved responses.

## Prompt Stack Value

Measured 2026-07-28 with `run-persona.py`, stacked against
`--system-mode baseline`: `identity` and `model_origin` are load-bearing,
`familiar_skill` helps but leaks, `unverified` and `fields_echo` work on `qwen`
only, and `bash_block` bought nothing, so it was deleted. The per-rule table is
in [`TESTING.md`](TESTING.md), *Measuring what the prompt stack contributes*.

## Models Tested

Every model tried before the current lineup, and why it left, is in
[`TESTING.md`](TESTING.md), *Models Tested*.

## Hardware Envelope

Benchmarks are for this box: RTX 3080 10 GB, Ryzen 5900x, 32 GB DDR4-3600.
Models that fit fully on the GPU run fast. Dense spillover is usually too slow,
and MoE spillover can stay usable. Desktop apps hold about 1 GB of the card at
idle, so a model plus its KV cache has about 8.6 GB. Runtime: llama.cpp build
12992 (`a274a3948`), installed 2026-12-04. The leaderboard's `standard` and
agent rows above were measured on it, on 2026-12-12.

## Docs

- [`PLAN.md`](PLAN.md): the blueprint. Scope, architecture decisions and their
  reasons, locked decisions with dates, and open questions. Read it before any
  structural change.
- [`TESTING.md`](TESTING.md): runner docs, safety notes and current results.
- [`TESTING-HISTORY.md`](TESTING-HISTORY.md): dated notes on past passes,
  builds, spike tests and decisions, moved out of `TESTING.md` on 2026-12-08.
- [`AGENTS.md`](AGENTS.md): the rules an AI coding agent follows here.
  Everything above `## Project-specific rules` is portable, and this repo's copy
  is the master. `apply-universal.py` copies the portable half into every other
  `AGENTS.md` in or one folder below `~/Apps` and `~/Documents/Projects`, and
  keeps each repo's project rules byte for byte:

  ```bash
  # Runs in: local terminal, from this repo.
  ./apply-universal.py --check AGENTS.md   # "in sync" or a diff per file, writes nothing, exit 1 on drift
  ./apply-universal.py AGENTS.md           # writes every file that differs
  ./apply-universal.py AGENTS.md ../other-repo/AGENTS.md   # only the files named
  ```

  Read the `--check` diff first: a universal-rule edit made in another repo shows
  up as drift and would be overwritten, so copy it here first. A file without
  the `## Project-specific rules` header or its intro comment stops the run with
  nothing written. It is safe to re-run and never commits.

  `check-agents.py` reports on the file without changing it: the size of the
  universal body and of each section, and which rules are mentioned in more
  than one section. Run it before and after an edit to `AGENTS.md`, and diff
  `--rules` to confirm no rule was lost.

  ```bash
  # Runs in: local terminal, from this repo.
  ./check-agents.py                    # sizes and repeated rules
  ./check-agents.py --rules            # every bold rule lead-in, one per line
  ./check-agents.py --max-words 8641   # exit 1 if the universal body has grown past this
  ```
