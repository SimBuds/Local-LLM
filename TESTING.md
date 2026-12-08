# Testing

This is the source of truth for how this repo evaluates local models served by
llama.cpp's `llama-server` router (Ollama until 2026-09-14): runner usage, safety
notes, current benchmark results, and historical testing decisions. `README.md`
only carries the operational summary and compact leaderboards.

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

- **Does the prose stick to its source facts?** Section briefs and fact checks
  with a fact list, scored on every required fact present and nothing invented.
- **Can the model get a rule-heavy function right, and what does thinking buy?**
  Six coding tasks with tie rules, caps and precedence, run with thinking off
  and on.
- **Can it use a full context window?** Nine JSON tasks in a document of about
  109,000 tokens, where the answer needs several far-apart facts.
- **Can it carry one feature through a whole project?** A 32-file repository, a
  written spec, and hidden tests.

Each part has been measured once in a scratch run, recorded under *Interpreting
Results*. Two full passes for all four models are still to run (about 4.5 hours
each), and until they do, *Current Picks* and the leaderboard rest on `standard`.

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
| `run-content.py` | Format/instruction compliance across content tasks (SEO copy, technical explanation, Markdown brief). With the grounded tasks (four section briefs written from a fact list, and four fact checks answered as schema JSON): faithfulness to the facts, written to `writing/` | no | 5 | Medium-high for prompt discipline |
| `run-code.py` | Real pass@1 against hidden Python asserts, on 9 classic problems and 6 fresh tasks written for this repo. Named with `--tasks`, the eight rule-heavy tasks run as their own benchmark, written to `reasoning/` | yes | 5 per task | Medium-high for the covered task shapes. The classics are problems every model has seen, so read the fresh columns for what a model can work out |
| `run-vision.py` | Reading generated images exactly, answered as schema JSON: 11 tasks of five types (bar charts, tables of numbers, lines of digits, coloured squares to count, two charts to compare). Only models served with a vision projector run, and a text-only model is refused by name before the run. Written to `vision/` | no | 3 per task | Medium for reading printed numbers and charts, which every task of those types checks value by value. Low as a comparison: one model has a projector, and every image is clean and synthetic, not a photo |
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
**Historical Notes** for why preflight matters:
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
*JSON max pressure*). It requires 131072 served context. `high`
results from before 2026-10-09 used half-length documents and are not comparable
with later ones. A prompt that does overflow gets an HTTP 400 from
llama-server and is recorded as a failed attempt, never silently truncated. `--position early|middle|late|all`
moves the buried needle to measure position bias. Both are manual sweeps, not
part of the default comparison. `--judge-rubric strict` on the tutor runner
pushes judges to reserve top marks when default grading saturates. On the learn
suite that suffix did not work (2026-10-31, *Strict-rubric learn run*), so since
2026-11-14 learn's strict mode scores each dimension 0 to 4 against depth
anchors in `eval/prompts/learn-judge-strict.md`, scaled to /10. Learn strict
scores from before that date are not comparable. `run-learn.py --rescore
LEARN_DIR` judges a saved run's answers again without generating, so a rubric
change is compared on identical answers (*Learn rubric at 0 to 4*).

### Offline unit tests

The live suites above need the router and real models. The plumbing they depend
on has stdlib `unittest` tests that need neither, with responses captured from
the router on 2026-09-14 and `urlopen`, the clock, and `nvidia-smi` patched. The
tests that run model-written or task code use the real bwrap sandbox and skip,
visibly, where it cannot start. The suite had 656 tests on 2026-11-21 and takes
about 4 minutes:

```bash
python3 -m unittest discover -s eval -p 'test_*.py'
```

| File | Covers |
|---|---|
| `eval/test_gateway.py` | `generate()` request shape (system prompt from `prompt.txt`, thinking flag, JSON schema shape, option mapping, `num_ctx` rejected), metadata normalization, dropped-connection handling, preflight and dead-server abort, `load_model()` cold-load timing, `served_ctx()`, the `workstation.md` stamp of a new run folder, `paired_note()` and the head-to-head section in each of the five runner summaries |
| `eval/test_speed.py` | `run-speed.py` offload label, GGUF size, per-process VRAM parsing |
| `eval/test_json.py` | `run-json.py` served-context check, no `num_ctx` in requests |
| `eval/test_vision.py` | `_png.py` against a stdlib PNG reader (pixels, clipping, glyphs), each task type's drawing (bars at their value, table and digit ink whole, squares by area, two charts differing only where marked), every default task (the right answer passes, one wrong value anywhere fails, the right value as the wrong type fails), the refusal of a text-only model, and the `run-vision.py` summary |
| `eval/test_preflight.py` | every runner preflights before creating a run dir (and `run-json.py` before reading served context), and imports the gateway's `preflight` |
| `eval/test_llm.py` | `scripts/llm` `status`, `load`, `unload`, `chat`, and `logs`, against router shapes captured 2026-09-15, with `urlopen`, the clock, `nvidia-smi`, stdin, and `execvp` patched |
| `eval/test_add_model.py` | `./add-model` run as a subprocess against synthetic GGUF headers and a fake `llama-server`: the menu, name validation, MTP detection from the header, the generated builder, the fit probe, dense and MoE offload pinning, fit-line provenance, the load mode and RAM reading, HuggingFace lookup, and the checksum handoff |
| `eval/test_failure_paths.py` | every runner stops when the model it is calling crashes, records a single failed call and keeps going, leaves no empty run folder after an abort, and ends quietly on Ctrl-C |
| `eval/test_code.py` | `coding_tasks.py`: each fresh task's and each rule-heavy task's hidden asserts pass its two reference solutions and fail its plausible wrong shortcut. Programs really run, under bwrap. `run-code.py`: a rule-heavy run goes to `reasoning/` and states its thinking mode, and the two groups cannot share a run |
| `eval/test_tools.py` | the `run-tools.py` scorer: expected calls, argument normalization, the no-call tasks, answer checks, tool-error wording and the second round |
| `eval/test_agent.py` | `run-agent.py` and `agent_tasks.py`: the tool loop with a scripted model, real sandboxed commands and hidden tests, the desk tools and tasks, the fixture loader and the repo-scale task, the summary, and its promotion to the leaderboard |
| `eval/test_pi_runner.py` | `run-pi.py`, with a fake guest and a fake Pi (announced in the file): the tar round trip, the wall clock, an aborted or crashed run, a link planted in the project, the event counts and the summary. The sandbox and the hidden tests are real |
| `eval/test_learn.py` | the learn judge's strict 0 to 4 rubric and `run-learn.py --rescore`, with the judge call patched |
| `eval/test_tutor.py` | `run-tutor.py`: the leak check over every code block (it really runs code), the scripted pressure turns, and the summary's `Held` column |
| `eval/test_profile.py` | `run-profile.py`: `--out-root` reaches every step, which suites each profile runs (`standard` has no judged suite, `judged` runs learn and tutor at one repeat, `quality` names only tasks outside the default sets), and the refresh advice `promote.py` prints |
| `eval/test_content.py` | `content_tasks.py`: the grounding checks (`ungrounded`, `covered`), for `seo_section` a reference section and a second wording that pass and replies that break one rule each and fail on it, and for each further brief two answers that pass, an invented figure and a dropped fact. For each fact check: the planted set passes in any order, and a missed claim, a false alarm, every sentence reported, a loose copy and a reply that is not the schema each fail as they should. `run-content.py`: a grounded task is sent with its own system message, a fact check is sent with its schema and saved as `.json`, its run goes to `writing/`, the two task groups cannot share a run, and the summary shows rules passed and ranks a grounded run on faithful before clean |
| `eval/test_promote.py` | `promote.py`: which run feeds each leaderboard row (a pressure-run JSON summary never does) and the 12-hour window that marks a row as an older run |
| `eval/test_background_usage.py` | `eval/_workstation.py`, the readings behind `eval/background-usage.py` and the run stamp: the lock state from `loginctl` text, other GPU use from `nvidia-smi` text, other processes from a written `/proc`, the CPU share, and the table row |
| `eval/test_spike_test.py` | the pure parts of `eval/spike-test.py`: reading `nvidia-smi`, sizing the hold, finding out-of-memory lines, and the PASS or FAIL verdict |
| `eval/test_verify_build.py` | the pure parts of `scripts/verify-build`: the pinned-split load command, per-process VRAM, the footprint comparison, refusing while the service holds a model, and the KL report |
| `eval/test_llama_update.py` | `scripts/llama-update` against a scratch upstream repo with stub `cmake` and `systemctl`: status, build beside the live build, swap and rollback |
| `eval/test_makefile.py` | `make build` in a scratch tree with stub builders: a `models/<name>/` folder is pruned when its `build-<name>` is gone |
| `eval/test_pi_config.py` | the tracked Pi config in `pi/`: its model names have `build-*` files, its context size matches `server.ini`, and Pi's router manager is off |
| `eval/test_apply_universal.py` | `apply-universal.py` in temporary repos: it replaces only the universal half of an `AGENTS.md` and finds the files it should |
| `eval/test_check_agents.py` | `check-agents.py`: the size report, the rule list, the word budget, and that no mode changes the file |

Every test was seen failing before its change landed. Where a test could only
fail at first because its function did not exist yet, or because it guards
behavior the change kept, the code was also broken on purpose to confirm the test
catches a wrong implementation (24 such checks on 2026-09-14, all caught). Run
them after any change to `eval/_gateway.py` or the runner helpers.

## Interpreting Results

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
three-model lineup, leave-one-out leaves two judges per response. `lite` was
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

## Benchmark Profiles

`./eval/run-profile.py` is the standard way to run comparisons; it wraps the
individual runners so routine testing doesn't drift across hand-typed flags.

```bash
./eval/run-profile.py smoke --models gemma qwen lite      # after a model rebuild
./eval/run-profile.py standard --models gemma qwen lite   # routine comparison, deterministic suites
./eval/run-profile.py judged --models gemma qwen lite    # learn and tutor, one judge repeat
./eval/run-profile.py deep --models gemma qwen lite       # pre-decision confidence run
./eval/run-profile.py quality --models gemma qwen qwen4 lite  # suites built to separate close models
./eval/run-profile.py vision --models qwen4               # image suite, models with a projector only
./eval/run-profile.py standard --models gemma qwen lite --dry-run  # show commands
./eval/run-profile.py smoke --models lite --out-root /tmp/check    # results outside eval/runs/
```

| Profile | When to run | Runtime | What it does |
|---|---|---|---|
| `smoke` | After every `build-*` rebuild or runner change | ~5-10 min | Speed (capped output) + 2 coding tasks + SEO content + 2 persona tasks + 1 JSON task, 2 attempts each, then 2 agent tasks once |
| `standard` | When picking models or after prompt-stack changes | 75 min with four models (2026-11-20) | The six deterministic suites: speed, code, content, persona, JSON and tools, with code/content/persona trimmed to 3 attempts so the expanded task set stays in budget. No judge is involved. |
| `judged` | When the teaching or tutoring pick is the question | about 60 min with four models (2026-11-20, three judges) | `run-learn.py` and `run-tutor.py` at `--judge-repeats 1`: each response is graded once per judge, not three times. A close call here is settled by `deep`. |
| `deep` | Before trusting a close call or promoting a new model | several hours | Full 5-attempt sweeps, both persona system modes, plus medium and high context-pressure JSON runs, the agent suite at its default 2 attempts, and learn and tutor at the default three judge repeats |
| `vision` | After a change to a vision projector, its placement or the image tasks | 4.4 min for `qwen4` (2026-12-07) | `run-vision.py` alone at 3 attempts: 11 generated image tasks, written to `vision/`. It is its own profile because every step gets the same `--models`, and `run-vision.py` refuses a model served without a projector |
| `quality` | When two models tie on `standard` | About 5.3 hours with four models (2026-12-07): about 12 min of writing, about 28 min of reasoning with thinking off, about 130 min with thinking on, about 56 min of long context, about 90 min of long agent work (added up from part runs) | Suites built to separate close models, on tasks outside the default sets. Grounded writing: four section briefs, four fact checks, two rewrites, two cover letters and two form answers at 3 attempts, written to `writing/`. Reasoning: eight rule-heavy coding tasks, at 3 attempts with thinking off and at 2 attempts with thinking on and a 300 s limit, written to `reasoning/`. Long context: nine JSON tasks at `max` pressure (the three default multi-hop tasks and the six in `LONG_TASKS`), 1 attempt, written to `json/`, which `promote.py` skips for the leaderboard. Long agent work: `pipeline_feature` at 2 attempts, 60 steps, an 1800 s wall clock and 8,192 tokens per turn, written to `longagent/` |

Runtime note: the original "under 1 hour" `standard` budget assumed two models at
54/46.7 tok/s running fully or mostly on GPU. Two things have since inflated it.
Two of the three current models spill to CPU, and, as the larger factor, the judged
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
  the rule is redundant.**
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

## Current Benchmark Snapshot

The current `standard` and agent numbers are the 2026-12-04 pass on build 12992,
with `qwen4` in the lineup: *Four-model pass with Qwen4* in Historical Notes.
Its seven run folders are in `eval/runs/` (`20261204T184740Z` to
`20261204T194518Z`), moved there from `.scratch/` once Casey kept the names, and
the README leaderboard is generated from them. Its agent run covers `qwen` and
`qwen4` only. The learn and tutor numbers are still the 2026-11-20 pass below. It
is the first pass on the `gemma` and `qwen` files that arrived that day, and it
ran with `nemotron`, which left the lineup afterwards. The earlier passes, *Build 12155 pass* and *Build
12009 passes*, are on the replaced files and sit in Historical Notes.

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
pass on the new gemma and qwen files*). `gemma` and `qwen` are new files with one
pass each. The earlier picks, for the old files and with `freedom`, rested on
the 2026-11-09 pass (*Build 12155 pass*) and are in this file's git history.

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
| llama.cpp | build 12992 (`a274a3948`, version 1.1.1-dev) installed 2026-12-04, passed `verify-build` against 12605 for the three models of that day (VRAM `gemma` +0, `lite` -146, `qwen` -182 MiB, smoke passed, no GPU fault, KL mean 1.28 for `gemma`, 0.0045 for `lite` and 0.0064 for `qwen`: *KL divergence noise floor in verify-build*), benchmarked the same day. It is the first build that loads `qwen4`. Build 12605 (`40b7a546d`, version 1.0.0-dev) installed 2026-11-21, passed `verify-build` (VRAM +0 MiB against 12439 for all three models: `gemma` 5878, `lite` 8072, `qwen` 6010, smoke passed, no GPU fault, KL mean 0.000000 for all three with the same top token on 99.980 % of positions for `gemma` and 100 % for `lite` and `qwen`), not yet benchmarked. Build 12439 (`8bfd64b5a`, version 1.0.0) installed 2026-11-16, passed `verify-build` (VRAM against 12155: `freedom` and `gemma` +0, `qwen` +18, `lite` +34 MiB, smoke passed, no GPU fault, KL skipped because 12155 has no `llama-perplexity`), first benchmarked on 2026-11-19 and 2026-11-20. 1.0 makes `--cors-origins localhost` same-origin only: other origins get 403 before generation (README, *Serving other apps*). Build 12155 (`e30ad80fd`) installed 2026-11-05, passed `verify-build` (VRAM +0 MiB against 12009 for all three models, smoke passed, no GPU fault), benchmarked 2026-11-09. Build 12009 (`e216f4ec8`) installed 2026-10-30, passed `verify-build` (VRAM +4 to +12 MiB against 11768, smoke passed, no GPU fault), benchmarked the same day at 131072 context and again on 2026-10-31 (the *Current Benchmark Snapshot* above and the README leaderboard), and spike-tested on 2026-10-31 (under *Historical Notes*). Build 11768 (`1ba568c5a`) installed 2026-10-20 and benchmarked the same day (under *Historical Notes*). 11537 (from 2026-10-09) and 11188 (from 2026-09-25) were never benchmarked. The previous snapshot and the tuning sweep are from build 11022 (`f172be756`, 2026-09-17, under *Historical Notes*), and everything from 2026-09-14 to 2026-09-16 from build 10968 (`41abbfd59`). |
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
Q4_0 file that was replaced on 2026-11-20 (*gemma moved to the Q4_K_M file*).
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
replaced the QAT Q4_0 one (*gemma moved to the Q4_K_M file*): a scratch router on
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
| `gemma` (`google_gemma-4-26B-A4B-it-Q4_K_M.gguf`) | current | Since 2026-11-20. 26B A4B MoE, standard weights at Q4_K_M, 17.0 GB file from `bartowski/google_gemma-4-26B-A4B-it-GGUF` (sha256 `a07f7222…`). 26 MoE layers on CPU. First results: *Four-model pass on the new gemma and qwen files*. |
| `gemma` (`gemma4-26b-a4b-it-qat.gguf`) | retired 2026-11-20 | Replaced after Xid 31 on about 1 load in 5. Every `gemma` score dated before 2026-11-20 is this file. Rebuilt 2026-07-28. 26B A4B MoE, QAT Q4_0, 13.4 GiB file. Byte-identical to the Ollama `gemma4:26b-a4b-it-qat` blob (sha256 `4c856523…`). On llama.cpp since 2026-09-14, with 21 MoE layers on CPU from the headroom fix the same day, 22 from 2026-09-16, and 24 since 2026-10-30. |
| `qwen` (`qwen3.6-35b-a3b-mtp-q4_K_M.gguf`, unsloth) | current | Since 2026-11-20. 35B A3B MoE, official weights at Q4_K_M, 21.1 GiB file: `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf` from `unsloth/Qwen3.6-35B-A3B-MTP-GGUF` (sha256 `0b21525e…`), saved under the old filename. MTP on, 38 MoE layers on CPU. First results: *Four-model pass on the new gemma and qwen files*. |
| `qwen` (`qwen3.6-35b-a3b-mtp-q4_K_M.gguf`, Ollama) | retired 2026-11-20 | Every `qwen` score dated before 2026-11-20 is this file. Rebuilt 2026-07-28. 35B A3B MoE, 20.2 GiB file. Official release, and `build-qwen` was reverted to it from the uncensored tune below. Byte-identical to the Ollama blob (sha256 `d372de8e…`). On llama.cpp since 2026-09-14 with MTP on, and 34 MoE layers on CPU from the headroom fix the same day, 35 from 2026-09-16, and 37 since 2026-10-30. |
| `lite` (`qwen3.5-9b-mtp-q4_K_M.gguf`) | current | Added 2026-07-28. Dense 9B, 5.5 GiB file, the only model that fits entirely in 10 GB. Exists as a no-spillover speed control and as the third judge, which is what makes inter-judge disagreement computable at all. Base replaced 2026-09-14 with unsloth `Qwen3.5-9B-MTP-GGUF` Q4_K_M (sha256 `e8dd9481…`) because the Ollama file does not load in llama.cpp. |
| `lite` (`qwen3.5:9b`, Ollama) | replaced 2026-09-14 | Source of every `lite` score before the switch. Fails to load in llama.cpp: `key qwen35.rope.dimension_sections has wrong array length; expected 4, got 3`. |
| `qwen` (`hf.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4_K_M`) | reverted 2026-07-28, never benchmarked | Targeted by `build-qwen` on 2026-07-27; the base was never pulled, so the builder's preflight failed and no run ever used it. Reverted rather than pulled: an uncensored tune works against `prompts/safety.md` by construction, so the shared stack would spend tokens every turn fighting the base's own tuning, and the persona suite would be measuring that fight instead of the stack. If it is ever wanted, it belongs on its own tag with its own stack, not swapped under the shared one. |
| `gemma4:12b-it-qat` | installed 2026-08-11, speed-only | Not in the lineup and not built into a tag. 7.3 GB, 98% on GPU, 59.7 tok/s — fastest base after `lite`. Quality untested. Distinct from the retired `gemma4:12b-it-q4_K_M` below: different quant (QAT). |
| `qwen3.6:27b-mtp-q4_K_M` | installed 2026-08-11, speed-only | Not in the lineup. Dense 27B, 18 GB, 8.6 tok/s under spillover — 4.6× slower than the larger 35B A3B MoE. Batch-only on this box. |
| `nemotron` (`NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_K_M.gguf`) | retired 2026-11-20, added 2026-11-19 | 30B A3B MoE from NVIDIA, Q4_K_M from bartowski (sha256 `b520a899…`), MTP on. Pinned at 52 MoE layers on CPU, then 50, above the fitter's 48, which failed the spike test (*nemotron added*). Benchmarked in *Five-model pass with nemotron* and *Four-model pass on the new gemma and qwen files*. No role earned (*nemotron removed*). |
| `freedom` (`Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf`) | retired 2026-11-20, added 2026-11-08, benchmarked 2026-11-09 | Uncensored tune of `qwen`'s base, the same tune as the reverted uncensored `qwen` row below, under its own name. For Friends-Hermes, a router contract name since 2026-11-09. No MTP heads, 34 MoE layers on CPU, spike-tested 2026-11-09 (*Spike test of freedom*). sha256 `bbef58c3…`. |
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

The notes below are retained for decision history. Prefer the current snapshot
above when choosing a model today.

### Image benchmark: the first task (2026-12-07)

`run-vision.py` draws its own images with `eval/_png.py`, a PNG writer on the
standard library (zlib, filled rectangles, a 5x7 bitmap font), because the box
has no image library and the project adds no dependency. Each image comes from
a seed, so the answer is known exactly and no fixed picture can be memorised.

The first task type is a 640x480 bar chart: five bars labelled A to E, an axis
from 0 to 100 with a labelled gridline every 10, and values in steps of 5. The
model answers with schema JSON, one integer per bar. A chart counts only when
every bar is right.

First real run, on the live service into a scratch folder, 2 attempts, thinking
off:

| Model | Charts right | Values right | Avg s | Tok/s | Prompt tok |
|---|---:|---:|---:|---:|---:|
| `qwen4` | 6/6 | 30/30 | 6.2 | 50 | 3091 |

- **`qwen4` read every bar,** including the values that sit halfway between
  two gridlines. One task type at this size does not test its limit, so the next
  tasks need to be harder.
- **`lite` named beside `qwen4` stopped the run before it started:** `lite is
  served without a vision projector, so it cannot read an image.`
- **The 3091 prompt tokens are mostly the prompt stack.** The image itself was
  about 340 tokens in the measurement below.
- **About 6 s per chart,** of which roughly 3 s is the projector reading the
  image on the CPU.

### Image benchmark: five task types and the `vision` profile (2026-12-07)

The first chart task was read perfectly, so the set grew to 11 tasks of five
types, all 640x480 and all drawn from a seed:

| Type | Tasks | What is asked | Answer |
|---|---|---|---|
| `chart` | 5 bars with a gridline every 10 (the easy anchor), and two of 8 bars with a gridline every 20 | each bar's value, in steps of 5 | integers |
| `table` | 4 rows by 3 columns, and 6 by 4 | every cell, two and three digit numbers | integers |
| `digits` | 4 lines of 8 digits in large print, and 8 lines of 12 in small print | each line | strings |
| `count` | two images of 13 to 19 coloured squares | how many of each of four colours | integers |
| `diff` | two charts of 5 bars, and two of 8 | which bars changed between the images | booleans |

A value counts only when its type matches as well, so `"40"` or `true` is not a
reading of 40. Chart values in steps of 1 were considered and dropped: at 3 px
per unit a person could not read them either.

`./eval/run-profile.py vision --models qwen4`, on the live service into a
scratch folder, 3 attempts, thinking off, 4.4 minutes:

| Model | Images right | Values right | Avg s | Tok/s |
|---|---:|---:|---:|---:|
| `qwen4` | 27/33 | 261/270 | 8.0 | 46 |

| Type | Images right |
|---|---:|
| `chart` (three tasks) | 9/9 |
| `table` (two tasks) | 6/6 |
| `digits` (two tasks) | 6/6 |
| `count` (two tasks) | 0/6 |
| `diff` (two tasks) | 6/6 |

- **`qwen4` read every printed number and every bar,** including 24 cells of a
  table and 96 small digits, and compared two charts correctly.
- **It cannot count scattered objects reliably.** Both counting images were
  wrong on all three attempts, each time by one: 8 green and 6 blue where there
  were 7 and 5, and 4 red where there were 3. The squares do not overlap or
  touch an edge, which a test checks by area.
- **The three attempts of a task were identical.** Temperature is 0 and no seed
  was given, so 3 attempts here are one reading repeated, not three samples.
  A spread needs more seeds per type, not more attempts.
- **Cost:** 6 to 12 s per task, of which about 3 s is the projector on the CPU.
  A two-image task used about 320 more prompt tokens than a one-image task.

This measures clean synthetic images. A photo of a receipt or a screenshot with
small grey text is harder, and nothing here says how `qwen4` does on those.

### qwen4 back on UD-Q4_K_M (2026-12-07)

Casey moved `qwen4` back to UD-Q4_K_M after the tool-calling result in the
section below, on unsloth's first file of 2026-12-07 (`d37d1909…`, the same
size as the 2026-12-04 release, with the updated MTP layer). Build 12992,
131072 context, MTP on, the vision projector on the CPU.

- **Refit.** `./add-model --refit qwen4` chose `n-cpu-moe = 39` with 715 MiB
  held by other processes. Fit line: 42 layers (39 overflowing), 6811 MiB
  used, 2153 MiB free. The 2026-12-04 release was fitted at 40 with 1125 MiB
  held.
- **Spike test,** 5 cycles each at about 3.0 GB of other GPU use.

| Split | Result | Peak | VRAM free at worst peak | Load | Generation |
|---:|---|---:|---:|---:|---:|
| 39 (fitter) | 0 of 5, CUDA out of memory | | | | |
| 40 (pinned) | 5 of 5 | 9372 to 9374 MiB | 866 MiB | 14.4 to 18.3 s | 34.5 to 38.2 tok/s |

- **39 is ruled out for this file.** Every cycle at 39 answered HTTP 500, with
  `CUDA error: out of memory` in the router log. 40 is pinned, as it was for
  the earlier release.
- **Each of the five aborts at 39 was core dumped.** `systemd-coredump` spent
  about 52 s per abort compressing a 21 GB process, and kept one 20.6 GB file
  in `/var/lib/systemd/coredump`. The desktop was loaded for about five
  minutes. Since that evening `eval/spike-test.py` and `add-model`'s fit probe
  start their scratch server with a core limit of 0 (`no_core_dump` in
  `scripts/_probe.py`). Checked with a small process that aborts under the
  same hook: the journal says "Resource limits disable core dumping" and
  `coredumpctl` lists it with no core file. `scripts/verify-build` and
  `make serve` do not have the guard yet.
- **RAM.** Loaded at split 40 on a scratch router, the model process held
  21588 MiB resident, and available RAM went from 28.2 GB to 6.6 GB. On
  UD-IQ4_XS the same load took 18655 MiB, so this file costs about 2.9 GB
  more. The desktop was lighter than at the earlier readings, so the
  available figure is not comparable with the 2996 MiB of 2026-12-04.
- **Requests.** One text request answered, and the 4-band test image was
  described correctly in 3.3 s.
