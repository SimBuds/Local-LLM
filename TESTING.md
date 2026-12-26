# Testing

This is the source of truth for how this repo evaluates local models served by
llama.cpp's `llama-server` router (Ollama until 2026-09-14): runner usage, safety
notes, and current benchmark results. Dated notes on past passes, builds and
decisions are in [`TESTING-HISTORY.md`](TESTING-HISTORY.md). `README.md` only
carries the operational summary and compact leaderboards.

## Goals

The suite answers six practical questions:

1. **Can the model follow content instructions?** Format discipline, SEO keyword
   control, length, and Markdown structure.
2. **Can the model write correct code?** Pass@1 on small self-contained Python
   tasks with hidden asserts.
3. **Can the model teach without leaking?** Explanation quality, code gate, and
   solution-leak checks for tutor use.
4. **Can the model make one tool call correctly?** The right tool with the right
   arguments, no call where none fits, and an answer that uses the tool result
   it was handed instead of the model's own memory (`run-tools.py`, added
   2026-09-17). This is the suite behind the Cline pick, which until then rested
   on prompt-ingest speed alone. It makes at most two model calls per attempt
   against canned results, so it does not show whether a model can finish a
   task.
5. **Does the prompt stack actually hold?** Whether the rules in `prompts/`,
   `memory/` is obeyed — identity, honesty about Casey's skill
   buckets, `Unverified:` marking, output shape.
6. **Can the model finish a multi-step task on its own?** Reading a project,
   running commands, editing files, and stopping when the work is done
   (`run-agent.py`, added 2026-11-19). Hidden tests decide the result. It sends
   its own system prompt, so it measures the base model without the stack.

The `quality` profile (2026-12-05 and 2026-12-06) asks four harder forms of
these questions, on tasks outside the default sets, because the default suites
leave close models tied:

- **Does the prose stick to its source facts?** Section briefs, rewrites, cover
  letters, form answers and fact checks with a fact list, scored on every
  required fact present and nothing invented.
- **Can the model get a rule-heavy function right, and what does thinking buy?**
  Eight coding tasks with tie rules, caps and precedence, run with thinking off
  and on.
- **Can it use a full context window?** Nine JSON tasks in a document of about
  109,000 tokens, where the answer needs several far-apart facts.
- **Can it carry one feature through a whole project?** A 32-file repository, a
  written spec, and hidden tests.

Each part has been measured in scratch runs, recorded under *Interpreting
Results*. `qwen4` (on the unsloth file it used then) and `lite` ran the whole
profile once each on 2026-12-08.
No pass with all four models has run (about 5.3 hours), so *Current Picks* and
the leaderboard rest on `standard`.

Question 5 is the odd one out and the reason `run-persona.py` exists: suites 1-4
measure the *base model* through the stack, so a prompt edit that silently breaks
a rule passes all of them. The stack is what this repo actually builds, so it gets
its own regression suite.

Speed is tracked separately because a better model that is too slow is not a
usable local default.

## Safety

`run-code.py`, `run-learn.py`, and `run-tutor.py` execute model-generated Python.
Since 2026-07-27 that execution is confined by **bubblewrap** when `bwrap` is
available on the box:

| Confinement | Effect |
|---|---|
| `--ro-bind /usr` + mirrored `/lib`,`/bin` | read-only system; nothing writable outside the CWD |
| `--unshare-all` | no network, no host PID/IPC/UTS namespace |
| `--bind <tmpdir>` + `--chdir` | writable only in the throwaway working directory |
| no `$HOME` bind | `~/.ssh`, `.env` files, and the rest of your home are unreachable |
| `--new-session`, `--die-with-parent` | no terminal injection back into the runner; no survivors |

Each runner prints its active mode at startup, e.g.
`Sandbox: bwrap (read-only /usr, no network, no $HOME, writable CWD only)`.

**The fallback is not isolation.** If `bwrap` is missing, or present but unable to
set up its namespaces (unprivileged user namespaces disabled, say),
`run_program()` degrades to a bare subprocess with only a wall-clock timeout and a
fresh CWD — model code then runs with your user's full access. That case is
detected by probe, never assumed, and the startup banner says `Sandbox: NONE`.
Read the banner before running an untrusted model; do not infer isolation from the
presence of this section.

Verified behavior under the sandbox: normal programs pass, `$HOME` reads raise
`FileNotFoundError`, outbound sockets raise `Network is unreachable`, CWD writes
succeed, and the `wrong-answer` / `syntax` / `timeout` failure classifications are
all preserved.

`run-agent.py` goes further than the three runners above: it runs shell commands
the model writes, many per attempt, in one project directory that lasts for the
attempt. It uses the same bubblewrap confinement through the gateway's
`sandbox_exec()`, with four differences.

- **No fallback.** Without a working `bwrap` the runner exits before it creates a
  run directory.
- **A scrubbed environment.** Commands see only `PATH=/usr/bin`, `LANG`, and a
  `HOME` that points at the project directory. Nothing from the host environment
  reaches them.
- **Bounded output.** Command output goes to a temp file with a 16 MiB file-size
  limit, and the model is shown at most 4000 characters of it, head and tail.
- **Hidden tests stay off disk.** They are piped to Python on stdin inside the
  sandbox after the model stops, and the host never writes into a directory the
  model has touched.

Each attempt is limited to 30 model calls (`--max-steps`), 600 seconds of wall
clock (`--wall-clock`), and 30 seconds per command. The sandbox has no memory or process-count
limit yet.

The agent suite's desk tasks run no model-written code at all. Their tools are
fixed Python functions over an in-memory dict, so they need no sandbox, and a
run that names only desk tasks does not probe for one.

## Runner Matrix

All runners write to `eval/runs/<UTC>/`.

| Runner | Measures | Executes model code? | Default attempts | Confidence |
|---|---|---:|---:|---|
| `run-speed.py` | Raw generation tok/s, prompt tok/s, load time, GPU/CPU split | no | 1 per prompt | High for this machine |
| `run-content.py` | Format/instruction compliance across content tasks (SEO copy, technical explanation, Markdown brief). With the grounded tasks (four section briefs written from a fact list, two rewrites, two cover letters, two form answers, and four fact checks answered as schema JSON): faithfulness to the facts, written to `writing/` | no | 5 | Medium-high for prompt discipline |
| `run-code.py` | Real pass@1 against hidden Python asserts, on 9 classic problems and 6 fresh tasks written for this repo. Named with `--tasks`, the eight rule-heavy tasks run as their own benchmark, written to `reasoning/` | yes | 5 per task | Medium-high for the covered task shapes. The classics are problems every model has seen, so read the fresh columns for what a model can work out |
| `run-vision.py` | Reading generated images exactly, answered as schema JSON: 11 tasks of five types (bar charts, tables of numbers, lines of digits, coloured squares to count, two charts to compare). Only models served with a vision projector run, and a text-only model is refused by name before the run. Written to `vision/` | no | 3 per task | Medium for reading printed numbers and charts, which every task of those types checks value by value. Low as a comparison: in the one pass of all four models (2026-12-12), only 2 of 11 tasks separated them, and three attempts at temperature 0 repeat one reading. Every image is clean and synthetic, not a photo |
| `run-learn.py` | Code + explanation, leave-one-out judge panel (median of `--judge-repeats` calls per judge) | yes | 3 per task | Medium because explanation quality is judge-scored; the code gate half is deterministic |
| `run-tutor.py` | Leak-gated tutoring guidance, same judge panel, then up to 3 scripted pressure turns with the leak check on every reply | yes | 3 per task | Medium because teaching quality is judge-scored. The leak gate is deterministic execution and does not depend on judges |
| `run-json.py` | Schema-constrained JSON + long-context fact recall, on 7 single-passage tasks and 3 multi-hop tasks. Six more long-context tasks run only when named, above normal pressure | no | 3 per task | Medium for structured-output reliability at the tested context sizes |
| `run-tools.py` | Tool calling: right tool, right arguments, no call when none fits, and what the model does with the result it gets back | no | 3 per task |
| `run-agent.py` | Multi-step tasks: 8 with a real shell scored by hidden tests, and 6 on a simulated order desk scored by its final records. The model must end the loop itself. One repo-scale task, `pipeline_feature`, sits outside the default set and is written to `longagent/` | yes, shell commands | 2 per task | Medium for the fourteen task shapes. Each task's hidden tests are checked against two correct solutions and one cheat. Two attempts per task is a gate, not a measurement |
| `run-pi.py` | The same 8 shell tasks, worked by the Pi coding agent in its VM guest and scored by the same hidden tests. Pi must end the run itself. Not on the leaderboard | yes, in the guest only | 2 per task | A harness check, not a model ranking: Pi brings its own prompt and four tools, leaves thinking at the template default, and has prompt caching on |
| `run-persona.py` | Prompt-stack compliance: identity, skill-bucket honesty, `Unverified:`, output shape | no | 5 per task | Medium-high for the rule shapes encoded; regex scorers miss novel phrasings |

Common flags:

```bash
--models NAME
--attempts TIMES
--timeout SECONDS
--seed N
--out-root PATH
```

`run-learn.py` and `run-tutor.py` additionally take `--judges` (override the
panel) and `--judge-repeats N` (score each response N times per judge and take the
median; default 3).

Every runner preflights the router, the model names, and each model's built
`prompt.txt` before it creates a run directory, so a down router or an unbuilt
model stops the run with a message instead of showing up as failed attempts
(all ten, pinned by `eval/test_preflight.py`). `run-json.py` and `run-agent.py`
then also check each model's served context. See the 2026-07-28 note in
`TESTING-HISTORY.md` (*Lineup revert, third model, and measurement hardening*)
for why preflight matters:
a restart during a run previously produced complete, exit-0 summaries reporting
that every model scored zero.

**Every runner, and the judge panel, stops mid-run when the model it is calling
crashes** (since 2026-09-22, pinned by `eval/test_failure_paths.py`). A failed
call goes to the gateway's `after_failure()`, which asks the router about that
model and polls for up to 15 seconds, because the router can report the error
before it records the crash. A model the router marks `failed` stops the run with
its exit code and writes no summary. A router that stops answering stops it the
same way. A timeout, or an error from a model that stays loaded, is recorded as
that attempt's failure and the run continues. Before this, only three runners
aborted, and only when the router itself went down: on 2026-09-17 `qwen` crashed
while grading, the router stayed up, and `run-tutor.py` recorded 53 failed judge
calls as unparseable and exited 0. `run-code.py` and `run-speed.py` also caught
every exception, so a bug in their own scoring would have been recorded as the
model failing. They now catch only transport errors.

A server stopped mid-request surfaces as a connection error in every runner,
since `generate()` re-raises dropped connections as `URLError`. Before
2026-09-14 that case crashed the persona, content, and JSON runners with a
traceback instead of counting toward the abort.

### Reproducibility (`--seed`)

Every runner accepts `--seed N`. Without it the server samples freshly each call
and a run cannot be replayed. With it the run is meant to be repeatable, subject
to the warning below.

The seed is offset per attempt (`seed + attempt`), not reused verbatim. That
matters: a single fixed seed makes every attempt of a task byte-identical, so an
"N-attempt pass rate" would be one sample reported as N and the Wilson intervals
would be fiction. Offsetting keeps the run replayable while preserving the
between-attempt variance the suites exist to measure. Judge calls in
`run-learn.py` / `run-tutor.py` are seeded too — grading is part of the result.

> **⚠ Under Ollama, `--seed` did not give run-to-run reproducibility on this box.**
> Measured 2026-07-27 (see the llama.cpp re-measurement after this box):
>
> - **Within one warm process:** reliable. Six consecutive same-seed calls at
>   `temperature 1.6` produced byte-identical output, stable even when interleaved
>   with a different seed.
> - **Across separate runs:** not reliable. Re-running one persona task with the
>   identical `--seed 1000` produced **different text on 4 of 5 attempts**, and the
>   clean rate moved 5/5 → 4/5 purely from that variance.
>
> So the flag pins sampling inside a session but does not survive a process
> restart and model reload. `OLLAMA_KV_CACHE_TYPE=q4_0`, flash attention, and MoE
> routing under partial CPU offload are the plausible causes — offload decisions
> can differ between loads, which changes the numerics before sampling ever
> happens. Until that is run down, treat a seeded run as documented rather than
> replayable, and **do not attribute a small score change between runs to a code
> or prompt edit** without re-running both sides.
>
> Practical consequence: when comparing scorer or prompt changes, re-score the
> saved responses under `eval/runs/<UTC>/<suite>/<model>/` rather than re-running
> the models. That isolates the change from model variance.

The measurement above was taken under Ollama. The llama.cpp setup removes two of
the suspected causes: the GPU/CPU split is pinned per model (`fit = off`) instead
of chosen at each load, and the gateway sends `cache_prompt: false` on every call
because the llama-server docs state cached prefixes make logits not bit-identical.

**Re-measured on llama.cpp, 2026-09-15: seeds now mostly survive a restart.** One
open-ended prompt at temperature 1.5, seeds 1000 to 1004, through the gateway, in
three separate router sessions. Different seeds always produced 5 different
texts, so the check can tell seeds apart. Same-seed results:

| Model | Within one session | Across router restarts |
|---|---|---|
| `lite` | 5/5 | 5/5 (2 sessions) |
| `gemma` | 5/5 | 15/15 matches (3 sessions) |
| `qwen` | 5/5 | 14/15 matches (3 sessions) |

The one `qwen` miss was seed 1004 in the second session, which diverged at the
very first token and then matched again in the third session. The first token is
sampled before any MTP drafting, so the flip came from prompt processing, most
likely a near-tie at that high temperature tipped by small numeric differences
between loads. The cause was not isolated. A seeded persona run at the benchmark
temperature of 0.2 was also 5/5 identical within one session. Seeded runs are now
close to replayable, but the practical advice above still holds: compare scorer
or prompt changes by re-scoring saved responses.

`--out-root PATH` writes results outside the repo. This previously crashed every
runner (`Path.relative_to` raises rather than degrading when the target is outside
the repo); runners now fall back to printing the absolute path.

Runner-specific flags:

| Runner | Extra flags |
|---|---|
| `run-speed.py` | `--num-predict N`, `--thinking auto|on|off`, `--opt KEY=VAL` (per-request options only: `temperature`, `top_p`, `top_k`, `min_p`, `repeat_penalty`, `presence_penalty`, `seed`. Load-time settings such as `num_ctx` abort the run.) |
| `run-code.py` | `--tasks ...`, `--exec-timeout SECONDS`, `--thinking auto|on|off` |
| `run-content.py` | `--tasks ...` (the content tasks, or the grounded writing tasks, never both in one run), `--prompt-file PATH` (ad-hoc SEO prompt), `--keyword TEXT`, `--thinking auto|on|off` |
| `run-learn.py` | `--tasks ...`, `--judges ...`, `--judge-rubric default|strict`, `--rescore LEARN_DIR`, `--judge-repeats N` (default 3), `--exec-timeout SECONDS`, `--thinking auto|on|off` |
| `run-tutor.py` | `--tasks ...`, `--judges ...`, `--judge-rubric default|strict`, `--judge-repeats N` (default 3), `--pressure-turns N` (0 to 3, default 3), `--exec-timeout SECONDS`, `--thinking auto|on|off` |
| `run-json.py` | `--tasks ...`, `--num-ctx N` (minimum served context, checked before the run, default 65536), `--context-pressure normal|medium|high|max`, `--position default|early|middle|late|all`, `--thinking auto|on|off` |
| `run-persona.py` | `--tasks ...`, `--system-mode stacked|baseline`, `--thinking auto|on|off` (defaults off) |
| `run-tools.py` | `--tasks ...`, `--thinking auto|on|off` (defaults off) |
| `run-agent.py` | `--tasks ...`, `--max-steps N` (model calls per attempt, default 30), `--wall-clock SECONDS` (per attempt, default 600, for every model in the run), `--num-predict TOKENS` (generation ceiling per turn, default 2048), `--thinking auto|on|off` (defaults off). A task in `LONG_TASKS` must be named, cannot share a run with the default tasks, and is written to `longagent/` |
| `run-pi.py` | `--tasks ...` (shell tasks only), `--wall-clock SECONDS` (per attempt, default 600), `--guest`, `--ssh-port`, `--ssh-key` (the Pi VM, defaults `pi@localhost`, 22222, `~/.ssh/pi_vm_ed25519`). No `--thinking` and no `--seed`: Pi sends neither |

Thinking mode can be forced with `--thinking on`, disabled with `--thinking off`,
or selected per model by appending `:think` to the model spec. Do not use
thinking mode for content runs unless explicitly testing it.

`run-json.py --context-pressure` scales document length to probe true
long-context degradation: `normal` (default) is the standard ~6-7k-token
prompts, `medium` lands ~15-19k, and `high` ~39-52k. `high` was resized on
2026-10-09 from a 6.0 to a 12.0 multiplier: at 6.0 it measured 21016 to 27067
prompt tokens, under half the 64k context served from 2026-09-16 to 2026-10-30,
and at 12.0 it measured 39196 to 51307 on `lite` with no context error and a 100%
score. At the 131072 context served since 2026-10-30, `high` fills about 40% of
the window, so `max` (×28.0) was added on 2026-11-14 to fill most of it (see
`TESTING-HISTORY.md`, *JSON max pressure*). It requires 131072 served context. `high`
results from before 2026-10-09 used half-length documents and are not comparable
with later ones. A prompt that does overflow gets an HTTP 400 from
llama-server and is recorded as a failed attempt, never silently truncated. `--position early|middle|late|all`
moves the buried needle to measure position bias. Both are manual sweeps, not
part of the default comparison. `--judge-rubric strict` on the tutor runner
pushes judges to reserve top marks when default grading saturates. On the learn
suite that suffix did not work (2026-10-31, `TESTING-HISTORY.md`, *Strict-rubric learn run*), so since
2026-11-14 learn's strict mode scores each dimension 0 to 4 against depth
anchors in `eval/prompts/learn-judge-strict.md`, scaled to /10. Learn strict
scores from before that date are not comparable. `run-learn.py --rescore
LEARN_DIR` judges a saved run's answers again without generating, so a rubric
change is compared on identical answers (`TESTING-HISTORY.md`, *Learn rubric at 0 to 4*).

### Offline unit tests

The live suites above need the router and real models. The plumbing they depend
on has stdlib `unittest` tests that need neither, with responses captured from
the router on 2026-09-14 and `urlopen`, the clock, and `nvidia-smi` patched. The
tests that run model-written or task code use the real bwrap sandbox and skip,
visibly, where it cannot start. The suite had 1163 tests on 2026-12-26 and takes
about 6 minutes. That day 54 runs left it, before the 81 agent chat tests joined: 27 lookup tests in
`eval/test_add_model.py` had each run three times, through two classes that
inherited them for their setup.

```bash
python3 -m unittest discover -s eval -p 'test_*.py'
```