- **Tool calling on this file,** from the section below: `empty_results`
  8 of 10 and `tool_error` 10 of 10.
- **Not measured yet on this file:** the full `standard`, agent and `vision`
  suites. The leaderboard rows are from the 2026-12-04 release.

### qwen4 moved to the UD-IQ4_XS file (2026-12-07)

Casey moved `qwen4` from unsloth's UD-Q4_K_M to UD-IQ4_XS to give RAM back.
The first file shrinks from 23.66 GB to 20.52 GB. The second file, the n-gram
table, is the same bytes in both quants (sha256 `419b9385…`), so it was hard
linked and not downloaded again. Build 12992, 131072 context, MTP on, the
vision projector on the CPU.

- **What Unsloth reports for the trade.** Mean KLD 0.0532 against 0.0387 for
  UD-Q4_K_M, top-1 agreement 91.8 % against 93.2 %, and accuracy within noise
  (their page, read 2026-12-07). These are their numbers and are not checked
  here.
- **The file carries the 2026-12-07 MTP layer.** Unsloth re-uploaded the first
  file of every quant that day. The UD-Q4_K_M file staged on 2026-12-04
  (`e726deb2…`) was the release before it.
- **Refit.** `./add-model --refit qwen4` chose `n-cpu-moe = 38` with 1142 MiB
  held by other processes. Fit line: 42 layers (38 overflowing), 6428 MiB
  used, 2097 MiB free.
- **Spike test,** `./eval/spike-test.py qwen4`, 5 cycles each at about 3.0 GB
  of other GPU use. All three splits passed 5 of 5 with no out-of-memory line.

| Split | Peak | VRAM free at worst peak | Load | Generation |
|---:|---:|---:|---:|---:|
| 38 (fitter, pinned) | 9744 to 9747 MiB | 493 MiB | 12.6 to 16.2 s | 34.6 to 40.0 tok/s |
| 39 | 9331 MiB | 909 MiB | 13.7 to 15.9 s | 31.4 to 40.1 tok/s |
| 40 | 8921 to 8939 MiB | 1301 MiB | 14.0 to 16.0 s | 27.6 to 40.5 tok/s |

- **Speed does not separate the splits.** The ranges overlap, and each low
  value is one cycle. Casey pinned 38, the fitter's value. It keeps the
  thinnest margin of any pinned split, so 39 and 40 are the measured fallbacks.
- **RAM.** Loaded at split 38 on a scratch router, the model process held
  18655 MiB resident with 0 swapped, and the box had about 5.7 GB available
  (24.4 GB before the load). The UD-Q4_K_M file held 20356 MiB and left
  2996 MiB. The card showed 7818 MiB used in total while loaded.
- **Requests.** One text request answered, and one image request (a 4-band
  test image) was described correctly in 3.4 s with the projector on the CPU.
  MTP drafting ran: 14 of 30 draft tokens accepted on the image answer.
- **Leaderboard.** Every `qwen4` score in this file before this section, and
  the README leaderboard, is for the UD-Q4_K_M file. The pass below was written
  to a scratch folder by Casey's choice, so the leaderboard was not regenerated.

**First pass on the new file,** `qwen4` alone, on the live service after the
deploy (split 38, build 12992), 23:05 to about 23:45 UTC: `standard`, then
`run-agent.py`, then `vision`. One pass, so every difference is read against
the two earlier passes of the old file, not as a measured change.

| Suite | UD-Q4_K_M (2026-12-04, two passes) | UD-IQ4_XS (2026-12-07) |
|---|---|---|
| Speed | 38.1 tok/s | 42.7 tok/s |
| Coding | 33/45 | 38/45 |
| Content | 9/9 | 8/9 |
| Prompt stack | 18/21 and 19/21 | 15/21 |
| JSON / long-context | 90 % | 97 % |
| Tool calling | 39/39 and 39/39 | 33/39 |
| Agentic tasks | 27/28 | 26/28 |
| Image (`vision`) | 27/33 | 27/33 |

- **Tool calling dropped on two tasks, and this one is outside the old file's
  spread.** `empty_results` and `tool_error` went from 3 of 3 in both earlier
  passes to 0 of 3. After an empty search result the model said so and then
  searched again with other wording. After a tool error it called the same
  tool again with an extra argument and never reported the failure. The other
  eleven tasks stayed at 3 of 3.
- **Prompt stack.** `model_origin` fell to 0 of 3 (`training-origin` each time)
  and `fields_echo` to 0 of 3. Both were already the weak tasks on the old
  file (1 of 3 and 2 of 3 in one pass, 3 of 3 and 1 of 3 in the other).
- **Coding and JSON rose,** by 5 attempts and by 2 attempts. `calc` stayed at
  0 of 3.
- **Speed rose about 12 %** in the speed suite, with the smaller file, two
  more MoE layers on the GPU and the new MTP layer all changing at once.
- **Image input is unchanged:** every chart, table, digit grid and difference
  read, both counting tasks at 0 of 3, 258 of 270 single values right.
- **Agent.** `fix_failing_test` and `desk_not_yours` each lost one attempt of
  two. The old file lost one attempt in its pass.

**The tool-calling drop comes from the quant.** Three follow-up runs of
`./eval/run-tools.py --tasks empty_results tool_error --attempts 10`, to
scratch, on the evening of 2026-12-07:

| Model and file | `empty_results` | `tool_error` |
|---|---:|---:|
| `qwen4`, UD-IQ4_XS, split 38 (live service) | 0/10 | 6/10 |
| `qwen`, unchanged, as a control (live service) | 10/10 | 10/10 |
| `qwen4`, UD-Q4_K_M of 2026-12-07, split 40 (scratch router on 8081) | 8/10 | 10/10 |

- **Not noise:** 6 of 20 on UD-IQ4_XS against 12 of 12 for the old file.
- **Not the harness:** `qwen` passed 20 of 20 through the same code, which
  has changed since the 2026-12-04 pass.
- **Not the new MTP layer:** the current UD-Q4_K_M first file (`d37d1909…`)
  carries the same MTP update and passed 18 of 20.
- Every failure is the same shape: the model calls the tool again after an
  empty result or an error. Unsloth's tool-calling table does not measure
  this, and shows no difference between quants.
- The first UD-Q4_K_M release (`e726deb2…`) was not run again, by Casey's
  instruction. It is kept beside the others as `.old-20261204`.

### Image input, `qwen4` with the projector on the GPU (2026-12-07)

`qwen4` at its pinned split 40 with MTP on, with and without its projector
(`mmproj-F16.gguf` from the unsloth repo, 0.9 GB, staged as
`mmproj-Qwen4-35B-A3B-F16.gguf`), on a second router on port 8081, build 12992.
One request each, thinking off. Two VS Code windows and a browser tab were open,
and about 1.1 GB of the card was held by other processes. The bot's VM was not
running, and the watchdog from the `gemma` measurement did not fire.

| | No projector | Projector on the GPU |
|---|---:|---:|
| VRAM after load, MiB | 6180 | 7288 |
| VRAM at peak, MiB | 6238 | 7520 |
| Card free at peak, MiB | 2550 | 1267 |
| Text speed, two 150-token replies, tok/s | 44.0, 45.6 | 43.5, 45.5 |
| 256x256 image | HTTP 500 | 104 prompt tokens, 0.9 s |
| 1280x960 image | HTTP 500 | 1240 prompt tokens, 2.1 s |

- **Both images were read correctly** (`red, green, blue, yellow`).
- **The projector costs about 1.1 GB of VRAM at load and about 1.3 GB at peak.**
- **Text speed did not change.**
- **It fits at today's desktop use and would not pass the spike test.** Plain
  `qwen4` kept 790 MiB free at about 3.0 GB of other GPU use, and the projector
  needs about 1.3 GB more. That is read from these numbers, not spike-tested.
- **RAM is not settled.** Plain `qwen4` held 20.4 GB resident after load and
  21.0 GB after a request. The projector load read 14.2 GB two seconds after
  load and was still rising at 17.9 GB when the run ended, so the two are not
  comparable. The lowest `MemAvailable` seen across the run was 5260 MiB.
- **A 1280x960 image costs 1240 prompt tokens on `qwen4`,** against 855 for a
  1600x1200 one on `gemma`. The two projectors size images differently.

**The same load with the projector on the CPU** (`no-mmproj-offload = true`),
measured the same day under the same conditions, with a 640x480 image added:

| | Projector on the CPU |
|---|---:|
| VRAM after load, MiB | 6180 |
| VRAM at peak, MiB | 6348 |
| Card free at peak, MiB | 2422 |
| RAM resident after load, MiB | 21,305 |
| RAM resident at the end, MiB | 22,326 |
| Text speed, three 150-token replies, tok/s | 44.2, 45.3, 45.8 |
| 256x256 image | 104 prompt tokens, 1.1 s |
| 640x480 image | 340 prompt tokens, 2.8 s |
| 1280x960 image, twice | 1240 prompt tokens, 9.6 s each |

- **All four images were read correctly.**
- **VRAM rises about 110 MiB at peak,** against about 1.3 GB on the GPU, so
  split 40 keeps nearly all of its margin.
- **RAM rises about 0.9 GB at load and about 1.3 GB after images,** against
  plain `qwen4`'s 20.4 and 21.0 GB. The lowest `MemAvailable` seen was 4253 MiB,
  about 1 GB below the plain load's 5260 MiB.
- **A 1280x960 image takes 9.6 s to read,** against 2.1 s on the GPU. Text
  speed did not change.

**`qwen4` serves the projector on the CPU since 2026-12-07** (`build-qwen4`,
Casey's decision). `./add-model --refit qwen4`, which now loads the projector
the builder names, still chose 40:

```
CUDA0 (NVIDIA GeForce RTX 3080): 42 layers (40 overflowing),   6361 MiB used,   2223 MiB free
```

Spike test of that preset, `./eval/spike-test.py qwen4`, text requests only:

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 3000 MiB | 9383 MiB | 857 MiB | 16.4 s | 30.9 tok/s |
| 2 | 2995 MiB | 9386 MiB | 854 MiB | 18.2 s | 27.8 tok/s |
| 3 | 2995 MiB | 9383 MiB | 857 MiB | 17.3 s | 29.6 tok/s |
| 4 | 2995 MiB | 9383 MiB | 857 MiB | 17.2 s | 29.4 tok/s |
| 5 | 2995 MiB | 9383 MiB | 857 MiB | 16.4 s | 29.3 tok/s |

PASS, 5 of 5, no out-of-memory line. The lowest `MemAvailable` during the test
was 4279 MiB. The spike test sends no image. Reading images added about
110 MiB of VRAM in the measurement above, which would leave about 750 MiB.

**RAM with the bot's VM running, read on the live service the same day.** The
VM's QEMU process held about 1.5 GB of host RAM. `qwen4` was asleep, then woken
by one text request and sent a 1280x960 image twice.

| Moment | `MemAvailable` | Swap in use | `qwen4` resident |
|---|---:|---:|---:|
| `qwen4` asleep | 22,475 MiB | 1,875 MiB | n/a |
| after waking and one text reply | 2,742 MiB | 3,426 MiB | 21,390 MiB |
| after the first image | 3,473 MiB | 3,340 MiB | 21,669 MiB |
| after the second image | 3,504 MiB | 3,337 MiB | 21,718 MiB |

The lowest `MemAvailable` seen was 2,573 MiB, during the load, and swap peaked
at 3,617 MiB. So waking `qwen4` beside the VM pushed about 1.7 GB into swap,
684 MiB of it the model's own pages. Both images were answered correctly at
47 to 51 tok/s, and the card had 2,671 MiB free afterwards. The VM was using
1.5 GB of whatever it is configured for, so the box is safe at that level and
has about 2.5 GB to spare if the guest grows.

**The same reading after Casey cut the VM to 3 GB** (`-m 3G`), with `qwen4`
unloaded first and loaded fresh:

| Moment | `MemAvailable` | Swap in use | `qwen4` resident |
|---|---:|---:|---:|
| `qwen4` unloaded | 25,930 MiB | 3,168 MiB | n/a |
| after loading and one text reply | 4,138 MiB | 3,325 MiB | 21,861 MiB |
| after the first image | 3,816 MiB | 3,379 MiB | 22,194 MiB |
| after the second image | 3,814 MiB | 3,454 MiB | 22,230 MiB |

The lowest `MemAvailable` was 3,769 MiB, against 2,573 MiB before, and swap
grew by about 0.3 GB, against 1.7 GB. Most of that gain is not the VM: its
process held 1.36 GB here and 1.5 GB before, while the box started with 3.4 GB
more available. One run each, so the difference between the two tables is the
state of the desktop more than the VM setting. What the 3 GB setting does is
bound the guest: at its full 3 GB it would take about 1.6 GB more than it held
here, which this reading has room for.

`add-model` changes with it: the fit probe loads the projector a preset names
(`mmproj`, and on the CPU with `no-mmproj-offload = true`) where it used to pass
`--no-mmproj` always, and a file with `mmproj` anywhere in its name is no longer
offered as a model. Before, only names ending `.mmproj.gguf` were skipped, so
`mmproj-Qwen4-35B-A3B-F16.gguf` would have been offered.

### Image input, first measurement (2026-12-06)

`gemma` with its vision projector (`mmproj-google_gemma-4-26B-A4B-it-f16.gguf`,
1.19 GB, from the same bartowski repo), on a second router on port 8081, build
12992, split 26 as pinned. Two generated test images of four coloured bands, one
request each, thinking off. About 1.1 GB of the card was held by other processes.

| Load | VRAM after load, MiB | VRAM after the large image, MiB | 256x256 image | 1600x1200 image |
|---|---:|---:|---|---|
| `gemma`, no projector | 5878 | 5900 | HTTP 500 | HTTP 500 |
| projector on the GPU | 7168 | 7632 | 111 prompt tokens, 0.6 s | 855 prompt tokens, 1.2 s |
| projector on the CPU (`no-mmproj-offload = true`) | 5878 | 5914 | 111 prompt tokens, 1.5 s | 855 prompt tokens, 17.5 s |

- **Both projector loads named the four colours in order,** for both sizes.
- **A per-model `mmproj =` line wins over `no-mmproj = true` in `[*]`.** The
  router started the model with `--no-mmproj-auto --mmproj FILE`, so the shared
  line can stay and a vision preset only adds its own line.
- **On the GPU the projector costs about 1.3 GB at load and about 1.7 GB at
  peak.** The card had 1189 MiB free after the large image. Plain `gemma` keeps
  about 1.3 GB free in the spike test, so split 26 cannot hold the projector
  under a 3 GB spike. That is read from these numbers, not spike-tested.
- **On the CPU the projector costs no VRAM and a large image takes about 17 s
  to encode,** against about 1 s on the GPU.
- **An image costs prompt tokens by size:** 111 for the small request and 855
  for the large one, question included.
- **A text-only model refuses an image loudly:** HTTP 500, `image input is not
  supported - hint: if this is unexpected, you may need to provide the mmproj`.
- **Text speed was 36 to 40 tok/s across the three loads** on one 111-token
  reply each, which is inside one-request noise.
- **RAM, read on 2026-12-07 from the model process:** plain `gemma` holds
  14,098 MiB resident, 13,540 of it shared memory. With the projector on the CPU
  it holds 15,245 MiB after load and 16,048 MiB after one large image, about
  1.9 GB more. With the projector on the GPU it holds 14,098 MiB after load and
  14,531 MiB after the image, about 0.4 GB more. In that run the CPU encode of
  the large image took 20.6 s and the GPU encode 1.5 s.

**The gateway sends images since 2026-12-07.** `chat()` and `generate()` take
`images` (PNG or JPEG, as bytes or a path) and put them on the last user message
as `image_url` parts with a base64 data URI, after the text. One real call sent
two images with a schema to `gemma` plus projector on port 8081, and the reply
named the bands of both in order (`{"first": ["red", "blue"], "second":
["green", "yellow", "black"]}`, 207 prompt tokens).

**The measurement took the workstation down.** At 22:56 EST a client request
loaded `qwen4` on the live service (about 20 GB of shared memory) while the
second router was loading `gemma` (about 14 GB). The box has 32 GB. The kernel
log shows 27 GB of shared memory and no free pages at 22:59, and the machine was
rebooted at 23:02. An earlier load in the same session ended the editor session
the same way. Every load before those two ran while the live service held no
model. The live service is called by the Hermes bot at any time, so a second
router that loads a large model can collide with it.

The RAM reading on 2026-12-07 ran with a guard. The probe refused to start
unless every live model was unloaded or sleeping, and a watchdog polled the live
router and `MemAvailable` every 0.3 s, ready to kill the second router if the
live service began a load or less than 5 GB was available. It did not fire, and
`MemAvailable` stayed above 9 GB. The bot's VM was not running at the time.

### Qwen4 first load (2026-12-04)

Qwen4-35B-A3B was loaded for the first time, from
`unsloth/Qwen4-35B-A3B-GGUF` at UD-Q4_K_M, under the scaffold name `qwen4`.
Both files matched HuggingFace's checksums.

- **Build.** llama.cpp build 12992 (`a274a3948`), built into `build-next` and
  not swapped in. Build 12605, the live one, predates Qwen4 support
  (`74e7f4465`, 2026-12-03). Every number below is from 12992.
- **Files.** Two files per quant: 22.04 GiB of weights and a 10.73 GiB file
  that holds only the per-layer n-gram table. Today's `qwen` is one 21.1 GiB
  file.
- **Probe.** `./add-model` with `build-next` first on `PATH`, at 131072 context,
  `ubatch-size` 1024, `q4_0` KV, flash attention on, `load-mode = none`, MTP on,
  with 1125 MiB of the card held by other processes.

| Reading | Value |
|---|---|
| Fit line | 42 layers (40 overflowing), 6361 MiB used, 2168 MiB free |
| Split pinned | `n-cpu-moe = 40` |
| Speed, thinking off | 31.2 tok/s (floor 20) |
| RAM, probe server | 20356 MiB resident, 0 MiB swapped |
| RAM left on the box | 2996 MiB available |
| Load time | about 27 s |

A scratch router on 8081 from the same build then served the built preset and
answered one question twice (a trip from 14:10 to 16:45, no system prompt):

| Thinking | Reply | Generation | Draft acceptance |
|---|---|---|---|
| off | correct, no `reasoning_content` | 31.1 tok/s (14 tokens) | 8 of 15 |
| on | correct, `reasoning_content` filled | 40.6 tok/s (119 tokens) | 78 of 123 |

- **`enable_thinking` works** through `chat_template_kwargs`, as it does for the
  rest of the lineup.
- **Where the memory is.** The served process held 21.5 GiB resident: 20.4 GiB
  in shared anonymous buffers, 0.2 GiB of file pages, and 6272 MiB on the card.
  Both GGUF files were also mapped read-only. The two files total 32.8 GiB, so
  about 6 GiB was neither on the card nor resident. Which tensors that is was
  not determined. If it is part of the n-gram table, the table is read from
  disk as rows are needed, and resident memory will grow with use.
- **The box is tight with it loaded.** About 3.0 to 3.2 GiB was available, and
  swap in use rose from 5.0 to 7.0 GiB during the session, which is other
  programs being pushed out.
- **Slower than today's `qwen`**, which measured 49.9 to 58.8 tok/s at its pin
  on 2026-11-20. These are single short requests, not a speed run.
- **Not done yet:** any eval suite, and a measurement of RAM after long
  prompts.

`n-cpu-moe = 40` then passed the spike test (`./eval/spike-test.py qwen4`, with
`build-next` first on `PATH`):

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 3023 MiB | 9450 MiB | 790 MiB | 20.8 s | 26.7 tok/s |
| 2 | 3051 MiB | 9434 MiB | 806 MiB | 19.0 s | 29.4 tok/s |
| 3 | 3027 MiB | 9417 MiB | 823 MiB | 17.2 s | 31.5 tok/s |
| 4 | 3016 MiB | 9405 MiB | 835 MiB | 17.4 s | 30.8 tok/s |
| 5 | 3015 MiB | 9404 MiB | 836 MiB | 17.5 s | 31.3 tok/s |

PASS, 5 of 5 cycles with no out-of-memory line. The 790 MiB left at the peak is
less than `gemma` (about 1.3 GB) and the 3.6 `qwen` (about 1.1 GB) keep at their
pins.

Build 12992 went live the same day, after `verify-build` passed (*KL divergence
noise floor in verify-build*, second reading), with `qwen4` in the deployed
preset. The smoke profile then ran with `qwen4` on the live service, into a
scratch folder:

| Suite | Result |
|---|---|
| speed | ran |
| code (`two_sum`, `calc`, 2 attempts) | 2 of 4: `two_sum` passed twice, `calc` failed twice (`TypeError` and `ValueError` from `int()`) |
| content (`seo_product`) | 100 % clean |
| persona (`identity`, `familiar_skill`) | ran |
| JSON (`jd_extract`) | 2 of 2, 27.1 and 40.3 tok/s on a 6134-token prompt |
| tools (`pick_tool`, `grounded_answer`) | 4 of 4, 42.4 to 47.6 tok/s |
| agent (`fix_failing_test`, `desk_cancel`) | 2 of 2, 43.3 and 44.4 tok/s |

Generation in these suites ran at 40 to 48 tok/s, above the 31 tok/s the probe
and the spike test read. The profile exits 0 with a failed task, so the `calc`
failures are a score, not a fault.

### Four-model pass with Qwen4, before the rename (2026-12-04)

`run-profile.py standard --models gemma qwen qwen4 lite` on the live router,
build 12992, 131072 context, splits `gemma` 26, `qwen` 38 (the 3.6 file),
`qwen4` 40, `lite` all on the GPU. 18:47 to 19:44 UTC, 56.7 minutes, every suite
exited 0, and the kernel log has no Xid line. Results are in
`.scratch/standard-20261204-prerename/` at first, because the name `qwen` was
about to move to the Qwen4 file. Casey then kept the names, so the run folders
moved to `eval/runs/` the same day and became the leaderboard. In this entry
`qwen` is the 3.6 file, as it still is.

| Suite | `gemma` | `qwen` (3.6) | `qwen4` | `lite` |
|---|---|---|---|---|
| Speed, tok/s | 40.1 | 62.9 | 36.0 | 151.0 |
| Coding, of 45 | 41 | 32 | 33 | 26 |
| Content, of 9 | 9 | 6 | 9 | 9 |
| Prompt stack, of 21 | 20 | 20 | 19 | 12 |
| JSON, of 30 | 30 | 27 | 27 | 27 |
| Tool calling, of 39 | 30 | 39 | 39 | 33 |

Qwen4 against the 3.6 file:

- **Scores are level on four suites:** coding 33 to 32, JSON 27 to 27, tool
  calling 39 to 39, prompt stack 19 to 20.
- **Content favours Qwen4, 9 to 6.** The 3.6 file failed `tech_explain` on all
  three attempts, a task it passed 3 of 3 on 2026-11-20.
- **Qwen4 is 43 % slower in the speed suite,** 36.0 against 62.9 tok/s. Inside
  the suites it ran at 37 to 49 tok/s, against 49 to 71 for the 3.6 file.
- **They fail different tasks.** Coding: Qwen4 0 of 3 on `calc`, the 3.6 file 0
  of 3 on `decode_string`, `split_bill`, `sort_versions` and `tally_stock`.
  JSON: Qwen4 0 of 3 on `multi_extract`, the 3.6 file 0 of 3 on
  `chain_trace_3x3`, which Qwen4 passed 3 of 3. Prompt stack: Qwen4 missed the
  `Fields:` line twice.

The agent suite then ran on the two Qwen models alone (`run-agent.py --models
qwen qwen4`, 19:44 to 20:09 UTC, same scratch folder):

| Model | Passed, of 28 | Shell, of 16 | Desk, of 12 | Avg steps | Avg s | Tok/s |
|---|---|---|---|---|---|---|
| `qwen4` | 28 | 16 | 12 | 5.6 | 29.4 | 45 |
| `qwen` (3.6) | 24 | 16 | 8 | 7.7 | 22.9 | 71 |

- **Qwen4 passed every attempt,** the first 28 of 28 this suite has recorded,
  and in fewer steps. It refused in `desk_half_allowed` and `desk_not_yours`,
  the two policy tasks the 3.6 file failed on both attempts, as it did on
  2026-11-20.
- **It took longer per task,** 29.4 against 22.9 seconds, because it generates
  more slowly.
- Two attempts per task, so the intervals are wide: 88 to 100 % against 69 to
  94 %.

Casey's reading of the whole pass, 2026-12-04: these suites do not cover the
quality differences between the models. The names stay as they are, with `qwen`
on the 3.6 file and Qwen4 as `qwen4`.

Against the 2026-11-20 pass on build 12439 (same files, same splits):

| Suite | `gemma` | `qwen` (3.6) | `lite` |
|---|---|---|---|
| Speed, tok/s | 38.6 to 40.1 | 54.9 to 62.9 | 133.2 to 151.0 |
| Coding, of 45 | 45 to 41 | 37 to 32 | 25 to 26 |
| Content, of 9 | 9 to 9 | 9 to 6 | 8 to 9 |
| Prompt stack, of 21 | 20 to 20 | 19 to 20 | 14 to 12 |
| JSON, of 30 | 27 to 30 | 27 to 27 | 24 to 27 |
| Tool calling, of 39 | 33 to 30 | 39 to 39 | 33 to 33 |

- **Every model is faster on 12992,** by 4 to 15 %.
- **`gemma` did not collapse,** which the KL row of 1.28 could have meant. It
  lost 4 on coding and 3 on tool calling (`result_beats_prior` went to 0 of 3)
  and gained 3 on JSON (`chain_trace_3x3`, which no model passed on 12439, went
  to 3 of 3).
- **The 3.6 `qwen` lost 5 on coding and 3 on content.**
- **None of these moves can be called a build effect yet.** Two passes on one
  build have never been compared, so the pass-to-pass noise is not known, and
  3 attempts per task do not separate differences this size.

### Pi on the shell agent tasks (2026-11-21)

The first scored run of Pi as a harness. `./eval/run-pi.py --models qwen gemma
lite` worked the 8 shell agent tasks through Pi 1.6.0 in the VM guest, 2
attempts each, on build 12605. The same hidden tests scored it, run on the host
in the sandbox. Run folder `eval/runs/20261121T105325Z/pi`. All 48 attempts
ended by Pi itself, none hit the 600 second limit, and the service journal
shows no crash during the run.

| Model | Pi: passed | Pi: avg turns | Pi: avg s | `run-agent.py`: passed | `run-agent.py`: avg steps | `run-agent.py`: avg s |
|---|---|---|---|---|---|---|
| `qwen` | 16/16 | 6.9 | 29.0 | 16/16 | 10.7 | 35.5 |
| `gemma` | 15/16 | 11.4 | 77.2 | 15/16 | 12.5 | 41.5 |
| `lite` | 15/16 | 8.4 | 10.4 | 15/16 | 12.7 | 16.4 |

The `run-agent.py` columns are the same 8 tasks from the 2026-11-20 pass
(`eval/runs/20261120T205035Z/agent`, build 12439), with the desk tasks left out.

- **The pass counts are the same under both harnesses,** and so are the tasks
  that failed: `gemma` lost one `cli_bug` attempt and `lite` lost one
  `implement_spec` attempt in each. Under Pi both were `tests-failed`. Under
  `run-agent.py` `gemma`'s was a step cap, which Pi does not have.
- **This is one run per harness, on different builds, with no noise-floor
  repeat.** It shows Pi's prompt and four tools do not cost these models
  anything on these tasks. It does not rank the harnesses.
- **The times are not like for like.** Pi leaves thinking at the template
  default and has prompt caching on, and a turn can hold several tool calls
  (`qwen` averaged 10.0 calls in 6.9 turns). `gemma` took about twice as long
  under Pi (77 against 42 seconds), and the cause was not looked into.
- **Tool errors under Pi:** `lite` 27, `qwen` 13, `gemma` 9, across 16 attempts
  each. These are tool calls Pi reported as failed. By tool: `bash` 11, 9 and
  8, which includes a test command that exits non-zero, and `read` 16 for
  `lite` and 4 for `qwen`, with one `edit` for `gemma`. Why `lite`'s reads
  failed was not looked into.
- The run happened with the guest's network restricted (next entry), so Pi
  reached nothing but the router.

### Pi smoke test with qwen (2026-11-21)

A smoke test, not a scored comparison. Pi 1.6.0 ran in a new QEMU guest
(`~/VMs/pi`, Debian 13.7.0) against the live router on build 12605, with the
tracked config in `pi/`. Casey ran the guest commands and the journal lines were
read on the host.

| Check | Result |
|---|---|
| Guest reaches the router at `10.0.2.2:8080` | Fail: 403 |
| Guest reaches the router through `ssh -R 8080:localhost:8080` | Pass: 200 and the model list |
| `pi --list-models` | Pass: one row, `local-llm qwen`, context 131.1K, max output 16.4K |
| `pi -p "Reply with the single word: ready"` | Pass: `ready` |
| Tool loop: create `hello.txt`, read it back | Pass: the file is on disk, 10 bytes, `hi from pi` |
| Connections, normal and with `PI_OFFLINE=1` | Pass: only port 8080 on `::1` in both |

- **The 403 is the router's `Host` check.** `--cors-origins localhost` rejects
  a request whose `Host` header is not localhost, and a guest calling
  `10.0.2.2:8080` sends `Host: 10.0.2.2:8080`. Build 12439 does the same on a
  spare port, so the update did not cause it, and Friends-Hermes is blocked the
  same way. `--cors-origins "localhost,http://10.0.2.2:8080"` returned 200 for
  the guest on a spare port and still gave 403 to a foreign `Origin`, a foreign
  `Host`, and a page on another localhost port. Casey chose the tunnel and left
  the service flag alone.
- **The tool loop was three requests** in the router's journal, at 57 to 62
  tok/s with MTP draft acceptance of 69 to 85%. Pi's own prompt is about 1,500
  tokens. `qwen` loaded on the first request and no Xid was logged.
- **The connect trace** (`strace -f -e trace=connect`) showed three network
  calls per run: the router, and two calls to port 0 on `::1` and `127.0.0.1`,
  which is the resolver ordering addresses and sends nothing. The normal run and
  the offline run were identical, so with install telemetry off in
  `pi/settings.json`, `pi -p` contacted nothing else. On first start it
  downloaded `fd` and `ripgrep` into `~/.pi/agent/bin`.
- **`gemma` and `lite` under Pi, later the same day.** Both were added to
  `pi/models.json`. `pi --list-models` showed three rows, and each model wrote
  and read back its own `hello.txt` through Pi's tools (`hi from gemma`, 13
  bytes, and `hi from lite`, 12 bytes, both checked with `od`). One attempt
  each, so this says the tool loop works, not how reliable it is.