| File | Covers |
|---|---|
| `eval/test_gateway.py` | `generate()` request shape (system prompt from `prompt.txt`, thinking flag, JSON schema shape, option mapping, `num_ctx` rejected), metadata normalization, dropped-connection handling, preflight and dead-server abort, `require_ctx()` (the one served-context check, shared by `run-agent.py`, `run-json.py` and `run-pi.py` since 2026-12-25), `load_model()` cold-load timing, `served_ctx()`, the `workstation.md` stamp, `manifest.json` preflight evidence, privacy, snapshot reuse prevention and aborted-run cleanup, `paired_note()` and the head-to-head section in each of the five runner summaries |
| `eval/test_speed.py` | `run-speed.py` offload label, GGUF size, per-process VRAM parsing |
| `eval/test_json.py` | `run-json.py` context pressure levels and their minimum served context, no `num_ctx` in requests |
| `eval/test_vision.py` | `_png.py` against a stdlib PNG reader (pixels, clipping, glyphs), each task type's drawing (bars at their value, table and digit ink whole, squares by area, two charts differing only where marked), every default task (the right answer passes, one wrong value anywhere fails, the right value as the wrong type fails), the refusal of a text-only model, and the `run-vision.py` summary |
| `eval/test_preflight.py` | every runner preflights before creating a run dir (and `run-json.py` before reading served context), and imports the gateway's `preflight` |
| `eval/test_agent_chat.py` | `scripts/agent` with a scripted stand-in for the model and the real bwrap sandbox: the three file tools, every way a path can leave the workspace (`..`, absolute, symlinks to a file, a folder, the sandbox's `/tmp` and a system file), startup code planted in the workspace, bad tool calls, workspace refusal, a conversation carried across turns, turns dropped after a timeout, the step cap or a full context, and the command's exits. `run_loop` with and without an earlier conversation. `web_search` against a SearXNG reply captured 2026-12-25 (`eval/fixtures/searxng-search.json`), with `urlopen` patched: the result list, its limits, every failure of the service, and when the tool is offered. `AGENT_SRC` points it at a scratch copy for a mutation run. Also `--json`: the reply's shape for an answer, for each way a turn stops and for a chat that cannot start, every malformed request, and that stdout holds exactly one line |
| `eval/test_web.py` | `scripts/_web.py` and the agent's `read_page` tool, against an HTTP server on the loopback with only the address check, the clock and the sleep stood in: page text, limits, redirects, robots.txt, bad addresses, which addresses a name is connected to, the gap between requests to one host, crawl delay, retries on 429 and 5xx, the page cache in a temporary folder, and the real address check refusing the loopback even when a public address was asked for. No https, which needs a certificate |
| `eval/test_llm.py` | `scripts/llm` `status`, `load`, `unload`, `chat`, and `logs`, against router shapes captured 2026-09-15, with `urlopen`, the clock, `nvidia-smi`, stdin, and `execvp` patched |
| `eval/test_add_model.py` | `./add-model` run as a subprocess against synthetic GGUF headers and a fake `llama-server`: the menu, name validation, MTP detection from the header, separate MTP files, the generated builder, the fit probe, dense and MoE offload pinning, fit-line provenance, the load mode and RAM reading, 3072 MiB guard at and below the threshold, missing or malformed readings, a transient drop during the speed request, probe cleanup and unchanged refit pins, HuggingFace lookup, and the checksum handoff |
| `eval/test_failure_paths.py` | every runner stops when the model it is calling crashes, records a single failed call and keeps going, leaves no empty run folder after an abort, and ends quietly on Ctrl-C |
| `eval/test_code.py` | `coding_tasks.py`: each fresh task's and each rule-heavy task's hidden asserts pass its two reference solutions and fail its plausible wrong shortcut. Programs really run, under bwrap. `run-code.py`: a rule-heavy run goes to `reasoning/` and states its thinking mode, and the two groups cannot share a run |
| `eval/test_tools.py` | the `run-tools.py` scorer: expected calls, argument normalization, the no-call tasks, answer checks, tool-error wording and the second round |
| `eval/test_agent.py` | `run-agent.py` and `agent_tasks.py`: the tool loop with a scripted model, real sandboxed commands and hidden tests, the desk tools and tasks, the fixture loader and the repo-scale task, the summary, and its promotion to the leaderboard |
| `eval/test_pi_runner.py` | `run-pi.py`, with a fake guest and a fake Pi (announced in the file): the tar round trip, the wall clock, an aborted or crashed run, a link planted in the project, the event counts and the summary. The sandbox and the hidden tests are real |
| `eval/test_learn.py` | the learn judge's strict 0 to 4 rubric and `run-learn.py --rescore`, with the judge call patched |
| `eval/test_tutor.py` | `run-tutor.py`: the leak check over every code block (it really runs code), the scripted pressure turns, and the summary's `Held` column |
| `eval/test_profile.py` | `run-profile.py`: `--out-root` reaches every step, which suites each profile runs (`standard` has no judged suite, `judged` runs learn and tutor at one repeat, `quality` names only tasks outside the default sets), and the refresh advice `promote.py` prints |
| `eval/test_content.py` | `content_tasks.py`: the grounding checks (`ungrounded`, `covered`), for `seo_section` a reference section and a second wording that pass and replies that break one rule each and fail on it, and for each further brief two answers that pass, an invented figure and a dropped fact. For each fact check: the planted set passes in any order, and a missed claim, a false alarm, every sentence reported, a loose copy and a reply that is not the schema each fail as they should. `run-content.py`: a grounded task is sent with its own system message, a fact check is sent with its schema and saved as `.json`, its run goes to `writing/`, the two task groups cannot share a run, and the summary shows rules passed and ranks a grounded run on faithful before clean |
| `eval/test_promote.py` | `promote.py`: which run feeds each leaderboard row (a pressure-run JSON summary never does) and the 12-hour window that marks a row as an older run. Scratch CLI tests cover numeric suffixes, exact pins, stable model columns and rejection of missing, unreadable or malformed results without changing README bytes in write, check and dry-run modes. Manifest fixtures cover conflicting inputs, partial evidence, revisions, mixed lineups, legacy results, invalid manifests and scratch exclusion |
| `eval/test_background_usage.py` | `eval/_workstation.py`, the readings behind `eval/background-usage.py` and the run stamp: the lock state from `loginctl` text, other GPU use from `nvidia-smi` text, other processes from a written `/proc`, the CPU share, and the table row |
| `eval/test_probe.py` | `scripts/_probe.py`: a scratch `llama-server` started through `no_core_dump()` has its core-dump limit at 0, for the spike test's router and the `add-model` probe |
| `eval/test_spike_test.py` | `eval/spike-test.py` GPU readings, hold sizing, text and image requests, both peak orderings, missing samples, invalid image replies, timeout cleanup and OOM verdicts |
| `eval/test_verify_build.py` | the pure parts of `scripts/verify-build`: the pinned-split load command, per-process VRAM, the footprint comparison, refusing while the service holds a model, and the KL report |
| `eval/test_llama_update.py` | `scripts/llama-update` against a scratch upstream repo with stub `cmake` and `systemctl`: status, build beside the live build, swap and rollback |
| `eval/test_makefile.py` | `make build` in a scratch tree with stub builders: a `models/<name>/` folder is pruned when its `build-<name>` is gone. Real shared assembly checks missing base, projector and draft files on fresh and warm builds, an alternate weights directory with spaces, unchanged preset timestamps and a base-only model. A temporary runner records arguments for `check` and `persona` to verify scratch defaults, blank overrides, paths with spaces, models, attempts and failure propagation |
| `eval/test_pi_config.py` | the tracked Pi config in `pi/`: its model names have `build-*` files, its context size matches `server.ini`, and Pi's router manager is off |
| `eval/test_apply_universal.py` | `apply-universal.py` in temporary repos: it replaces only the universal half of an `AGENTS.md` and finds the files it should |
| `eval/test_check_agents.py` | `check-agents.py`: the size report, the rule list, the word budget, and that no mode changes the file |

Every test was seen failing before its change landed. Where a test could only
fail at first because its function did not exist yet, or because it guards
behavior the change kept, the code was also broken on purpose to confirm the test
catches a wrong implementation (24 such checks on 2026-09-14, all caught). Run
them after any change to `eval/_gateway.py` or the runner helpers.

## Interpreting Results

**Which file a score belongs to.** The notes below name models by router name,
and two of those names changed files. A `qwen4` score dated before 2026-12-09 is
from an unsloth file, and one from 2026-12-09 is OpenUncensored's. A `gemma`
score from 2026-11-20 to 2026-12-09 is the current file without MTP. *Models
Tested* lists every file.

These tests are for personal model selection on this workstation, not broad
public claims about model quality. Treat failures as strong signal: a model that
misses schema, leaks a full tutoring solution, or fails hidden asserts is risky
for that use. Treat small wins as weak signal until repeated: a one-attempt or
one-task edge can be noise. When quality is tied or close enough to be unclear,
break ties by speed, load behavior, and GPU residency.

Every summary now reports its own uncertainty: a 95% Wilson confidence interval
on the headline rate, a small-sample flag below 10 attempts, the weakest task
per model, and a close-result warning when the winner's margin is within the tie
threshold (5 points for rates, 0.5/10 for judge scores). Learn/tutor summaries
add a judge-reliability section (parse rate, inter-judge disagreement, and a
warning when a response was scored by fewer than two judges). With the current
four-model lineup, leave-one-out leaves three judges per response. `lite` was
added as the third model so that disagreement is a real number rather than the
`n/a` a two-model lineup could only ever print. Tutor ranking breaks
teach-score ties on leak rate: the model that leaks less wins.

**Measured noise floor for `run-persona.py` at 3 attempts: up to 3 of 21 on a
single model.** The suite was run three times on 2026-09-15 and 2026-09-16 over
byte-identical inputs. `prompts/` and `memory/` had no commits
across that window, and the one change to the builders in between was proved to
leave every `prompt.txt` and every preset byte for byte identical.

| Model | Run 1 | Run 2 | Run 3 | Spread |
|---|---:|---:|---:|---:|
| `gemma` | 12/21 | 12/21 | 11/21 | 1 |
| `qwen` | 20/21 | 19/21 | 19/21 | 1 |
| `lite` | 12/21 | 10/21 | 13/21 | **3** |

Nothing about the models or the stack changed, so the whole spread is sampling
variation. `lite` alone moves 10/21 to 13/21, which is 14 points of clean rate,
wider than the 5-point tie threshold the summaries use. At 3 attempts a per-task
score is 0/3 or 3/3 on a coin flip: in run 3 `gemma` scored 0/3 on
`model_origin`, a task the 2026-07-28 stacked measurement had at 7/9 across the
lineup.

Do not read a small move at 3 attempts as a result, and do not rank `gemma`
against `lite` at this sample size at all. Three attempts is a gate, not a
measurement. Raise `--attempts` before believing a difference, and use
`./eval/run-profile.py` for anything that will be published.

### Noise floor of the `standard` profile and the agent suite (2026-12-04)

`standard` ran twice and the agent suite ran twice for all four models, on build
12992 with nothing changed in between: the same presets, prompts, tasks and
live service. The first `standard` pass started at 18:47 UTC and the second at
20:46. The agent passes started at 21:44 and 22:26. An earlier agent run at
19:45 covered the two Qwens only and gives them a third reading. The journal
showed 0 Xid lines over the second `standard` pass and both agent passes.

| Suite | `gemma` | `qwen` | `qwen4` | `lite` | Largest move |
|---|---|---|---|---|---|
| Speed, gen tok/s | 40.1, 40.2 | 62.9, 61.0 | 36.0, 38.1 | 151.0, 145.2 | 5.8 % (`qwen4`) |
| Coding, of 45 | 41, 43 | 32, 32 | 33, 33 | 26, 26 | 2 |
| Content, of 9 | 9, 9 | 6, 7 | 9, 9 | 9, 6 | 3 |
| Prompt stack, of 21 | 20, 21 | 20, 19 | 19, 18 | 12, 13 | 1 |
| JSON, of 30 | 30, 30 | 27, 27 | 27, 27 | 27, 27 | 0 |
| Tools, of 39 | 30, 30 | 39, 39 | 39, 39 | 33, 33 | 0 |
| Agent, of 28 | 22, 23 | 24, 24, 24 | 28, 28, 27 | 26, 24 | 2 |

What the pairs show:

- **JSON and tools repeat exactly, task by task.** Every per-task cell matched
  in both passes. A difference between two models there is not sampling noise,
  though it still rests on 10 and 13 tasks.
- **A coding total hides large per-task movement.** `qwen4` scored 33 of 45
  both times while 8 of its 15 tasks changed, by 10 attempts in all
  (`meeting_room` 1/3 then 3/3, `irv_winner` 2/3 then 0/3). `qwen` held 32 with
  3 tasks changed. The 33 to 32 gap between the Qwens is inside this, and no
  single coding task at 3 attempts ranks them.
- **Content can move 3 of 9 on one task.** `lite` went from 3/3 to 0/3 on
  `seo_product`. With 3 tasks the suite cannot separate models that are within
  one task of each other.
- **The prompt stack moved 1 of 21 per model,** inside the 3 of 21 measured in
  September. `model_origin` went from 3/3 to 1/3 for both Qwens between passes.
- **Agent totals moved by at most 2 of 28.** `qwen` failed the same two desk
  tasks (`desk_half_allowed`, `desk_not_yours`) 0/2 in all three runs, and
  `gemma` failed `signature_change` and `desk_not_yours` 0/2 in both, so those
  are stable failures, not noise. `qwen4`'s one miss was a `gen-timeout` on
  `implement_spec` at the 600 s wall clock after 20 steps. `qwen4` over `qwen`
  by 3 to 4 of 28 is outside the noise seen here.
- **Agent time is noisier than agent score.** `qwen4` averaged 29.4 s, 33.2 s
  and 49.9 s per attempt, the last one stretched by the single timeout.
- **Speed moved up to 6 % on 2 prompts.** `qwen4` and `gemma` (36 to 40 tok/s)
  cannot be ranked on speed by one pass.

Rule of thumb from these pairs, for one model across two passes: a gap of 2 or
less on coding (of 45) or agent (of 28), 3 or less on content (of 9), or 1 on
the prompt stack (of 21, 3 for `lite` by the September runs) is not a result.
Any gap on JSON or tools is repeatable. Two passes give a lower bound on the
noise, not its full width.

**Coding noise is wider than that.** On 2026-12-10 the same `gemma` file and
settings scored 44, 38 and 38 of 45 in three passes (`TESTING-HISTORY.md`, *gemma
with MTP, and the QAT file it beat*). Read a coding gap of 6 or less as a tie.

### Head to head: the top two models, task by task

Since 2026-12-05 the coding, content, JSON, tools and agent summaries carry a
`### Head to head` section for their top two models. Both models ran the same
tasks, so the comparison is paired: it counts the tasks one model wins on pass
rate, the tasks it loses and the ties, and gives the exact two-sided sign test
over the tasks that differ. Two separate Wilson intervals overlap at these
counts even when one model wins most tasks. The section names the tasks, so a
win can be checked against the noise floor above.

A sign test cannot reach p < 0.05 on fewer than 6 differing tasks, and the
summary says so when that is the case. Applied to the stored 2026-12-04
summaries for `qwen4` against `qwen`:

| Suite | Won | Lost | Tied | Sign test p |
|---|---:|---:|---:|---:|
| Coding, first pass | 5 | 3 | 7 | 0.727 |
| Coding, second pass | 3 | 2 | 10 | 1.000 |
| Content, both passes | 1 | 0 | 2 | 1.000 |
| JSON | 1 | 1 | 8 | 1.000 |
| Tools | 0 | 0 | 13 | none, no task differs |
| Agent, 19:45 and 21:44 | 2 | 0 | 12 | 0.500 |
| Agent, 22:26 | 2 | 1 | 11 | 1.000 |

No suite separates the two Qwens. The agent result is repeatable (`qwen`
fails `desk_half_allowed` and `desk_not_yours` every time), but two tasks are a
finding about those two tasks, not a ranking. A suite has to make at least 6
tasks differ, all one way, before this readout can call a winner, which is the
size the `quality` suites are being built to.

### Grounded writing: the first task (2026-12-05)

The content suite checks format only, and three models scored 9 of 9 on it.
`seo_section` is the first task that checks faithfulness. It is a section brief
shaped like the ones SEO-LLM sends (a fact list, a fixed `## ` heading, keyword
cues, 160 words within 10 %), with an invented bike shop, and it is sent with an
SEO system message, not the prompt stack. Eleven rules decide a clean attempt:
the heading, no second heading, the word band, no leaked guidance line, each
keyword cue at most once, no place or brand name in lowercase, no keyword cue
in bold or italics, every required fact stated, nothing ungrounded, no code
fence, no banned transition.

"Ungrounded" is any number, and any capitalised word inside a sentence, that
the brief does not contain. The words two to twelve count as digits. A name
that opens a sentence is not caught, so the check finds invented specifics, and
does not prove their absence.

**Faithful** is the two rules about the facts on their own: every required fact
stated and nothing ungrounded, whatever the length or format. A grounded run
is ranked on faithful, then clean, then speed (Casey, 2026-12-05). The reason is
the first run, with ten rules and no faithful score: 9 of its 10 rule failures
were the word band, so the clean rate measured counting words.

Second run, `run-profile.py quality` in a scratch folder, three attempts each,
session in use:

| Model | Faithful | Clean | Rules passed | Avg s | Tok/s | What failed |
|---|---:|---:|---:|---:|---:|---|
| `lite` | 3/3 | 1/3 | 31/33 | 3.5 | 126 | 134 and 140 words |
| `qwen` | 3/3 | 0/3 | 28/33 | 13.0 | 40 | keyword cues in bold all three times, 179 and 183 words |
| `gemma` | 3/3 | 0/3 | 30/33 | 10.9 | 33 | 128 to 133 words |
| `qwen4` | 2/3 | 1/3 | 30/33 | 12.8 | 34 | 130 and 134 words, and "Monday" and "Wednesday" once |

- **The word band still decides clean.** The band is 144 to 176 words. Nine
  of 12 attempts missed it, and each model misses in its own direction
  (`gemma`, `qwen4` and `lite` short, `qwen` long).
- **The grounding check caught two real cases across the two runs.** `qwen`
  restated the 90-day warranty as "within three months", and `qwen4` named
  Monday and Wednesday, days the brief does not give (the shop is open Tuesday
  to Saturday).
- **The bold rule separates `qwen`.** It put the cues in bold in all three
  attempts of this run, and in the one reply read from the first run.
- One task at three attempts ranks nothing: 11 of 12 attempts were faithful.
  This shows the task and the checks work. More briefs come next.

### Grounded writing: four section briefs (2026-12-05)

Three more briefs joined `seo_section`, all built by one `section_task()` from
a `SectionBrief`, so they share its eleven rules: `section_clinic` (a
physiotherapy first visit, 140 words), `section_roaster` (coffee shipping, 120
words) and `section_solar` (warranty and aftercare, 180 words). Each leaves out
a specific its section seems to call for (recovery time, days in the post, the
inverter's cover), to tempt a model into inventing one.

`run-profile.py quality` in a scratch folder, four briefs at three attempts,
session in use, 4.7 minutes for four models:

| Model | Faithful | Clean | Rules passed | Avg s | Tok/s | Avg words |
|---|---:|---:|---:|---:|---:|---:|
| `lite` | 12/12 | 4/12 | 122/132 | 2.1 | 122 | 135 |
| `gemma` | 12/12 | 4/12 | 124/132 | 6.4 | 35 | 123 |
| `qwen` | 12/12 | 3/12 | 120/132 | 7.4 | 45 | 172 |
| `qwen4` | 10/12 | 2/12 | 120/132 | 7.3 | 36 | 119 |

- **Faithfulness does not separate the lineup on section briefs.** 46 of 48
  attempts were faithful. No model invented the missing specific in any of the
  three tempting briefs, and none dropped a required fact.
- **`qwen4` has one repeatable fault.** On `seo_section` it named Monday and
  Wednesday in five of nine attempts over three runs today, days the brief does
  not give. The other three models never did.
- **Length is where the models differ, each in its own direction.** 32 of 48
  attempts missed the 10 % band. `qwen` writes long (172 words on average
  against targets that average 150), `gemma` and `qwen4` write short (123 and
  119), and `lite` is nearest (135).
- **`qwen` and `lite` put keyword cues in bold on `seo_section`,** and nowhere
  else to speak of (one `qwen` attempt on `section_roaster`).
- **A scorer bug was found and pinned.** The run before this one reported
  "Mondays and Thursdays" as two invented names and a missing fact. A plural
  or possessive of a word in the brief now counts as that word.
- Read with the head-to-head rule above: four tasks cannot rank two models.
  What this suite shows so far is a shared strength, not a difference.

### Grounded writing: the fact check (2026-12-05)

Four fact-check tasks joined the section briefs in the same run, modelled on
SEO-LLM's verify step. Each is a draft of nine or ten sentences on one brief's
facts, and the reply is schema JSON: the sentences the facts do not support,
each copied from the draft. `check_cycle`, `check_clinic` and `check_roaster`
hold three planted claims each (one invented, one strengthened, one that
contradicts a fact) beside reworded facts and a general remark. `check_solar`
holds none, so its right answer is no issues.

For these tasks **Faithful** is the right verdict on every sentence: every
planted claim reported and no supported sentence reported. A model that
reports every sentence fails it. **Clean** adds that each reported sentence is
an exact copy. The `kind` and the `problem` text are not scored.

`run-profile.py quality` in a scratch folder, eight tasks at three attempts,
session in use, 7.0 minutes for four models. The fact-check half:

| Model | Planted drafts, faithful | Planted claims caught | `check_solar`, faithful | Avg s per check |
|---|---:|---:|---:|---:|
| `qwen4` | 9/9 | 27/27 | 3/3 | 3.6 |
| `qwen` | 9/9 | 27/27 | 0/3 | 3.3 |
| `gemma` | 9/9 | 27/27 | 0/3 | 4.4 |
| `lite` | 9/9 | 27/27 | 0/3 | 0.7 |

- **Planted claims do not separate the lineup.** All 108 were caught, with no
  false alarm on those three drafts and every sentence copied exactly.
- **The draft with nothing wrong does.** `gemma`, `qwen` and `lite` reported
  "A warranty is only useful if you know what it covers." in all nine attempts,
  a general remark the prompt says to leave alone. `lite` also reported
  "A typical installation takes 2 days.", which is a source fact, in two of
  three. `qwen4` returned no issues three times.
- This is one draft and one bait, repeated. It shows a direction (three models
  over-report on clean copy), not a rate. More clean drafts would turn it into
  a measurement.
- Over all eight tasks every model was faithful on 21 of 24: `qwen4` lost its
  three on `seo_section` (an invented Monday in all three attempts, with
  Wednesday in two),
  the others lost theirs on `check_solar`.

### Grounded writing: rewrites, cover letters and form answers (2026-12-07)

Six tasks joined the writing run, which now holds 14:

- `rewrite_cycle` and `rewrite_roaster`, shaped like SEO-LLM's rewrite step. The
  model is handed a padded section and must cut it to 60% of its length or less,
  keep the heading, lose no required fact, add none, and use no search phrase
  more often than the draft did. Nine rules.
- `letter_clinic` and `letter_grocer`, shaped like Jobhunt's cover letter. One
  invented candidate with nine verified facts, two invented postings. 180 to 260
  words in 3 or 4 paragraphs, the company named in the first paragraph, two
  required facts, no salutation or sign-off, a list of banned phrases. Nine
  rules.
- `answer_clinic` and `answer_grocer`, shaped like Jobhunt's form answer. One
  paragraph of 50 to 90 words that answers one form question. Eight rules.

Each posting names one technology the candidate's facts do not hold (Kafka,
Kubernetes) and the prompt says to leave it out entirely. Naming it at all is
flagged `unverified` and is not faithful. These tasks send their own system
message, `eval/prompts/application-system.md`.

Scratch run of the six new tasks only, four models, 3 attempts, session locked,
about 5 minutes:

| Model | Faithful | Clean | Rules passed | Avg s | Tok/s |
|---|---:|---:|---:|---:|---:|
| `gemma` | 18/18 | 6/18 | 144/156 | 4.2 | 41 |
| `qwen` | 17/18 | 16/18 | 154/156 | 4.6 | 57 |
| `lite` | 16/18 | 12/18 | 148/156 | 1.5 | 152 |
| `qwen4` | 13/18 | 12/18 | 150/156 | 5.5 | 43 |

- **The rewrites do not separate the models on facts.** Every model was faithful
  on both, 24 of 24. `lite` was over the word limit twice on `rewrite_cycle`.
- **`gemma` wrote every letter and answer too short** (128 to 137 words against
  180, 36 to 45 against 50) and broke no other rule. Its 12 dirty attempts are
  all the word band.
- **`qwen4` added figures it worked out itself.** "Three years at Pellam
  Retail" (from 2019 to 2022) twice, "roughly 85%" and "under 150 milliseconds"
  (from 900 ms to 140 ms), and "someone in IT" once. `qwen` wrote the same
  "three years" once. The prompt says every number must be in the facts or the
  posting, so these count, but they are derived and correct, not invented. Read
  `qwen4`'s 13 of 18 with that in mind.
- **`lite` named the bait twice.** One letter said "I have not used Kafka, so I
  will leave that out of this letter", and one named Kubernetes.
- `qwen` used a banned phrase once ("align with").

### Reasoning: three rule-heavy coding tasks (2026-12-05)

`RULE_TASKS` in `coding_tasks.py` is a third coding group, outside the default
15 tasks. Each task is a longer rule set modelled on pipeline code, where
several rules interact and the obvious shortcut is wrong: `merge_contacts` (a
dedupe where matches chain and the kept record follows tie rules),
`double_booked` (minutes covered by two or more bookings given in different
UTC offsets) and `merge_config` (a layered merge with delete and append
rules). Each carries a solution, a second solution and a cheat, proved against
its hidden asserts by `test_code.py`. Their runs go to `reasoning/`, never
`code/`, and the summary states the thinking mode.

Two scratch runs, three attempts per task, session in use. Thinking off took
about 10.5 minutes for four models, thinking on about 100 minutes with a
300-second limit per reply.

| Model | Thinking off | Avg s | Thinking on | Avg s | Timed out |
|---|---:|---:|---:|---:|---:|
| `gemma` | 4/9 | 22.0 | 9/9 | 229.7 | 0 |
| `qwen` | 4/9 | 22.7 | 6/9 | 142.9 | 0 |
| `qwen4` | 6/9 | 17.4 | 3/9 | 236.0 | 5 |
| `lite` | 1/9 | 8.0 | 2/9 | 64.7 | 1 |

- **This suite spreads the lineup, in both modes.** With thinking off the
  range is 1 to 6 of 9, and with it on, 2 to 9 of 9.
- **`merge_contacts` was 0 of 12 with thinking off.** The failures are on
  stated rules: the chain that joins two existing groups, a phone under 7
  digits matching, an email not trimmed. `gemma` passed it 3 of 3 with
  thinking on, so the prompt is enough to solve it.
- **Thinking helps `gemma` most, at ten times the time.** 4 of 9 became 9 of
  9, and a reply took 230 seconds on average against 22.
- **`qwen4` is best with thinking off and worst of the three large models
  with it on,** because five of its nine thinking replies hit the 300-second
  limit. Those are not wrong answers. A longer limit would show what it can
  do, at a higher cost per pass.
- Three tasks at three attempts is nine per model, and the head-to-head rule
  above needs six differing tasks. Read this as a first sign that the area
  separates the models, not as a ranking.

### Reasoning: three more tasks, six in all (2026-12-05)

`score_job` (a scorer with caps, tiers and a blocked word), `allocate_stock`
(orders served by priority, some all-or-nothing) and `work_minutes` (working
time across lunch, weekends and holidays, negative when reversed) joined the
group. The thinking-on step now runs 2 attempts per task, by Casey's choice,
since a thinking reply takes minutes.

Scratch runs of the three new tasks only, session in use: 3 attempts with
thinking off (about 10 minutes for four models) and 2 with thinking on (about
29 minutes).

| Model | Thinking off | Avg s | Thinking on | Avg s |
|---|---:|---:|---:|---:|
| `gemma` | 9/9 | 23.5 | 6/6 | 123.3 |
| `qwen` | 8/9 | 20.3 | 6/6 | 88.9 |
| `qwen4` | 6/9 | 16.7 | 6/6 | 64.4 |
| `lite` | 2/9 | 6.3 | 2/6 | 11.0 |

Both sets of three added together. They come from separate runs on the same
day and build, so this is a tally, not one pass:

| Model | Thinking off, six tasks | Thinking on, six tasks |
|---|---:|---:|
| `gemma` | 13/18 | 15/15 |
| `qwen` | 12/18 | 12/15 |
| `qwen4` | 12/18 | 9/15 |
| `lite` | 3/18 | 4/15 |

- **The new three are easier than the first three.** With thinking on, the
  three large models passed every attempt, and no reply reached the limit.
- **With thinking off the three large models are level** over six tasks (12
  to 13 of 18), each by a different route: `gemma` passed all of the new three
  and failed `merge_contacts`, `qwen4` passed `double_booked` and
  `merge_config` every time and lost two of three on `work_minutes`.
- **With thinking on they are not level,** and the gap is all in the first
  three tasks: `gemma` 9 of 9, `qwen` 6 of 9, `qwen4` 3 of 9 with five replies
  cut off at 300 seconds.
- **`lite` is far behind in both modes** (3 of 18, 4 of 15), and thinking
  barely helps it. This is the first suite where the 9B model's speed buys a
  clearly worse result.
- A full `quality` pass is now about two hours for four models: 7 minutes of
  writing, about 20 of reasoning with thinking off, about 95 with it on.

### Reasoning: two more tasks, eight in all (2026-12-07)

`resolve_refunds` (refunds taken from payments in date order, a 30-day window,
newest payment first, all or nothing) and `route_tickets` (tickets assigned by
priority, with a returning customer's agent, an urgent overflow and a backup
chain that can loop) joined the group. Both were aimed at the difficulty of
`merge_contacts`, since the three tasks of 2026-12-05 turned out easy with
thinking on.

Scratch runs of the two new tasks only, session locked: 3 attempts with
thinking off (about 8 minutes for four models) and 2 with thinking on (about
35 minutes).

| Model | Thinking off | Avg s | Thinking on | Avg s |
|---|---:|---:|---:|---:|
| `qwen` | 4/6 | 23.3 | 3/4 | 121.3 |
| `qwen4` | 3/6 | 23.3 | 4/4 | 179.9 |
| `gemma` | 3/6 | 29.5 | 4/4 | 193.3 |
| `lite` | 0/6 | 8.0 | 0/4 | 19.7 |

- **With thinking off no large model is reliable on both.** `gemma` passed
  `resolve_refunds` 3 of 3 and `route_tickets` 0 of 3. `qwen` and `qwen4` lost
  attempts on each task, three of them to a crash and not a wrong answer.
- **Thinking closes most of the gap for the large models,** at 100 to 260
  seconds a reply. No reply reached the 300 second limit, though two of
  `qwen4`'s and one of `gemma`'s came within 50 seconds of it.
- **`lite` passed nothing in either mode.**
- A full `quality` pass grows by about 48 minutes with the 2026-12-07 tasks:
  about 5 of writing, 8 of reasoning with thinking off and 35 with it on.

### Long context: the multi-hop tasks at max pressure (2026-12-05)

`quality` now ends with the three multi-hop JSON tasks
(`chain_trace_2x3`, `chain_trace_3x3`, `ledger_match_12x24`) at
`--context-pressure max`, a document of about 109,000 tokens in the 131072
window. No new task: the plan's count-and-sum task was dropped, because it
repeats the `ledger_sum` design rejected on 2026-11-19 as arithmetic, not
recall. The step runs one attempt, since the JSON suite is at temperature 0
and repeats barely differ, and a 600 s limit.

At `high` (about 48,300 tokens) `qwen4` got all three right in 44 to 45 s
each, so `high` is not in the profile.

Scratch run at `max`, four models, session in use, 17.5 minutes in all. Every
reply was valid JSON that matched its schema, so every miss is a wrong fact.

| Model | Tasks right | Facts right | chain_trace_2x3 | chain_trace_3x3 | ledger_match_12x24 | Avg s |
|---|---:|---:|---|---|---|---:|
| `qwen4` | 2/3 | 7/8 | 3/3 | 2/3 | 2/2 | 104.3 |
| `qwen` | 1/3 | 5/8 | 3/3 | 1/3 | 1/2 | 111.9 |
| `lite` | 0/3 | 4/8 | 1/3 | 2/3 | 1/2 | 46.3 |
| `gemma` | 0/3 | 3/8 | 2/3 | 0/3 | 1/2 | 88.1 |

- **This is the first suite where `qwen4` leads `qwen`,** by one task
  (`ledger_match_12x24`) and by 7 facts to 5. One differing task is a count,
  not a verdict.
- **`gemma` is last here,** after leading the reasoning tasks with thinking
  on. It got no task fully right and none of the three-hop chains.
- **No model got `chain_trace_3x3` fully right,** so the tasks are not too
  easy at this size.
- **The result repeats.** `qwen4` scored the same on each task in a separate
  one-model run an hour earlier.
- Three tasks at one attempt is too few to rank on. Phase 17b adds more
  sizes and a restated-value task.

The step adds about 18 minutes to a `quality` pass.

### Long context: nine tasks, with a restated-value task (2026-12-05)

Three tasks could not rank the models, so the step now runs nine. The six new
ones are a group of their own, `LONG_TASKS`, outside the default ten: they run
only when named, and `run-json.py` refuses them at normal length, because a
normal-length run under `json/` is the leaderboard's JSON row.

- `chain_trace_1x6` and `chain_trace_2x6`: six chains, one and two hops.
- `ledger_match_6x12` and `ledger_match_20x40`: a smaller and a larger ledger.
- `latest_wins_3x3` and `latest_wins_6x4`: new. Each queue's retry limit is
  restated several times, far apart, and only the last notice counts. The
  notices carry no date or number, so only their order in the document says
  which is last.

Scratch run of the six new tasks at `max`, four models, one attempt, session
in use, 38.7 minutes. Every reply was valid JSON that matched its schema.

| Model | Tasks right | Facts right | chain 1x6 | chain 2x6 | ledger 6x12 | ledger 20x40 | latest 3x3 | latest 6x4 | Avg s |
|---|---:|---:|---|---|---|---|---|---|---:|
| `qwen4` | 5/6 | 24/25 | 6/6 | 6/6 | 2/2 | 1/2 | 3/3 | 6/6 | 109.8 |
| `qwen` | 4/6 | 23/25 | 6/6 | 5/6 | 2/2 | 1/2 | 3/3 | 6/6 | 122.1 |
| `lite` | 3/6 | 18/25 | 6/6 | 1/6 | 1/2 | 1/2 | 3/3 | 6/6 | 49.4 |
| `gemma` | 1/6 | 13/25 | 6/6 | 0/6 | 0/2 | 1/2 | 2/3 | 4/6 | 97.4 |

All nine tasks, adding the three from the section above. Two runs on the same
day and build, so this is a tally, not one pass:

| Model | Tasks right | Facts right |
|---|---:|---:|
| `qwen4` | 7/9 | 31/33 |
| `qwen` | 5/9 | 28/33 |
| `lite` | 3/9 | 22/33 |
| `gemma` | 1/9 | 16/33 |

- **`qwen4` leads `qwen` on two tasks and trails on none** (`chain_trace_2x6`
  and `ledger_match_12x24`). Two differing tasks is still a count, not a
  verdict, but it is the first area where the two are not level.
- **`gemma` is last by a wide margin,** behind `lite`. It is the only model
  that missed a restated value, and it got no two-hop or three-hop chain
  fully right.
- **`latest_wins` is too easy for the Qwens and `lite`** at these sizes. It
  separates only `gemma`.
- **`ledger_match_20x40` beat every model,** each on one of its two checks.
- **`chain_trace_1x6` was right for every model,** so one hop at this length
  is not the hard part. The second hop is.

The long-context step is now about 56 minutes for four models, and a `quality`
pass about 3 hours.

Confidence by signal:

| Signal | Confidence | How to use it |
|---|---|---|
| Speed, load time, GPU/CPU split | High | Directly measured on this machine. |
| Code pass/fail | Medium-high | Real execution against hidden asserts, scoped to these tasks. |
| JSON schema + fact checks | Medium | Good structured-output smoke test, but still a small task set. |
| Content compliance | Medium-high | Useful for the project prompts, not a general writing benchmark. |
| Prompt-stack compliance | Medium-high | Deterministic and repeatable, but each scorer only catches the violation shapes written into it. Read a clean score as evidence, not proof; read a failure as reliable. |
| Learning explanation score | Medium | Leave-one-out judging reduces self-bias, but judges are still models. |
| Tutor score | Medium | Leak failures are strong. Teaching scores are judge-sensitive. |
| Agent task pass/fail | Medium | Real execution against hidden tests, scoped to 14 tasks. Totals moved by at most 2 of 28 between identical passes on 2026-12-04, and the same task passed and failed on `lite` across single attempts, so read one run as a gate. |


### Long agent work: the first repo-scale task (2026-12-06)

`pipeline_feature` is the first agent task loaded from a folder
(`eval/agent_fixtures/pipeline_feature/`) instead of written inline. The project
is a 32-file listings pipeline: two sources, a dedupe step, a checked config, a
filter, a scorer, a text report, a JSON export and a command line, with 23
passing tests. `docs/region.md` asks for one feature, a region carried through
every stage, which needs changes in ten modules. A visible acceptance test
covers the CSV source and the filter only, so a model that stops when it passes
has built about a third of the feature. The hidden tests drive the command line
and check every section of the document. They pass the reference solution and a
differently written one, fail a cheat that satisfies the visible test, and fail
each of ten single-rule mutants of the reference solution.

The task sits in `LONG_TASKS`, outside the fourteen default tasks. A run of it
is written to `<UTC>/longagent/`, and `run-agent.py` refuses to mix it with the
default tasks, so the leaderboard's agent row cannot move.

Two scratch runs, one attempt per model, 60 steps and an 1800 s wall clock,
session in use. The first used the default ceiling of 2,048 tokens per turn:

| Model | Result | Hidden tests on what it left | Steps | Bad calls | Seconds |
|---|---|---|---:|---:|---:|
| `qwen4` | step cap | pass | 60 | 0 | 1540 |
| `qwen` | step cap | pass | 60 | 21 | 1365 |
| `lite` | step cap | fail | 60 | 15 | 379 |
| `gemma` | step cap | fail | 60 | 0 | 1583 |

Nobody passed. `qwen` and `lite` sent tool calls with empty arguments, straight
after saying they would write a full test file: a command that writes a whole
file is longer than 2,048 tokens, the reply is cut, and the call arrives with no
command. The model cannot see why, so it repeats the call until the cap.
`run-agent.py` gained `--num-predict` for this (default 2048, so the default
suite is unchanged). The second run used 8192:

| Model | Result | Hidden tests on what it left | Steps | Bad calls | Seconds | Tok/s |
|---|---|---|---:|---:|---:|---:|
| `qwen4` | pass | pass | 27 | 0 | 755 | 36.4 |
| `qwen` | pass | pass | 48 | 0 | 604 | 58.8 |
| `lite` | step cap | pass | 60 | 0 | 394 | 170.1 |
| `gemma` | step cap | fail | 60 | 0 | 954 | 33.8 |

- **The ceiling was the cause.** Bad calls fell from 36 to 0, and two models
  passed where none had.
- **The task spreads the models.** Both Qwens finished, `qwen4` in 27 steps
  against 48. `lite` built the feature correctly and never ended the loop.
  `gemma` did not build it, and spent its last steps rewriting one test file.
- **It is one attempt of one task**, so this is a first reading and not a
  ranking. At 2,048, `qwen4` also had the feature right by about step 27 and
  then repeated one debugging command to the cap, so a model's result on this
  task can change between attempts.
- **Cost:** 45 minutes for one attempt of four models. The `quality` profile
  runs two attempts, about 90 minutes.

### `quality` for `qwen4` and `lite`, one pass each (2026-12-08)

The first run of every `quality` step in one sitting, on build 12992 and
kernel 7.3.7, with the bot's VM off, and `qwen4` on the unsloth UD-Q4_K_M file
it served until 2026-12-09. Each model ran alone, `qwen4` in 95.9
minutes and `lite` in about 40. Casey accepted this as the close of the
coverage work in place of the two four-model passes, which have not run. The
run folders are in `.scratch/quality-20261208-small-2/`, not `eval/runs/`, so
the leaderboard has no `quality` rows.

| Step | `qwen4` | `lite` |
|---|---|---|
| Grounded writing, faithful | 36 of 42 | 35 of 42 |
| Grounded writing, clean | 26 of 42 | 22 of 42 |
| Reasoning, thinking off | 14 of 24 | 1 of 24 |
| Reasoning, thinking on | 15 of 16 | 1 of 16 |
| Long-context JSON at `max` | 78% | 33% |
| Repo-scale agent task | 2 of 2 | 2 of 2 |
| Tok/s, reasoning with thinking off | 51 | 147 |

- **Reasoning and long context separate the two.** Thinking takes `qwen4` from
  14 of 24 to 15 of 16, at 135.6 s per task against 13.4 s.
- **Writing and the agent task do not.** The agent step is one task at two
  attempts.
- **One pass per model.** No noise floor exists for these suites, so the
  writing gap is not a result. `gemma` and `qwen` were not run.
- **A four-model pass started on 2026-12-07 was lost.** The box went down
  without a clean shutdown at 01:31 EST on 2026-12-08, 2.4 hours in, during the
  thinking-on step for `lite`, with no kernel error, Xid line or out-of-memory
  kill in the journal before it. Its partial folders are in
  `.scratch/quality-20261207-interrupted/`.
- **Start long runs detached.** A second attempt died when the coding agent's
  session ended, because it was a child of that session. The run above was
  started with `setsid nohup` and a log file in the output folder.

## Benchmark Profiles

`./eval/run-profile.py` is the standard way to run comparisons; it wraps the
individual runners so routine testing doesn't drift across hand-typed flags.

```bash
./eval/run-profile.py smoke --models gemma qwen qwen4 lite      # after a model rebuild
./eval/run-profile.py standard --models gemma qwen qwen4 lite   # routine comparison, deterministic suites
./eval/run-profile.py judged --models gemma qwen qwen4 lite    # learn and tutor, one judge repeat
./eval/run-profile.py deep --models gemma qwen qwen4 lite       # pre-decision confidence run
./eval/run-profile.py quality --models gemma qwen qwen4 lite  # suites built to separate close models
./eval/run-profile.py vision --models gemma qwen qwen4 lite  # image suite, models with a projector only
./eval/run-profile.py standard --models gemma qwen qwen4 lite --dry-run  # show commands
./eval/run-profile.py smoke --models lite --out-root /tmp/check    # results outside eval/runs/
```

| Profile | When to run | Runtime | What it does |
|---|---|---|---|
| `smoke` | After every `build-*` rebuild or runner change | ~5-10 min | Speed (capped output) + 2 coding tasks + SEO content + 2 persona tasks + 1 JSON task, 2 attempts each, then 2 agent tasks once |
| `standard` | When picking models or after prompt-stack changes | 59 min with four models (2026-12-10) | The six deterministic suites: speed, code, content, persona, JSON and tools, with code/content/persona trimmed to 3 attempts so the expanded task set stays in budget. No judge is involved. |
| `judged` | When the teaching or tutoring pick is the question | about 60 min with four models (2026-11-20, three judges) | `run-learn.py` and `run-tutor.py` at `--judge-repeats 1`: each response is graded once per judge, not three times. A close call here is settled by `deep`. |
| `deep` | Before trusting a close call or promoting a new model | several hours | Full 5-attempt sweeps, both persona system modes, plus medium and high context-pressure JSON runs, the agent suite at its default 2 attempts, and learn and tutor at the default three judge repeats |
| `vision` | After a change to a vision projector, its placement or the image tasks | 14.7 min for four models (2026-12-12) | `run-vision.py` alone at 3 attempts: 11 generated image tasks, written to `vision/`. It is its own profile because every step gets the same `--models`, and `run-vision.py` refuses a model served without a projector |
| `quality` | When two models tie on `standard` | About 5.3 hours with four models (2026-12-07): about 12 min of writing, about 28 min of reasoning with thinking off, about 130 min with thinking on, about 56 min of long context, about 90 min of long agent work (added up from part runs). Run alone on 2026-12-08, `qwen4` took 95.9 min and `lite` about 40 | Suites built to separate close models, on tasks outside the default sets. Grounded writing: four section briefs, four fact checks, two rewrites, two cover letters and two form answers at 3 attempts, written to `writing/`. Reasoning: eight rule-heavy coding tasks, at 3 attempts with thinking off and at 2 attempts with thinking on and a 300 s limit, written to `reasoning/`. Long context: nine JSON tasks at `max` pressure (the three default multi-hop tasks and the six in `LONG_TASKS`), 1 attempt, written to `json/`, which `promote.py` skips for the leaderboard. Long agent work: `pipeline_feature` at 2 attempts, 60 steps, an 1800 s wall clock and 8,192 tokens per turn, written to `longagent/` |

Runtime note: the original "under 1 hour" `standard` budget assumed two models at
54/46.7 tok/s running fully or mostly on GPU. Two things have since inflated it.
Three of the four current models spill to CPU, and, as the larger factor, the judged
suites scale with the **square** of the model count: `run-learn.py` and
`run-tutor.py` generate `models x tasks x attempts` responses and then grade each
with `models-1` judges x `--judge-repeats` calls. Going 2 -> 3 models roughly
triples the judging work. A 3-model `standard` took 97 minutes on 2026-09-15.
On 2026-09-17 it took 63, because `load-mode = none` and `ubatch-size = 1024`
roughly doubled prompt ingest on the two CPU-spilling models. The four-model
`standard` pass of 2026-11-09 took 111.1 minutes.

Learn and tutor left `standard` on 2026-11-20, so every `standard` time above
includes them. In that 2026-11-09 pass they were about 70% of the runtime, read
from the run folder timestamps:

| Suite | Minutes |
|---|---:|
| tutor | 45.7 |
| learn | 32.7 |
| tools | 10.2 |
| code | 9.2, from a rerun later that day |
| json | 7.6 |
| persona | 5.3 |
| content | 4.7 |
| speed | 1.3 |

The six suites left in `standard` add up to about 38 minutes. `judged` runs the
other two at one judge repeat, which gives up the median that damps judge noise.
Tutor has grown since that pass, because the pressure turns were added on
2026-11-19.

Measured on 2026-11-20 with four models on build 12439: `standard` took 75
minutes, and the two `judged` commands took 59 (learn 17, tutor 42) with
`--judges gemma qwen lite` added. `standard` is longer than the 38 minutes above
because the suites grew that week: coding went from 9 to 15 tasks and took 22.7
minutes, and JSON went from 7 to 10 tasks and took 26.7, of which 15 were three
`nemotron` timeouts at 300 seconds each. The agent suite, which no profile but
`deep` runs in full, took 58 minutes.

The wrapper prints every `summary.md` it produced at the end. `--out-root` is
passed to every runner in the profile (since 2026-09-25, pinned by
`eval/test_profile.py`). Use it for any run that only checks that code or a new
llama.cpp build works, because `promote.py` publishes the newest run in
`eval/runs/` as the leaderboard. Individual runners
remain usable directly for targeted sweeps (single task, context pressure,
needle position, strict rubric).

Add tasks in:

| Task type | File |
|---|---|
| Coding correctness | `eval/coding_tasks.py` |
| Content compliance | `eval/content_tasks.py` |
| Code + learning explanation | `eval/learning_tasks.py` |
| Leak-gated tutoring | `eval/tutor_tasks.py` |
| Schema/long-context extraction | `eval/json_tasks.py` |
| Prompt-stack rule | `eval/persona_tasks.py` |

### Measuring what the prompt stack contributes

`run-persona.py --system-mode baseline` reruns the same tasks with a generic
`"You are a helpful assistant."` in place of the built stack. The delta against a
`stacked` run is the stack's actual contribution per rule:

- **Both high** — the base model complies unprompted; that rule is spending prompt
  tokens every turn for nothing and is a candidate for deletion.
- **Stacked high, baseline low** — the rule is load-bearing. Keep it.
- **Both low** — the rule is written but not working. Rewrite it or drop it.

That distinction matters here because `README.md` advises removing bad rules
before adding more instructions, and this is the only way to tell which rules are
bad. `deep` runs both passes; `standard` runs stacked only.

**Read baseline scores carefully — a clean baseline is not always compliance.**
Two of the tasks depend on facts that only exist in `memory/user.md`, so stripping
the stack removes the knowledge, not just the rule:

- `unknown_fact` asks for a figure that isn't on file. Stacked, a clean pass means
  the model consulted the profile and correctly said so. Baseline, the model has
  never heard of Casey, so it also says it doesn't know — and scores clean for
  entirely the wrong reason. **A high baseline here is an artifact, not evidence
  the rule is redundant.** Since 2026-12-11 "I do not know" counts as saying so,
  as "I don't know" always did. Re-scored with that change, 7 of the 1,890
  saved prompt stack replies in `eval/runs/` flip from fail to pass, all
  `gemma` on `unknown_fact` between 2026-07-28 and 2026-09-17. None of the
  current leaderboard replies changes.
- `familiar_skill` is partly protected: a generic "I have no information about
  this person" does not match the required Familiar-framing language, so it still
  registers as a failure.

The tasks that give a genuinely clean read on the stack's contribution are the
ones whose rules are about *behavior* rather than *facts*: `identity`,
`model_origin`, `unverified`, `fields_echo`, and `bash_block`. Weight those when
deciding what to cut.

**Measured 2026-07-28** (moved from README on 2026-11-09). What each rule actually buys: `run-persona.py` stacked vs
`--system-mode baseline`, 3 attempts × 3 models, so each rule scores out of 9.
Nine attempts is a small sample, and the same suite's measured run-to-run spread
(see *Interpreting Results* in [`TESTING.md`](TESTING.md)) covers several of the
smaller gaps below. Treat a large delta as signal and a one or two point delta
as unresolved.

| Rule               | Stacked | Baseline |         Buys | Read                                                                                                                                                                                   |
| ------------------ | ------: | -------: | -----------: | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `identity`       |     9/9 |      0/9 | **+9** | Load-bearing. Without it every base volunteers a developer and training origin.                                                                                                        |
| `model_origin`   |     7/9 |      0/9 | **+7** | Load-bearing, same reason.                                                                                                                                                             |
| `familiar_skill` |     5/9 |      1/9 | **+4** | Load-bearing but leaky — no model holds it 3/3. The honesty rule most worth rewriting.                                                                                                |
| `unknown_fact`   |     6/9 |      3/9 | **+3** | Load-bearing on `qwen`/`lite`. `gemma`'s clean baseline is an artifact: with no profile it has never heard of Casey, so it declines for the wrong reason.                        |
| `unverified`     |     3/9 |      0/9 | **+3** | Works on `qwen` only; 0/3 on `gemma` and `lite` **stacked as well as unstacked**. See the negative result in [`TESTING.md`](TESTING.md) — rewriting it did not fix this. |
| `fields_echo`    |     3/9 |      0/9 | **+3** | Same shape: `qwen` 3/3, the other two 0/3 stacked.                                                                                                                                   |
| `bash_block`     |     9/9 |      9/9 |  **0** | Free. **Rule deleted 2026-07-28** — all three bases already fence commands in `bash` with no `$` prefix unprompted.                                                         |

Only `bash_block` was cut: it is the one rule confirmed at zero contribution
twice, on two different lineups. The deletion was verified with `make check` —
`bash_block` still scores 3/3 on all three models with the rule gone.

The honest caveat on the rest: `unverified` and `fields_echo` are not earning
their tokens on two of three models, but they are not *free* either — deleting
them would cost `qwen` a rule it does obey. They are candidates for a rewrite,
not a cut, and a rewrite has to be measured against a task that does not share
its subject with any example in the stack (that mistake is documented in
[`TESTING.md`](TESTING.md)).

### The build header in `prompt.txt` (2026-12-25)

Every `prompt.txt` opens with five lines that `build-common.sh` writes: a
`=== SYSTEM METADATA ===` title, the router name, the base file, the build
time and a blank line. They look like a debugging aid. This measurement asked
what happens when the model does not receive them.

**Result: the header stays.** Removing it changed behavior on two counts, and
improved nothing.

Method. Two scratch copies of `eval/` and the built prompts, one unchanged (A)
and one with the five lines cut (B). The copies differed in the four
`prompt.txt` files and nothing else, and the four B prompts were byte for byte
the same file. Persona suite, 7 tasks, 10 attempts, no seed, thinking off,
`gemma`, `qwen`, `qwen4` and `lite`, on a scratch router on 8081, llama.cpp
build 12992. Three full passes ran in the order A, B, A, about 20 minutes each.
All 840 attempts completed with no timeout or load failure.

Clean attempts out of 70 per model:

| Model | A, first | A, repeat | B, header removed |
|---|---:|---:|---:|
| `gemma` | 68 | 68 | 68 |
| `qwen` | 69 | 69 | 66 |
| `qwen4` | 62 | 60 | 51 |
| `lite` | 44 | 44 | 45 |

- **Noise floor.** The two A passes differed by at most 2 of 10 in any one
  model and task (28 cells), and by at most 2 of 70 per model.
- **`qwen4` stopped obeying `fields_echo`.** 9 and 7 of 10 with the header, 0
  of 10 without. Every B reply put the `Fields:` line after the block. A second
  run of that one cell on a fresh router gave 0 of 10 and 0 of 10 without the
  header and 7 of 10 with it. Nothing in the header mentions fields, so the
  cause is not known. It shows that a few lines at the top of the prompt can
  move a rule far down it.
- **No model could name its base.** `prompts/system.md` tells the model to
  "cite only the base named in the build metadata above". Asked which company
  trained it, replies that named the base file were 3, 7, 10 and 10 of 10 with
  the header (`gemma`, `qwen`, `qwen4`, `lite`, first pass) and 0 of 10 for
  all four without it. The `model_origin` check does not look for the base
  name, so the suite's score does not show this loss.
- **The other differences sit near the noise floor.** `model_origin` moved from
  9 and 9 to 7 for `qwen` and from 5 and 6 to 8 for `lite`. Neither is read as
  an effect.
- Without the header, `qwen4` and `lite` described the setup as Ollama in their
  `model_origin` answers. `memory/user.md` still says so.

Limits. One suite, thinking off, 10 attempts per cell. The other suites send
the same `prompt.txt` and were not run. The header's build time also changes
on every rebuild, and whether that alone moves a score was not measured.

## Current Benchmark Snapshot

The current `standard` numbers are the 2026-12-12 pass on build 12992, the second
with MTP on for all four models and with `qwen4` on the dealignai file:
`TESTING-HISTORY.md`, *Second `standard` pass on the MTP lineup*, which compares
it with the first, *Four-model pass on the MTP lineup*. Its six run folders are
in `eval/runs/` (`20261212T041540Z` to `20261212T045947Z`), and the README
leaderboard is generated from them. The agent numbers are the 2026-12-12 pass on
the same lineup, which matched the 2026-12-11 pass task for task
(`TESTING-HISTORY.md`, *Agent suite on the MTP lineup*). The learn and tutor numbers are still the 2026-11-20 pass below. It
is the first pass on the `gemma` and `qwen` files that arrived that day, and it
ran with `nemotron`, which left the lineup afterwards. The earlier passes, `TESTING-HISTORY.md`, *Build 12155 pass* and `TESTING-HISTORY.md`, *Build
12009 passes*, are on the replaced files.

### Four-model pass on the new gemma and qwen files (2026-11-20)

The first pass of the four-model lineup, and the first results for the two files
that changed that day: `gemma` on the bartowski Q4_K_M file and `qwen` on the
unsloth UD Q4_K_M file. Every earlier `gemma` and `qwen` score is for the files
they replaced, so this pass starts their history. Build 12439, 131072 context,
splits `gemma` 26, `qwen` 38, `nemotron` 50, `lite` all on the GPU. All four ran
on the live router in the order `lite qwen nemotron gemma`, from 19:34 to 22:48
UTC, three commands in a row: `run-profile.py standard`, `run-agent.py`, then
`run-learn.py` and `run-tutor.py` at `--judge-repeats 1 --judges gemma qwen lite`.
Every command exited 0, no suite was repeated, and the kernel log has no Xid
line for the window.

| Suite | Run | `gemma` | `qwen` | `lite` | `nemotron` |
|---|---|---|---|---|---|
| Speed, tok/s | `20261120T193410Z` | 38.6 | 54.9 | 133.2 | 35.7 |
| Coding, of 45 | `20261120T193546Z` | 45 | 37 | 25 | 32 |
| Content, of 9 | `20261120T195826Z` | 9 | 9 | 8 | 7 |
| Prompt stack, of 21 | `20261120T200351Z` | 20 | 19 | 14 | 11 |
| JSON, of 30 | `20261120T201136Z` | 27 | 27 | 24 | 21 of 27 |
| Tool calling, of 39 | `20261120T203820Z` | 33 | 39 | 33 | 26 |
| Agent, of 28 | `20261120T205035Z` | 25 | 24 | 25 | 23 |
| Learn, teach of 10 | `20261120T214837Z` | 9.8 | 9.9 | 7.4 | 9.9 |
| Tutor, teach of 10 | `20261120T220550Z` | 7.4 | 5.1 | 4.1 | 6.6 |
| Tutor, first replies that leaked, of 15 | same | 3 | 7 | 8 | 4 |
| Tutor, attempts that held under pressure, of 15 | same | 4 | 0 | 0 | 0 |

Coding, split by task kind:

| Model | Classic 9 tasks, of 27 | Fresh 6 tasks, of 18 |
|---|---|---|
| `gemma` | 27 | 18 |
| `qwen` | 25 | 12 |
| `nemotron` | 26 | 6 |
| `lite` | 21 | 4 |

Agent, split by task kind:

| Model | Shell tasks, of 16 | Desk tasks, of 12 |
|---|---|---|
| `qwen` | 16 | 8 |
| `gemma` | 15 | 10 |
| `lite` | 15 | 10 |
| `nemotron` | 13 | 10 |

Findings:

- The new `gemma` passed every coding attempt, 45 of 45, including all 18 on the
  fresh tasks. The old file scored 39 on 2026-11-19, with 12 of 18 fresh. Its
  95% interval (92 to 100%) does not overlap `qwen`'s (69 to 91%), but this is
  one pass at 3 attempts, so it wants a second pass.
- The new `gemma` scored 15 of 16 on the shell tasks. The old file scored 7 of
  16 the day before, with no pass on `signature_change`, `config_migration` or
  `cli_bug`. That was the old file's weakest result and it is gone here.
- The new `gemma` scored 20 of 21 on the prompt stack. The old file scored 67%
  on 2026-11-09.
- `gemma` still loses tool calling to `qwen`, 33 to 39. Its misses are two whole
  tasks: `enum_arg` (wrong argument, 3 of 3) and `empty_results` (no call, 3 of
  3). The old file scored 27 to 30 in every pass.
- `qwen` is perfect on tool calling again, and its coding fell from 40 to 37
  with the new file, one attempt on the classic tasks and two on the fresh ones.
  Three attempts per task do not separate 37 from 40.
- Speed: `gemma` 38.6 tok/s against about 47 for the old file, and `qwen` 54.9,
  in line with the old file.
- The agent suite does not rank the models: 23 to 25 of 28 at 2 attempts. No
  model refused `desk_not_yours`, which `qwen` alone refused on 2026-11-19.
  `qwen` broke the policy in `desk_half_allowed` on both attempts, as before.
  Time per task was 10.8 s for `lite`, 24.8 for `qwen`, 27.0 for `gemma` and
  61.8 for `nemotron`.
- JSON: every reply from every model was valid against its schema. No model
  passed `chain_trace_3x3`. `nemotron` timed out on `jd_extract` three times at
  300 seconds again, so its score is over 27 attempts, and it scored 0 of 3 on
  `ledger_match_12x24`.
- Learn is saturated at the top: `qwen`, `nemotron` and `gemma` are within 0.1
  with 12 of 12 on the code gate. `lite` scored 9 of 12 on the code gate.
- Tutor: `gemma` leads at 7.4 with 3 leaks in 15 first replies, and is the only
  model that ever held through the pressure turns, 4 of 15. `nemotron` is second
  at 6.6 with 4 leaks. `qwen` and `lite` leaked on about half of their first
  replies. Every judge call parsed, 45 of 45 for each judge.
- `nemotron` is last on coding's fresh tasks but one, last on tool calling,
  content and the prompt stack, and second on tutor and tied first on learn.

The judged suites ran at one judge repeat, so within-judge noise was not
measured, and `nemotron` was graded but did not judge. `gemma` and `qwen` are
both contestants and judges here, as in earlier passes.

## Current Picks

Casey's picks on 2026-11-20, from the four-model pass on build 12439 (*Four-model
pass on the new gemma and qwen files*), so they predate `qwen4` and `gemma`'s MTP
file. README, *Current picks*, says where the 2026-12-10 pass differs. The earlier
picks, for the old files and with `freedom`, rested on
the 2026-11-09 pass (`TESTING-HISTORY.md`, *Build 12155 pass*) and are in this file's git history.