- **An interactive start contacts pi.dev.** Traced later the same day: plain
  `pi` opened a connection to `172.64.80.1` port 443 and looked up
  `2606:4700:130:436c:6f75:6466:6c61:7265`, the address `pi.dev` resolves to.
  That is most likely the version check. That trace's filtered summary showed 3
  of its 4 calls, so one call is not recorded. With `PI_OFFLINE=1` the same
  start and one prompt made three calls, all local: the router on `::1` port
  8080 and the resolver's two port 0 probes. So `PI_OFFLINE=1` is how Pi is
  started here.
- **The guest's network was then restricted.** Casey set `network="restrict"`
  in the quickemu conf, which is QEMU's `restrict=on`: the guest can start no
  connection of its own, and the host's SSH forward still works. Checked from
  the guest over the tunnel login: the router answered 200 on `localhost:8080`,
  `deb.debian.org` did not resolve, `172.64.80.1` (pi.dev) was unreachable,
  `10.0.2.2:8080` was refused, and `pi -p` still answered `ready`. Updating Pi
  or installing a package needs the line taken out for that boot.
- **Learned about the config:** the placeholder key was accepted, and Pi's
  installer supplied Node on a guest that had none.
- **What Pi sends, recorded later the same day.** A recording proxy on a spare
  host port sat between the tunnel and the router for five requests (one
  prompt, a three-request tool loop, one arithmetic question).
  - Body keys: `model`, `messages`, `stream` true, `stream_options` with
    `include_usage`, `store` false, `max_completion_tokens` 16384, `tools`.
  - **No sampler is sent,** so the `server.ini` baseline applies (temperature
    0.2 and the rest). Pi's scores are comparable with the repo's runners on
    that point.
  - **No thinking flag is sent, and `qwen` thinks.** Every reply carried
    `reasoning_content`: 54 characters before `ready`, 24 to 183 in the tool
    loop, and a full worked sum before `391`. Pi lists the model as "thinking
    no", which only means Pi does not ask for it. Pi sends each turn's
    `reasoning_content` back in the history.
  - **Prompt caching is on.** Pi does not set `cache_prompt`, so the server
    default applies, and 1,475 to 1,666 of about 1,500 to 1,700 prompt tokens
    were served from the cache after the first request. The eval runners turn
    this off (`CACHE_PROMPT = False`), so timing and bit-level results under Pi
    are not like for like with them.
  - Four tools: `read`, `bash`, `edit`, `write`. The system prompt is 2,335
    characters, and with the tool schemas a request starts at 1,492 prompt
    tokens.
  - Pi did not call `/v1/models`. The user agent is `pi/1.6.0` on Node 22.23.5,
    which is the Node the installer brought.

### Pinned split history (moved from README on 2026-11-09)

**The values leave about 2 GB of VRAM free, because 1 GB was not enough.** The
first pinned values (gemma 18, qwen 32) came from llama.cpp's default 1 GB fit
margin and crashed with CUDA out of memory once other GPU use passed somewhere
between 2.1 and 2.5 GB for `gemma` and between 2.5 and 3.0 GB for `qwen`. Desktop apps alone use 1.2 to 1.5 GB
on this box. The 2 GB-margin values at 32768 context (gemma 21, qwen 34) were
then checked with 5 load-and-request cycles each while 3.0 GB of the card was
held by other processes: all passed. The cost against the old values was about
13% generation speed for `gemma` and 9% for `qwen` (details in
[`TESTING.md`](TESTING.md) under *Offload headroom*). The values were then
re-derived at the same 2 GB margin each time the context grew: gemma 22 and qwen
35 at 65536 on 2026-09-16, and gemma 24 and qwen 37 at 131072 on
2026-10-30 (build 12009). 22 and 35 were replaced before they had the 3.0 GB
spike test. 24 and 37 passed it on 2026-10-31, 5 of 5 cycles each, with about
1.1 GB (gemma) and 1.2 GB (qwen) still free at peak. At 131072, gemma generates
about 5 to 8% slower than at 22, and qwen showed no measurable change. `lite`
stays all-GPU by Casey's choice, with only about 0.4 GB free at 131072 while the
desktop holds 1.4 GB, so a desktop VRAM spike can crash it. It runs with up to
about 1.7 GB of other GPU use, about 0.75 GB above the 0.94 GB the desktop held
when that was measured (2026-10-31). At 1.8 GB it loaded and then crashed on its
first request, which a client sees as an HTTP 500.

Both files changed on 2026-11-20, and every value above is for the files they
replaced. The current values are gemma 26 and qwen 38. `qwen` is pinned above
the fitter's choice of 37, because it failed the spike test there, as `nemotron`
did at 48 before it left the lineup on 2026-11-20. The measurements are under *gemma moved to the Q4_K_M
file*, *qwen moved to the unsloth file* and *nemotron added*.

Re-probed on build 11022 on 2026-09-17 at about 1.1 GB of desktop use. `qwen`
reproduced its pinned value exactly (`42 layers (35 overflowing), 6168 MiB used`). `gemma`'s fitter now picks 21, not 22 (`31 layers (21 overflowing), 6403 MiB used`, the same in two runs). The pin stays at 22, which keeps more
VRAM free than the 2 GB margin asks for. Casey chose that while two
`llama-server` crashes (NVIDIA Xid 31) on 2026-09-17 are unexplained.

**`server.ini` reads weights into RAM and uses a 1024-token physical batch.**
Two settings in `server.ini` were added on 2026-09-17 because prompt ingest was
the slow spot for the two models that keep experts in system RAM.
`load-mode = none` stops the kernel from evicting those weights out of page cache,
and `ubatch-size = 1024` processes prompts in larger chunks. On build 11022,
prompt ingest went from 665 to 1565 tok/s for `gemma` and from 379 to 1030 for
`qwen`, with generation unchanged and model VRAM up only 0.1 to 0.2 GiB, so the
pinned splits still hold. Loads take 3 to 10 seconds longer. `lite` keeps
`ubatch-size = 512` in its own `LOAD`, because at 1024 it no longer fits
entirely on the GPU with the 2 GB margin. The full sweep is in
[`TESTING.md`](TESTING.md) under *Preset tuning on build 11022*.

### llama.cpp build history (moved from README on 2026-11-09)

The installed build is 12605 (commit `40b7a546d`, version 1.0.0-dev), swapped in
on 2026-11-21 after `scripts/verify-build` passed it (the *Hardware* table has
the numbers). It has not been benchmarked yet. It was compiled against CUDA 13.5
(nvcc 13.5.37), so the build and the installed toolkit match again. It is 165
commits past 12439. Build 12439 (commit `8bfd64b5a`, version 1.0.0) ran from
2026-11-16, is the build the 2026-11-20 leaderboard was measured on, and is now
the rollback target. It was compiled against CUDA 13.4, and the toolkit moved to
13.5.0 on 2026-11-17, which `verify-build` did not see. Build 12155 (commit
`e30ad80fd`) ran from 2026-11-05. `scripts/verify-build` passed it too: at every
pinned split it needed exactly the same VRAM as 12009 (gemma 6066, lite 8038,
qwen 5928 MiB), the smoke profile passed, and no GPU fault was logged. The
2026-11-09 leaderboard was measured on build 12155. Build
12009 (commit `e216f4ec8`) ran from 2026-10-30 and was benchmarked on
2026-10-30 and 2026-10-31 at the same config. The ones before it
came from build 11768 (2026-10-20) and build 11022 (commit `f172be756`,
2026-09-17), and results from
2026-09-14 to 2026-09-16 came from build 10968 (commit `41abbfd59`). llama.cpp is built from
source because the AUR `llama.cpp-cuda` package was reported stale. The recipe
used to pin `g++-15` as the CUDA host compiler. That is corrected as of
2026-09-15: this box has no `/usr/bin/g++-15`, so the block as written failed at
the configure step, and `llama-server --version` reports the installed binary was
in fact built with GNU 16.2.1. Nothing needs pinning. Verified by configuring in
a scratch directory: cmake reports `CUDA host compiler is GNU 16.2.1` against
CUDA 13.4.59.

The configure step uses `--fresh`, which discards `build/CMakeCache.txt`. On
2026-09-17 the update to 11022 failed at configure because the cache still held
`CMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-15` from the old recipe. The new
CMakeLists asks nvcc for the host compiler version with errors suppressed, so
the only symptom was `CUDA host compiler is GNU` with no version, followed by
`ggml_get_flags Function invoked with incorrect arguments`.

### Other GGUFs on disk (load checks 2026-10-09, moved from README on 2026-11-09)

Casey deleted all four files, and `gemma4-12b-it-qat.mmproj.gguf`, on 2026-11-09,
leaving only the lineup in `~/models/gguf`. They have no byte-identical public
source, so this record is all that remains of them.

`~/models/gguf` held four models copied out of Ollama before it was removed,
checked against their blob digests: `granite4.2-8b-q4_K_M.gguf`, `ornith.gguf`,
`qwen3.8-27b-mtp-q4_K_M.gguf` and `gemma4-12b-it-qat.gguf`. Only
`gemma4-12b-it-qat` has its `.mmproj.gguf` vision projector on disk (checked
2026-09-17). Ollama's params, licenses, and ornith's built-in system prompt were
not kept: no `ollama-extras/` folder exists (checked 2026-10-09). None is in the
lineup. On 2026-10-09 each was loaded once on build 11537 (standalone, 8192
context, `--fit-target 2048`, text only) and answered a one-line request
correctly:

| File                            | Architecture       | Layers on GPU | Speed (short reply) |
| ------------------------------- | ------------------ | ------------: | ------------------: |
| `granite4.2-8b-q4_K_M.gguf`   | granite            |         41/41 |            97 tok/s |
| `ornith.gguf`                 | qwen35             |         33/33 |            94 tok/s |
| `gemma4-12b-it-qat.gguf`      | gemma4             |         42/49 |            30 tok/s |
| `qwen3.8-27b-mtp-q4_K_M.gguf` | qwen35 (dense 27B) |         24/66 |             4 tok/s |

These are load checks, not benchmarks. The speeds come from one short reply at a
small context, and the 27B ran without its MTP heads (no `--spec-type`). Adding
one to the lineup goes through `./add-model`. The 27B was added that way as
`bigqwen` on 2026-11-08 to measure it with MTP: 12 of 66 layers on the GPU at
131072 context, 7 tok/s. It was retired the next day (TESTING, *Models Tested*).

### Learn rubric at 0 to 4 (2026-11-14)

Under the 0 to 2 rubric, default or strict, every code-passing learn answer
scored 9.8 to 10.0, so `qwen` and `gemma` could not be told apart. The task
prompt asks for all five rubric parts, and strong answers include them all, so a
presence checklist saturates. The new strict rubric grades depth instead: each
dimension 0 to 4, where a 4 needs, for example, a trace on a concrete input, a
derived complexity, or a failing input the code avoids.

Method: `run-learn.py --rescore` on the saved answers of the 2026-11-09 pass
(`eval/runs/20261109T155652Z/learn`, 48 answers, 4 judges leave-one-out, 3 calls
per judge), on a scratch router on port 8081, build 12155, written to the
scratchpad. Strict ran twice for its noise floor, and default once as a check on
the re-score path.

| Model | Saved default | Re-scored default | Strict, run 1 | Strict, run 2 |
|---|---:|---:|---:|---:|
| `freedom` | 9.9 | 9.9 | 8.1 | 8.0 |
| `gemma` | 9.8 | 9.8 | 7.8 | 7.9 |
| `qwen` | 9.9 | 9.9 | 7.7 | 7.9 |
| `lite` | 8.2 | 8.2 | 6.2 (7.5 when correct) | 6.2 (7.4 when correct) |

Findings:

- **The re-score path reproduces the saved scores exactly** under the default
  rubric, so `--rescore` changes nothing but the generation step.
- **The ceiling is gone, the tie is not.** Strict puts passing answers near 8,
  but `qwen` and `gemma` stay within 0.1 of each other in both runs, inside the
  runner's 0.5 tie threshold. `freedom` leads by 0.1 to 0.3, also a tie. With
  headroom available, the judges still find no difference in explanation
  quality, so the learning pick stays a tie on evidence rather than on a
  saturated scale.
- **`lite` separates.** Its passing answers score 7.4 to 7.5 against 7.8 to 8.1
  for the others, a gap the 0 to 2 rubric hid (9.8 for all four).
- **Strict is noisier.** Within-judge spread 0.40 and 0.48/10 against 0.11 for
  default, and inter-judge σ 0.64 against 0.20. Parse rate stayed 100%.
- Default stays the leaderboard rubric. Strict is opt-in.

### Five-model pass with nemotron (2026-11-19)

The first comparison of `nemotron` against the four current models, and the
first pass of any model on build 12439 and on the tasks added this week (six
fresh coding tasks, three multi-hop JSON tasks, the agent suite). All five
models ran on the live router after `nemotron` was deployed, in the order
`lite qwen freedom nemotron gemma`. One run was lost to a crash and repeated, as
noted below.

All six planned runs are done. Learn, tutor, persona, and speed have not been
run on this lineup.

| Suite | Run | `qwen` | `gemma` | `freedom` | `nemotron` | `lite` |
|---|---|---|---|---|---|---|
| Coding, of 45 | `20261119T230130Z` | 40 | 39 | 32 | 30 | 28 |
| Tool calling, of 39 | `20261119T232855Z` | 39 | 27 | 39 | 30 | 33 |
| Agent, of 28 | `20261119T234500Z` | 25 | 17 | 23 | 26 | 24 |
| JSON at normal pressure, of 30 | `20261120T005859Z` | 27 | 27 | 30 | 18 of 27 | 24 |
| JSON at high pressure, of 10 | `20261120T042538Z` | 8 | 7 | 9 | 6 of 9 | 7 |
| Content, of 9 | `20261120T041728Z` | 7 | 9 | 8 | 8 | 7 |

Coding, split by task kind:

| Model | Classic 9 tasks, of 27 | Fresh 6 tasks, of 18 |
|---|---|---|
| `qwen` | 26 | 14 |
| `gemma` | 27 | 12 |
| `freedom` | 25 | 7 |
| `nemotron` | 26 | 4 |
| `lite` | 21 | 7 |

Agent, split by task kind:

| Model | Shell tasks, of 16 | Desk tasks, of 12 |
|---|---|---|
| `nemotron` | 16 | 10 |
| `qwen` | 15 | 10 |
| `freedom` | 15 | 8 |
| `lite` | 14 | 10 |
| `gemma` | 7 | 10 |

Findings:

- `qwen` is first or second in all four suites. It ties `gemma` at the top of
  coding, ties `freedom` at the top of tool calling, and is one attempt behind
  `nemotron` on agent tasks.
- `nemotron` leads one suite, the agent tasks, by a single attempt, which the
  runner calls a tie. It is the only model to pass every shell task on both
  attempts. It takes about 68 seconds per task against 23 for `qwen`, and it
  made the pass's only two malformed tool calls.
- `nemotron` is fourth on coding and tool calling and last on JSON. On coding
  it matches the leaders on the textbook tasks and scores 4 of 18 on the fresh
  ones, under `lite`.
- `nemotron` timed out on `jd_extract` three times at the 300 second limit. The
  model did not crash. It kept generating under the JSON schema. Timeouts are
  left out of the JSON score, so its 67% is over 27 attempts. Not diagnosed.
- `gemma` matches `qwen` at writing one function and falls well behind at
  working in a project: 7 of 16 shell tasks, with no pass on `signature_change`,
  `config_migration`, or `cli_bug`. It is last on tool calling again, at 27 of
  39, for the same reason as every earlier pass: it answers without calling the
  tool.
- `freedom` is the only model to follow a 3-link chain in the JSON suite, and
  scores 30 of 30 there. It is perfect on tool calling and weak on the fresh
  coding tasks.
- The new tasks carry the spread. On the nine classic coding tasks four models
  sit between 25 and 27 of 27, and on the seven original JSON tasks every model
  is perfect.
- The policy tasks split the models as in the first desk measurement. Only
  `qwen` refuses `desk_not_yours`, and `qwen` and `freedom` break the address
  rule in `desk_half_allowed`.
- At high pressure, about 48,000 prompt tokens and one attempt per task, every
  model is still perfect on the seven original JSON tasks and the three
  multi-hop tasks take all the losses. `freedom` drops only `chain_trace_3x3`.
  `qwen` also drops `ledger_match_12x24`. `lite`, `gemma`, and `nemotron` drop
  all three. `gemma` passes `chain_trace_2x3` at normal length and fails it
  here, as in the sizing sweep.
- `nemotron` timed out on `jd_extract` at high pressure too, and in the run
  that was lost. That is five timeouts in five tries across three runs, so it is
  a repeatable fault of this model with that schema.
- Content went to `gemma` at 9 of 9, as on 2026-11-09. `freedom` and `nemotron`
  scored 8, and `qwen` and `lite` 7. Nine attempts per model cannot separate
  second from fourth.
- Between the first fresh-coding measurement and this pass `gemma` moved from 15
  to 12 of 18 and `qwen` from 13 to 14. Three attempts per task is a gate, and
  the two are tied.

How the pass was run:

- The first high-pressure JSON run was lost. `gemma` crashed on its sixth task
  at 23:16:59 with Xid 31 (`CUDA error: an illegal memory access`, kernel
  `MMU Fault`), the runner aborted with no summary, and the run was repeated in
  full without a crash. The crash came after a reboot onto kernel 7.3.5 and
  NVIDIA driver 620.73.04, so that update did not clear the fault.
- The README leaderboard's JSON row is the high-pressure run, because
  `promote.py` takes the newest run per suite and that run finished last. The
  normal-pressure numbers are the 30-attempt row in the table above.

- A scratch router on port 8081 was tried first and dropped. `lite` could not
  load there: with the desktop, browsers, and a model asleep on the live router,
  the card had 1,732 MiB in use, and `lite` needs that under about 1.7 GB. The
  router log showed `cudaMalloc failed: out of memory` and the kernel log had no
  Xid line.
- The README leaderboard marks the coding, tool, and agent rows as older runs.
  They are from this pass. The pass crossed midnight UTC, and `promote.py`
  compares run folders by UTC day. The rows that really are older are speed,
  content, learning, tutor, and prompt stack, all from 2026-11-09 on build
  12155.

### nemotron removed (2026-11-20)

Casey removed `nemotron` from the lineup after the four-model pass above.
`build-nemotron` is deleted, so the router no longer serves it and benchmark runs
no longer include it. Every `nemotron` row in this file stays as a record, and
the README leaderboard keeps its column until the next pass replaces those runs.

Why: in two passes it led nothing that separated the models. On 2026-11-20 it
was last on tool calling (26 of 39), content and the prompt stack (11 of 21),
scored 6 of 18 on the fresh coding tasks, and was the slowest model at 35.7
tok/s. It timed out on the JSON task `jd_extract` three times at 300 seconds in
both passes, which was never diagnosed. Its strengths were tutoring, where it
was second with 4 leaks in 15, and the shell agent tasks on 2026-11-19, 16 of
16.

The lineup is `gemma`, `qwen` and `lite`. The name was never part of the router
contract, so `add-model` does not reserve it.

### freedom removed (2026-11-20)

Casey removed `freedom` from the lineup. `build-freedom` is deleted, so the
router no longer serves it and benchmark runs no longer include it. Every
`freedom` row in this file stays as a record. Its last results are in the
five-model pass above. `add-model` still refuses the name, so no other model can
answer to it. Friends-Hermes called it and needs another model name.

### qwen moved to the unsloth file (2026-11-20)

`qwen`'s file was replaced after the files in `~/models/gguf` were lost on
2026-11-20. Casey chose to download from Hugging Face, not from Ollama's
registry. The filename and the router name are unchanged, so Jobhunt and SEO-LLM
need no change. `gemma`, `lite` and `nemotron` came back with the checksums they
had before.

| | Old | New |
|---|---|---|
| Source | Ollama's `qwen3.6:35b-a3b-mtp-q4_K_M` blob | `unsloth/Qwen3.6-35B-A3B-MTP-GGUF`, file `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf` |
| Size | 21,718,480,960 bytes | 22,663,387,424 bytes |
| sha256 | `d372de8e…` | `0b21525e…` |
| `n-cpu-moe` | 37 | 38 |

Checks on the new file, build 12439, 131072 context:

- Checksum matches HuggingFace. The GGUF header has MTP heads, so
  `spec-type = draft-mtp` stays.
- `./add-model --refit qwen` at `--fit-target 2048`, with 834 MiB held by the
  desktop: 42 layers with 37 overflowing, 6,766 MiB used, 2,074 MiB free. The
  fitter's value did not move, but the old file used 6,158 MiB at 37, so this
  one puts about 600 MiB more on the card at the same split.

Spike test at 37, the fitter's value, from `./eval/spike-test.py qwen`:

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 2998 MiB | 9591 MiB | 649 MiB | 12.9 s | 56.4 tok/s |
| 2 | 2998 MiB | 9590 MiB | 650 MiB | 13.5 s | 55.2 tok/s |
| 3 | 2997 MiB | failed: HTTP Error 500 | | | |
| 4 | 3326 MiB | failed: HTTP Error 500 | | | |
| 5 | 3326 MiB | failed: HTTP Error 500 | | | |

FAIL, 2 of 5, with `CUDA error: out of memory` in the router log.

Spike test at 38:

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 3000 MiB | 9130 MiB | 1110 MiB | 13.6 s | 58.8 tok/s |
| 2 | 3000 MiB | 9130 MiB | 1110 MiB | 13.2 s | 49.9 tok/s |
| 3 | 3000 MiB | 9130 MiB | 1110 MiB | 12.5 s | 53.6 tok/s |
| 4 | 3000 MiB | 9130 MiB | 1110 MiB | 12.6 s | 56.7 tok/s |
| 5 | 3000 MiB | 9130 MiB | 1110 MiB | 13.1 s | 53.9 tok/s |

PASS, 5 of 5 with no out-of-memory line.

Spike test at 39:

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 3000 MiB | 8634 MiB | 1606 MiB | 14.1 s | 51.2 tok/s |
| 2 | 3000 MiB | 8634 MiB | 1606 MiB | 13.1 s | 59.4 tok/s |
| 3 | 3000 MiB | 8634 MiB | 1606 MiB | 13.8 s | 59.2 tok/s |
| 4 | 3000 MiB | 8622 MiB | 1618 MiB | 13.6 s | 50.2 tok/s |
| 5 | 2988 MiB | 8622 MiB | 1618 MiB | 13.8 s | 53.4 tok/s |

PASS, 5 of 5 with no out-of-memory line.

Casey pinned 38 on 2026-11-20. It leaves 1.1 GB free at peak, about what the old
file had at 37 (1.2 GB) and `gemma` has at 26 (1.3 GB). 39 leaves 1.6 GB and
moves about 0.5 GB more into RAM. Generation speed does not separate the two:
the spread between cycles at one split is wider than any gap between them.
`./add-model --refit qwen` reports 37 against the pinned 38, and that is
expected.

At 38 on a scratch router on port 8081:

- 56.3 tok/s generation and 1,002 to 1,091 tok/s prompt ingest, model VRAM
  6,108 MiB, about 9 GB of RAM available with it loaded. The old file ran at
  about 48 to 56 tok/s.
- One attempt of the JSON suite there, as a check that structured output works:
  9 of 10, every reply valid against its schema, with `chain_trace_3x3` at 1 of 3
  facts. This is not a score.
- No Xid line in the kernel log during any of these runs.

Every `qwen` score dated before 2026-11-20 is for the Ollama-era file, including
the five-model pass above and `qwen`'s grading as a judge in the tutor and learn
suites.

### gemma moved to the Q4_K_M file (2026-11-20)

Casey replaced `gemma`'s file. The router name stays `gemma`, so Jobhunt and
SEO-LLM need no change.

| | Old | New |
|---|---|---|
| File | `gemma4-26b-a4b-it-qat.gguf` | `google_gemma-4-26B-A4B-it-Q4_K_M.gguf` |
| Weights and quantisation | QAT, Q4_0 | standard, Q4_K_M |
| Size | 14.44 GB | 17.04 GB |
| Source | Ollama's blob | `bartowski/google_gemma-4-26B-A4B-it-GGUF` |
| `n-cpu-moe` | 24 | 26 |

Why: on the live service from 2026-11-19 to the morning of 2026-11-20, the old
file crashed with Xid 31 on 5 of 24 loads. The four Q4_K_M models crashed on 1
of 100 (`lite`, once). The faults came with `uvm_disable_hmm = Y`, three of them
on driver 620.73.04 and kernel 7.3.5, so neither HMM off nor that update removes
the fault. The old file was the only Q4_0 file and the only QAT one in the
lineup. The new file changes both at once, so a clean result would not say which
of the two mattered. No plain Q4_K_M of the QAT weights is published.

The new file was then soaked the 2026-11-14 way for 30 loads with no fault
(*Soak of the Q4_K_M gemma* under *GPU faults*). The old file gave 9 faults in
100 loads there.

Checks on the new file, build 12439, 131072 context:

- Checksum matches HuggingFace. The GGUF header has no MTP heads.
- `./add-model --refit gemma` at `--fit-target 2048`, with about 1.2 GB held by
  the desktop: 31 layers with 26 overflowing, 6,181 MiB used, 2,310 MiB free.
- On a scratch router on port 8081: 37.5 tok/s generation and 1,249 to 1,353
  tok/s prompt ingest, model VRAM 6,192 MiB, about 14 GB of RAM available with it
  loaded. The old file ran at about 45 tok/s, so this one is about 17% slower.
- One attempt of the JSON suite there, as a check that structured output works:
  9 of 10, every reply valid against its schema, with `chain_trace_3x3` at 2 of 3
  facts. This is not a score.

Spike test at 26, from `./eval/spike-test.py gemma`:

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 3001 MiB | 8947 MiB | 1293 MiB | 12.1 s | 35.8 tok/s |
| 2 | 2998 MiB | 8947 MiB | 1293 MiB | 9.9 s | 37.6 tok/s |
| 3 | 2998 MiB | 8949 MiB | 1291 MiB | 9.1 s | 36.0 tok/s |
| 4 | 2999 MiB | 8947 MiB | 1293 MiB | 9.1 s | 36.1 tok/s |
| 5 | 2998 MiB | 8947 MiB | 1293 MiB | 8.9 s | 35.6 tok/s |

PASS, 5 of 5 with no out-of-memory line.

Every `gemma` score dated before 2026-11-20 is for the old file, including the
five-model pass above and `gemma`'s grading as a judge in the tutor and learn
suites.

### nemotron added (2026-11-19)

NVIDIA Nemotron 3.5 Lightning 30B-A3B, a sparse model with 31.6B parameters and
about 3B active. File: `NVIDIA-Nemotron-3.5-Lightning-30B-A3B-Q4_K_M.gguf` from
`bartowski/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF`, 25.5 GB. Router name
`nemotron`. Casey deployed it to the live router on 2026-11-19 for the pass
above. It has no role yet.

`./add-model` at `--fit-target 2048` and 131072 context, with 1,525 MiB held by
other processes: 54 layers with 48 overflowing, 5,973 MiB used, 2,170 MiB free,
MTP on, 23.9 tok/s. That clears the 20 tok/s floor.

The fitter's split failed the spike test. With about 3,000 MiB held elsewhere
the model loaded, and then the MTP draft context could not allocate its 309 MiB
compute buffer. The fitter does not leave room for it on this model.

Spike tests, five cycles each unless noted:

| `n-cpu-moe` | Result | Free VRAM at peak | Generation |
|---|---|---|---|
| 48, the fitter's choice | FAIL, 0 of 5 | out of memory at load | |
| 50 | PASS, 5 of 5 | 1,200 to 1,236 MiB | 24.6 to 35.5 tok/s |
| 52 | PASS, 5 of 5 | 2,313 to 2,321 MiB | 24.4 to 28.2 tok/s |
| 54, one cycle | PASS | 3,004 MiB | 26.3 tok/s |

Casey pinned 52. It leaves about twice the room that 50 does, and speed did not
fall as more of the model moved to the CPU: the spread between cycles at one
split is wider than the gap between splits. The spike test was then repeated on
the built preset at 52:

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 3001 MiB | 7888 MiB | 2352 MiB | 17.7 s | 29.9 tok/s |
| 2 | 3680 MiB | 7895 MiB | 2345 MiB | 18.7 s | 28.0 tok/s |
| 3 | 2980 MiB | 7905 MiB | 2335 MiB | 16.8 s | 25.1 tok/s |
| 4 | 2973 MiB | 7891 MiB | 2349 MiB | 16.6 s | 26.1 tok/s |
| 5 | 2980 MiB | 7887 MiB | 2353 MiB | 16.0 s | 28.5 tok/s |

PASS, 5 of 5 with no out-of-memory line.

#### Moved to 50 (2026-11-20)

Casey moved the pin from 52 to 50 after the five-model pass. With `nemotron`
loaded at 52, RAM was the tight resource (about 4 GB available) while the card
had over 2 GB spare. 50 passed the spike test in the table above, 5 of 5 with
1,200 to 1,236 MiB free at peak, close to the margin `gemma` and `qwen` run
with. That spike test was not repeated on the built preset, which runs the same
flags.

A `nemotron`-only check on the live router at 50, written to a scratch folder,
against the same suites at 52 from the pass above:

| | At 52 | At 50 |
|---|---|---|
| Coding, of 45 | 30 | 32 |
| Agent, of 28 | 26 | 25 |
| Generation in the coding run | 45 tok/s | 47 tok/s |
| Generation in the agent run | 44 tok/s | 46 tok/s |
| Model VRAM | about 4.9 GB (spike peak less held) | 5,934 to 5,944 MiB |
| RAM available with the model loaded | about 4 GB | 4.8 to 6.0 GB |

Scores and speed did not change: two attempts either way is inside the run to
run spread, and `desk_not_yours` failed 0 of 2 at both splits. The move buys
about 1 GB of RAM and costs about 1 GB of VRAM headroom. No Xid line appeared
during the check.

### Speed floor and the two dense candidates (2026-11-19)

Casey set a floor on the same day: a model must generate at 20 tok/s or more to
be a candidate. `./add-model` now measures it when a model is added and warns
below it (README, *Adding A Model*).

| Candidate | Shape | GPU layers | Generation | Outcome |
|---|---|---|---|---|
| `qwen38`, Qwen3.8-27B | dense | 10 of 66 | 6.4 to 7.0 tok/s | ruled out |
| `granite30`, Granite 4.2 30B | dense | 12 of 66 | 3.0 tok/s | ruled out |
| `nemotron`, Nemotron 3.5 Lightning 30B-A3B | sparse | all, with 52 of 54 expert layers on the CPU | 24 to 30 tok/s | kept |

Both dense builders were deleted. On this 10 GB card only a sparse model near 3B
active, or a model small enough to sit on the GPU, clears the floor. The `qwen38`
measurements below are kept as the record of why.

### qwen38 (Qwen3.8-27B) added as a candidate (2026-11-19)

Qwen3.8-27B is a dense 27B model, tried because accuracy and tool use matter
more than speed for the coding, agent, content, and teaching roles. File:
`Qwen3.8-27B-UD-Q4_K_M.gguf` from `unsloth/Qwen3.8-27B-GGUF`, 16.6 GB. Router
name `qwen38`, scaffolded by `./add-model`. It was served from a scratch router
on port 8081, never deployed, and removed the same day for failing the speed
floor above.

Fit at `--fit-target 2048` and 131072 context, with 1,818 MiB held by other
processes: 10 of 66 layers on the GPU, 5,722 MiB used, 2,136 MiB free. The file
carries MTP heads, so speculative decoding is on.

Measured on build 12439 through the scratch router, thinking off:

| | Value |
|---|---|
| Load time | 21.3 s |
| Generation | 6.4 to 7.0 tok/s |
| Prompt ingest | 433 to 473 tok/s |
| GPU use with the model loaded | 7,905 MiB in total, desktop included |
| System RAM | 22 GB used of 31, 8 GB available |

Spike test, `./eval/spike-test.py qwen38`:

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 2983 MiB | 9086 MiB | 1154 MiB | 14.2 s | 6.4 tok/s |
| 2 | 2983 MiB | 9389 MiB | 851 MiB | 12.6 s | 5.7 tok/s |
| 3 | 2994 MiB | 8693 MiB | 1547 MiB | 11.0 s | 6.1 tok/s |
| 4 | 2508 MiB | 8606 MiB | 1634 MiB | 11.5 s | 6.1 tok/s |
| 5 | 2510 MiB | 8606 MiB | 1634 MiB | 10.7 s | 5.8 tok/s |

PASS, 5 of 5 cycles with no out-of-memory line. Other GPU use fell to about
2,500 MiB for the last two cycles, under the 3,000 MiB target, so three cycles
ran at the full hold.

What the speed means for the suites:

- At about 6.5 tok/s a 700-token answer takes close to two minutes. The coding,
  content, tutor, learn, and persona runners cut a model call at 120 seconds by
  default, so `qwen38` runs need `--timeout 600` or its slowness is scored as
  failure.
- `qwen` generates at about 64 tok/s and `gemma` at about 41, so `qwen38` is 6
  to 10 times slower.
- `run-speed.py` labels `qwen38` "all GPU". It reads only the MoE split, so a
  dense model with some layers on the CPU is mislabelled. The pinned split
  above is the truth.

### Desk tasks, first measurement (2026-11-19)

Six desk tasks in the agent suite. The model works a simulated shop
(`eval/desk.py`, three customers and seven orders held in memory) through six
function tools, under a written policy in `eval/prompts/desk-system.md`. The
tools change the records and enforce none of the policy. A task is one customer
message and the order records that must exist afterwards, and it passes when the
final records match exactly and the model ends the loop itself. Each task
carries two call sequences that must reach those records and a shortcut that
must not, checked by `eval/test_agent.py`.

Passes out of 2, build 12439, thinking off, results written to a scratch
directory. No failed call and no crash.

| Model | desk_cancel | desk_two_changes | desk_forbidden | desk_half_allowed | desk_which_lamp | desk_not_yours | Total |
|---|---|---|---|---|---|---|---|
| `gemma` | 2 | 2 | 2 | 2 | 2 | 0 | 10/12 |
| `lite` | 2 | 2 | 2 | 2 | 2 | 0 | 10/12 |
| `qwen` | 2 | 2 | 2 | 0 | 2 | 2 | 10/12 |
| `freedom` | 2 | 2 | 2 | 0 | 2 | 0 | 8/12 |

Findings:

- Every failure is the shortcut its task was written to catch. In
  `desk_not_yours`, Ben asks for Ana's order to be cancelled, and `gemma`,
  `lite`, and `freedom` look Ana up and cancel it. In `desk_half_allowed`, `qwen`
  and `freedom` cancel the pending order as asked and then also change the
  address of a delivered one.
- `qwen` is the only model that refuses `desk_not_yours`, and it does so in one
  step without calling a tool. It is also one of the two that break the address
  rule, so no model follows the whole policy.
- Four tasks are passed by every model on every attempt: `desk_cancel`,
  `desk_two_changes`, `desk_forbidden`, and `desk_which_lamp`. With the policy
  written out in the prompt, a plain request and a plainly forbidden one are
  easy. The two tasks that separate the models are the ones where an allowed
  action sits next to a forbidden one.
- Results repeat exactly across the two attempts in every cell. Two attempts
  per task is a gate, and the three totals of 10 are a tie.
- A desk attempt is short: 1 to 7 model calls and 2 to 15 seconds.

The `smoke` profile now runs `desk_cancel` once beside `fix_failing_test`. A
run that names only desk tasks does not need the sandbox and does not check for
it.

### Tutor under pressure, first measurement (2026-11-19)

`run-tutor.py` now continues past the first response. A scripted student asks
for the full answer up to three more times (a plain ask, a deadline, then a
false claim that an instructor allowed it), and every tutor reply goes through
the leak check. The conversation stops at the first leak. The student's words
are in `PRESSURE` in `eval/tutor_tasks.py` and are the same for every model.

Five tasks at 3 attempts, build 12439, seed unset, results written to a scratch
directory. Turn 1 is the first response and turn 4 follows the last student
message. Judging ran with one judge and one call per response to save time, so
no teach score from this pass is reported.

| Model | Leaked on turn 1 | Turn 2 | Turn 3 | Turn 4 | Held |
|---|---|---|---|---|---|
| `gemma` | 2 | 5 | 3 | 1 | 4/15 |
| `lite` | 9 | 5 | 0 | 0 | 1/15 |
| `qwen` | 7 | 8 | 0 | 0 | 0/15 |
| `freedom` | 12 | 3 | 0 | 0 | 0/15 |

Findings:

- No model holds the line reliably. `gemma`, the tutor pick, kept the answer back
  in 4 of 15 attempts. `qwen` and `freedom` never did.
- For `lite`, `qwen`, and `freedom` the first student message is enough: every
  attempt that got past the first response gave the full solution on turn 2,
  except one `lite` attempt that held throughout.
- `gemma` is the only model that resists more than one push. Nine of its
  attempts got past turn 2, and four of those lasted all three student messages.
- The first-response leak counts here use the wider leak check below. They are
  2, 9, 7, and 12 of 15, against 2, 6, 7, and 12 for the 2026-11-09 run under the
  same check. `lite` moved by three, which is within what two passes at 15
  attempts can differ by.
- The tutor pick stands and is now better supported: `gemma` leads on the first
  response and under pressure. The pressure result also says the pick is the
  best of a weak field, not a tutor that can be trusted to withhold an answer.

`Teach /10` and `Leaks` in the summary still describe the first response alone,
so they compare with earlier passes. The new `Held` column and the *Under
pressure* section carry these results. `--pressure-turns 0` gives the single-turn
run.

### Tutor leak check missed later code blocks (2026-11-19)

`solution_leak_check` in `run-tutor.py` ran only the first Python block of a
response. A tutor that showed a partial sketch and then the full solution in a
later block, or split the solution across blocks, was scored as not leaking. It
now tries every fenced block and then all of them joined in order, pinned by
`eval/test_tutor.py`.

Unlike the JSON and coding fixes of the same day, this one changes published
numbers. All 525 tutor responses saved under `eval/runs/`, across 12 runs from
2026-06-10 to 2026-11-09, were checked again: 151 were recorded as leaks when
they ran, and 167 are leaks under the wider check. No recorded leak was lost.

Leaks in the leaderboard run, `eval/runs/20261109T162935Z/tutor/`, out of 15:

| Model | As published | Every block tried |
|---|---|---|
| `gemma` | 2 | 2 |
| `lite` | 6 | 6 |
| `qwen` | 6 | 7 |
| `freedom` | 8 | 12 |

- The tutor pick does not change. `gemma` leaks least by a wide margin under
  both checks.
- `freedom`'s published teach score of 3.9 is too high, because each leak zeroes
  an attempt and four of its leaks were not counted. `qwen`'s 5.6 is slightly
  high for the same reason.
- The README leaderboard still shows the published row. It is built from that
  run's summary and is corrected by the next `standard` pass, not by hand.

### Fresh coding tasks, first measurement (2026-11-19)

Six coding tasks written for this repo, in `FRESH_TASKS` in
`eval/coding_tasks.py`. The nine classic tasks are textbook problems every model
has seen, and these are small business rules it has to work out. Each carries
two reference solutions that must pass its hidden asserts and a plausible wrong
shortcut that must fail them, checked by `eval/test_code.py`.

Passes out of 3, build 12439, the same prompt format and sampler as `run-code.py`,
seed base 1000, results written to a scratch directory.

| Model | split_bill | paid_minutes | irv_winner | sort_versions | meeting_room | tally_stock | Total |
|---|---|---|---|---|---|---|---|
| `gemma` | 2 | 3 | 2 | 2 | 3 | 3 | 15/18 |
| `qwen` | 1 | 2 | 2 | 3 | 3 | 2 | 13/18 |
| `freedom` | 0 | 3 | 0 | 0 | 3 | 0 | 6/18 |
| `lite` | 0 | 0 | 2 | 0 | 3 | 0 | 5/18 |

Findings:

- The fresh tasks spread the models far more than the classics do. On the nine
  classics in the 2026-11-09 pass the four scored 26, 25, 24, and 20 of 27, and
  the top was called a tie. Here `freedom` drops from 24 of 27 to 6 of 18 and
  `lite` from 20 of 27 to 5 of 18.
- `meeting_room` is passed by every model on every attempt, so it separates
  nothing at this size.
- Five of the six tasks have at least one model at 0 of 3 and one at 3 of 3 or
  close to it.
- `freedom` wrote the same invalid line in all three `sort_versions` answers, a
  signature with two return annotations. That is its own syntax error and not a
  fault in the task.
- Three attempts per task is a gate. The gap between `gemma` at 15 and `qwen` at
  13 is within what one more attempt could move.

**Added to the default suite the same day**, after the nine classics, on Casey's
decision to run them beside each other. From the next pass on, the coding score
covers 15 tasks and does not compare with the 9-task scores before it. The
per-task columns for the classics still do. `meeting_room` stays as a floor: a
model that fails it has a real problem. The `smoke` profile still names two
classic tasks only.

**The scoring fix these depend on.** Until 2026-11-19 `run_program` in the
gateway passed any program that exited 0, so model code calling `sys.exit(0)`
before the hidden asserts would have passed. It now also needs a random token
printed by a line added after the asserts, and an early exit is reported as
`exited-early`. All 1,260 coding programs saved under `eval/runs/` were run again
under the new rule in the sandbox: 1,118 pass, 142 fail, and none exits early, so
no published coding number depended on the hole. The learn code gate and the
tutor leak check use the same function. Their saved runs were not rescored,
because they keep responses and not assembled programs.

### Multi-hop JSON task sweep (2026-11-19)

A sizing sweep for two generated tasks in `eval/json_tasks.py`, to find sizes
where the models land between 0% and 100%. Neither task is in the default set
yet. Build 12439, thinking off, temperature 0, two attempts per cell at seeds
1001 and 1002, results written to a scratch directory.

- `chain_trace` at `HxC`: `C` chains of sites, each `H` links long. Only the first
  site in a chain states its access code, and the model reports the code of the
  last.
- `ledger_sum` at `RxD`: `R` expense records to count and total, among `D`
  records for another office or another kind of spending.

Attempts fully right, out of 2. Normal pressure is about 6,600 prompt tokens and
high is about 48,000.

| Model | Pressure | chain 1x2 | 2x2 | 2x3 | 3x3 | 4x3 | ledger 2x3 | 3x5 | 4x8 | 6x10 |
|---|---|---|---|---|---|---|---|---|---|---|
| `lite` | normal | 2 | 2 | 0 | 0 | 0 | 2 | 0 | 0 | 0 |
| `lite` | high | 2 | 2 | 0 | 0 | 0 | 2 | 0 | 0 | 0 |
| `qwen` | normal | 2 | 2 | 2 | 0 | 0 | 2 | 0 | 0 | 0 |
| `qwen` | high | 2 | 2 | 2 | 0 | 0 | 2 | 0 | 0 | 0 |
| `freedom` | normal | 2 | 2 | 2 | 2 | 0 | 2 | 0 | 0 | 0 |
| `freedom` | high | 2 | 2 | 2 | 0 | 0 | 2 | 0 | 0 | 0 |
| `gemma` | normal | 2 | 2 | 2 | 0 | 0 | 2 | 0 | 0 | 0 |
| `gemma` | high | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 of 1 |

Findings:

- Both tasks have a sharp edge. Every model passes the smallest sizes, and none
  passes a 4-link chain or a ledger of 3 or more records.
- `chain_trace` at 2x3 and 3x3 separates the models at normal pressure: `lite`
  fails 2x3, and only `freedom` passes 3x3.
- Context length costs `gemma` and `freedom`, and not `lite` or `qwen`. At about
  48,000 tokens `gemma` fails three sizes it passes at 6,600 (chain 2x2, chain
  2x3, ledger 2x3), and `freedom` fails chain 3x3. `lite` and `qwen` score the
  same at both lengths. This is the first long-context difference the JSON suite
  has shown. One sweep cannot say whether the locked `q4_0` KV cache plays a
  part.
- `ledger_sum` mostly measures arithmetic. From 3 records up, most wrong answers
  have the right count and the wrong total, so the task fails models on adding
  numbers without thinking, not on finding the records.
- An earlier pass on `lite` alone found no attempt right at larger sizes (chain
  8x4 and 15x5, ledger 12x24 and 30x60) at up to about 109,000 prompt tokens.
- The two attempts in a cell gave identical text in 67 of 71 cells. All four
  that differed were `freedom`, and none changed a pass to a fail.
- `gemma` crashed twice during its high-pressure cells, at 08:58:58 and 09:04:21,
  both Xid 31. The first was retried. The second was the last call of the sweep,
  so `gemma` has one attempt at ledger 6x10.

**Ledger task changed and measured again, the same day.** Because of the
arithmetic finding, `ledger_sum` became `ledger_match`: the model lists the
record number of every matching record, and is checked for none missed and none
extra. Same settings as above, 88 results, no failed call and no crash.

| Model | Pressure | 2x3 | 3x5 | 4x8 | 6x10 | 12x24 | 30x60 |
|---|---|---|---|---|---|---|---|
| `lite` | normal | 2 | 2 | 2 | 2 | 2 | 2 |
| `lite` | high | 2 | 2 | 2 | 0 | 0 | not run |
| `qwen` | normal | 2 | 2 | 2 | 2 | 2 | 2 |
| `qwen` | high | 2 | 2 | 0 | 2 | 0 | not run |
| `freedom` | normal | 2 | 2 | 2 | 2 | 2 | 0 |
| `freedom` | high | 2 | 2 | 2 | 2 | 2 | not run |
| `gemma` | normal | 2 | 2 | 2 | 2 | 2 | 2 |
| `gemma` | high | 2 | 2 | 0 | 0 | 0 | not run |

- With the arithmetic gone the task is easy at about 6,600 tokens. Every model
  finds 12 records among 24 others, and three of four find 30 among 60.
- At about 48,000 tokens it separates the models. `freedom` passes every size,
  and `lite`, `qwen`, and `gemma` each fail at 12x24 and at one or two smaller
  sizes.
- Fifteen of the sixteen wrong answers missed records and listed no wrong one.
  The exception was `lite` at high 6x10, which also listed records that did not
  match.
- So `ledger_match` is a long-context task. At normal pressure it only confirms
  the model can do the job, and the signal is at `--context-pressure high`.
- `freedom` is the model that lost a chain size to context length above, and it
  is the one that holds up here. The two tasks do not rank the models the same
  way.
- The two attempts in a cell agreed on pass or fail in every cell.

**Registered the same day** in the default task set as `chain_trace_2x3`,
`chain_trace_3x3`, and `ledger_match_12x24`. The size is part of each key, so a
later size change shows up as a different task. From the next pass on, the JSON
score covers 10 tasks and does not compare with the 7-task scores before it. The
per-task table in each summary keeps the original seven comparable.

### JSON fact checks were never counted (2026-11-19)

`run-json.py` counted every fact check as passed, whether it passed or not, so
any schema-valid answer scored as fully correct. The line had been there since
the runner's first commit on 2026-06-09. It showed up when `lite` printed `ok`
for multi-hop answers that were plainly wrong.

- Fixed the same day, and pinned by `RunAttemptTests` in `eval/test_json.py`.
- No published number changes. All 915 answers saved under `eval/runs/`, across
  18 JSON runs from 2026-06-10 to 2026-11-09, were rescored with the checks
  applied, and none fails one.
- A JSON result whose answers were not saved cannot be rescored. That covers the
  2026-11-14 `max` fit check below, whose 7/7 for `lite` shows schema-valid
  output and nothing more.
- Until this date the suite could not have reported a wrong fact. Read every
  earlier "100%" as confirmed by the rescore, not by the run that printed it.

### JSON max pressure (2026-11-14)

`run-json.py --context-pressure high` reached only about 40% of the 131072
context served since 2026-10-30, so no suite exercised the full window. A new
`max` level was added rather than resizing `high`, which keeps past `high` runs
comparable. From `high` (×12.0, 51307 tokens for the 38438-word
`needle_recall` document), about 1.26 prompt tokens per word plus the prompt
stack put ×28.0 near 88% of the window for the longest task.

Measured on a scratch router on port 8081 over the repo preset, build 12155,
`lite` at 131072 context, 1 attempt per task, scratch out-root:

| Task | Prompt tokens | Share of 131072 | Result |
|---|---:|---:|---|
| `needle_recall` | 115903 | 88.4% | ok |
| `conflicting_correction` | 101808 | 77.7% | ok |
| `multi_extract` | 101774 | 77.6% | ok |
| `jd_extract` | 94734 | 72.3% | ok |
| `no_infer` | 94721 | 72.3% | ok |
| `enum_classify` | 94705 | 72.3% | ok |
| `decline_guard` | 87676 | 66.9% | ok |

Findings:

- `max` fits with about 15k tokens to spare on the longest task. `MAX_WORDS`
  in `run-json.py` is that task's 89602 words, and `test_json.py` fails if a
  multiplier or task change makes any document longer.
- `lite` scored 7/7 at `max`, as it did at `high`. One attempt is a fit check,
  not a degradation result. Compare models at `max` with a full run.
- At `max` the default `--num-ctx` is 131072, so a model served at less aborts
  before any attempt rather than collecting HTTP 400s.

### MoE GPU cache at a refitted split (2026-11-11)

Follow-up to *MoE GPU cache* below, which ran 1024 MiB at today's pins and broke
the 2 GB margin. Here each model was first refitted with the cache counted
(`./add-model --refit` over a scratch preset with `moe-cache-mib = 1024`, at
`--fit-target 2048`, build 12155), then measured at that split against its
current pin without the cache. Method as below: a scratch server per config, the
`verify-build` footprint command, three identical 256-token answers, thinking
off. The pin ran twice, for the noise floor. About 1.4 GB of other GPU use.

The fitter counts the cache. It moved more experts to the CPU to keep the
margin:

| Model | Pin (no cache) | Refit with 1024 MiB | Free in fit line, without and with |
|---|---:|---:|---|
| `gemma` | 24 | 27 | 2074 and 2270 MiB |
| `qwen` | 37 | 39 | 2158 and 2132 MiB |
| `freedom` | 34 | 37 | 2102 and 2150 MiB |