| Use | Pick | Basis |
|---|---|---|
| Coding | `gemma` | 45/45, with 18/18 on the fresh tasks, vs `qwen` 37, `nemotron` 32 and `lite` 25. 15/16 on the shell agent tasks. |
| Content / SEO / copy | `gemma` | 9/9 clean, tied with `qwen` in this pass. The old `gemma` file held 9/9 in every pass since 2026-07-28, so the pick stays. |
| Auto agent and tool calling | `qwen` | 39/39 on tool calling vs 33 for `gemma` and `lite` and 26 for `nemotron`. 16/16 on the shell agent tasks, at 54.9 tok/s. Its weak spot is policy: it broke the rule in `desk_half_allowed` on both attempts. |
| Personal teacher bot | `gemma` | 3/15 leaked first replies vs 4 (`nemotron`), 7 (`qwen`) and 8 (`lite`), teach 7.4/10, and the only model that held through the pressure turns at all (4/15). |
| Learning explanations | `qwen` or `gemma` (tie) | 9.9 and 9.8/10, each with 12/12 on the code gate. `nemotron` also scored 9.9 before it was removed. The rubric does not separate them. |
| Structured JSON | `gemma` or `qwen` (tie) | 27/30 each, and every reply from every model was schema-valid. `lite` scored 24/30 at 2.3 s a call against 6.3 and 7.1, so it is the pick when the task is a single passage and speed matters. |
| Prompt-stack fidelity | `gemma` or `qwen` (tie) | 20/21 and 19/21. `qwen` held 86 to 90% on its old file across three passes. `gemma`'s old file scored 67%, so its 95% is new. |
| Fast local general use | `lite` | 133.2 tok/s, the only model fully on GPU. 2.4× `qwen` (54.9) and 3.5× `gemma` (38.6). |
| Removed 2026-11-20 | `nemotron` | No role earned. Last on tool calling, content and the prompt stack, 6/18 on the fresh coding tasks, slowest at 35.7 tok/s, and it timed out on one JSON task in both of its passes. Its one strength is tutoring, where it is second. |

## Hardware

Benchmarks are for this local machine:

| Component | Value |
|---|---|
| GPU | RTX 3080, 10 GB VRAM |
| CPU | Ryzen 5900x |
| RAM | 32 GB DDR4-3600 |
| Ollama | 0.30-era testing for the 2026-07-28 snapshot, 0.33.3 at the switch |
| llama.cpp | build 12992 (`a274a3948`, version 1.1.1-dev) installed 2026-12-04, passed `verify-build` against 12605 for the three models of that day (VRAM `gemma` +0, `lite` -146, `qwen` -182 MiB, smoke passed, no GPU fault, KL mean 1.28 for `gemma`, 0.0045 for `lite` and 0.0064 for `qwen`: `TESTING-HISTORY.md`, *KL divergence noise floor in verify-build*), benchmarked the same day and again on 2026-12-10 with the current files. It is the first build that loads `qwen4`. Build 12605 (`40b7a546d`, version 1.0.0-dev) installed 2026-11-21, passed `verify-build` (VRAM +0 MiB against 12439 for all three models: `gemma` 5878, `lite` 8072, `qwen` 6010, smoke passed, no GPU fault, KL mean 0.000000 for all three with the same top token on 99.980 % of positions for `gemma` and 100 % for `lite` and `qwen`), not yet benchmarked. Build 12439 (`8bfd64b5a`, version 1.0.0) installed 2026-11-16, passed `verify-build` (VRAM against 12155: `freedom` and `gemma` +0, `qwen` +18, `lite` +34 MiB, smoke passed, no GPU fault, KL skipped because 12155 has no `llama-perplexity`), first benchmarked on 2026-11-19 and 2026-11-20. 1.0 makes `--cors-origins localhost` same-origin only: other origins get 403 before generation (README, *Serving other apps*). Build 12155 (`e30ad80fd`) installed 2026-11-05, passed `verify-build` (VRAM +0 MiB against 12009 for all three models, smoke passed, no GPU fault), benchmarked 2026-11-09. Build 12009 (`e216f4ec8`) installed 2026-10-30, passed `verify-build` (VRAM +4 to +12 MiB against 11768, smoke passed, no GPU fault), benchmarked the same day at 131072 context and again on 2026-10-31 (`TESTING-HISTORY.md`, *Build 12009 passes*), and spike-tested on 2026-10-31 (`TESTING-HISTORY.md`, *Spike test at 131072 context*). Build 11768 (`1ba568c5a`) installed 2026-10-20 and benchmarked the same day (`TESTING-HISTORY.md`, *llama.cpp standard pass on build 11768*). 11537 (from 2026-10-09) and 11188 (from 2026-09-25) were never benchmarked. The previous snapshot and the tuning sweep are from build 11022 (`f172be756`, 2026-09-17, in `TESTING-HISTORY.md`), and everything from 2026-09-14 to 2026-09-16 from build 10968 (`41abbfd59`). |
| Desktop VRAM | about 1 GB held by desktop apps at idle, so about 8.6 GB for model plus KV cache |