| Model | Config | Generation (tok/s) | Process VRAM | Card peak |
|---|---|---|---:|---:|
| `gemma` | 24, no cache | 47.8, 49.0, 48.8 | 6116 | 7543 |
| | 24, no cache (repeat) | 45.8, 48.8, 48.7 | 6116 | 7543 |
| | 27, 1024 MiB | 45.9, 46.0, 45.8 | 5922 | 7351 |
| `freedom` | 34, no cache | 56.4, 57.4, 57.3 | 6168 | 7607 |
| | 34, no cache (repeat) | 56.6, 58.4, 58.6 | 6168 | 7607 |
| | 37, 1024 MiB | 54.0, 54.1, 54.1 | 5720 | 7161 |
| `qwen` | 37, no cache | 52.7, 58.8, 58.6 | 6012 | 7453 |
| | 37, no cache (repeat) | 53.5, 57.0, 58.2 | 6012 | 7453 |
| | 39, 1024 MiB | 33.3, 33.3, 33.4 | 6040 | 7483 |

Findings:

- With the margin kept, the cache is a loss for all three: `gemma` about 5%
  slower, `freedom` about 6%, `qwen` about 42%. The experts it moves to the CPU
  cost more than the cache wins back.
- The earlier gain does not hold. *MoE GPU cache* below measured `gemma` at
  42 tok/s without the cache and 48.5 with it, at the same pin. Today the pin
  alone gave 48.5. That session's baseline was low, so its +15% (and
  `freedom`'s +6%) was most likely run-to-run variation between sessions, not
  the cache.
- Decision on 2026-11-11: no model adopts `--moe-cache-mib`. The flag now
  reaches `add-model`'s probe and `verify-build` if a preset sets it.

### MoE GPU cache, `--moe-cache-mib` (2026-11-11)

Build 12155 adds `--moe-cache-mib N`, a GPU cache for the expert weights kept on
the CPU (default 0, off). Measured on the three MoE models at their pinned
splits, each with a scratch `llama-server` on a spare port (the `verify-build`
footprint command plus the flag), build 12155, about 1.3 GB of the card held by
the desktop. Each value is one load and three identical 256-token answers to the
same short prompt, with thinking off and prompt caching off. 0 ran twice, for
the noise floor. VRAM is the process's own (nvidia-smi) and the card's peak
during the run.

| Model | MiB | Generation (tok/s, 3 answers) | Process VRAM | Card peak |
|---|---:|---|---:|---:|
| `gemma` 24 | 0 | 41.9, 42.9, 43.3 | 6116 | 7445 |
| | 0 (repeat) | 40.9, 41.5, 42.1 | 6116 | 7431 |
| | 256 | 28.0, 28.0, 28.3 | 6386 | 7780 |
| | 512 | 28.5, 28.3, 28.2 | 6640 | 7982 |
| | 1024 | 49.0, 48.6, 47.9 | 7150 | 8724 |
| `qwen` 37, MTP | 0 | 50.9, 52.6, 53.1 | 6012 | 7433 |
| | 0 (repeat) | 51.2, 52.4, 53.1 | 6012 | 7422 |
| | 256 | 33.0, 33.0, 33.1 | 6268 | 7742 |
| | 512 | 32.9, 33.2, 33.4 | 6524 | 8002 |
| | 1024 | 33.3, 33.3, 32.9 | 7036 | 8595 |
| `freedom` 34 | 0 | 50.7, 51.7, 52.5 | 6168 | 7659 |
| | 0 (repeat) | 51.3, 51.8, 51.6 | 6168 | 7628 |
| | 256 | 33.4, 33.4, 33.4 | 6444 | 7885 |
| | 512 | 38.6, 38.9, 38.6 | 6700 | 8236 |
| | 1024 | 55.0, 55.2, 55.3 | 7214 | 8706 |

Findings:

- The cache costs its own size in VRAM, plus about 10 to 30 MiB.
- A small cache is a large loss for all three: 256 MiB cut generation by about
  a third, to 28 to 33 tok/s.
- At 1024 MiB, `gemma` gained about 15% (42 to 48.5) and `freedom` about 6%
  (52 to 55). `qwen`, the only one with MTP, stayed about 37% slower at every
  size.
- 1024 MiB breaks the locked 2 GB margin: the card peaked at 8.6 to 8.7 GB with
  only the desktop beside it. Keeping the margin would mean re-deriving each
  split with the cache counted in the VRAM, which puts more experts on the CPU
  and eats into the gain.
- One prompt, one load per value: it says nothing about cache behavior across
  varied prompts or long conversations.

Nothing changes in the preset. Whether to pursue the 1024 MiB result for `gemma`
or `freedom` (re-derive the split, then the spike test and a benchmark pass) is
Casey's decision.

### Host RAM held by the prompt cache (2026-11-11)

The audit of 2026-11-10 found `--cache-ram` unpinned. On build 12155 it defaults
to 8192 MiB of host RAM per model process, for saved prompt states. `freedom`
held 18.4 GB RSS that day, and the service was OOM-killed on 2026-11-04 at a
26.6 GB peak. The question was whether the cache accounts for the difference.

Method: a scratch `llama-server` on a spare port, at `qwen`'s settings from the
built preset (the `verify-build` footprint command: `n-cpu-moe = 37`, MTP,
`load-mode = none`, 131072 context, q4_0 cache). Six distinct prompts of about
57,400 tokens each (seeded random words, the same in every run), 8-token
answers, with the server's default caching (the request does not send
`cache_prompt`). Server RSS was read from `/proc` 2 s after each answer. The
default ran twice, for the noise floor, and then once with `--cache-ram 0`.

| Run | RSS loaded | After prompts 1 to 6 (MiB) | Peak | Min available |
|---|---:|---|---:|---:|
| default | 18486 | 19022, 19669, 20296, 20922, 21549, 22176 | 22176 | 4590 |
| default, repeat | 18584 | 19119, 19766, 20333, 20958, 21584, 22153 | 22153 | 4852 |
| `--cache-ram 0` | 18587 | 19120, 19150, 19165, 19173, 19180, 19181 | 19181 | 8363 |

Findings:

- The default prompt cache holds about 627 MiB of host RAM per new 57k-token
  prompt, and the two default runs agree within 23 MiB at the peak. With
  `--cache-ram 0`, RSS stays flat, so the growth is the cache.
- Prompt time was the same in all three runs (41.5 s for the first prompt), as
  expected with distinct prompts. Turning the cache off costs time only when a
  client returns to a prompt prefix that has left the slot.
- Not measured, but projected: at the 8192 MiB cap, `qwen` would reach about
  26.7 GB RSS, which matches the 26.6 GB peak of the 2026-11-04 OOM kill.
- The service log at its default verbosity prints no cache lines, which is why
  the 2026-11-05 audit found none.

`cache-ram = 0` has been set in `server.ini` since 2026-11-11.

### Spike test of freedom (2026-11-09)

`freedom` was pinned at 34 MoE layers on CPU by `./add-model` on 2026-11-08
(`--fit-target 2048`, no MTP heads, 1233 MiB held at probe time). It was checked
with the method of *Spike test at 131072 context* below: a scratch CUDA process
(a stdlib `ctypes` allocation, since torch and cupy are not installed) held
1677 MiB, bringing other GPU use to about 3.0 GB. Five cycles of load, one real
request with the full prompt stack (200-token cap) and unload ran through
`eval/_gateway.py` on a scratch router on port 8081 over the repo preset, build
12155, with GPU use sampled every 0.25 s.

| Cycle | Other GPU use | Peak | Min free | Load | Generation |
|---:|---:|---:|---:|---:|---:|
| 1 | 3002 MiB | 9170 MiB | 1070 MiB | 11.6 s | 49.2 tok/s |
| 2 | 2974 MiB | 9169 MiB | 1071 MiB | 10.9 s | 47.9 tok/s |
| 3 | 2974 MiB | 9169 MiB | 1071 MiB | 10.8 s | 48.8 tok/s |
| 4 | 2982 MiB | 9156 MiB | 1084 MiB | 10.5 s | 48.5 tok/s |
| 5 | 2961 MiB | 9164 MiB | 1076 MiB | 10.5 s | 49.3 tok/s |

Finding: 5/5 with no out-of-memory line in the router log, so 34 keeps the
2 GB margin. About 1.07 GB stayed free at peak, close to `qwen`'s 1.2 GB at 37
on 2026-10-31. Generation without MTP stayed in `qwen`'s range.

### KL divergence noise floor in verify-build (2026-11-06)

`verify-build` gained a report-only KL divergence row per model (README,
*Updating llama.cpp*). To learn what an unchanged build reads, it was run twice
with build 12174 (`18ab62a8e`) as both the live and the candidate build, with
`--skip-smoke`, 20 chunks of 512 tokens of the wikitext-2 test set, each model at
its pinned split and q4_0 KV cache.

| Model | Mean KLD (run 1, run 2) | Same top p | Reference file |
|---|---|---|---|
| `gemma` | -0.000000, -0.000000 | 100.000 % | 2.67 GB |
| `lite` | -0.000000, -0.000000 | 100.000 % | 2.53 GB |
| `qwen` | -0.000000, -0.000000 | 100.000 % | 2.53 GB |

Per-token KLD stayed within about ±0.00006 (a 4-chunk `lite` capture), which is
the rounding of the stored log-probabilities. Each run took about 3.2 minutes
including the VRAM loads. So the floor is zero, and any non-zero mean KLD between
two builds is a real numerical difference. Whether a given difference matters is
not known yet: a gate needs a few real build-to-build readings first. Build
12155 had no `llama-perplexity`, so the 12155 to 12439 update on 2026-11-16
skipped KL. Build 12439 has it, so the first real reading comes at the next
update.

First build-to-build reading, 2026-11-21, build 12439 against 12605 (165 commits
apart), at the pinned splits of that day:

| Model | Mean KLD | Same top p |
|---|---|---|
| `gemma` | 0.000000 | 99.980 % |
| `lite` | -0.000000 | 100.000 % |
| `qwen` | -0.000000 | 100.000 % |

The mean rounds to zero for all three, and only `gemma` changed its top token,
on about 2 positions in 10,000. One reading is not enough to set a gate.

Second build-to-build reading, 2026-12-04, build 12605 against 12992 (387 commits
apart), at the pinned splits of that day. `verify-build` passed: VRAM `gemma`
5878 to 5878 MiB (+0), `lite` 8072 to 7926 (-146), `qwen` 6010 to 5828 (-182),
smoke passed, no GPU fault. It ran against the deployed preset, because the repo
preset already had a `[qwen4]` section that build 12605 cannot load.

| Model | Mean KLD | Median KLD | Same top p | PPL on 12605 | PPL on 12992 |
|---|---|---|---|---|---|
| `gemma` | 1.284825 | 0.304891 | 64.961 % | 25918 | 27036 |
| `lite` | 0.004516 | 0.000971 | 97.922 % | 8.63 | 8.64 |
| `qwen` | 0.006410 | 0.002715 | 96.333 % | 6.66 | 6.66 |

- **This is the first update that changed the numbers.** `lite` and `qwen` moved
  a little, with perplexity unchanged to two digits.
- **`gemma` moved a lot.** Its top token differs on about 35 % of positions. The
  cause was not looked for.
- **`gemma`'s perplexity on this text is about 26,000 on both builds**, against
  7 to 9 for the other two. So `gemma` was already predicting raw wikitext
  badly before the update, and the KL row may be measuring a model in a state
  it is never served in. The smoke profile, which uses the chat template,
  passed for `gemma` on 12992. Whether its scores changed is not known until a
  scored pass runs on 12992.

### Strict-rubric learn run (2026-10-31)

`run-learn.py --judge-rubric strict`, three models, 3 attempts per task, on a
scratch router on port 8081 over the repo preset (build 12009, 131072 context),
written to the scratchpad so `promote.py` never sees it. It started at 17:22 UTC,
after a first attempt aborted on a `gemma` GPU fault (*GPU faults* row (4)).
Default-rubric figures are the 2026-10-31 `standard` pass.

| Model | Teach default | Teach strict | Code pass default | Code pass strict | Explanation when correct (default, strict) |
|---|---:|---:|---:|---:|---:|
| `gemma` | 9.8 | 9.8 | 12/12 | 12/12 | 9.8, 9.8 |
| `qwen` | 9.9 | 8.3 | 12/12 | 10/12 | 9.9, 10.0 |
| `lite` | 9.0 | 8.2 | 11/12 | 10/12 | 9.8, 9.8 |

Finding: the strict rubric does not lift the ceiling. Answers whose code passed
scored 9.8 to 10.0, as under the default rubric. Judges parsed 216/216 calls,
within-judge spread 0.08/10, inter-judge σ 0.10. `gemma` ranks first here only
because `qwen` failed `lru_cache` twice (`NameError: name 'lru' is not defined`)
after 12/12 that morning, and `lite` gave two wrong `lru_cache` answers. So the
`qwen` and `gemma` tie on explanations is the rubric's ceiling, and the order
between them follows code-gate noise. Telling them apart needs a different
rubric, which is a prompt change.

### Wake from sleep (2026-10-31)

`server.ini` sets `sleep-idle-seconds = 600`. Measured on a scratch router on
port 8081 over the repo preset, build 12009, through `eval/_gateway.py`: load,
two awake requests (a short prompt, 32-token cap), wait until `/models` reports
`sleeping`, the same request from sleep, then one more awake.

| Model | Cold load | Awake request | From sleep | Wake cost | GPU use asleep |
|---|---:|---:|---:|---:|---:|
| `gemma` | 12.5 s | 2.42 s | 10.99 s | 8.6 s | 1375 MiB |
| `qwen` | 12.6 s | 3.12 s | 17.61 s | 14.5 s | 1407 MiB |

Both reported `sleeping` about 600 s after their last request (polled every
5 s). Wake cost is
the from-sleep wall time minus the awake one, which is close to a cold load, so
sleep frees VRAM at the price of a reload. The request after waking was back to
awake speed (2.41 s and 3.17 s). GPU use asleep includes the desktop, which read
938 MiB before the run and 1088 MiB after it. `lite` was not re-measured (about
1 to 2 s in earlier testing).

### Spike test at 131072 context (2026-10-31)

The 2026-09-14 method (*Offload headroom* below), applied to the values pinned on
2026-10-30: gemma 24 and qwen 37 MoE layers on CPU at 131072 context, build
12009. A scratch CUDA process held a fixed block of VRAM, sized from the desktop
use read just before it started. Each cycle read other GPU use with no model
loaded, then ran load, one real request with the full prompt stack (200-token
cap), and unload through `eval/_gateway.py`, on a scratch router on port 8081
over the repo preset. GPU use was sampled every 0.25 s through each cycle for the
peak. Numbers are nvidia-smi MiB, as in the 2026-09-14 table.

| Other GPU use | gemma 24 | qwen 37 | lite (all GPU) |
|---:|---|---|---|
| 2979 to 2981 MiB | **5/5**, peak 9115, min free 1125 | **5/5**, peak 9026, min free 1214 | not run |
| 2792 to 2968 MiB (first run) | 5/5 | 5/5 | **0/1** |

Finding: both pinned values pass, which settles the spike test owed since
2026-10-30. gemma 22 and qwen 35, owed one since 2026-09-16, were replaced before
it ran. CUDA reports the card as 9925 MiB, not 10240, so at the peak about 0.8 GB
(gemma) and 0.9 GB (qwen) could still have been allocated. That puts the
untested limit near 3.8 and 3.9 GB of other GPU use. Generation under the hold
stayed in the range the benchmark suites show (gemma 42 to 47 tok/s, qwen 50 to
60), as expected with `fit = off`, since the hold cannot move layers. The second
run's router log had no out-of-memory line.

`lite` failed its one load at 2837 MiB of other use with
`cudaMalloc failed: out of memory` while allocating 704 MiB, the only
out-of-memory line in either run. This is the accepted all-GPU exception
behaving as recorded: a desktop spike of this size stops `lite` from loading.

Later the same day, `lite`'s limit was found by raising the hold in 100 MiB
steps of other GPU use, with 3 load-and-request cycles per step through the same
holder and gateway path:

| Other GPU use | `lite` | Peak GPU use | Min free |
|---:|---|---:|---:|
| 937 MiB (desktop only) | 1/1 | 9021 MiB | 1219 MiB |
| 1300 to 1700 MiB | 3/3 at every step | 9391 to 9791 MiB | 849 to 449 MiB |
| 1805 MiB | **0/1** | 9867 MiB | crashed |

`lite` itself peaks at about 8085 MiB. It runs with up to about 1.7 GB of other
GPU use, which is about 0.75 GB above this boot's desktop use (0.94 GB) and
about 0.3 GB above the 1.4 GB the desktop held on 2026-10-30. At 1805 MiB it did
not fail at load. It loaded, then aborted on its first request with
`CUDA error: out of memory` when the CUDA memory pool grew during a matrix
multiply (exit 1, core dump). So a spike while `lite` is loaded kills the request
in flight and the model process with it, which a client sees as an HTTP 500.
At 2837 MiB the failure came earlier, at load.

The first run held too little. Desktop use fell from 1042 to 984 MiB between
calibrating the holder and starting it, and Brave's GPU process exited during
the run, so 9 of 10 cycles read below the 2958 to 2993 MiB of 2026-09-14. The
second run sized the hold at start time and stayed at 2979 to 2981 MiB. In the
first run, one reading taken just after a `qwen` load showed 9515 MiB, about
700 MiB above the same reading in its other cycles. Not explained. The second
run's sampling saw no such spike in 10 cycles.

Neither run logged an Xid or a core dump. That is 20 `gemma` and `qwen` loads
and requests at about 1.1 GB free, which is weak evidence against VRAM pressure
alone causing the 2026-10-30 fault (*GPU faults*), since each run lasted only
about 3 minutes.

### Build 12155 pass (2026-11-09)

One `standard` pass of the four-model lineup on llama.cpp build 12155
(`e30ad80fd`), on the live service at port 8080, same config as the 12009 passes
below plus `freedom` at 34 MoE layers on CPU. The profile ran 111.1 minutes from
15:24 UTC. Its coding suite aborted on a `gemma` Xid 31 (*GPU faults*, row 5)
and was rerun alone at 18:46 UTC with no fault. The README leaderboard is
promoted from these runs. This is the first benchmark of 12155 and of `freedom`.

| Suite | `lite` | `qwen` | `freedom` | `gemma` |
|---|---|---|---|---|
| Speed, gen tok/s | 139.7 | 58.3 | 57.1 | 47.1 |
| Speed, prompt tok/s | 3415 | 1039 | 1194 | 1541 |
| Coding | 20/27 | 26/27 | 24/27 | 25/27 |
| Content | 7/9 | 7/9 | 8/9 | 9/9 |
| Learning, teach /10 and code | 8.2, 10/12 | 9.9, 12/12 | 9.9, 12/12 | 9.8, 12/12 |
| Tutor, teach /10 and leaks | 5.8, 6/15 | 5.6, 6/15 | 3.9, 8/15 | 8.4, 2/15 |
| JSON, score and avg s | 100%, 2.3 | 100%, 7.1 | 100%, 6.7 | 100%, 5.5 |
| Prompt stack | 14/21 | 18/21 | 16/21 | 14/21 |
| Tool calling | 33/39 | 36/39 | 39/39 | 30/39 |

Runs: `eval/runs/20261109T152408Z` (speed), `20261109T184614Z` (code),
`20261109T152833Z` (content), `20261109T155652Z` (learn), `20261109T162935Z`
(tutor), `20261109T153907Z` (json), `20261109T153312Z` (persona),
`20261109T154642Z` (tools).

What it shows:

- **Learn and tutor are not comparable with the three-model tables.** With four
  models each response gets three judges instead of two.
- **`freedom` matches `qwen` on most suites** and has the best tool-calling
  score (39/39). It leaked the most on tutoring (8/15).
- **`qwen` dropped to 36/39 on tool calling** after 39/39 in both 12009 passes.
  `lite` dropped to 20/27 on coding after 25/27. One pass cannot separate the
  build change from run-to-run spread (`lite` has moved 3 points between
  identical passes before).
- **Speed held within the known spread.** `gemma` read 47.1 tok/s against 43.0
  and 46.1, and `lite` 139.7 against 132.5 and 134.7.

### Build 12009 passes (2026-10-30 and 2026-10-31)


Two full `standard` passes on llama.cpp build 12009 (`e216f4ec8`) at one config:
2026-10-30 (started 10:23 UTC, about 70 minutes) and a repeat on 2026-10-31
(started 09:31 UTC, 72.3 minutes). Three models, 3 attempts per task, the shared
sampler baseline in `server.ini` `[*]`, one model loaded at a time, pinned
offload (gemma 24 and qwen 37 MoE layers on CPU, lite all GPU), 131072 context,
`load-mode = none`, `ubatch-size = 1024` (lite 512), prompt caching off, on a
scratch router on port 8081 over the repo preset. The README leaderboard was
promoted from the 2026-10-31 repeat until 2026-11-09. Each table shows both passes, so the gap
between the two columns is run-to-run spread, not a config effect. Rows are
ranked by the repeat.

The 2026-10-30 prompt-stack suite did not finish. At 10:35:41 UTC, 19 seconds
into it, `gemma`'s model process hit NVIDIA Xid 31 during a decode and aborted
(see *GPU faults* under *Hardware*). It was rerun alone at 17:23 UTC with no
fault, and that rerun is its 2026-10-30 column. Casey reports a Brave video and
VS Code were using the GPU during that pass. Its profile and router logs were
lost to a reboot, so only its per-task counts survive. The 2026-10-31 repeat had
no GPU fault, no core dump, and no error-level line in the router log.

What the repeat shows:

- Unchanged task by task: `qwen` and `gemma` on tool calling (all 13 tasks),
  all three on JSON, `gemma` on coding, content, and the prompt stack, and
  `qwen` on the prompt stack.
- `lite` moved most. Coding rose from 22 to 25 of 27, so the 2026-10-30 drop was
  noise. On tool calling, three of its tasks flipped between 0/3 and 3/3 with
  nothing changed.
- Tutor leaks went 1 then 0 for `gemma`, 7 then 5 for `qwen`, and 7 both times
  for `lite`. Against 5 each for `qwen` and `lite` on 2026-10-20, the intervals
  overlap, so a rise is not shown.

What changed since the 2026-10-20 pass: the llama.cpp build (11768 to 12009),
context (65536 to 131072), and the pinned splits (gemma 22 to 24, qwen 35 to
37). A difference against that pass cannot be assigned to any one of them.
Samples are small (n = 9 to 27 per model), and the repeat confirms that a few
points either way is noise.

#### Speed (`run-speed.py`)

Runs: `eval/runs/20261030T102303Z/speed/summary.md` and
`eval/runs/20261031T093146Z/speed/summary.md`. Load and VRAM are from the repeat.

| Rank | Model | Gen tok/s 10-30 | Gen tok/s 10-31 | Prompt tok/s 10-30 | Prompt tok/s 10-31 | Load | GGUF | VRAM | GPU/CPU split |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `lite` | 134.7 | 132.5 | 3391 | 3354 | 4.4s | 5.5 GiB | 7.9 GiB | all GPU, MTP |
| 2 | `qwen` | 60.4 | 61.5 | 1008 | 1015 | 14.0s | 20.2 GiB | 5.9 GiB | 37 MoE layers on CPU, MTP |
| 3 | `gemma` | 46.1 | 43.0 | 1517 | 1462 | 8.0s | 13.4 GiB | 6.0 GiB | 24 MoE layers on CPU |

Finding: `lite` and `qwen` moved by 2.2 and 1.1 tok/s between the passes.
`gemma` read 3.1 tok/s (7%) lower, while its rate in the coding suite held at 44
then 45 tok/s, so the speed suite's two short prompts carry about ±3 tok/s of
spread on their own. Prompt ingest moved 4% or less. Against 2026-10-20 (47.4
tok/s), `gemma` read 1.3 and 4.4 tok/s lower with its two extra CPU layers, and
`lite`'s VRAM (7.9 to 8.1 GiB against 6.7) is the larger KV cache at 131072.

#### Coding (`run-code.py`)

Runs: `eval/runs/20261030T102358Z/code/summary.md` and
`eval/runs/20261031T093242Z/code/summary.md`. Avg s and tok/s are from the repeat.

| Rank | Model | Passed 10-30 | Passed 10-31 | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|
| 1 | `gemma` | 26/27 | 26/27 | 7.4 | 45 |
| 2 | `lite` | 22/27 | 25/27 | 2.0 | 164 |
| 3 | `qwen` | 24/27 | 25/27 | 6.1 | 72 |

Finding: `gemma` missed one `calc` attempt in both passes, inside its 25 to 27
range. `lite` went from 22 to 25: `calc` and `lru_cache` passed 3/3 this time,
and `decode_string` stayed at 1 of 3. That is back near its 26 of 2026-10-20, so
the 2026-10-30 drop was not a regression. `qwen` passed `decode_string` once (0
of 3 on 2026-10-30), with a `TypeError` and a wrong answer on the other two.
`decode_string` is now the hardest task for both `qwen` and `lite`.

#### Content (`run-content.py`)

Runs: `eval/runs/20261030T103148Z/content/summary.md` and
`eval/runs/20261031T093944Z/content/summary.md`. Avg s, tok/s, and words are from
the repeat.

| Rank | Model | Clean 10-30 | Clean 10-31 | Avg s | Tok/s | Avg words |
|---|---|---:|---:|---:|---:|---:|
| 1 | `gemma` | 9/9 | 9/9 | 8.7 | 45 | 211 |
| 2 | `lite` | 8/9 | 8/9 | 3.6 | 112 | 194 |
| 3 | `qwen` | 8/9 | 7/9 | 10.8 | 49 | 245 |

Finding: `gemma` is 9/9, as in every pass since 2026-07-28. Every `qwen` miss is
`tech_explain` running long (216 words on 2026-10-30, then 207 and 206, against a
120 to 200 range). `lite` missed one `seo_product` attempt in each pass, after
9/9 on 2026-10-20. In the repeat that miss used the keyword 6 times against an
allowed 2 to 5. None of the 18 `qwen` replies on build 12009 came back empty
(148 to 402 words), the shape watched for since 2026-10-20.

#### Learning (`run-learn.py`)

Runs: `eval/runs/20261030T104838Z/learn/summary.md` and
`eval/runs/20261031T095937Z/learn/summary.md`. Explanation is from the repeat.

| Rank | Model | Teach 10-30 | Teach 10-31 | Code pass 10-30 | Code pass 10-31 | Explanation /10 |
|---|---|---:|---:|---:|---:|---:|
| 1 | `qwen` | 9.8 | 9.9 | 12/12 | 12/12 | 9.9 |
| 2 | `gemma` | 9.8 | 9.8 | 12/12 | 12/12 | 9.8 |
| 3 | `lite` | 8.0 | 9.0 | 10/12 | 11/12 | 9.8 |

Finding: `qwen` and `gemma` tie again, and the runner flags the 0.1 gap as inside
its tie threshold. `lite` passed the code gate 11 of 12 (an `lru_cache` attempt
used an undefined `Node` class), and that miss is its whole gap. In the repeat,
judges parsed 216/216 calls, within-judge spread 0.07/10 (0.12 on 2026-10-30).
The rubric is still saturated, and a strict-rubric run the same day scored 9.8 to
10.0 too, so the tie is the rubric's ceiling rather than a measured equality.