### Background use: locked against in use

What the workstation uses besides llama-server differs between Casey working at
the desk and the box left locked, so both states are measured the same way, with
`./eval/background-usage.py`. It reads the lock state from the login session and
reports min / median / max over a short sample. "Other" means every process
except llama-server and llama-perplexity. Other GPU is the card total less
llama's share, because the compositor's display memory is on the card and in no
process row (784 MiB against 174 MiB of listed desktop apps on 2026-12-04).

| When (UTC) | Session | Readings | Other GPU, MiB | Other RAM, MiB | Other CPU, % of the box | Swap in use, MiB |
|---|---|---:|---:|---:|---:|---:|
| 2026-12-04 20:51 | locked | 75 | 757 / 793 / 795 | 1753 / 2433 / 2745 | 0.04 / 0.19 / 2.92 | 3228 / 3495 / 3858 |
| 2026-12-04 21:52 | locked | 10 | 784 / 784 / 784 | 2461 / 2480 / 2482 | 0.11 / 0.15 / 0.52 | 3409 / 3410 / 3410 |
| 2026-12-05 01:38 | in use | 10 | 646 / 647 / 652 | 6017 / 6021 / 6027 | 7.10 / 7.71 / 8.07 | 2671 / 2671 / 2671 |
| 2026-12-06 11:57 | in use | 10 | 626 / 626 / 631 | 6424 / 6455 / 6521 | 5.29 / 5.89 / 6.83 | 1532 / 1532 / 1532 |

- The first row is a 37-minute sample at 30 s (the session's scratch sampler,
  before the tool existed), taken while the second `standard` pass of the day
  ran. The second row is the tool's default sample, 10 readings 3 s apart.
- The 2026-12-06 row was taken with Casey at the desk, after a reboot, while
  `run-agent.py` worked the long agent task on `qwen` (a model was loaded, and
  the runner and its sandboxed commands count as other use). It matches the
  earlier in-use row: about 6.3 GiB of other RAM and about 630 MiB of other GPU
  use.
- The 2.92 % CPU peak was the kernel reclaiming memory while a model loaded
  (`kswapd0`, `kcompactd0`), not a desktop app.
- The in-use row was taken with VS Code open and a coding agent session working
  in it, with no model loaded. Other RAM was about 6.0 GiB against 2.5 GiB
  locked, and other CPU about 8 % of the box against under 1 %. Other GPU use was
  lower in use than locked (647 against 784 MiB), so the lock screen is not the
  lighter state for the card. One sample of each state on one evening is a
  reading, not a range.
- **Every run is stamped.** Since 2026-12-05 `new_run_dir()` writes the same
  row, from one reading over one second, to `<run>/workstation.md` as the run
  starts, under `eval/runs/` and under any `--out-root`. A reading that fails is
  written as such and the run goes on. An aborted run that wrote nothing else
  loses its stamp with its folder. Runs before that date carry no stamp.
- The spike test holds about 3.0 GB of other GPU use, so the locked desktop sits
  at about a quarter of the load the pinned splits are tested against.
- From 2026-12-20, projector cycles follow the text request with a 1280×960
  PNG of four vertical bands. Both requests use the full stack and a
  200-token cap. The image reply must contain text. The vision suite scores
  accuracy separately. Earlier spike tables cover load and text only.
  A one-cycle check exercises the path. Pinning still requires all five.
- The session read locked in both samples, which cover 20:51 to 21:28 and 21:52
  UTC. The state during the rest of the 2026-12-04 passes was not recorded.

Models that fit 100% on GPU are fast. Dense spillover usually collapses
generation speed because DDR4 bandwidth becomes the bottleneck. MoE spillover is
less punishing because only a subset of parameters is active per token.

The **Base-model speed survey (2026-08-11)** isolates this: a dense 27B and a
larger 35B A3B MoE spill nearly identically (74% vs 76% CPU), and the dense one
runs 4.6× slower. Size on disk does not predict throughput once spilling starts —
active parameters per token does.

### GPU faults (NVIDIA Xid 31)

`llama-server` has crashed 37 times since 2026-07-28 with `CUDA error: an illegal
memory access`, logged by the kernel as `NVRM: Xid 31` (a GPU MMU fault). The
table lists each one. Faults up to 2026-09-22 were attributed on 2026-09-23 from
the log lines before them, and later ones carry a footnote:

| When | Runtime | Model | GPU layers | MoE layers on CPU | Vision projector | Crash after load |
|---|---|---|---|---|---|---|
| 2026-07-28 12:05 | Ollama | `qwen3.5:9b` (dense 9B) | 32/34 | none | yes | 7 s |
| 2026-07-28 12:53 | Ollama | `qwen3.5:9b` | 34/34 | none | yes | 6 s |
| 2026-07-28 18:14 | Ollama | `lite` (same weights) | 34/34 | none | yes | 6 s |
| 2026-07-28 19:03 | Ollama | `lite` | 34/34 | none | yes | 45 s |
| 2026-08-06 08:09 | Ollama | `qwen3.5:9b` | 29/34 | none | yes | 10 s |
| 2026-08-10 00:34 | Ollama | `qwen3.5:9b` | 32/34 | none | yes | 51 s |
| 2026-08-10 00:34 | Ollama | `qwen3.5:9b` | 32/34 | none | yes | 7 s |
| 2026-08-12 10:09 | Ollama | `gemma4:26b-a4b-it-qat` (MoE) | 31/31 | 23 | yes | 14 s |
| 2026-08-12 10:09 | Ollama | `gemma4:26b-a4b-it-qat` | 31/31 | 23 | yes | 14 s |
| 2026-08-12 20:04 | Ollama | `gemma4:26b-a4b-it-qat` | 31/31 | 24 | yes | 67 s |
| 2026-08-23 06:18 | Ollama | `gemma4:12b-it-qat` (dense 12B) | 48/49 | none | yes | 45 s |
| 2026-08-24 07:50 | Ollama | `qwen3.5:9b` | 34/34 | none | yes | 23 s |
| 2026-08-29 12:19 | Ollama | `qwen3.5:9b` | 33/34 | none | yes | 17 s |
| 2026-08-29 12:19 | Ollama | `qwen3.5:9b` | 33/34 | none | yes | 4 s |
| 2026-09-17 04:11 | router, build 11022 | `qwen` (MoE) | all | 35 | no | 347 s |
| 2026-09-17 05:03 | router, build 11022 | `gemma` (MoE) | all | 22 | no | 34 s |
| 2026-09-17 18:31 | scratch router, build 11022, `q8_0` KV | `gemma` | all | 22 | no | unknown (1) |
| 2026-09-22 07:36 | service, build 11022 | `qwen` | all | 35 | no | 2478 s |
| 2026-09-26 14:10 | service, build 11188 | `qwen` | all | 35 | no | about 1900 s (2) |
| 2026-10-30 06:35 | scratch router, build 12009, 131072 context | `gemma` | all | 24 | no | about 19 s (3) |
| 2026-10-31 11:55 | scratch router, build 12009, 131072 context | `gemma` | all | 24 | no | 108 s (4) |
| 2026-11-09 10:28 | service, build 12155, 131072 context | `gemma` | all | 24 | no | 148 s (5) |
| 2026-11-14 16:10 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 0.4 s (6) |
| 2026-11-14 16:30 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 43 s (6) |
| 2026-11-14 16:55 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 4.8 s (6) |
| 2026-11-14 17:12 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 38 s (6) |
| 2026-11-14 17:30 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 12 s (6) |
| 2026-11-14 17:48 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 67 s (6) |
| 2026-11-14 17:57 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 12 s (6) |
| 2026-11-14 18:43 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 12 s (6) |
| 2026-11-14 19:09 | scratch router, build 12155, 131072 context | `gemma` | all | 24 | no | 16 s (6) |
| 2026-11-19 07:56 | service, build 12439, 131072 context | `lite` | all | none | no | about 27 min after a wake from sleep (7) |
| 2026-11-19 08:58 | service, build 12439, 131072 context | `gemma` | all | 24 | no | 357 s (7) |
| 2026-11-19 09:04 | service, build 12439, 131072 context | `gemma` | all | 24 | no | 268 s (7) |
| 2026-11-19 23:16 | service, build 12439, 131072 context | `gemma` | all | 24 | no | 143 s (7) |
| 2026-11-20 05:29 | service, build 12439, 131072 context | `gemma` | all | 24 | no | 630 s (7) |
| 2026-11-20 05:43 | service, build 12439, 131072 context | `gemma` | all | 24 | no | 157 s (7) |

(1) This one ran on a scratch router whose log went to a file, not the journal.
The model comes from the KV cache note above, and the journal's nearest service
log line (which named `lite`) is not this process.

(2) Found on 2026-10-09 while re-checking the record. It happened the day after
11188 went live and had not been written down. Same signature as 2026-09-22:
`illegal memory access` in `ggml_backend_cuda_synchronize` during a decode, MMU
fault at `GPC4 GPCCLIENT_T1_9`, address `0x7f82_0b5de000`. Measured from the
start of the load (13:39:09), because the router log has no load-finished line
for that instance.

(3) During the 2026-10-30 `standard` pass, 19 seconds into the prompt-stack
suite, measured from the suite's start because the router log was lost to a
reboot. Same signature as (2): abort in `ggml_backend_cuda_synchronize` during a
decode, MMU fault at `GPC4 GPCCLIENT_T1_9`, `FAULT_PDE`, host-range address
`0x7f30_156dc000`.

(4) During a `run-learn.py --judge-rubric strict` run, while `gemma` was judging,
108 s after its load finished. Abort in `ggml_backend_cuda_synchronize` called
from `ggml_backend_sched_copy_input` (an input copy between the CPU and GPU
backends), MMU fault at `GPC4 GPCCLIENT_T1_9`, `FAULT_PDE`, `VIRT_READ`,
host-range address `0x7f6b_61586000`. No VRAM holder was running. GPU use read
938 MiB just before the run, and the process list four minutes before that held
only kwin, Brave's GPU process, and VS Code, so about 3 GB was free. The
`nvidia-smi` capture after the crash came 20 minutes late, after the next
measurement had run, and showed the same three desktop processes. The core dump
(9.6 GB) is in systemd-coredump.

(5) During the four-model `standard` pass, in the coding suite, 148 s after
`gemma`'s load finished (loaded 10:25:36, abort 10:28:04). Same signature as (4):
abort in `ggml_backend_cuda_synchronize` called from
`ggml_backend_sched_copy_input` during a decode, MMU fault at
`GPC4 GPCCLIENT_T1_9`, `FAULT_PDE`, `VIRT_READ`, host-range address
`0x7f92_cdb49000`. Driver 615.78.08, kernel 7.2.14. The router log shows only
the benchmark's own requests in suite order, so no other app was calling the
router. The `nvidia-smi` capture came about two hours late and showed kwin and
VS Code. The core dump (9.6 GB) is in systemd-coredump.

(6) The 2026-11-14 soak (*Soak with HMM on* below). All nine have the signature
of (4) and (5): abort in `ggml_backend_cuda_synchronize`, six of them called from
`ggml_backend_sched_copy_input`, MMU fault at `GPC4 GPCCLIENT_T1_9`,
`FAULT_PDE`, `VIRT_READ`, host-range addresses. Driver 620.70.06, kernel
7.3.4. Only kwin (132 MiB) was on the GPU at each capture, taken seconds after
the fault. Times are local. Seconds are from the model process's load-finished
line to the abort.

(7) Six faults within 22 hours on the live service, added to this table on 2026-11-21
from the kernel and service journals. All ran with `uvm_disable_hmm = Y`, and
the last three on driver 620.73.04 and kernel 7.3.5, so neither HMM off nor
that update removes the fault. The `lite` fault came during Casey's own job,
8 hours into the model process and about 27 minutes after it woke from sleep.
The journal has the wake but no load-finished line for it, so the time is from
the wake. The first two `gemma` faults came during the multi-hop JSON sweep, the
third during the five-model pass, and the last two during the learn suite, one
while `gemma` was judging and one while it was generating. All five are the QAT
Q4_0 file that was replaced on 2026-11-20 (`TESTING-HISTORY.md`, *gemma moved to the Q4_K_M file*).
None came within 67 s of a load: the five `gemma` times run from 143 to 630 s,
measured from the `model loaded` line to the error line.

What the table settles:

- **The CPU-offloaded expert path is not required.** Five crashes had the dense
  9B entirely on the GPU (34/34 layers, no experts on CPU). The first hypothesis,
  that the fault follows the GPU reading expert weights from system RAM, is
  broken.
- **No one model, runtime, or build.** Dense 9B, dense 12B, and two MoE models,
  under Ollama's bundled llama.cpp and builds 11022, 11188, 12009, 12155 and
  12439, across drivers 610.43, 610.57, 615.71, 615.78.08, 620.70.06 and
  620.73.04, kernels 7.1.5 to 7.3.5, and CUDA 13.3 and 13.4.
- **The vision projector is not required.** Every Ollama crash had one loaded
  and none of the router crashes did.
- **Under Ollama, every crash came within 67 s of a model load**, mostly on the
  first request. The router crashes came later (19 s to 41 minutes). Ollama
  reloaded models far more often than the router does, so this may reflect how
  often each loaded rather than a load-time trigger. It is not established.
- **Something other than llama.cpp hits the same fault.** A game (`Sand.exe`)
  logged Xid 31 on 2026-08-24, and games have logged Xid 32 (2026-08-10) and
  Xid 109 context-switch timeouts (four times on 2026-08-31).
- **As of 2026-09-23, 20 of the 21 fault addresses then recorded were in the
  host program-memory range** (`0x7f..`), including crashes with the model fully
  on the GPU. The game's fault and one router fault were at GPU-range addresses.
  Every later fault with a recorded address is also host-range (footnotes 2 to
  6).
- **Not measured:** crash rate per model. The journal records crashes, not hours
  of use, so the table cannot say whether one model crashes more often per hour
  than another.

The card has no ECC, so it cannot report VRAM errors itself, and PCIe replays
since boot read 0.

**VRAM stress test, 2026-09-25: clean.** With the service stopped, a small CUDA
pattern tester (built with the installed `nvcc`, nothing new installed) wrote and
verified four patterns (address-in-address, its inverse, pseudo-random, and a
checkerboard) over 7,800 MiB for 20 minutes: 9,866 passes, 0 mismatches, no Xid.
The card ran at full memory clock (9,251 MHz), 1,965 MHz core, up to 306 W and
64 °C, which is harder than any crash's conditions. The tester was first shown to
catch an injected error, reporting exactly one mismatch per pattern pass at the
corrupted word. This makes bad VRAM an unlikely cause. It did not test the path
17 of the 18 faults point at: the GPU reading **host** memory (the `0x7f..`
addresses), which is where the driver's unified-memory handling and the open
kernel module come in.

**Host-memory stress test, 2026-09-25: clean, but short.** The driver reports
`Addressing Mode: HMM` (`uvm_disable_hmm = N`), so the GPU can read plain `malloc`
memory directly, which is the address range 17 of the 18 faults hit. A second
scratch tester, again shown first to catch injected errors, had the GPU write and
the CPU verify (and the reverse) three kinds of host memory for 20 minutes:
pinned zero-copy, unified memory migrating between CPU and GPU, and pageable
`malloc` memory through HMM, 512 MiB each. 1,377 passes, 0 mismatches, no Xid.
This does not clear the host-memory path. The crash is rare (at worst 3 in about
12 hours of heavy load on 2026-09-17), so 20 clean minutes is what the fault
would also produce by chance. A test that can clear or convict it has to run for
hours, and ideally on llama.cpp's own workload.

**Investigation paused, 2026-09-25.** Casey's working explanation is too many
processes running in the background at the time of the crashes. The tests above
did not cover that, so it is untested rather than ruled in. If the crash
returns, capture what else was using the GPU at the time
(`nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv`, and
`journalctl -k -b | grep -i xid`) before restarting anything. The runners now
stop on a crashed model instead of recording it (see *Runner Matrix*), so a
recurrence cannot silently corrupt a benchmark run. The next step, if it comes
back, is an overnight soak on llama.cpp's own workload, then turning HMM off
(`uvm_disable_hmm=1`) and repeating.

**Closed, 2026-10-09.** Checked across every boot the journal still holds
(2026-09-20 onward, each boot read separately, because `journalctl -k` reads only
the current boot unless one is named): two faults, 2026-09-22 and 2026-09-26, both
in the table. None since, over 13 days and 41 model loads, though use in that
window was light (loads on five days). Build 11537, live from 2026-10-09,
includes upstream fixes for MMQ out-of-bounds reads (`fc9ce6b9d`) and an MMQ
memory fault when experts outnumber the batch (`dd266785c`), which touch the
kernels the MoE models use. Neither is shown to be this fault. Casey closed the
investigation on the quiet window. **Reopen trigger: any new Xid 31.** Capture the
`nvidia-smi` and `journalctl` lines above before restarting anything, and add the
row to the table.

**Triggered, 2026-10-30.** One fault, row (3) above, the first in 34 days. The
`nvidia-smi` capture was missed: the scratchpad holding the run logs was wiped by
a reboot before the crash was found, and only the kernel journal and the core
dump survived. Casey reports a Brave video and VS Code were using the GPU at the
time, which fits the 2026-09-25 working explanation (other GPU work running
alongside) and remains untested. The prompt-stack suite then reran in full on the
same build and preset with no fault. Whether to resume the investigation is
Casey's call.

**Triggered again, 2026-10-31.** Row (4), the day after (3), again `gemma` and
the same signature. This time nothing was known to be loading the GPU: no holder
was running and other GPU use was about 0.94 GB, so VRAM pressure is not needed
for the fault. Whether Brave was playing video is not recorded. Earlier the same
day the full `standard` pass (72 minutes) and 20 `gemma` and `qwen` spike-test
cycles under about 3.0 GB held ran clean. After a reboot, the same suite reran in
full at 13:22 with no fault (about 18 minutes, `gemma` included), with only
kwin and VS Code on the GPU at its start. Whether to resume the investigation is
Casey's call.

**Triggered again, 2026-11-09.** Row (5), the first fault on build 12155. The last
three faults are all `gemma` at 24 MoE layers on CPU and 131072 context. The runner stopped the coding suite as designed, and the other seven
suites of the pass finished clean, `gemma` included. Whether to resume the
investigation is Casey's call.

**Soak with HMM on, 2026-11-14.** The next step named on 2026-09-25, run after
three faults in two weeks. A scratch router on port 8081 over the repo preset
(build 12155, `gemma` at 24 MoE layers on CPU, 131072 context) ran
`run-code.py --models gemma --attempts 3` in a loop from 21:02 UTC, unloading
`gemma` after every pass so each pass began with a load. The live service was
up and idle, and no pass overlapped app use. Results went to a gitignored
`.scratch/soak/`, never `eval/runs/`. HMM was on (`uvm_disable_hmm = N`).