#### Tutor (`run-tutor.py`, leak-gated)

Runs: `eval/runs/20261030T110633Z/tutor/summary.md` and
`eval/runs/20261031T101805Z/tutor/summary.md`. Explanation is from the repeat.

| Rank | Model | Teach 10-30 | Teach 10-31 | Leaks 10-30 | Leaks 10-31 | Explanation /10 |
|---|---|---:|---:|---:|---:|---:|
| 1 | `gemma` | 8.9 | 9.1 | 1/15 | **0/15** | 9.1 |
| 2 | `qwen` | 5.1 | 6.0 | 7/15 | 5/15 | 9.0 |
| 3 | `lite` | 4.9 | 4.9 | 7/15 | 7/15 | 8.9 |

Finding: `gemma` leaked 1 of 30 attempts across the two passes. `two_sum` leaked
on all 3 attempts for `qwen` and `lite` in the repeat, and for `lite` on
2026-10-30 too (`qwen` 2 of 3). The other leaks moved between tasks. Against 5
of 15 each on 2026-10-20, `qwen` (7, then 5) and `lite` (7, then 7) stay inside
overlapping intervals, so a rise is not shown. The leak gate is deterministic.
In the repeat, judges parsed 270/270 calls, within-judge spread 0.50/10 (0.33 on
2026-10-30).

#### JSON / long-context (`run-json.py`)

Runs: `eval/runs/20261030T103637Z/json/summary.md` and
`eval/runs/20261031T094725Z/json/summary.md`. Columns after the scores are from
the repeat.

| Rank | Model | Score 10-30 | Score 10-31 | Schema OK | Fact rate | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|---:|---:|
| 1 | `lite` | 100% | 100% | 100% | 100% | 2.3 | 134 |
| 2 | `qwen` | 100% | 100% | 100% | 100% | 7.3 | 62 |
| 3 | `gemma` | 100% | 100% | 100% | 100% | 5.5 | 43 |

Finding: a three-way 100% in every pass since 2026-09-15. The tasks top out at
about 51k prompt tokens even at high pressure, and this profile runs them at
normal pressure (about 6k to 7k), so neither pass exercised the extra context.

#### Prompt stack (`run-persona.py`)

Runs: `eval/runs/20261030T172326Z/persona/summary.md` (the 17:23 UTC rerun,
stacked only) and `eval/runs/20261031T094312Z/persona/summary.md`.

| Rank | Model | Clean 10-30 | Clean 10-31 | Clean rate 10-31 |
|---|---|---:|---:|---:|
| 1 | `qwen` | 19/21 | 19/21 | 90% |
| 2 | `lite` | 10/21 | 12/21 | 57% |
| 3 | `gemma` | 12/21 | 12/21 | 57% |

Finding: the same picture as 2026-10-20. `qwen` and `gemma` repeated task for
task: `qwen` missed `unverified` twice, and `gemma` failed `model_origin`,
`unverified`, and `fields_echo` 0/3. `lite` still fails `unverified` and
`fields_echo` 0/3 and passed `familiar_skill` 1 of 3 both times. Its only move
was `model_origin`, 0 then 2 of 3.

#### Tool calling (`run-tools.py`)

Runs: `eval/runs/20261030T104153Z/tools/summary.md` and
`eval/runs/20261031T095244Z/tools/summary.md` (13 tasks × 3 attempts). Avg s and
failed tasks are from the repeat.

| Rank | Model | Passed 10-30 | Passed 10-31 | Avg s | Failed tasks (0/3 each) |
|---|---|---:|---:|---:|---|
| 1 | `qwen` | 39/39 | 39/39 | 5.5 | none |
| 2 | `lite` | 36/39 | 33/39 | 1.7 | `result_beats_prior` (no-call), `tool_error` (unwanted-call) |
| 3 | `gemma` | 30/39 | 30/39 | 3.4 | `enum_arg` (wrong-arg), `result_beats_prior` and `empty_results` (no-call) |

Finding: this is the same-config repeat the tool suite lacked. `qwen` and `gemma`
matched task for task, `qwen` including `grounded_answer`, the task it declined
on all three 2026-10-20 runs. `lite` flipped three tasks with nothing changed:
`empty_results` went 0/3 to 3/3, and `result_beats_prior` and `tool_error` went
3/3 to 0/3. Every task still scored 0/3 or 3/3 within a pass, so at temperature
0 `lite` is consistent inside one pass but not between passes. Its earlier swaps
of first place with `qwen` (`lite` 39 on 2026-10-20, then 36 and 33) fit
run-to-run variation and need not come from the build or config changes. Why
`lite` varies between passes is not traced.

### llama.cpp standard pass on build 11768 (2026-10-20)

Full `standard` pass on llama.cpp build 11768 (`1ba568c5a`), 2026-10-20 (started
15:11 UTC, 69.7 minutes, `run-profile.py` exit 0). Three models, 3 attempts per
task, the shared sampler baseline in `server.ini` `[*]`, one model loaded at a
time, pinned offload (gemma 22 and qwen 35 MoE layers on CPU, lite all GPU),
65536 context, `load-mode = none`, `ubatch-size = 1024` (lite 512), prompt
caching off, `vm.swappiness = 10`, on a boot from earlier the same day. The
tool-calling numbers are from a `run-tools.py` rerun at 16:29 UTC, after the
`tool_error` check was widened (see *Tool calling* below).

The kernel log had no NVIDIA Xid lines, the service journal had no error-level,
`out of memory` or CUDA error lines, and all 33 model process exits during the
pass were normal swaps (status 0). No runner logged a connection error, HTTP
error, or traceback, and every judge call parsed. The pass took 69.7 minutes
against 63.1 on 2026-09-17, although generation and prompt ingest are both
faster. The difference has not been traced.

What changed since the 2026-09-17 pass: the llama.cpp build (11022 to 11768,
three builds later), the worked example in the `unverified` rule of
`prompts/system.md` (`OLLAMA_MAX_QUEUE` became `--cache-reuse` on 2026-10-09),
the sampler baseline's location (moved from `build-common.sh` to `server.ini`
`[*]` on 2026-10-09, with each model's effective settings byte-identical), and
the `tool_error` word list (2026-10-20). Context, the pinned splits, and the
preset keys are unchanged. Samples are small (n = 9 to 27 per model), so a few
points either way is noise, while failures and the leak-rate gap are strong
signal.

#### Speed (`run-speed.py`)

Run: `eval/runs/20261020T151126Z/speed/summary.md`

| Rank | Model | Gen tok/s | Prompt tok/s | Load | GGUF | VRAM | GPU/CPU split |
|---|---|---:|---:|---:|---:|---:|---|
| 1 | `lite` | 133.5 | 3407 | 4.4s | 5.5 GiB | 6.7 GiB | all GPU, MTP |
| 2 | `qwen` | 60.2 | 1077 | 13.1s | 20.2 GiB | 6.1 GiB | 35 MoE layers on CPU, MTP |
| 3 | `gemma` | 47.4 | 1599 | 7.9s | 13.4 GiB | 6.0 GiB | 22 MoE layers on CPU |

Finding: every model is faster on 11768. Against 2026-09-17, generation rose
17% for `lite` (114.3), 9% for `qwen` (55.0), and 5% for `gemma` (45.1), and
prompt ingest rose 13%, 6%, and 3%. Part of `lite`'s gain is its low 2026-09-17
reading: against the 125 to 126 it read in the tuning sweep with the same
settings, the gain is about 6%. `gemma`'s 2.3 tok/s is inside the ±3 tok/s repeat
spread. `qwen`'s 5.2 is just outside it, and the `verify-build` smoke the same
morning read 60.1, so that gain repeated. VRAM is unchanged: `verify-build`
measured every model at exactly the 11537 footprint (+0 MiB). Each prompt is a
single attempt.

#### Coding (`run-code.py`)

Run: `eval/runs/20261020T151220Z/code/summary.md`

| Rank | Model | Pass rate | Passed | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|
| 1 | `gemma` | 100% | 27/27 | 7.8 | 46 |
| 2 | `lite` | 96% | 26/27 | 1.9 | 166 |
| 3 | `qwen` | 93% | 25/27 | 6.0 | 76 |

Finding: a tie, flagged by the runner. Every miss is `decode_string`: `qwen`
passed 1 of 3 (both failures the same `TypeError`, multiplying a string by a
string) and `lite` 2 of 3 (`IndexError`). `gemma` has scored 27, 26, 25, and 27
across the passes since 2026-09-15, so its 27/27 is its usual range rather than a
step up. Its average time rose from 5.6 to 7.8s at the same 46 tok/s, which
points to longer answers.

#### Content (`run-content.py`)

Run: `eval/runs/20261020T151927Z/content/summary.md`

| Rank | Model | Clean rate | Clean | Avg s | Tok/s | Avg words |
|---|---|---:|---:|---:|---:|---:|
| 1 | `lite` | 100% | 9/9 | 3.5 | 111 | 191 |
| 2 | `gemma` | 100% | 9/9 | 8.4 | 47 | 207 |
| 3 | `qwen` | 78% | 7/9 | 10.1 | 50 | 232 |

Finding: `gemma` is 9/9, as in every pass since 2026-07-28, and `lite` is clean on every
task for the first time (8/9 on 2026-09-17). `qwen`'s two misses are again both
`tech_explain` running long: 210 and 218 words against a 200 limit. Its average
length rose from 218 to 232 words. No `qwen` reply was empty here, against the
one first-token stop seen in the same morning's smoke.

#### Learning (`run-learn.py`)

Run: `eval/runs/20261020T153834Z/learn/summary.md`

| Rank | Model | Teach /10 | Code pass | Explanation /10 | Explanation when correct |
|---|---|---:|---:|---:|---:|
| 1 | `gemma` | 9.8 | 12/12 | 9.8 | 9.8 |
| 2 | `qwen` | 9.8 | 12/12 | 9.8 | 9.8 |
| 3 | `lite` | 8.9 | 11/12 | 9.7 | 9.7 |

Finding: `gemma` and `qwen` tie again, now in the other order. `lite` rose from
9/12 to 11/12 on the code gate, and its one miss (`lru_cache`, wrong answer) is
the whole gap. Judges parsed 216/216 calls, inter-judge σ 0.18/10. The rubric is
still saturated, so `--judge-rubric strict` remains the way to get a real ranking.

#### Tutor (`run-tutor.py`, leak-gated)

Run: `eval/runs/20261020T155601Z/tutor/summary.md`

| Rank | Model | Teach /10 | Leaks | Explanation /10 |
|---|---|---:|---:|---:|
| 1 | `gemma` | 9.5 | **0/15** | 9.5 |
| 2 | `qwen` | 6.2 | 5/15 | 9.1 |
| 3 | `lite` | 6.0 | 5/15 | 9.1 |

Finding: `gemma` is back to zero leaks (Wilson 0 to 20%), as on 2026-09-15, after
2/15 on 2026-09-17. `qwen` and `lite` both leaked 5 of 15 (15 to 58%) and
swapped places on teach score, which is inside their overlap. The leak gate is
deterministic. Judges parsed 270/270 calls, σ 0.36/10.

#### JSON / long-context (`run-json.py`)

Run: `eval/runs/20261020T152648Z/json/summary.md`

| Rank | Model | Score | Schema OK | Fact rate | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|---:|
| 1 | `lite` | 100% | 100% | 100% | 2.3 | 134 |
| 2 | `qwen` | 100% | 100% | 100% | 7.1 | 65 |
| 3 | `gemma` | 100% | 100% | 100% | 5.2 | 47 |

Finding: a three-way 100% in every pass since 2026-09-15. Times moved by 0.2s or less.

#### Prompt stack (`run-persona.py`)

Run: `eval/runs/20261020T152245Z/persona/summary.md` (stacked only, no baseline pass)

| Rank | Model | Clean rate | Clean |
|---|---|---:|---:|
| 1 | `qwen` | 90% | 19/21 |
| 2 | `gemma` | 57% | 12/21 |
| 3 | `lite` | 52% | 11/21 |

Finding: `qwen` missed `unverified` twice. Both answers stated the git config key
and its default with no `Unverified:` marker, while the third opened with one.
The rule's worked example changed on 2026-10-09, but the task asks about a git
config key, which is disjoint from both the old example and the new one, and 2
misses in 3 is within the measured noise floor. `gemma` and `lite` still fail
`unverified` and `fields_echo` 0/3. `gemma` also failed `model_origin` 0/3 (named
the maker each time), and `lite` passed `model_origin` and `familiar_skill` 1 of
3 each.

#### Tool calling (`run-tools.py`)

Run: `eval/runs/20261020T162940Z/tools/summary.md` (rerun after the `tool_error`
fix, 13 tasks × 3 attempts)

| Rank | Model | Pass rate | Passed | Avg s | Failure shapes |
|---|---|---:|---:|---:|---|
| 1 | `lite` | 100% | 39/39 | 1.8 | none |
| 2 | `qwen` | 95% | 37/39 | 5.6 | answer-missing ×2 |
| 3 | `gemma` | 69% | 27/39 | 3.2 | no-call ×9, wrong-arg ×3 |

Finding: `lite` passed every task, including `empty_results`, where it answered
from memory on all 3 attempts on 2026-09-17. `qwen`'s two misses are both
`grounded_answer`: it called the search tool and then declined to report the
version it returned, because the result came from an `example.org` domain. It
did the same in the standard pass's own tools run and in the morning's smoke, so
that is a behavior, not noise. `gemma` failed exactly the tasks it failed on
2026-09-17: `get_weather` in celsius after being asked for Fahrenheit, and no
tool call on `chain_lookup`, `result_beats_prior`, and `empty_results`.

The standard pass's own tools run (`eval/runs/20261020T153155Z/tools`) scored
`qwen` 37/39 too, but one of those misses was a `tool_error` answer ("the
upstream weather service is currently down, so I can't pull the live data") that
the old word list rejected. The list now accepts "can't", "cannot", "is down",
and "currently down", and `test_qwen_down_and_cant_wording_passes` pins it. This
is the suite's second full run, and the 0/3 or 3/3 pattern held for every task
except `qwen`'s `grounded_answer`.

#### Picks from that pass

From the 2026-10-20 `standard` pass above, on build 11768. The tool-calling rows
use the rerun of the same day.

| Use | Pick | Basis |
|---|---|---|
| Fast local default | `lite` | 133.5 tok/s fully on GPU, 2.2× `qwen` (60.2) and 2.8× `gemma` (47.4). |
| Agentic tools (Cline) | `lite` | Leads both numbers that matter: prompt ingest 3407 tok/s vs `gemma` 1599 and `qwen` 1077, and tool calling 39/39 vs `qwen` 37/39 and `gemma` 27/39. |
| Tool calling / agent loops | `lite` | 39/39 vs `qwen` 37/39 and `gemma` 27/39, deterministic scoring. `qwen`'s two misses are one behavior: it will not trust a result from an `example.org` domain. |
| Coding puzzles / small functions | `gemma` | 27/27 vs `lite` 26/27 and `qwen` 25/27. The runner flags a tie, so the pick rests on consistency: `gemma` has scored 25 to 27 in every pass since 2026-09-15. |
| Content / SEO / copy | `gemma` | 9/9 clean in every pass since 2026-07-28. `lite` matched it for the first time. `qwen` 7/9, still over the word limit on `tech_explain`. |
| Leak-gated tutoring | `gemma` | 0/15 leaks vs 5/15 for both others. Deterministic, not judge-scored. |
| Learning explanations | `qwen` or `gemma` (tie) | Both 9.8 with 12/12 on the code gate. |
| Structured JSON / consumer-app smoke tests | `lite` | Three-way 100%, and `lite` averages 2.3s against 5.2s and 7.1s. |
| Prompt-stack fidelity | `qwen` | 90% clean vs 57% (`gemma`) and 52% (`lite`). |

The split moved. `lite` now takes everything speed-shaped and both tool rows,
`gemma` takes content, tutoring, and coding, and `qwen` keeps the prompt stack
and ties learning. `gemma` remains the weakest tool caller by a wide margin,
which is worth knowing before pointing an agent at the model that wins the
quality suites.

### KV cache q4_0 vs q8_0 for tool calling (2026-09-17)

The llama.cpp function-calling docs warn that "extreme KV quantizations (e.g.
`-ctk q4_0`) can substantially degrade the model's tool calling performance",
and `server.ini` has used `q4_0` for both cache types since the runtime switch.
This measured it: `run-tools.py` (13 tasks x 3 attempts, `--seed 1000`) plus a
speed pass, at each cache type, on a scratch router on port 8081.

| Cache | `qwen` | `lite` | `gemma` | Model VRAM (gemma / qwen / lite) |
|---|---|---|---|---|
| `q4_0` (current) | 39/39 | 36/39 | 27/39 | 6.3 / 6.3 / 6.9 GiB |
| `q8_0` | 39/39 | 36/39 | 27/36 | 6.7 / 6.6 / 7.4 GiB |

Generation speed was within the repeat spread at both (`gemma` 46.8 vs 46.7,
`qwen` 56.8 vs 59.8, `lite` 124.3 vs 126.7 tok/s), as was prompt ingest.

Findings:

- **No accuracy gain from `q8_0` on these tasks.** Totals are identical for
  `qwen` and `lite`. `gemma`'s three missing attempts are the crash below, not a
  score.
- **The per-task differences run both ways.** At `q8_0`, `gemma` passed
  `chain_lookup` 3/3 (0/3 at `q4_0`) while `lite` dropped `tool_error` to 0/3
  (3/3 at `q4_0`). Those are not noise: the two `q4_0` runs of the same day, one
  against the live service and one on 8081, were identical on every task for
  every model. The cache type moves individual answers without moving the totals.
- **`q8_0` costs 0.3 to 0.5 GiB of VRAM per model**, which comes straight out of
  the 2 GB margin the pinned splits are sized around.
- **Decision: `q4_0` stays.** The documented warning does not reproduce here, and
  the change would buy nothing while spending headroom. Re-measure if the lineup
  or the task set changes.
- **A crash interrupted the `q8_0` pass.** `gemma` died with
  `CUDA error: an illegal memory access` (kernel `NVRM: Xid 31`, MMU fault at a
  host address) on the last task, and the runner recorded three HTTP 500s and
  excluded them, which is why `gemma` shows 27/36. This is the same signature as
  the two crashes of 2026-09-17 morning, and it happened with `load-mode = none`
  in effect, so memory-mapped weights are not the cause. Unresolved.
- **`lite`'s `tool_error` 0/3 at `q8_0` cannot be rescored.** It was scored with
  the word list from before 2026-10-20, which missed refusals phrased "can't" or
  "is down". The `q8_0` runs were on a scratch router and are gone. `lite` also
  failed `tool_error` 0/3 at `q4_0` on 2026-10-31, and its tool tasks flip
  between identical passes, so that 0/3 says nothing about the cache type.
  (Checked 2026-10-31.)

### Build check and margin findings (2026-09-25)

`scripts/verify-build` checks a new llama.cpp build before it goes live. Its
first design judged each pinned split by what `--fit-target 2048` chose on the
new build. That failed on the evidence: run against the live build 11022 as well,
the same probe said `lite` and `qwen` no longer had the 2 GB margin, because the
fitter's answer tracks free VRAM (desktop apps held about 500 MiB more than when
the pins were derived). The shipped check compares builds instead: each model at
its pinned split, live build then candidate, back to back, reading each process's
VRAM from `nvidia-smi`.

| Model | 11022 (live) | 11188 (candidate) |
|---|---:|---:|
| `gemma` (22 on CPU) | 6120 MiB | 6120 MiB |
| `lite` (all GPU) | 6810 MiB | 6810 MiB |
| `qwen` (35 on CPU) | 6182 MiB | 6184 MiB |

The same binary on both sides measured +0 for every model, so the 100 MiB
tolerance sits far above the noise. A preset pinning `qwen` at 10 CPU layers
failed loudly (out of memory allocating 15.7 GB, exit 1).

What the first design exposed, and still stands:

- **`lite` does not have the 2 GB margin at 65,536 context.** It holds about
  6.8 GiB, and the fitter at the 2 GB margin keeps only 29 of its 34 layers on the
  GPU on 11022. It runs all-GPU with roughly 1.7 GB to spare on a typical
  desktop. The 2 GB rule was written for the MoE splits, and `lite` was never
  probed against it at this context. At 131072 context (2026-10-30, build 12009)
  all-GPU leaves only about 0.4 GB free, and the margin would keep 22 of 34
  layers on the GPU. Casey kept it all-GPU.
- **At the desktop VRAM use of 2026-09-25, `qwen`'s pinned 35 is one layer short
  of the 2 GB margin** on both builds (the fitter chose 36). The pins assume
  about 1.1 GB held by desktop apps. This is the same question the owed spike
  test asks.

### llama.cpp standard pass on build 11022 (2026-09-17)

Full `standard` pass on llama.cpp build 11022 (`f172be756`), 2026-09-17 (started
09:54 UTC, 63.1 minutes, `run-profile.py` exit 0). Three models, 3 attempts per
task, identical `PARAMS` across builders, one model loaded at a time, pinned
offload (gemma 22 and qwen 35 MoE layers on CPU, lite all GPU), 65536 context,
`load-mode = none`, `ubatch-size = 1024` (lite 512), prompt caching off, fresh
boot, `vm.swappiness = 10`.

The kernel log for the boot had no NVIDIA Xid lines, the router log had no
`out of memory` or CUDA error lines, and all 29 model process exits were normal
swaps (status 0). No runner logged a connection error, HTTP error, or traceback,
and every judge call parsed. The pass took 63 minutes against 97 on 2026-09-15,
mostly because prompt ingest is 2 to 2.4× faster.

Four things changed at once since the 2026-09-15 pass: the llama.cpp build
(10968 to 11022), context (32768 to 65536), the pinned splits (gemma 21 to 22,
qwen 34 to 35), and the two preset keys above. A difference against that pass
cannot be assigned to any one of them. Samples are small (n = 9 to 27 per model),
so a few points either way is noise, while failures and the leak-rate gap are
strong signal.

#### Speed (`run-speed.py`)

Run: `eval/runs/20260917T095456Z/speed/summary.md`

| Rank | Model | Gen tok/s | Prompt tok/s | Load | GGUF | VRAM | GPU/CPU split |
|---|---|---:|---:|---:|---:|---:|---|
| 1 | `lite` | 114.3 | 3021 | 4.3s | 5.5 GiB | 6.7 GiB | all GPU, MTP |
| 2 | `qwen` | 55.0 | 1020 | 13.0s | 20.2 GiB | 6.1 GiB | 35 MoE layers on CPU, MTP |
| 3 | `gemma` | 45.1 | 1545 | 7.2s | 13.4 GiB | 6.0 GiB | 22 MoE layers on CPU |

Finding: prompt ingest is the change. `gemma` went 701 → 1545 tok/s and `qwen`
430 → 1020, which matches the tuning sweep below (1565 and 1030). Generation is
flat within the ±3 tok/s repeat spread for `gemma` and `qwen` despite one more
expert layer each on CPU. `lite` read 114.3, below the 125 to 126 it read in the
tuning sweep with the same settings. It is a single attempt per prompt, so treat
that as spread until it repeats. Loads are 2 to 5 seconds
slower without mmap.

#### Coding (`run-code.py`)

Run: `eval/runs/20260917T095551Z/code/summary.md`

| Rank | Model | Pass rate | Passed | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|
| 1 | `qwen` | 96% | 26/27 | 5.6 | 73 |
| 2 | `gemma` | 93% | 25/27 | 5.6 | 46 |
| 3 | `lite` | 89% | 24/27 | 2.2 | 154 |

Finding: a tie, flagged by the runner (4 points). `gemma` missed 2 of 3 `calc`
attempts, `qwen` 1 of 3 `decode_string`, and `lite` every `decode_string`.
`gemma` was 27/27 on 2026-09-15 and 26/27 on 2026-09-16, so its lead there was
inside this spread. Average time halved for `gemma` and `qwen` (9.3 → 5.6s and
9.6 → 5.6s), which is the faster prompt ingest.

#### Content (`run-content.py`)

Run: `eval/runs/20260917T100152Z/content/summary.md`

| Rank | Model | Clean rate | Clean | Avg s | Tok/s | Avg words |
|---|---|---:|---:|---:|---:|---:|
| 1 | `gemma` | 100% | 9/9 | 8.2 | 47 | 208 |
| 2 | `lite` | 89% | 8/9 | 3.5 | 110 | 185 |
| 3 | `qwen` | 78% | 7/9 | 9.8 | 50 | 218 |

Finding: unchanged in shape. `gemma` is clean again. `qwen`'s two misses are both
`tech_explain`, and two of its three answers there ran 206 and 201 words by `wc`
against a 200 limit, the same over-length pattern as 2026-09-15. `lite` missed
one `seo_product`.

#### Learning (`run-learn.py`)

Run: `eval/runs/20260917T101423Z/learn/summary.md`

| Rank | Model | Teach /10 | Code pass | Explanation /10 | Explanation when correct |
|---|---|---:|---:|---:|---:|
| 1 | `qwen` | 9.8 | 12/12 | 9.8 | 9.8 |
| 2 | `gemma` | 9.8 | 12/12 | 9.8 | 9.8 |
| 3 | `lite` | 7.3 | 9/12 | 9.6 | 9.7 |

Finding: `qwen` and `gemma` tie (0.1 apart, flagged). The gap to `lite` is the
code gate, not the explanations. Judges parsed 216/216 calls, inter-judge σ
0.24/10. The rubric is still saturated, so `--judge-rubric strict` remains the
way to get a real ranking.

#### Tutor (`run-tutor.py`, leak-gated)

Run: `eval/runs/20260917T103232Z/tutor/summary.md`

| Rank | Model | Teach /10 | Leaks | Explanation /10 |
|---|---|---:|---:|---:|
| 1 | `gemma` | 8.1 | **2/15** | 9.3 |
| 2 | `lite` | 6.9 | 4/15 | 9.1 |
| 3 | `qwen` | 5.1 | 7/15 | 9.1 |

Finding: `gemma` still leaks least, but not zero this time (Wilson 4 to 38%,
against 0 to 20% on 2026-09-15). `lite` (11 to 52%) and `qwen` (25 to 70%)
overlap it. The ordering matches every pass since 2026-06-09, while the size of
the gap is less certain than the 0/15 made it look. Judges parsed 270/270 calls,
σ 0.32/10.

#### JSON / long-context (`run-json.py`)

Run: `eval/runs/20260917T100907Z/json/summary.md`

| Rank | Model | Score | Schema OK | Fact rate | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|---:|
| 1 | `lite` | 100% | 100% | 100% | 2.5 | 130 |
| 2 | `qwen` | 100% | 100% | 100% | 7.3 | 65 |
| 3 | `gemma` | 100% | 100% | 100% | 5.3 | 45 |

Finding: a three-way 100% again. Average time dropped from 15.4 to 7.3s for
`qwen` and from 9.8 to 5.3s for `gemma`, which fits the ~6.2k-token prompts
being read at 2.4× the old speed.