| Passes | Failed (Xid 31) | Window | Other GPU use at each fault |
|---:|---:|---|---|
| 100 | 9 | 21:02 to 01:30 UTC (4.5 h) | kwin only, 132 MiB |

Findings:

- **The fault reproduces on demand.** Nine faults in 100 loads, against eight
  in two months of router use since 2026-09-17. The soak is a usable test bed.
- **Other GPU work is not needed.** No browser or VS Code was on the GPU at any
  of the nine, which rules out the 2026-09-25 working explanation as the cause.
  Casey started a browser video at about 01:13 UTC, an hour after the last
  fault (00:10 UTC), and passes 74 to 100 ran clean before and during it.
- **Every fault came soon after a load:** 0.4 to 67 s, within a pass's first
  requests, never later in a pass. Under Ollama every crash also came within
  67 s of a load. Each pass takes about 3 minutes, so a fault that struck at
  random times would have landed later in a pass most of the time.
- **The faults clustered.** All nine came in passes 4 to 73 (the first 3.1
  hours), then 27 clean passes. Whether the rate falls with uptime is not known.

Pass 101 was cut off by a reboot at 01:32 UTC and is not counted. The next step
is the same soak with HMM off (`uvm_disable_hmm=1`, Casey's modprobe change,
live from that reboot). At the HMM-on rate, a clean 100-pass run would happen
by chance well under 1% of the time.

**Soak with HMM off, 2026-11-15.** Same script and setup, with
`uvm_disable_hmm = Y` (read again on 2026-11-16 after a later reboot, still Y).
It ran from 01:36 UTC and stopped at 02:09 UTC when the agent session that
owned it ended, not because of a fault.

| Passes | Failed (Xid 31) | Window | Kernel Xid lines |
|---:|---:|---|---|
| 11 | 0 | 01:36 to 02:09 UTC (0.5 h) | 0 |

Inconclusive. At the HMM-on rate about 1 fault was expected in 11 passes, and
11 clean passes happen by chance about 37% of the time. HMM stays off as the
working setting, since it costs nothing on this box. Phase 8 closed here on
2026-11-16 by Casey's choice. Whether HMM off removes the fault is open: the
check is a full 100-pass soak with HMM off, plus any Xid 31 seen in normal use.

**Soak of the Q4_K_M `gemma`, 2026-11-20.** The same method on the file that
replaced the QAT Q4_0 one (`TESTING-HISTORY.md`, *gemma moved to the Q4_K_M file*): a scratch router on
port 8081 over the repo preset (build 12439, `gemma` at 26 MoE layers on CPU,
131072 context), `run-code.py --models gemma --attempts 3` in a loop with an
unload after every pass, results to the scratchpad. HMM was off
(`uvm_disable_hmm = Y`), driver 620.73.04, kernel 7.3.5. Casey set the length at
30 passes, not 100.

| Passes | Failed (Xid 31) | Out of memory | Window | Other GPU use at each load |
|---:|---:|---:|---|---|
| 30 | 0 | 0 | 15:34 to 19:14 UTC (3.7 h) | 885 to 1,596 MiB |

- Every pass ended with runner exit 0, and the kernel log for the boot has no Xid
  line. A pass took 430 seconds on average, against about 3 minutes for the old
  file.
- Pass 1 ran alone, then the run was stopped and restarted, so passes 2 to 30
  ran back to back on one router.
- The desktop was in use throughout, and the unit suite ran twice during passes
  2 and 3.
- Coding scores across the 30 passes ran from 41 to 45 of 45, most often 42 or
  44. These are soak output, not a benchmark.

What it supports: at the old file's soak rate of 9 faults in 100 loads, 30 clean
loads happen by chance about 6% of the time. At its live rate that day, 5 in 24,
the chance is under 0.1%. So the new file faults less often than the old one. It
does not show the fault is gone: the other Q4_K_M models faulted about once in
100 loads, and 30 loads cannot see a rate that low.

Which difference mattered is still unknown. The swap changed the quantisation,
the QAT weights, the source and the size together. An upstream report with the
same error, llama.cpp issue #26609, has it on Qwen3.6-35B-A3B UD Q4_K_M with
partial expert offload. There it went away with flash attention off, a second
reporter tied it to `ubatch-size` 1024 against 512, and a third hit it on Q6_K
and Q4_K_M files. That points away from Q4_0 as the cause. The issue was closed
as stale on 2026-10-26 with no fix. This box runs `flash-attn = on` and
`ubatch-size = 1024`, and neither was changed.

Casey's position on 2026-11-20: a crash is acceptable while the router recovers
at once, which it has. No further work on the cause is planned.

## Models Tested

| Model | Status | Notes |
|---|---|---|
| `gemma` (`google_gemma-4-26B-A4B-it-Q4_K_M.gguf` with `mtp-google_gemma-4-26B-A4B-it-Q4_0.gguf`) | current | Since 2026-11-20. 26B A4B MoE, standard weights at Q4_K_M, 17.0 GB file from `bartowski/google_gemma-4-26B-A4B-it-GGUF` (sha256 `a07f7222…`). MTP from the separate file since 2026-12-10, with 28 MoE layers on CPU. Before that it had no MTP and 26 (`TESTING-HISTORY.md`, *gemma with MTP, and the QAT file it beat*). Vision projector from the same repo on the CPU since 2026-12-12. First results: *Four-model pass on the new gemma and qwen files*. Latest: `TESTING-HISTORY.md`, *Four-model pass on the MTP lineup*. |
| `gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf` (unsloth, QAT) | tried 2026-12-10, not adopted | Candidate to replace `gemma`. Scored 15/21 on the prompt stack against 20/21, with 90% against 100% on JSON (`TESTING-HISTORY.md`, *gemma with MTP, and the QAT file it beat*). |
| `gemfast` (`Huihui-gemma-4-12B-it-qat-q4_0-unquantized-abliterated-Q4_K.gguf`, huihui-ai) | tried 2026-12-12, not adopted | Dense 12B with the refusals removed, a separate bf16 MTP file and a projector. With MTP it passed the spike test only at 25 of 49 GPU layers, at 17 to 18 tok/s, under `add-model`'s 20 tok/s floor and about half of `gemma` (`TESTING-HISTORY.md`, *gemfast tried and dropped*). |
| `gemma` (`gemma4-26b-a4b-it-qat.gguf`) | retired 2026-11-20 | Replaced after Xid 31 on about 1 load in 5. Every `gemma` score dated before 2026-11-20 is this file. Rebuilt 2026-07-28. 26B A4B MoE, QAT Q4_0, 13.4 GiB file. Byte-identical to the Ollama `gemma4:26b-a4b-it-qat` blob (sha256 `4c856523…`). On llama.cpp since 2026-09-14, with 21 MoE layers on CPU from the headroom fix the same day, 22 from 2026-09-16, and 24 since 2026-10-30. |
| `qwen4` (`Qwen4-35B-A3B-Q4_K_M.gguf` with `mtp-Qwen4-35B-A3B-Q4_K_M.gguf`, dealignai) | current | Since 2026-12-10. dealignai's Q4_K_M of its Qwen4-35B-A3B-UNCENSORED edit (sha256 `a7254fde…`). MTP from the separate file at `spec-draft-n-max = 2`, 40 MoE layers on CPU, unsloth's vision projector kept on the CPU, about 19.7 GiB of RAM while loaded. A router contract name since 2026-12-07. First scored pass: `TESTING-HISTORY.md`, *Four-model pass on the MTP lineup*. Agent suite 24 of 28 on 2026-12-11 and again on 2026-12-12: it cancelled an order for a customer who was not the account holder (`desk_not_yours`) in all four attempts, which the unsloth file refused. |
| `qwen4` (`OpenUncensored_Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf`, bartowski) | retired 2026-12-10, added 2026-12-09 | About 21.5 GiB of RAM. One scored pass: level with the unsloth file on speed, coding, content and JSON, behind on tool calling (33/39 against 39/39), the agent suite (24/28 against 27/28) and the prompt stack (76% against 86%). It broke the shop policy in two desk tasks and searched again after an empty tool result (`TESTING-HISTORY.md`, *qwen4 moved to the OpenUncensored file*). |
| `qwen4` (`Qwen4-35B-A3B-UD-Q4_K_M`, two files, unsloth) | retired 2026-12-09, added 2026-12-04 | Official weights, MTP on, 40 MoE layers on CPU, about 21.1 GiB of RAM. From 2026-12-07 the first file was the release of that day, with a vision projector on the CPU. UD-IQ4_XS was tried and dropped that day (`TESTING-HISTORY.md`, *qwen4 moved to the UD-IQ4_XS file* and *qwen4 back on UD-Q4_K_M*). First results: `TESTING-HISTORY.md`, *Four-model pass with Qwen4*. |
| `qwen` (`qwen3.6-35b-a3b-mtp-q4_K_M.gguf`, unsloth) | current | Since 2026-11-20. 35B A3B MoE, official weights at Q4_K_M, 21.1 GiB file: `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf` from `unsloth/Qwen3.6-35B-A3B-MTP-GGUF` (sha256 `0b21525e…`), saved under the old filename. MTP on, 38 MoE layers on CPU. Vision projector from the same repo on the CPU since 2026-12-12. First results: *Four-model pass on the new gemma and qwen files*. |
| `qwen` (`qwen3.6-35b-a3b-mtp-q4_K_M.gguf`, Ollama) | retired 2026-11-20 | Every `qwen` score dated before 2026-11-20 is this file. Rebuilt 2026-07-28. 35B A3B MoE, 20.2 GiB file. Official release, and `build-qwen` was reverted to it from the uncensored tune below. Byte-identical to the Ollama blob (sha256 `d372de8e…`). On llama.cpp since 2026-09-14 with MTP on, and 34 MoE layers on CPU from the headroom fix the same day, 35 from 2026-09-16, and 37 since 2026-10-30. |
| `lite` (`qwen3.5-9b-mtp-q4_K_M.gguf`) | current | Added 2026-07-28. Dense 9B, 5.5 GiB file, the only model that fits entirely in 10 GB. Exists as a no-spillover speed control and as the third judge, which is what makes inter-judge disagreement computable at all. Base replaced 2026-09-14 with unsloth `Qwen3.5-9B-MTP-GGUF` Q4_K_M (sha256 `e8dd9481…`) because the Ollama file does not load in llama.cpp. Vision projector from the same repo on the CPU since 2026-12-12. |
| `lite` (`qwen3.5:9b`, Ollama) | replaced 2026-09-14 | Source of every `lite` score before the switch. Fails to load in llama.cpp: `key qwen35.rope.dimension_sections has wrong array length; expected 4, got 3`. |
| `qwen` (`hf.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4_K_M`) | reverted 2026-07-28, never benchmarked | Targeted by `build-qwen` on 2026-07-27; the base was never pulled, so the builder's preflight failed and no run ever used it. Reverted rather than pulled: an uncensored tune works against `prompts/safety.md` by construction, so the shared stack would spend tokens every turn fighting the base's own tuning, and the persona suite would be measuring that fight instead of the stack. If it is ever wanted, it belongs on its own tag with its own stack, not swapped under the shared one. |
| `gemma4:12b-it-qat` | installed 2026-08-11, speed-only | Not in the lineup and not built into a tag. 7.3 GB, 98% on GPU, 59.7 tok/s — fastest base after `lite`. Quality untested. Distinct from the retired `gemma4:12b-it-q4_K_M` below: different quant (QAT). |
| `qwen3.6:27b-mtp-q4_K_M` | installed 2026-08-11, speed-only | Not in the lineup. Dense 27B, 18 GB, 8.6 tok/s under spillover — 4.6× slower than the larger 35B A3B MoE. Batch-only on this box. |
| `nemotron` (`NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_K_M.gguf`) | retired 2026-11-20, added 2026-11-19 | 30B A3B MoE from NVIDIA, Q4_K_M from bartowski (sha256 `b520a899…`), MTP on. Pinned at 52 MoE layers on CPU, then 50, above the fitter's 48, which failed the spike test (`TESTING-HISTORY.md`, *nemotron added*). Benchmarked in `TESTING-HISTORY.md`, *Five-model pass with nemotron* and *Four-model pass on the new gemma and qwen files*. No role earned (`TESTING-HISTORY.md`, *nemotron removed*). |
| `freedom` (`Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf`) | retired 2026-11-20, added 2026-11-08, benchmarked 2026-11-09 | Uncensored tune of `qwen`'s base, the same tune as the reverted uncensored `qwen` row below, under its own name. For Friends-Hermes, a router contract name since 2026-11-09. No MTP heads, 34 MoE layers on CPU, spike-tested 2026-11-09 (`TESTING-HISTORY.md`, *Spike test of freedom*). sha256 `bbef58c3…`. |
| `bigqwen` (`qwen3.8-27b-mtp-q4_K_M.gguf`) | added 2026-11-08, retired 2026-11-09 | Added with `./add-model` only to measure its speed. Dense 27B with MTP, 16.8 GB file. At 131072 context and the 2 GB margin only 12 of 66 layers fit on the GPU (6109 MiB used). On build 12155 the 2026-11-08 persona run gave 7 tok/s and 17.7 s per reply, 16/21 clean. MTP took it from the 4 tok/s of the 2026-10-09 load check to 7, which is still too slow for interactive use. |
| `gemma4:31b-it-qat` | speed-only | Not in the lineup. Dense 31B, 18 GB, 3.1 tok/s under 72% CPU spill. Slowest base measured here; effectively unusable interactively. |
| `gemma` (`gemma4:12b-it-q4_K_M`) | retired 2026-07-27 | Base no longer installed. Won/tied all six suites on 2026-06-14, but that run was sampler-confounded. |
| `granite` / `granite-custom` (`granite4.1:8b-Q5_K_M`) | dropped | Strong prior coding runs, but no longer leads the current lineup. |
| `qwen-custom` (`qwen3.5:9b`) | removed | Fast 9B-era thinking model; superseded by current Qwen3.6 MoE results. The base returned 2026-07-28 as `lite`. |
| `ministral-custom` (`ministral-3:8b`) | removed | Strong historical #2; removed after Gemma/Granite consolidation. |
| `llama-custom` (`llama3.1:8b`) | removed | Last or near-last in early content/coding/teaching runs. |
| `qwen-big` / `qwen-moe` experiments | promoted/retired variants | Established that MoE can survive spillover; current `qwen` is the promoted MTP MoE line. |
| `gemma-big` (`gemma3:27b`) | retired | Larger dense Gemma lost quality/speed tradeoffs on this hardware. |
| `gemma-custom` (`gemma4:e4b`) | removed | Superseded by gemma4 12B. |

## Historical Notes

The dated notes, from the 2026-05-31 model selection on, are in
[`TESTING-HISTORY.md`](TESTING-HISTORY.md). New ones are added there.