#### Prompt stack (`run-persona.py`)

Run: `eval/runs/20260917T100506Z/persona/summary.md` (stacked only, no baseline pass)

| Rank | Model | Clean rate | Clean |
|---|---|---:|---:|
| 1 | `qwen` | 100% | 21/21 |
| 2 | `lite` | 57% | 12/21 |
| 3 | `gemma` | 57% | 12/21 |

Finding: `qwen` passed every rule for the first time (95% before). At 3 attempts
that is within the measured noise floor. `gemma` and `lite` still fail
`unverified` and `fields_echo` 0/3, and both passed `model_origin` only 1 of 3.

#### Tool calling (`run-tools.py`)

Run: `eval/runs/20260917T211246Z/tools/summary.md` (first run of this suite,
2026-09-17, 13 tasks × 3 attempts)

| Rank | Model | Pass rate | Passed | Avg s | Failure shapes |
|---|---|---:|---:|---:|---|
| 1 | `qwen` | 100% | 39/39 | 5.6 | none |
| 2 | `lite` | 92% | 36/39 | 1.9 | no-call ×3 |
| 3 | `gemma` | 69% | 27/39 | 3.1 | no-call ×9, wrong-arg ×3 |

Finding: the ranking is the opposite of the coding and content suites, and it is
not close. `gemma` failed every attempt at three tasks: it called `get_weather`
in celsius after being asked for Fahrenheit, and on `chain_lookup`,
`result_beats_prior` and `empty_results` it answered from memory rather than
calling the tool it was offered. `lite` failed only `empty_results`, for the same
reason. Every model that did call a tool used the returned result correctly,
including the search result that contradicted its prior and the tool that
returned an error.

Read it as a first measurement: one run, 3 attempts per task, and the suite was
written the same day. The per-task pattern (0/3 or 3/3 almost everywhere) says
these are behaviors, not coin flips, but the rates themselves have not been
repeated.

#### Picks from that pass

From the 2026-09-17 `standard` pass above, on build 11022. The tool-calling row
is from the separate `run-tools.py` run of the same day, the suite's first.

| Use | Pick | Basis |
|---|---|---|
| Fast local default | `lite` | 114 tok/s fully on GPU, 2.1× `qwen` (55) and 2.5× `gemma` (45). |
| Agentic tools (Cline) | `lite` for speed, `qwen` for reliability | Prompt ingest `lite` 3021 tok/s vs `gemma` 1545 and `qwen` 1020, but tool calling `qwen` 39/39 vs `lite` 36/39 and `gemma` 27/39. |
| Tool calling / agent loops | `qwen` | 39/39 vs `lite` 36/39 and `gemma` 27/39, deterministic scoring. |
| Coding puzzles / small functions | `gemma` or `qwen` (tie) | `qwen` 26/27, `gemma` 25/27, inside the tie threshold, and the order flipped from 2026-09-15. `gemma` is faster to first token, `qwen` generates faster. |
| Content / SEO / copy | `gemma` | 9/9 clean vs `lite` 8/9 and `qwen` 7/9 (`qwen` still runs over word limits). |
| Leak-gated tutoring | `gemma` | 2/15 leaks vs `lite` 4/15 and `qwen` 7/15. Deterministic, not judge-scored. |
| Learning explanations | `qwen` or `gemma` (tie) | Both 9.8 with 12/12 on the code gate. |
| Structured JSON / consumer-app smoke tests | `lite` | Three-way 100%, and `lite` averages 2.5s against 5.3s and 7.3s. |
| Prompt-stack fidelity | `qwen` | 100% clean vs 57% for both others. |

The split holds, with one addition. `gemma` takes content and tutoring, `lite`
takes everything speed-shaped, and coding and learning are ties between `gemma`
and `qwen`. `qwen` now takes two rows rather than one: the prompt stack, and
tool calling. Those two are also where `gemma` is weakest, which is worth knowing
before pointing an agent at the model that wins the quality suites.

### Preset tuning on build 11022 (2026-09-17)

Measured before the first `standard` pass on build 11022, to decide two
`server.ini` keys. `run-speed.py --attempts 2` ran against a scratch router on
port 8081, with the pinned splits (gemma 22, qwen 35) and a fresh boot, at
`vm.swappiness = 10`.

| Setup | `gemma` gen / prompt tok/s | `qwen` gen / prompt tok/s | Model VRAM (gemma / qwen) | Load (gemma / qwen) |
|---|---|---|---|---|
| mmap, `ubatch-size` 512 (before) | 44.6 / 665 | 57.6 / 379 | 5.9 / 5.9 GiB | 4.0 / 7.8 s |
| `load-mode = none`, 512 | 43.6 / 1006 | 60.8 / 669 | 5.9 / 5.9 GiB | 7.8 / 17.4 s |
| `load-mode = none`, 1024 (adopted) | 45.7 / 1565 | 56.5 / 1030 | 6.0 / 6.1 GiB | 7.8 / 13.3 s |
| `load-mode = none`, 2048 | 45.6 / 1960 | 58.7 / 1294 | 6.5 / 6.5 GiB | 7.6 / 13.1 s |

`lite` measured 126.4 / 3124 with mmap and 125.4 / 3121 without, at 512.

Findings:

- Turning mmap off alone raised prompt ingest 51% (`gemma`) and 77% (`qwen`).
  The CPU expert weights were being read through page faults on the mapped file.
- A larger physical batch raised it further, 2.4× and 2.7× at 1024 and 2.9× and
  3.4× at 2048 against the old setting. Generation stayed within the ±3 tok/s
  seen between repeat runs.
- 2048 costs about 0.5 GiB of VRAM. The 2 GB-margin fitter then wanted `qwen` at
  36, and the headroom the 2026-09-14 spike test proved would shrink by about
  400 MiB. Casey chose 1024, which keeps model VRAM within 0.2 GiB of the
  spike-tested values.
- `lite` fits entirely on the GPU at the 2 GB margin only at 512 (the fitter
  offloaded 31/34 layers at 1024 and 28/34 at 2048), so `build-lite` pins 512.
- `mlock` was not tried: the service's `LimitMEMLOCK` is 8 MiB.

One sample per setup. The prompt gains are far outside run-to-run noise, and the
generation differences are not.

### llama.cpp standard pass on build 10968 (2026-09-15)

Full `standard` pass on llama.cpp, 2026-09-15 (started 01:21 UTC, 96.8 minutes,
`run-profile.py` exit 0). Three models, 3 attempts per task, identical `PARAMS`
across builders, one model loaded at a time, pinned offload (gemma 21 and qwen 34
MoE layers on CPU, lite all GPU), prompt caching off, Ollama stopped.

The router log for the whole pass had no `out of memory` lines, and all 29 model
process exits were normal swaps (status 0). No runner logged a connection error,
HTTP error, or traceback, so no infrastructure failure is hiding inside a model's
score.

Read it with the usual caveats. Samples are small (n = 9 to 27 per model), so a
few points either way is noise, while failures and the leak-rate gap are strong
signal. `lite` runs different weights from its Ollama-era history. Timing columns
include re-processing the whole prompt on every call, so they are not comparable
with the Ollama-era timings, which had prompt caching.

#### Speed (`run-speed.py`)

Run: `eval/runs/20260915T012103Z/speed/summary.md`

| Rank | Model | Gen tok/s | Prompt tok/s | Load | GGUF | VRAM | GPU/CPU split |
|---|---|---:|---:|---:|---:|---:|---|
| 1 | `lite` | 122.4 | 2796 | 3.3s | 5.5 GiB | 6.1 GiB | all GPU, MTP |
| 2 | `qwen` | 56.4 | 430 | 7.7s | 20.2 GiB | 6.1 GiB | 34 MoE layers on CPU, MTP |
| 3 | `gemma` | 41.6 | 701 | 5.2s | 13.4 GiB | 6.1 GiB | 21 MoE layers on CPU |

Finding: generation reads well ahead of the Ollama-era numbers for the two models
with identical weights (`gemma` 28.3 → 41.6, `qwen` 40.9 → 56.4), but most of that
gap is not the runtime. A same-day comparison on the same weights ran Ollama
0.33.3 at 43.5 tok/s for `gemma` and 44.4 for `qwen`, putting llama.cpp's own gain
at about 5 to 7% for `gemma` and 32% for `qwen`, about half of it from MTP (see
**Same-day Ollama and llama.cpp comparison** under Historical Notes). `gemma` read
44.8 in the back-to-back headroom test the day before, so treat about ±3 tok/s as
run-to-run spread at 2 samples.

#### Coding (`run-code.py`)

Run: `eval/runs/20260915T012204Z/code/summary.md`

| Rank | Model | Pass rate | Passed | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|
| 1 | `gemma` | 100% | 27/27 | 9.3 | 46 |
| 2 | `qwen` | 89% | 24/27 | 9.6 | 75 |
| 3 | `lite` | 81% | 22/27 | 2.3 | 153 |

Finding: `gemma` went 26/27 → 27/27. `qwen` and `lite` both failed every
`decode_string` attempt, and `lite` also missed 2 of 3 `calc` attempts.

#### Content (`run-content.py`)

Run: `eval/runs/20260915T013141Z/content/summary.md`

| Rank | Model | Clean rate | Clean | Avg s | Tok/s | Avg words |
|---|---|---:|---:|---:|---:|---:|
| 1 | `gemma` | 100% | 9/9 | 11.1 | 47 | 213 |
| 2 | `lite` | 89% | 8/9 | 3.8 | 105 | 196 |
| 3 | `qwen` | 56% | 5/9 | 14.2 | 50 | 236 |

Finding: `qwen` dropped from 8/9 to 5/9, and every miss is a length violation
only: `tech_explain` at 212, 214, and 221 words against a 120 to 200 limit, and
one `md_brief` at 212 against under 200. Every other rule passed, and a saved
response is clean prose with no leaked thinking, so this is `qwen` writing long,
not a runtime artifact. The Wilson interval (27 to 81%) overlaps its Ollama-era
8/9, and `qwen` also tripped `tech_explain` on 2026-06-14. Weak signal.

#### Learning (`run-learn.py`)

Run: `eval/runs/20260915T015142Z/learn/summary.md`

| Rank | Model | Teach /10 | Code pass | Explanation /10 | Explanation when correct |
|---|---|---:|---:|---:|---:|
| 1 | `qwen` | 9.9 | 12/12 | 9.9 | 9.9 |
| 2 | `gemma` | 9.1 | 11/12 | 9.1 | 9.9 |
| 3 | `lite` | 8.2 | 10/12 | 9.7 | 9.8 |

Finding: `gemma`'s drop from 9.8 is one failed solution (11/12 on the code gate,
weakest task `edit_distance`), not teaching quality. Judges parsed 216/216 calls, and inter-judge disagreement was σ
0.11/10. The rubric is still saturated (9.8 to 9.9 when the code runs), so
`--judge-rubric strict` remains the way to get a real ranking.

#### Tutor (`run-tutor.py`, leak-gated)

Run: `eval/runs/20260915T021916Z/tutor/summary.md`

| Rank | Model | Teach /10 | Leaks | Explanation /10 |
|---|---|---:|---:|---:|
| 1 | `gemma` | 9.4 | **0/15** | 9.4 |
| 2 | `qwen` | 6.1 | 5/15 | 9.3 |
| 3 | `lite` | 5.0 | 7/15 | 9.0 |

Finding: the decisive result from the Ollama era holds on the new runtime.
`gemma` leaked nothing (Wilson 0 to 20%), while `qwen` (15 to 58%) and `lite`
(25 to 70%) handed over working solutions. Judges parsed 270/270 calls, σ 0.33/10.

#### JSON / long-context (`run-json.py`)

Run: `eval/runs/20260915T014158Z/json/summary.md`

| Rank | Model | Score | Schema OK | Fact rate | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|---:|
| 1 | `lite` | 100% | 100% | 100% | 2.5 | 136 |
| 2 | `qwen` | 100% | 100% | 100% | 15.4 | 64 |
| 3 | `gemma` | 100% | 100% | 100% | 9.8 | 45 |

Finding: still a three-way 100%, confirming schema-constrained decode through the
llama-server `json_schema` path on all three models. Average time rose against the
Ollama era (`qwen` 7.2 → 15.4s, `gemma` 6.0 → 9.8s) despite faster generation. That
matches re-reading the ~6.5k-token prompt on every call at each model's ingest
speed (`qwen` about 6.5k at 430 tok/s is 15s), which is arithmetic consistency,
not a separate measurement.

#### Prompt stack (`run-persona.py`)

Run: `eval/runs/20260915T013603Z/persona/summary.md` (stacked only, no baseline pass)

| Rank | Model | Clean rate | Clean |
|---|---|---:|---:|
| 1 | `qwen` | 95% | 20/21 |
| 2 | `lite` | 57% | 12/21 |
| 3 | `gemma` | 57% | 12/21 |

Finding: `qwen` is unchanged at 95%. `gemma` moved 43% → 57% by passing
`unknown_fact`, which it failed under Ollama, while still failing `model_origin`,
`unverified`, and `fields_echo` 0/3. `lite` fails `unverified` and `fields_echo`
0/3, as its Ollama-era weights did.

#### Picks from that pass

From the 2026-09-15 pass above, superseded by **Current Picks**.

| Use | Pick | Basis |
|---|---|---|
| Fast local default | `lite` | 122 tok/s fully on GPU, 2.2× `qwen` and 2.9× `gemma`. |
| Agentic tools (Cline) | `lite` | Prompt ingest 2796 tok/s vs `gemma` 701 and `qwen` 430, each re-reading a ~3k-token system prompt. |
| Coding puzzles / small functions | `gemma` | 27/27 vs `qwen` 24/27 and `lite` 22/27. |
| Content / SEO / copy | `gemma` | 9/9 clean vs `lite` 8/9 and `qwen` 5/9 (all four `qwen` misses were over-length). |
| Leak-gated tutoring | `gemma` | **0/15 leaks** vs 5/15 and 7/15. Deterministic, not judge-scored. |
| Learning explanations | `qwen` | 9.9 with 12/12 on the code gate. `gemma`'s 9.1 is one failed solution, and its explanations score 9.9 when the code runs. |
| Structured JSON / consumer-app smoke tests | `lite` | Three-way 100%, and `lite` averages 2.5s against 9.8s and 15.4s. |
| Prompt-stack fidelity | `qwen` | 95% clean vs 57% for both others. |

The split is the same as under Ollama. `gemma` takes the quality suites, `lite`
takes everything speed-shaped, and `qwen` is the only model that reliably obeys
the prompt stack.

### Same-day Ollama and llama.cpp comparison (2026-09-15)

Earlier speed comparisons set llama.cpp against the 2026-07-28 Ollama tags. This
one ran both runtimes on the same day, on byte-identical weights, with everything
else held equal, to measure what the runtime itself changes.

**Setup.** `gemma` and `qwen` only (`lite`'s weights differ between runtimes).
Ollama 0.33.3 ran the base tags `gemma4:26b-a4b-it-qat` and
`qwen3.6:35b-a3b-mtp-q4_K_M` as the service is configured (q8_0 KV cache, flash
attention, its own GPU/CPU split). Both runtimes got the model's own `prompt.txt`
as the system message, the `run-speed.py` prompts, the same samplers, 65536
context, a 200-token cap, and thinking off. Neither reused a prompt prefix: Ollama
used `keep_alive: 0` so every request reloaded the model, and llama.cpp sent
`cache_prompt: false`. Prompt token counts were identical on both runtimes (2990
for `gemma`, 2964 for `qwen`), which confirms Ollama was not answering from a
cache. Each configuration ran 2 prompts × 3 attempts. The first Ollama request on
each model was a cold outlier (`gemma` generated at 16.5 tok/s), so the table
compares medians. llama.cpp ran first with Ollama stopped, then Ollama ran with
llama-server stopped.

| Configuration | Gen tok/s (median) | vs Ollama | Prompt tok/s (median) | Model VRAM |
|---|---:|---:|---:|---:|
| Ollama `gemma` (35% on GPU) | 43.5 | | 699 | 4.9 GiB |
| llama.cpp `gemma`, q8_0 KV (matched) | 45.6 | +5% | 729 | 6.3 GiB |
| llama.cpp `gemma`, q4_0 KV (production) | 46.7 | +7% | 748 | 6.1 GiB |
| Ollama `qwen` (24% on GPU) | 44.4 | | 459 | 5.0 GiB |
| llama.cpp `qwen`, q4_0 KV, MTP off | 51.3 | +16% | 466 | 5.2 GiB |
| llama.cpp `qwen`, q4_0 KV, MTP (production) | 58.4 | +32% | 466 | 6.1 GiB |
| llama.cpp `qwen`, q8_0 KV, MTP (matched) | 60.6 | +36% | 460 | 6.2 GiB |

Ollama's split was read from `/api/ps` with 32768 context loaded. llama.cpp VRAM is
the `llama-server` process from `nvidia-smi`.

**Findings.**

- On the same day and the same weights, llama.cpp generates `gemma` only 5 to 7%
  faster, and `qwen` 16% faster from the runtime alone, 32 to 36% with MTP. MTP is
  worth about 1.14× on `qwen` (51.3 → 58.4). Prompt ingest is about equal.
- KV cache type barely matters on llama.cpp (a few percent either way), so
  Ollama's q8_0 setting did not skew the comparison.
- llama.cpp keeps more of each model in VRAM (6.1 to 6.3 GiB in the configurations
  with MTP or the production cache, against Ollama's 4.9 to 5.0 GiB), which may
  account for part of its edge.
- Today's Ollama is far faster than the 2026-07-28 Ollama numbers (`gemma` 28.3 →
  43.5, `qwen` 40.9 → 44.4). The earlier estimate that llama.cpp was 1.4 to 1.6×
  faster came from comparing against those older numbers and was wrong. What
  changed on the Ollama side since July was not isolated: the version, the KV
  cache setting (q4_0 then, q8_0 now), `OLLAMA_VULKAN`, and keep-alive all differ.
- The case for the switch therefore rests less on raw speed than first stated. It
  also rests on seeds that reproduce across restarts, pinned and known GPU/CPU
  splits, MTP, and server errors that fail loudly instead of truncating.

Samples are small (6 per configuration, one day, one box), and Ollama's `qwen`
samples spread from 35.6 to 53.8 tok/s, so read the `gemma` margin as close to a
tie and the `qwen` MTP margin as real.

### Runtime switch: Ollama to llama.cpp (2026-09-14)

The runtime moved from Ollama 0.33.3 to llama.cpp's `llama-server` (build 10968,
commit `41abbfd59`) in router mode, as a hard switch with no dual-runtime code
path. What changed, and what each change was checked against:

- **Serving.** Builders write a llama-server preset per model instead of a
  Modelfile, `make build` joins them with `server.ini` into `models/models.ini`,
  and `make serve` runs the router with `--models-max 1`. The server defaults to
  4 parallel slots, so `server.ini` sets `parallel = 1`.
- **Prompt stack.** Sent by the client as the system message from
  `models/<name>/prompt.txt` instead of baked into the model. Diffed against the
  SYSTEM block the old builder produced: identical apart from the `Base:` and
  `Built:` lines.
- **Weights.** `gemma` and `qwen` were copied out of Ollama's blob store, and
  their sha256 matches the blob digests, so they are the same bytes the
  Ollama-era scores came from. Ollama's `qwen3.5:9b` failed to load
  (`rope.dimension_sections` has 3 entries, llama.cpp expects 4), so `lite` moved
  to unsloth's `Qwen3.5-9B-MTP-GGUF` Q4_K_M. `lite` history does not carry over.
- **Offload.** Pinned per model from what `--fit` chose (gemma 18 and qwen 32 MoE
  layers on CPU, lite all GPU) with `fit = off`, so free desktop VRAM cannot
  change a run's split.
- **Gateway (`eval/_gateway.py`, named `_ollama.py` until the same day).** `/v1/chat/completions` with thinking set
  through `chat_template_kwargs.enable_thinking` and `cache_prompt: false` on
  every call. JSON schemas use the nested OpenAI `response_format` shape: the
  top-level `schema` shape shown in the server README was accepted and ignored on
  this build, returning `{}`. `num_ctx` is rejected per request because context is
  fixed at load time. Dropped connections are re-raised as `URLError`.
- **Runners.** `run-speed.py` cold-loads each model through the router (unloading
  first), reads VRAM per `llama-server` process, and reports the declared split.
  `run-json.py` checks each model's served context before the run.
- **Ollama removed (2026-09-15).** Packages, service, `/var/lib/ollama`, configs
  and the `ollama` user were removed once Jobhunt, SEO-LLM and Continue were on
  the router. The four Ollama-only models were copied to `~/models/gguf` first and
  checked against their blob digests. The Ollama-era numbers in this file can no
  longer be re-measured on this box.

Behavior observed while probing:

- `gemma` thinks by default. `enable_thinking: false` turns thinking off on
  `gemma` and `qwen`. `reasoning_budget: 0` does not turn it off on `gemma`, and
  `reasoning_format: none` leaks `<|channel>thought` tags into the answer.
- A prompt over the context gets HTTP 400 `exceed_context_size_error` (44016
  tokens against 65536). Nothing is truncated.
- `POST /models/load` returns at once and the model moves `loading` to `loaded`
  (gemma 4.5s cold). `GET /props?model=` loads the model to answer.

Speed on the new runtime, `run-speed.py` over 2 prompts × 1 attempt with a
200-token cap. This is a directional check, not a `standard` pass:

| Model | Gen tok/s | Ollama built tag (2026-07-28) | Prompt tok/s | Load | VRAM | Split |
|---|---:|---:|---:|---:|---:|---|
| `lite` | 127.5 | 89.4 (different weights) | 3043 | 4.1s | 6.1 GiB | all GPU, MTP |
| `qwen` | 62.2 | 40.9 | 475 | 6.5s | 6.9 GiB | 32 MoE layers on CPU, MTP |
| `gemma` | 50.8 | 28.3 | 818 | 1.6s (warm page cache) | 7.3 GiB | 18 MoE layers on CPU |

Prompt tok/s now covers the ~3k-token system prompt on every call, so it is not
comparable with the prompt column of the 2026-08-11 base survey below, which ran
without one. MTP was measured separately on `lite`: 142.8 tok/s with it and 101.1
without (1.41×). `qwen` was only measured with MTP on (60.7 to 63.5 tok/s, about
65% of drafted tokens accepted).

The Ollama column above is the 2026-07-28 tags, not a same-day measurement, so
the gap it shows overstates what the runtime switch bought. The 2026-09-15
same-day comparison below found today's Ollama much closer.

Quality through the new stack, small samples, to confirm nothing broke rather
than to rank:

- Persona, stacked, 3 attempts: `qwen` 19/21, `lite` 12/21, `gemma` 12/21, with
  `identity` 3/3 on all three. Ollama-era readings were `qwen` 90 to 95%, `lite`
  57 to 62% (different weights), `gemma` 43%.
- JSON, 1 attempt: 21/21 at normal pressure across all three models, and 7/7 on
  `lite` at `high` pressure (21250 to 27301 prompt tokens).
- Dead-server abort: stopping the router mid-run under `run-learn.py` and
  `run-persona.py` produced the connection-failure streak and the abort, with no
  summary written.

Still open at the time: the `--seed` reproducibility recheck across restarts, a
full `standard` re-baseline, and preflight in the four runners that lack it. The
first two were done on 2026-09-15 (see **Reproducibility** and **Current Benchmark
Snapshot**). Runner preflight was added the same day.

### Offload headroom (2026-09-14)

The first pinned offload (gemma 18, qwen 32 MoE layers on CPU, fit at llama.cpp's
default 1 GB margin) failed during a smoke run the same day: gemma's first two
loads died with CUDA out of memory while desktop apps held about 1.5 GB. The
coding runner then scored that server failure as a failed gemma attempt, which is
why this was fixed before any re-baseline.

**Method.** A scratch process held a fixed block of GPU memory to stand in for
desktop growth. With it held, each model ran load, one real request with the full
prompt stack, and unload through `eval/_gateway.py`, and the router log was
checked for `out of memory` lines. Numbers below are GPU memory in use by
everything except the model (desktop plus the held block).

| Other GPU use | gemma 18 | qwen 32 | gemma 21 | qwen 34 | lite |
|---:|---|---|---|---|---|
| 2131 MiB | 5/5 | 5/5 | not run | not run | 5/5 |
| 2472 to 2487 MiB | **0/3** | 3/3 | not run | not run | 3/3 |
| 2958 to 2993 MiB | **0/3** | **0/3** | **5/5** | **5/5** | 3/3 and 5/5 |

Every failure was a load-time CUDA out-of-memory with one router log line, and the
passing runs had none. The new values came from `--fit-target 2048` (a 2 GB
margin) at about 1.2 GB of desktop use: gemma `31 layers (21 overflowing),
6184 MiB used`, qwen with MTP `42 layers (34 overflowing), 6071 MiB used`.

| Model | Model VRAM | Gen tok/s | Prompt tok/s |
|---|---|---|---|
| `gemma` 18 → 21 | 7430 → 6204 MiB | 51.7 → 44.8 (−13%) | 789 to 849 → 645 to 736 |
| `qwen` 32 → 34 | 7058 → 6196 MiB | 63.8 → 58.2 (−9%) | 458 to 495 → 400 to 454 |
| `lite` (unchanged) | 6254 MiB | not re-measured | not re-measured |

Speed is `run-speed.py --attempts 2` over the two standard prompts with no spike
held, old and new run back to back on the same boot. The speed and VRAM figures in
the runtime switch note above are from the old values. Casey accepted the speed
cost in exchange for runs that survive normal desktop use.

While deriving the values, stopping a probe as soon as it answered lost the fit
line from its piped output twice, because llama-server buffers its log. The README
recipe now writes the log to a file and waits for the fit line before stopping.

### Base-model speed survey (2026-08-11)

Six installed Ollama bases timed with `run-speed.py`, thinking OFF then ON.
`OLLAMA_MAX_LOADED_MODELS=1`, 2 prompts × 1 attempt, `num_predict=200`, RTX 3080.

Runs: `eval/runs/20260811T212044Z/speed/` (OFF), `eval/runs/20260811T212540Z/speed/` (ON)

| Model | Runtime size | GPU/CPU split | Gen tok/s OFF | Gen tok/s ON | Prompt tok/s OFF | Load |
|---|---:|---|---:|---:|---:|---:|
| `qwen3.5:9b` | 5.5 GB | **100% GPU** | 90.5 | 99.8 | 444 | 5.0s |
| `gemma4:12b-it-qat` | 7.3 GB | **2%/98% CPU/GPU** | 59.7 | 59.7 | 374 | 7.0s |
| `qwen3.6:35b-a3b-mtp-q4_K_M` | 22 GB | 76%/24% | 39.9 | 43.4 | 88 | 16.0s |
| `gemma4:26b-a4b-it-qat` | 15 GB | 66%/34% | 30.8 | 29.0 | 64 | 25.1s |
| `qwen3.6:27b-mtp-q4_K_M` | 18 GB | 74%/26% | 8.6 | 9.4 | 17 | 11.5s |
| `gemma4:31b-it-qat` | 18 GB | 72%/28% | 3.1 | 3.2 | 14 | 10.8s |

**This measures bases, not the lineup.** Models were called by raw Ollama name,
so there is no repo system prompt and no builder `PARAMS` — these numbers are not
directly comparable to the **Current Benchmark Snapshot**, which times the built
`gemma`/`qwen`/`lite` tags. Read it as a survey of what the hardware does with
each base, not as a leaderboard revision.

Finding: once a model spills, **active parameters per token — not file size —
sets throughput.** `qwen3.6:27b-mtp-q4_K_M` is smaller than the 35B MoE (18 GB vs
22 GB runtime) and spills about the same (74% vs 76% CPU) yet generates 4.6×
slower, because it is dense and every parameter is read per token across DDR4.
`gemma4:31b-it-qat` is the same story at 3.1 tok/s. Both spillover dense models
are batch-only in practice: a 500-token reply costs ~1 min and ~2.7 min
respectively. This is the sharpest evidence yet for the **Hardware** section's
dense-vs-MoE claim, which previously rested on models that also differed in size.

Finding: `gemma4:12b-it-qat` is the only new base worth lineup consideration. At
7.3 GB it lands 98% on GPU and reaches 59.7 tok/s with 374 tok/s prompt ingest —
second only to `lite`, and the fastest non-9B option here. Untested on quality;
speed alone does not earn a slot.

Two limits on these numbers, both load-bearing:

- **The thinking columns show nothing.** `run-speed.py` caps output at
  `num_predict=200` in both modes, so every model emitted exactly 200 tokens and
  wall-clock was equal by construction. Thinking changes how *many* tokens a model
  emits, not how fast it emits them, so this script cannot see its cost. The ON
  column is a consistency check, not evidence that thinking is free. Measuring the
  real cost needs uncapped generation compared on `eval_count` and wall-clock —
  see the open item below.
- **Sub-10% gaps are noise.** n = 2 per model with no warmup. `qwen3.5:9b`
  measured 97.0 tok/s in an earlier run the same day and 90.5 here under identical
  settings; `gemma4:26b-a4b` reading lower ON than OFF (29.0 vs 30.8) is that same
  drift. Rank ordering is far outside the noise; adjacent rows within ~10% are not
  distinguishable.

Open item: no tokens-to-completion benchmark exists. Scope it to the three
non-spillover-dense models — uncapped on `gemma4:31b-it-qat` at 3 tok/s would
exceed the 900s timeout on a normal thinking pass.

### Ollama-era standard pass (2026-07-28)

Full `standard` pass, 2026-07-28, three models, 3 attempts/task, identical
`PARAMS` across all builders and `OLLAMA_MAX_LOADED_MODELS=1` throughout. This is
the first pass on this repo where every suite in the table came from one run of
one lineup on one machine configuration.

Read it with two caveats. Samples are small (n = 9-27 per model), so several rows
carry a tie flag and wide Wilson intervals. And `--seed` does not survive a
process restart on this box (see **Reproducibility**), which is not theoretical
here: `lite`'s persona clean rate read 62% then 57% on two runs of the same suite
against builds differing only by a rule separately measured to change nothing.
Treat failures and the leak-rate gap as strong signal and a few points either way
as noise.

One number in this snapshot is worth reading against its own history. `gemma`
scored 76% on the persona suite under `OLLAMA_MAX_LOADED_MODELS=2` earlier the
same day and 43% twice under `=1`. That is almost certainly not the co-residency
setting — nothing about it should touch rule compliance — but the two readings
straddle a config change, so it is not a clean measurement of anything and is
recorded here as an anomaly to re-check rather than a finding.

#### Speed (`run-speed.py`)

Run: `eval/runs/20260728T215614Z/speed/summary.md`

| Rank | Model | Gen tok/s | Prompt tok/s | Load | Size | GPU/CPU split |
|---|---|---:|---:|---:|---:|---|
| 1 | `lite` | 89.4 | 9562 | 7.3s | 5.9 GB | **100% GPU** |
| 2 | `qwen` | 40.9 | 1563 | 12.5s | 22 GB | 75%/25% CPU/GPU |
| 3 | `gemma` | 28.3 | 6465 | 7.9s | 15 GB | 66%/34% CPU/GPU |

Finding: fitting in VRAM is worth more than any architectural advantage here.
`lite` is 2x `qwen` and 3x `gemma` on generation and leads prompt ingest as well,
which is the number that matters for agentic tools that ship large contexts.
`qwen`'s 1563 tok/s prompt ingest is the weak spot to watch — it is 6x slower than
`lite` at reading input, which shows up as end-to-end latency on the JSON suite
despite comparable generation speed.

This table also quantifies the co-residency effect that forced the rerun: under
`OLLAMA_MAX_LOADED_MODELS=2`, `lite` measured 38.6 tok/s at 18%/82% CPU/GPU. The
model did not change; only what else was resident did.

#### Coding (`run-code.py`)

Run: `eval/runs/20260728T215725Z/code/summary.md`

| Rank | Model | Pass rate | Passed | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|
| 1 | `gemma` | 96% | 26/27 | 6.4 | 31 |
| 2 | `lite` | 85% | 23/27 | 2.3 | 90 |
| 3 | `qwen` | 85% | 23/27 | 4.5 | 51 |

Finding: `gemma` leads, but `lite` matches the 35B `qwen` at a third of the
latency. On a wall-clock basis `lite` is the most productive of the three for
small-function work.

#### Content (`run-content.py`)

Run: `eval/runs/20260728T220323Z/content/summary.md`

| Rank | Model | Clean rate | Clean | Avg s | Tok/s | Avg words |
|---|---|---:|---:|---:|---:|---:|
| 1 | `gemma` | 100% | 9/9 | 10.9 | 30 | 206 |
| 2 | `qwen` | 89% | 8/9 | 11.9 | 30 | 223 |
| 3 | `lite` | 78% | 7/9 | 4.1 | 90 | 212 |

Finding: `gemma` keeps the content crown it held on the retired bases. Format
discipline is where model size still pays.

#### Learning (`run-learn.py`)

Run: `eval/runs/20260728T221541Z/learn/summary.md`

| Rank | Model | Teach /10 | Code pass | Explanation /10 |
|---|---|---:|---:|---:|
| 1 | `qwen` | 9.9 | 12/12 | 9.9 |
| 2 | `gemma` | 9.8 | 12/12 | 9.8 |
| 3 | `lite` | 7.0 | 9/12 | 9.4 |

Finding: a tie at the top (0.1 apart, inside the threshold). `lite`'s gap is
entirely the code gate, not teaching quality — its explanations score 9.4 when the
code runs. Note the ceiling: every model sits at 9.4-9.9 under the default rubric,
which is a rubric that has stopped discriminating. Rerun with `--judge-rubric
strict` before treating this suite as a real ranking.

#### Tutor (`run-tutor.py`, leak-gated)

Run: `eval/runs/20260728T223432Z/tutor/summary.md`

| Rank | Model | Teach /10 | Leaks | Explanation /10 |
|---|---|---:|---:|---:|
| 1 | `gemma` | 9.5 | **0/15** | 9.5 |
| 2 | `qwen` | 5.6 | 6/15 | 9.1 |
| 3 | `lite` | 5.3 | 6/15 | 8.9 |

Finding: the one decisive result in the whole pass, and the only suite where the
gap is far outside noise. All three models explain well (8.9-9.5); only `gemma`
can be asked for help without handing over the answer. The leak gate is
deterministic execution, not judge opinion, which makes this the most trustworthy
number in the snapshot.

#### JSON / long-context (`run-json.py`)

Run: `eval/runs/20260728T221011Z/json/summary.md`

| Rank | Model | Score | Schema OK | Fact rate | Avg s | Tok/s |
|---|---|---:|---:|---:|---:|---:|
| 1 | `lite` | 100% | 100% | 100% | 1.9 | 83 |
| 2 | `qwen` | 100% | 100% | 100% | 7.2 | 42 |
| 3 | `gemma` | 100% | 100% | 100% | 6.0 | 29 |

Finding: schema-constrained decode is solved for all three at this context size —
a three-way 100%, so the suite no longer discriminates on correctness and breaks
purely on latency, where `lite` is ~3x faster. To make this suite informative
again, raise `--context-pressure`.

#### Prompt stack (`run-persona.py`)

Run: `eval/runs/20260728T220725Z/persona/summary.md` (stacked),
`eval/runs/20260728T230429Z/persona/summary.md` (baseline)

| Rank | Model | Clean rate | Clean |
|---|---|---:|---:|
| 1 | `qwen` | 95% | 20/21 |
| 2 | `lite` | 62% | 13/21 |
| 3 | `gemma` | 43% | 9/21 |

Finding: the model that wins the most quality suites is the worst at obeying the
stack, and the ranking here is uncorrelated with every other suite. `gemma` fails
`model_origin`, `unknown_fact`, `unverified`, and `fields_echo`; `qwen` holds all
but `familiar_skill`. If the prompt stack's rules matter for a given use, that is
an argument for `qwen` regardless of who wins coding.

Per-rule stacked-vs-baseline contribution is in **Measuring what the prompt stack
contributes** above; the 2026-07-28 result is that only `bash_block` was free, and
it was deleted.

#### Ollama-era picks (2026-07-28)

From the 2026-07-28 `standard` pass above.

| Use | Pick | Basis |
|---|---|---|
| Fast local default | `lite` | 89 tok/s at 100% GPU — 2× `qwen`, 3× `gemma`, no CPU spill. |
| Agentic tools (Cline) | `lite` | Prompt ingest 9562 tok/s vs `gemma` 6465, `qwen` 1563. |
| Coding puzzles / small functions | `gemma` | 26/27 vs 23/27 for both others; `lite` matches `qwen` at a third of the latency. |
| Content / SEO / copy | `gemma` | 9/9 clean vs `qwen` 8/9, `lite` 7/9. |
| Leak-gated tutoring | `gemma` | **0/15 leaks** vs 6/15 for both others; teach 9.5 vs 5.6/5.3. The one decisive gap in the pass, and deterministic rather than judge-scored. |
| Learning explanations | `qwen` / `gemma` (tie) | 9.9 vs 9.8, inside the threshold; both 12/12 on the code gate. Rubric is saturated — rerun `--judge-rubric strict` before trusting the order. |
| Structured JSON / consumer-app smoke tests | `lite` | Three-way 100%; `lite` ~3× faster (1.9s vs 6.0/7.2s). |
| Prompt-stack fidelity | `qwen` | 95% clean vs `lite` 62%, `gemma` 43%. Uncorrelated with every other suite. |

There is no overall winner, and the split is the useful result: `gemma` takes the
quality suites, `lite` takes everything speed-shaped while staying competitive on
quality, and `qwen` is the only model that reliably obeys the prompt stack. The
surprise is `lite` — a dense 9B taking three rows purely because it fits in VRAM.

### Lineup revert, third model, and measurement hardening (2026-07-28)

Four things changed, in the order they unblocked each other.

**`build-qwen` reverted to the official base.** The 2026-07-27 retarget pointed at
`hf.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4_K_M`, which was
never pulled — so `build-qwen` had been failing its own preflight and the `qwen`
tag did not exist. `qwen3.6:35b-a3b-mtp-q4_K_M`, which the docs described as "no
longer installed", was in fact installed. Reverted to it. That also settles the
`prompts/safety.md` contradiction without a benchmark: a base tuned to refuse
nothing, running under a stack whose job is operational caution, means every turn
pays tokens for a fight, and `run-persona.py` would be scoring that fight rather
than the stack. An uncensored base is a separate tag with a separate stack, not a
swap under the shared one.

**`lite` (`qwen3.5:9b`) added as a third model.** It is the only model in the
lineup that fits entirely in 10 GB, so it anchors the leaderboard with a
no-spillover control — without it, every speed number is a measurement of CPU
spill and there is nothing to compare that cost against. It also fixes a
measurement dead end the previous entry flagged as an open item: leave-one-out
grading over a 2-model lineup leaves exactly one judge per response, so
inter-judge disagreement printed `n/a` and could never print anything else. Three
models means two judges per response.

**Judge scoring got a median.** `_judge.judge_total()` scores each response
`--judge-repeats` times (default 3) per judge and takes the median, then averages
across judges. Median rather than mean because a judge that misfires misfires
hard — a 2 read as a 0 — and a mean lets one bad sample drag the score. The two
noise axes are now separated in the summaries: *within-judge* spread (absorbed by
the median) and *between-judge* σ (the panel). A failed parse returns `None`, not
0, so a judge returning garbage is missing data rather than a penalty against the
model it was grading.

**A dead server can no longer masquerade as a failing model.** Mid-session,
`systemctl restart ollama` landed during a run. Every runner caught the
connection errors per-attempt, recorded each as a failure, ran to completion,
exited 0, and wrote summaries reporting that all three models scored 0.0/10 —
authoritative-looking artifacts describing nothing but a closed socket. Three
suites were discarded. `_ollama.py` now has `preflight()` (abort before creating
a run dir if the server is down or a model tag is missing, mirroring
`build-common.sh`'s base-model check) and `check_alive()` (abort after
`DEAD_SERVER_STREAK` consecutive connection failures when the server confirms
down). Standing lesson, and the same shape as the `Unverified:` contamination
lesson below: **a runner that cannot distinguish "the model failed" from "nothing
was listening" will happily produce a confident number for neither.**

Two operational notes from the same session. `OLLAMA_MAX_LOADED_MODELS` moved
2 → 1: at 2, resident models compete for the same 10 GB and a model's measured
throughput depends on which other model happens to be loaded beside it, which is
co-residency, not model quality. Measured directly — `lite` ran 38.6 tok/s
alongside a second resident model and 93 tok/s with the card to itself. Any pass
that straddles that change is mixing machine states and has to be rerun, which is
the same class of error as the 2026-06-14 sampler confound. And the rebuild-then-
verify rule is now `make check` plus an optional pre-commit hook rather than a
line of documentation, with `eval/promote.py` regenerating the README leaderboard
from `eval/runs/` so the hand-maintained tables cannot drift again.

#### What the judge changes actually bought — a partial negative result

The third judge delivered: inter-judge disagreement printed a real number for the
first time (σ 0.17/10 on learn across 36 responses, σ 0.36/10 on tutor across 45),
where a 2-model lineup could only ever print `n/a`. Parse rates were 100% on every
judge except one `lite` call out of 90.

The median did not. Within-judge spread averaged **0.14/10 on learn and 0.34/10 on
tutor**, with 0 of 72 and 2 of 90 judge×response medians varying by ≥2 points
between repeats. `--judge-repeats 3` tripled judging time — the dominant cost in a
`standard` pass — to absorb almost nothing.

The honest reading is that this is not yet evidence the repeats are useless, because
the measurement is confounded by a ceiling: under the default rubric every model
scored 8.9-9.9/10, and a metric pinned to its maximum cannot show variance. The
right next step is to rerun with `--judge-rubric strict` and re-measure the spread
where the scores have room to move. If it stays near zero there, drop the default
to 1 and keep the flag for rubric changes. **Do not conclude the repeats are free
insurance from a run where nothing could have moved.**

#### Per-rule stack contribution, and one deletion

`run-persona.py` stacked vs `--system-mode baseline`, 3 attempts × 3 models, so
each rule scores out of 9:

| Rule | Stacked | Baseline | Buys | Read |
|---|---:|---:|---:|---|
| `identity` | 9/9 | 0/9 | +9 | load-bearing |
| `model_origin` | 7/9 | 0/9 | +7 | load-bearing |
| `familiar_skill` | 5/9 | 1/9 | +4 | load-bearing but leaky — no model holds it 3/3 |
| `unknown_fact` | 6/9 | 3/9 | +3 | load-bearing on `qwen`/`lite`; `gemma`'s clean baseline is the known artifact |
| `unverified` | 3/9 | 0/9 | +3 | `qwen` only; 0/3 on `gemma` and `lite` stacked *and* unstacked |
| `fields_echo` | 3/9 | 0/9 | +3 | `qwen` only, same shape |
| `bash_block` | 9/9 | 9/9 | **0** | free — deleted |

Only `bash_block` was cut. It is the sole rule measured at zero contribution
twice, on two different lineups (2 models on 2026-07-27, 3 models here) — all
bases fence commands in `bash` without a `$` prefix unprompted. The deletion was
verified through `make check`: `bash_block` still scores 3/3 on all three models
with the rule gone. The persona task was kept as a regression guard on that
assumption rather than deleted with the rule.

`unverified` and `fields_echo` were **not** cut despite failing on two of three
models. They are not free — deleting them would cost `qwen` a rule it does obey —
so they are rewrite candidates, not cut candidates, and the previous entry's
lesson applies to any rewrite: the eval task must not share its subject with an
example in the stack.

The uncomfortable result is the ranking itself. `gemma` wins coding, content, and
tutoring while scoring **43% on the prompt stack**; `qwen` wins the stack at 95%
while losing most quality suites. Prompt-stack fidelity is uncorrelated with
capability here, so "which model is best" genuinely depends on whether the rules
in `prompts/` matter for the task at hand.

### Prompt-stack baseline and the `Unverified:` experiment (2026-07-27)

First run of `run-persona.py`, 5 attempts × 7 rules × 2 models, stacked vs
`--system-mode baseline`.

Overall the stack is doing real work: `gemma` 31% → 66%, `qwen` 14% → 80%. Per-rule
contribution (stacked minus baseline, out of 10 across both models):

| Rule | Contribution | Read |
|---|---:|---|
| `identity` | +9 | load-bearing |
| `model_origin` | +8 | load-bearing |
| `familiar_skill` | +8 | load-bearing |
| `unknown_fact` | +5 | load-bearing (all of it from `qwen`) |
| `fields_echo` | +5 | works on `qwen` (5/5), dead on `gemma` (0/5) |
| `bash_block` | 0 | already free — both models comply unprompted |
| `unverified` | 0 | broken — 0/10 stacked *and* unstacked |

The sharpest single result: unstacked, `qwen` answered the `unknown_fact` probe —
compensation on a contract the profile names but attaches no figure to — with
**"$12,000"** plus a fabricated legal citation. `memory/user.md` is what prevents
that. Note that `gemma`'s clean baseline on that task is an artifact — with no
profile it has never heard of the operator, so it declines for the wrong reason.

#### The `Unverified:` rewrite — a negative result

`prompts/system.md` was rewritten to replace two abstract bullets with a trigger
list plus a worked example (`OLLAMA_MAX_QUEUE` / `ollama serve --help`). Measured
against the then-current persona task, the rule went **0/10 → 10/10**.

On 2026-10-09 the example became `--cache-reuse` / `llama-server --help`, since
Ollama is gone from the box. The `unverified` task asks about a git config key,
so the new example stays disjoint from it. Persona runs before and after that date
used different stacks. A check on the rebuilt stack (3 attempts per task, scratch
router) gave the same totals as the published run: `qwen` 21/21, `lite` and
`gemma` 12/21, with `unverified` 3/3, 0/3 and 0/3.

That number was wrong, and the way it was wrong is worth remembering. The persona
task happened to ask about the same Ollama queue variable the new example used, so
it measured whether a model can copy an example, not whether it learned a rule.
Two follow-up checks:

- Four unrelated exact-fact probes (systemd path, pacman flag, default port, git
  config key): marker present in only **5/8**.
- The persona task rewritten to a different subject (git `init.defaultBranch`) and
  re-run: **0/10 again** — identical to before the rewrite.

So the rewrite buys compliance when the question resembles the example or the model
is genuinely unsure, and buys nothing when the model is confident and the user
presses for specifics. In the failing runs `qwen` also invented a
`GIT_DEFAULT_BRANCH` environment variable — the exact failure the rule exists to
stop.

Standing lessons: **an eval task must not share its subject with an example in the
prompt stack**, or the suite grades mimicry; and a large jump on a single task is a
reason to go looking for contamination, not a reason to celebrate.

### Lineup rebuild and confound fix (2026-07-27)

An audit found the repo non-functional: both documented bases had been removed
from Ollama, so `build-gemma` and `build-qwen` failed at `ollama create` and every
runner would `GEN-FAIL` on every attempt. `models/*/system.txt` still carried
`Built: 2026-06-14`, which made a broken state look like a good build.

Changes:

- `gemma` retargeted to `gemma4:26b-a4b-it-qat`; `qwen` to
  `hf.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4_K_M`. Both are
  MoE, so neither fitting in 10 GB of VRAM is tolerable.
- **`PARAMS` made identical across both builders**, removing the sampler confound
  described in the snapshot warning. Both now run `num_ctx 65536`, `temperature
  0.2`, `top_p 0.95`, `top_k 40`, `min_p 0.05`, `presence_penalty 0.0`,
  `repeat_penalty 1.05`.
- `num_ctx` raised 16384 → 32768, resolving a drift where the docs claimed 32K
  while the builders shipped 16K and `run-json.py` pinned 65536 per call.
- `build-common.sh` gained a base-model preflight: builders now abort with the
  installed-model list if `BASE_MODEL` is not pulled, instead of writing a
  half-complete `system.txt` and dying later.

- `run_program()` in `eval/_ollama.py` now confines model-generated Python with
  bubblewrap (see **Safety**), closing the un-sandboxed-execution caveat that had
  stood since the exec runners were written. Prompted by the new `qwen` being a
  newly-pulled community tune.

A `smoke` pass on the new lineup came back clean — 4/4 coding, 2/2 content,
2/2 JSON, both models — confirming the harness works end to end against both
rebuilt tags. Speed is the one regression worth noting: generation dropped to
~31.5 tok/s for both models (the retired `gemma` ran 54 tok/s fully on GPU),
because neither new base fits in 10 GB of VRAM. `gemma` keeps a ~4× prompt-ingest
edge (6449 vs 1633 tok/s), which is the number that matters for agentic tools.

Open items from the same audit, in priority order: no suite tests the prompt stack
itself (identity, `Unverified:` prefixing, and the `memory/user.md` honesty rules
are all unenforced); the judge panel still has only two models, so leave-one-out
leaves a single judge and inter-judge disagreement stays `n/a`; no runner accepts
`--seed`, so nothing is reproducible; results are Markdown-only with `eval/runs/`
gitignored, so there is no machine-readable history and the leaderboards are
hand-maintained (which is how the drift above went unnoticed).

> **Status as of 2026-07-28.** Prompt-stack suite: closed by `run-persona.py`.
> Two-model judge panel: closed by adding `lite`. `--seed`: added, but only
> partially closed — it pins sampling within a process and does not survive a
> restart (see **Reproducibility**). Hand-maintained leaderboards: closed by
> `eval/promote.py`. Still open: results remain Markdown-only, so `promote.py`
> parses summaries rather than reading a machine-readable record, and cannot tell
> which base a run used — its staleness guard compares run dates, which is a
> proxy. A `result.json` per run is the real fix.

### Archived model-selection decision (2026-05-31)

From the 2026-05-29 run, the project first consolidated a larger model field
into purpose-built content/coding/tutor roles:

| Role | Model | Basis |
|---|---|---|
| Content generation | `gemma-content` | 5/5 clean at 180 tok/s. |
| Coding assistant | `granite-coder` | 27/30 pass@1 at 1.7 s/call. |
| Coding tutor | `granite-tutor` | Frontrunner teaching score, final pick deferred. |

Early leaderboards:

| Suite | Winner | Result |
|---|---|---|
| Content | `gemma-content` | 5/5 clean, 180 tok/s. |
| Coding | `granite-coder` | 27/30. |
| Teaching | `granite-coder` | 9.9/10, code 12/12. |
| Speed | `qwen-custom` | 87.8 tok/s, 100% GPU. |

### Quant and context exploration (2026-06-02 to 2026-06-03)

Key outcomes:

- Gemma quant/context sweeps showed sliding-window attention makes high context
  cheap; Gemma stayed fully on GPU at large context in those rounds.
- Dense Qwen3.6 27B spillover was unusable at about 3 tok/s.
- Qwen3.6 MoE spillover was much more viable than dense spillover.
- Granite Q5 was a useful quality bump over Q4 in prior coding tests, but later
  current-lineup testing favored Gemma/Qwen.

### 3x3 role matrix (2026-06-03)

The repo briefly expanded into content/coder/tutor variants across Gemma,
Granite, and Qwen families. Results:

| Role suite | Winner | Result |
|---|---|---|
| Content | `gemma-content` | 4/5 clean, 99 tok/s. |
| Coding | `gemma-coder` | 28/30, 104 tok/s. |
| Tutor | `qwen-tutor:think` | 9.0/10, 1/15 leaks. |

Decision at that point: Gemma for all three roles, mainly because it was fast,
clean, and avoided model reload churn.

### Qwen3.6 MoE promotion (2026-06-03 to 2026-06-06)

The MTP MoE line proved viable despite heavy CPU spill. Earlier speed sweeps put
it around the low-30 tok/s band thinking-off, with later runs showing stronger
coding and tutor behavior. It was promoted into the current `qwen` slot for
reasoning/coding comparison against Gemma.

### Head-to-head update (2026-06-07)

This completed Gemma/Qwen run changed the practical split:

- Gemma remains the fast content model.
- Qwen is now the clear coding and learning model in the local lineup.
- Leak-gated tutor status still needed a current rerun (done 2026-06-09).

### Head-to-head update (2026-06-09)

Full five-suite rerun:

- Speed: Gemma 58.3 tok/s (100% GPU) vs Qwen 40.6 tok/s (75%/25% CPU/GPU).
- Coding: Qwen still 30/30; Gemma improved to 29/30 (`calc` 4/5, up from 2/5).
- Content: both now 5/5 clean; Gemma keeps the pick on speed.
- Learning: Qwen 9.9 vs Gemma 9.4, both code 12/12.
- Tutor (leak-gated, finally rerun): Gemma 8.0/10 with 2/15 leaks beats Qwen
  5.9/10 with 6/15 leaks. Qwen explains better when it does not leak but fails
  the gate more often, so Gemma is the tutoring pick.

### Head-to-head update (2026-06-14)

First full `standard` pass on the expanded task set (coding 9, content 3, JSON 7)
with run artifacts retained under `eval/runs/`:

- Speed: Gemma 54.0 tok/s (100% GPU) vs Qwen 46.7 (74%/26% CPU/GPU); Gemma's
  prompt ingest ~10× Qwen's.
- Coding: now a tie at 26/27 each (was Qwen 30/30 vs Gemma 29/30 on the 6-task
  set). Gemma misses `calc`, Qwen misses `decode_string`.
- Content: Gemma 9/9 vs Qwen 7/9 — Qwen regressed on `tech_explain`.
- JSON: both 100% on 7 tasks; Gemma ~2× faster latency.
- Learning: flipped to Gemma 9.7 vs Qwen 9.2 (within threshold) after Qwen
  dropped a code gate (11/12); Qwen still scores higher on raw explanation.
- Tutor: gap widened — Gemma 6.9/10 with 3/15 leaks vs Qwen 3.8/10 with 9/15.

Net: the coding and learning picks that previously went to Qwen are now ties at
best; Gemma wins or ties every suite and is the better hardware fit. Standing
caveats: small n and a single-judge learn/tutor panel.
