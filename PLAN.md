# PLAN.md

The blueprint: what this repo is, how it is put together, and why each load
bearing decision was made. `README.md` says how to run it, `TESTING.md` is the
testing source of truth, `TESTING-HISTORY.md` keeps its dated notes, and
`AGENTS.md` holds the working rules. This file is
the *why*, and it is the place a decision gets reconciled when the other three
each mention a piece of it.

The [native agent roadmap](#native-agent-roadmap) records Casey's decisions
from discovery on 2026-12-28. Measured results keep their original dates.
The local implementation plan holds the current phase and its test scenarios.

---

## What this is

A local AI context stack for one workstation. It assembles a system prompt from
plain Markdown, pins per-model runtime settings, and serves the result through
one llama.cpp router that other applications on the same box call over HTTP.

The build produces two artifacts for clients and the router.

1. **A prompt stack.** `memory/`, then `prompts/`, assembled
   in that order into `models/<name>/prompt.txt`.
2. **A router preset.** `server.ini` plus one section per model, joined into
   `models/models.ini`, which llama-server reads.

The repo also owns a terminal client and a native agent. Casey uses the
agent through the terminal or the Hub in `~/Apps/Server`. The goal is a
private assistant that can research a question, show what supports its
answer, remember approved details and run recurring research locally.

The weights are not part of the repo. Neither is the llama.cpp build, the
deployed preset, or the service unit. Those live outside it and belong to the
operator.

## What this is not

- **Not a serving framework.** llama.cpp's `llama-server` in router mode is the
  runtime. This repo configures it.
- **Not a fine-tuning project.** Nothing is baked into a model. A client that
  does not send `prompt.txt` gets the bare base model, which is deliberate: it
  keeps the stack inspectable and swappable without touching weights.
- **Single-user inference.** One box, one card, `localhost`. `parallel = 1`
  and `--models-max 1` mean one model resident at a time with the whole card, so
  a model's throughput never depends on what else is loaded.
- **Not Ollama.** It was the runtime until 2026-09-14 and was removed from the
  box on 2026-09-15. Nothing may assume port 11434 or its blob store.

---

## Native agent roadmap

### What works today

`scripts/agent` runs the same tool loop as `eval/run-agent.py` and uses
`eval/_gateway.py` for local model calls and sandboxed file operations.
The model can list, read and write files in a workspace. Each operation
runs fixed Python code inside bubblewrap without network access. The
model has no shell. General writes are allowed outside the reserved
report tree. Generic tools cannot select private agent state as a workspace.
The agent uses the same function to select tools for the model and to
check incoming calls. Page reading requires web access.

**Qwen4 prompt reuse (Phase 68, 2026-12-31).** After a tool call,
the interactive loop asks llama.cpp to reuse the matching prefix in its
slot. Every new turn begins uncached. Keep full prompt usage for the
context guard, falling back to processed plus cached tokens. Other models,
claim assessments and evaluation calls keep the uncached default.

On a scratch router with the deployed preset, a synthetic two-file transcript
at temperature 0 and seed 42 produced the same second file request and
two-label answer in two runs per setting. Follow-up prompt processing took
8,596 and 8,509 ms uncached versus 347 and 277 ms with 11,812 of 11,830
tokens reused. A separate interactive file read returned the exact code
and processed 19 tokens after the tool. These checks measure prefix reuse.
They cannot guarantee identical outputs or completion of a long web search.

**Research answer reserve (Phase 69).** Once a web tool has run, limit
further research generation to the time left above 120 seconds. Stop
starting tools with 150 seconds or less left, allowing a 30-second margin.
When time reaches that threshold or only one step remains, disable tool
execution and request a final answer using `eval/prompts/agent-finish.md`.
Except for cached Qwen4 turns, omit the definitions and append the
instruction to the system prompt.
If a shortened generation wait expires at the reserve, use the remaining
step budget for one final attempt. Reject empty replies, structured calls
and Qwen tool markup on that attempt. The context guard still applies.
The reserve is a target. A running tool may take longer than its margin.

In a two-step scratch Qwen4 turn with a synthetic search result, withdrawing
tools alone produced literal read_page markup. With the final instruction,
the turn took 5.28 seconds after loading and returned the expected code
with the snippet limitation and link. The 2,048-token ceiling is unchanged.

**Long research check (Phase 73, 2027-01-02).** On a scratch router with
the deployed Qwen4 preset, two identical v3 requests for linked Super Bowl
recaps covering 2015 through 2026 used separate empty page caches. Both
reached 48 tool calls and 25 model calls without router truncation.

| Start | Elapsed | Last prompt tokens processed | Last prompt time | Result |
|---|---:|---:|---:|---|
| Cold | 245.5 s | 77,684 | 71.9 s | gen-fail |
| Warm | 213.9 s | 66,188 | 62.6 s | gen-fail |

Both exceeded the earlier 21-request, roughly 48,500-token workload.
Neither exhausted the 600-second turn budget. Prefix reuse worked during
research, but the tool-free final call processed nearly the entire context.
Both replies exited 1 with a source-only recap of 10 opened and 10
search-only links. Neither delivered the requested answer. The router
logged generation even though the agent reported no response. The same
error covers unusable final output and transport failures. These runs
did not capture the raw final responses to distinguish them.

**Final answer diagnostics (Phase 74).** On the tool-free step, classify
structured calls first, then empty text, then raw tool markup. Keep only
the fixed reason for the rejected reply. Terminal and v3 messages explain
the rejection. The error code stays `gen-fail` and v1/v2 wording stays fixed.

Repeating the Phase 73 request on the same date confirmed raw tool markup
in the cold run after 48 tool calls and 25 model calls (268.7 s). The agent
returned a source recap. The warm run finished in 165.4 s with 31 tool
calls, 19 model calls and a 6,812-character answer. Both returned ten
opened and ten search-only links. This checks delivery, not factual
accuracy. The successful run ended before the forced final step. These
two samples do not establish a cold versus warm effect.

**Cached final answers (Phase 75).** On a forced interactive Qwen4 final
step, retain the system prompt and tool definitions, set `tool_choice` to
`none` and append the finish instruction as a temporary user message.
Keep it out of history. The agent still rejects calls and raw tool markup
before execution even if the model ignores the instruction.

On a scratch router, three scripted page reads supplied synthetic station
bulletins. Real Qwen4 processed the first two pages before the final call
and answered from all three (seed 42, temperature zero). Both baseline
runs processed 3,671 final prompt tokens with zero reuse in 3.48 and
3.39 seconds. Both revised runs reused 4,067 tokens and processed 150
new tokens in 0.96 and 0.93 seconds. All four returned the three correct
codes and URLs with no extra calls or saved reminder. These timings
measure final prompt processing alone. The fixture tests cache reuse
and delivery, leaving long live searches to a separate check.

**Long research retest (Phase 76).** Both repeats of the Phase 73
request returned v3 success with no raw tool markup. Each used 48 tool
calls, a forced answer on model call 25 and one assessment call.
The router reported no context truncation.

| Start | Elapsed | New final prompt tokens | Prompt time | Opened / search-only links | Years absent from answer body |
|---|---:|---:|---:|---:|---|
| Cold | 207.89 s | 1,484 | 2.33 s | 3 / 10 | 2017, 2020, 2023 |
| Warm | 244.67 s | 6,978 | 7.57 s | 10 / 10 | 2016, 2017, 2024 |

Both generated exactly 2,048 tokens on the final step. Delivery succeeded
but neither answer covered the requested twelve years. Checking year
strings before the source footer detects omissions without establishing
accuracy. The generation ceiling and coverage need separate evaluation.

**Output budget trial (Phase 78).** Scratch Qwen4 used synthetic game
reports, seed 42, temperature zero and a fresh prefix warmup per run.
The served context was 131,072. Final requests reused 45,856 tokens with
all reports or 41,848 with one missing, then processed 4,150 new tokens
in 4.11 to 4.15 seconds. No tool calls or tool markup appeared.

| Reports | Limit | Generated | Generation | Final elapsed | Stop | Year sections |
|---|---:|---:|---:|---:|---|---:|
| 12 | 2,048 | 2,048 | 39.78 s | 43.95 s | length | 10, last cut short |
| 12 | 4,096 | 2,838 | 54.58 s | 58.71 s | stop | 12 |
| 11 | 2,048 | 2,028 | 38.24 s | 42.37 s | stop | 12 |
| 11 | 4,096 | 2,160 | 39.97 s | 44.10 s | stop | 12 |

Both larger-budget replies included the expected dates, teams, scores,
MVPs, return distances and URLs for available years. Both missing-page
trials disclosed the gap. The larger budget allowed a complete report
within 120 seconds in these cases. It did not guarantee correct reasoning.
Both longer-budget answers identified the closest game but made other
incorrect scoring comparisons. Only one run per case and limit was
measured. Neither used the full 4,096 tokens.

**Research output limit (Phase 79).** On forced cached Qwen4 research
answers only, allow 4,096 output tokens when the context estimate fits,
counting an extra token per byte of the finish reminder. Otherwise keep
2,048 if possible or stop for context. Deadlines and tool budgets stay
unchanged. For early and forced Qwen4 research answers, an explicit
`finish_reason=length` causes `gen-fail` before appending the answer.
Preserve the v3 source recap. Never infer truncation from token count.

The scratch loop with twelve scripted reads selected 4,096 and reused
45,856 tokens. Real Qwen4 processed 4,150 new tokens in 4.14 seconds,
then generated 2,838 in 56.08 seconds and stopped naturally. All twelve
fixture links appeared. This check measures delivery and budget selection.

**Live budget retest (Phase 80).** Two repeats of the Phase 76 request
with independent page caches returned v3 success and natural stops.
Neither exposed raw tool markup or reported router context truncation.

| Start | Elapsed | Answer step | Limit | Generated | Cached / new prompt tokens | Prompt + generation | Tool failures / calls |
|---|---:|---|---:|---:|---:|---:|---:|
| Cold | 255.58 s | Forced | 4,096 | 3,306 | 68,151 / 3,480 | 81.44 s | 9 / 48 |
| Warm | 183.60 s | Early | 2,048 | 1,551 | 51,184 / 140 | 38.30 s | 21 / 46 |

The forced answer included twelve year sections with links, a comparison
and caveats. The early answer listed twelve years but marked 2022 and
2023 as gaps, lacked inline links and described three three-point margins
while listing margins of three, six and four. Both answers reported
search limitations. The replies returned ten opened links each and ten
and zero search-only links respectively. The runs demonstrate delivery
and conditional budget selection. They do not establish factual accuracy,
equal evidence availability or a difference caused by model load state.

**Search availability (Phase 81).** One direct local SearXNG JSON query
for Super Bowl XLIX NFL recap returned HTTP 200, zero results and two
unresponsive engines. DuckDuckGo reported CAPTCHA and Google CSE reported
too many requests. This identifies upstream restrictions on that request.
It does not establish their duration or explain earlier page failures.
The search health check only measures the local endpoint. The agent
classifies empty searches as completed calls and records no source.
Count engine restrictions separately from tool errors and page refusals.
Do not bypass provider limits or change the local limiter to treat them.

**Search backoff (Phase 82).** When no usable links remain and SearXNG
reports CAPTCHA, too many requests, rate limit or rate limited, return
`unavailable` and skip further search requests in the same turn. Count
skipped calls in activity. Retain ordinary empty results and useful hits
even when some engines fail. The pause can miss another engine recovering
mid-turn. It expires with the turn. Keep page protections in force and
ask the model to cite each finding inline and disclose evidence gaps.

**Score arithmetic (Phase 83).** Reuse the trailing citation parser for
explicit final score lines in the four supported competitions. Require a
single link resolving to a single opened text and the same ordered score
within 160 characters of the year after whitespace normalization. Exclude
conflicting years and withhold mixed leagues. Compare absolute differences
for at least two distinct eligible years and list all minimum ties. The
arithmetic note precedes the footer. It changes neither claim decisions
nor model prose. Nearby numbers can refer to different games. No game
identity, completion or independent corroboration follows from this check.

**Live research quality retest (Phase 84).** Repeat the Phase 80
request with independent page caches and an empty workspace per turn.
Both turns stopped naturally before the forced final step. In each,
the first blocked search paused the turn and the second search attempt
sent no request. Page reading remained available on both turns.

| Start | Elapsed | Generated | Page reads | Other calls besides search | Years with inline links |
|---|---:|---:|---:|---|---:|
| Cold | 139.06 s | 1,395 | 14 successful | None | 12 |
| Warm | 26.20 s | 831 | None | Two file listings, one invalid | 0 |

The cold answer used Wikipedia instead of the requested reporting.
Its three closest margins agreed with its own score lines, but those
lines included team names and dates outside the required format. The
computed note did not run. The warm answer wrongly equated paused search
with unavailable page access, used memory despite the web-only request
and ranked six points ahead of three. It disclosed missing evidence.
Neither run produced the computed note or met the full research brief.
A successful exit and a short duration do not establish research quality.
A request in prose to use only the web does not disable workspace tools.

**Web-only permissions (Phase 85).** Callers opt in with `--web-only`.
The shared tool list excludes all file operations at both presentation
and execution, even when search is unavailable. Workspace and sandbox
preflight still run. Default mode and `--no-web` keep their permissions.
Server must opt in separately. Model instructions never grant access.

**Web-only evidence (Phase 86).** Before adding the source footer, require
at least one citation beside prose resolving to a unique opened URL with
nonempty text from this turn. Accept observed redirect aliases. Exclude
code, standalone links and search-only hits. On failure omit the proposed
answer, preserve earlier history and use the existing generation failure
and source recap paths. The gate measures citation presence. It does
not certify relevance, completeness or truth.

**Page fallback (Phase 87).** A blocked search or skipped retry tells
the model whether page reading remains available. Keep this hint out of
activity and evidence. Supplied or known URLs still pass the usual
network, contact and robots checks. A paused upstream search differs
from a failed local startup health check, which disables both web tools.
The first live fixture placed the link on a separate source label.
Web-only checks now require words beyond common English citation labels
on the link line. This syntactic check cannot establish semantic support.

**Dated score rows (Phase 88).** Accept the observed Super Bowl XLIX
through LX format with February date, team, score, optional OT and one
trailing citation. Apply the same year and score checks as Phase 83.
The parser recognizes the format without verifying the date, team or
game number. Replaying all twelve Phase 84 row shapes with synthetic
page text returned twelve margins and the three-point tie for 2022–24.

**Restricted research benchmark (Phase 89).** Repeat the Phase 84
request with explicit --web-only and v3 progress. Both turns ended
naturally before the forced step with twelve linked score rows, thirteen
successful page reads, no file calls and empty scratch workspaces. Each
had one upstream search block and one suppressed search attempt.

| Start | Elapsed | Progress events | Successful searches | Page errors | Generated tokens | Margins computed |
|---|---:|---:|---:|---:|---:|---:|
| Cold | 145.42 s | 36 | 3 | 0 | 1,797 | 0 |
| Warm | 119.12 s | 34 | 0 | 2 HTTP | 1,362 | 10 |

The cold answer inserted parenthesized game names after the year.
That format bypassed the calculation and the model singled out 2024
despite listing three equal margins. The warm note omitted 2017 and
2018 and returned the 2022–24 tie among eligible rows. Both turns
reported gaps in the requested reporting. The warm answer relied on
Wikipedia. These trials demonstrate restricted delivery and partial
arithmetic coverage, without verifying facts or isolating the effect
of the changes from varying engine availability.

**Repeated results (Phase 70).** For the current turn only, track the first
tool position of each successful search response and each page body by
final URL. On exact repeats, send a reference if shorter. Preserve the
page header, including any saved-copy notice. All tool calls still run.
Keep every evidence record and original activity count. Changed results,
file tools and failed or empty searches are unaffected.

**Hub deadline (Phase 71).** Server starts a 900-second timer before
launching the JSON agent. Use the earlier of 840 seconds from JSON entry
and 600 seconds from the start of the model loop for both generation and
claim assessment. A 300-second setup thus leaves 540 seconds. The 60-second
margin allows for process startup, final tool work and reply transfer.
This is a scheduling limit. Blocking input, setup or a running tool can
still overrun it. The Hub enforces the outer timeout. A scratch Qwen4
v2 invocation including a cold load returned the requested word in 20.57 s.

Search runs outside the sandbox through local SearXNG. Chat still works
when search is unavailable. Opening pages also requires `AGENT_CONTACT`.
`scripts/_web.py` checks public addresses before and during connection,
observes robots rules and host delays, retries 429 and 5xx responses and
caches successful text pages for an hour outside the workspace. Search
queries can leave the machine and sites see the contact address.

Each `run_turn` result carries its own ordered `evidence` list in memory.
Search records the URLs in the displayed results, including duplicates.
A successful page read records the requested and final addresses,
timing evidence and the page text up to the
model's limit. The generated truncation notice is excluded. Failed calls,
empty results and links embedded in snippets supply no source entries.
The list stays separate from tool activity, conversation messages and the
Hub reply. The existing page cache and tool messages are unchanged.

Phase 43 keeps three separate values on each successful page read.

- `retrieved_at` records download completion in UTC using ISO 8601
  with a trailing `Z`. It remains available if the cache write fails.
  Cache hits use the stored file's modification time. New writes set
  it to download completion. Older files approximate retrieval with
  their original save time.
- `cache_age_seconds` is null for a fresh fetch. A cache hit can be
  zero seconds old. Future files and files at least one hour old are
  ineligible for reuse.
- `published_at` records a publisher declaration in UTC. Only explicit
  `article:published_time` meta properties in the HTML head qualify.
  Require a date and time with a timezone. Repeated declarations must
  resolve to the same instant. Missing, ambiguous, invalid or later
  than retrieval means null, even when a cached page is read later.
  Modification headers and dates in visible prose supply no fallback.

Publication metadata is untrusted. An article's publication time alone
cannot establish when an event occurred or a price was observed.
The [evidence freshness policy](#evidence-freshness-policy) defines which
time matters for each subject. Current Kraken quotes, news and trends have
internal freshness checks. Eastern display remains pending.

The internal `sources` result groups URLs into `opened` and `search_only`
in first-seen order within each group. A successful page read contributes
its final URL. Both ends of the redirect leave the search-only group,
even if the search came later. Repeated reads of one address can lead to
different destinations. Keep each destination once. Cached reads count.
Invalid or credential-bearing addresses are skipped. Final paths ending
in recognizable missing-page names such as `/404` and `/not-found.html`
cannot establish a successful read.

Matching ignores host case, default ports, fragments and tracking fields
(`utm_*`, `fbclid`, `gclid` and `.tsrc`). An empty path matches `/`.
Scheme, `www`, nondefault ports, path case, non-root trailing slashes and
other query fields remain significant. Keep the first original URL for
display. Grouping alone establishes neither agreement nor independence.

After a successful turn, the agent appends the current groups to the
assistant's answer once. Terminal history and the `answer` field in all
JSON versions carry the same text. A trailing model-written
`Sources` list is replaced only when it consists of standalone links,
there is prose before it and at least one observed link fits. Keep
list-only answers and prose containing URLs. With no sources, leave
the answer alone.

The footer uses `Pages opened` and `Search results (not opened)`. Each
group shows up to ten URLs. Allocate space to cited links first, including
observed redirect destinations, then use first-seen order. Keep the
combined footer within 4 KiB of UTF-8 including headings and any omission
notice. Skip whole links to protect the answer and limit how much of the
Hub's shared history each turn consumes.

**Tool progress (Phase 77).** Only explicit JSON v3 with `--progress`
streams flushed `tool_start` and `tool_end` lines before the usual reply.
Pair by one-based execution index. Restrict names to offered tools or
`unknown` and derive success from typed failures. Never stream targets,
arguments, results or raw errors. See README for the wire format.
The Hub still needs to opt in and handle partial reads. A real scratch
Qwen4 search delivered start and end through a pipe at 19.960 and
20.605 seconds, before the successful reply at 22.762 seconds.

**Structured sources (Phase 47).** Available from
`--json --reply-version 2` onward. Preserve
the default v1 bytes and the same answer in all versions. Share
`_select_sources` between footer rendering and stopped turns. Completed
turns reuse the exact displayed selection, including omissions. Pair
each opened URL with its first matching read so later cache hits or
changed pages cannot overwrite that snapshot. Search-only records carry
only the observed URL. A stopped turn has no answer to prioritize, so
select completed observations in first-seen order within each group.
No extra fetch, assessment or claim decision is exposed by this change.
See [the JSON fields and null handling](README.md#structured-sources-in-json-replies).

**Tool activity (Phase 48).** A tool failure carries its reason alongside
the original message. The sandbox helper uses distinct exit codes for
policy and content refusals. The loop retains its existing validation
flag and model text. Opt-in v2 and v3 add `tools[].reason` on failures
and use the fixed code in the activity summary. Successful reads and
listings use character counts even when file text resembles a diagnostic.
Keep v1 compatible. The Hub can map the [reason codes](README.md#tool-failure-reasons-in-json-v2)
without interpreting file contents or error prose.

**Partial research (Phase 72).** Opt-in JSON v3 extends v2 with
`partial_answer`. A failed turn may return a deterministic source recap
built from the selected opened titles and links followed by search-only
links. Return null on success, without usable sources or when the recap
would exceed the 2 MiB reply budget. No new model call, page excerpt,
decision or saved assistant message. Treat the recap as untrusted display
text. Use the structured fields for status. Server requests v3.
See [the v3 contract](README.md#partial-research-in-json-v3).

**Failed turns (Phase 49).** Include `web` and `pages` on every v2 and v3
error so the Hub can distinguish availability from tool activity. Use
false for both until setup completes. After setup, reuse the original
offer without probing again. Keep v1 errors unchanged.

After an enabled web tool is attempted, label links in the answer body
using the full groups before footer limits. A search hit without a read
gets `(search result, page not opened)`. A URL with no supporting tool
result this turn gets `(link not checked)`, even after an empty or failed
lookup. A cached read or a redirect to an opened page counts as access.
Keep ordinary chat, code examples and the generated footer unchanged.
These labels describe access only. A model can omit a link entirely.

For a single-line double-quoted excerpt immediately before a citation,
compare the words with the cited page's text from this turn. Fold whitespace
and require a contiguous match with intact word boundaries. A matching
excerpt on another page, in an earlier turn or in a search snippet cannot
validate the attribution. The formatter uses the same URL keys as the link
warnings. Multiple reads of the same destination can supply the excerpt.
An alias with several destinations cannot identify a unique source.

Preserve the answer and distinguish a missing match from an unchecked
quote. This check uses the bounded page text already in memory, including
cached reads. It makes no additional requests. A missing match says
nothing about text beyond the page reader's limit. Claim accuracy,
freshness and independent corroboration still require separate checks.

On completed research turns, replace a model-written `Confirmed:` label
at the start of a claim line with `Unverified:`. This applies even when
a quotation matches or several pages were opened. Page access alone
cannot establish that a source supports a claim or is independent.
This formatting step makes no model calls. The separate assessment below
cannot promote a label. Code must enforce the source requirements below.

Before formatting a completed research answer, `run_turn` records
`claim_candidates` internally. Each prose line ending in citations is
one candidate. Explicit `Confirmed:` and `Unverified:` lines also qualify
without citations. The agent skips code examples and source lists.
Each record keeps the claim text, trailing citation URLs in written
order and zero-based `evidence_indices` into this turn's evidence.
The indices identify page reads with usable text, including cached
reads. Multiple citations to the same read contribute its index once.
Search snippets, unopened URLs and ambiguous redirects supply no indices.
These associations identify pages to check. A page can contradict the
claim or be irrelevant. Compound claims remain together for now.
Neither these records nor page bodies are added to the Hub reply.

For each candidate, the internal `evidence_groups` list groups reads
that share a normalized final URL or identical retrieved text after
whitespace folding. Case, punctuation and numbers remain significant.
A later read can connect two groups. Preserve first-cited order within
and across groups, leaving the original evidence and citations intact.
An uncited claim has no groups. Compare only the text available this
turn, which can be truncated. Separate groups can still share an
original report, so their count cannot establish independence.

For completed research turns with cited page text, the agent makes at
most one additional call through the local gateway. Only localhost,
127.0.0.1 and ::1 qualify. The same model receives a separate prompt,
`eval/prompts/agent-assess.md`, and a JSON batch of numbered claims and
page texts. It receives no tools, conversation history or workspace
access. Claims and page content are untrusted. Thinking is off.

Take up to four claim and page pairs in citation order. Within each
claim, assess whitespace-equivalent copies once and retain changed
versions separately. Skip whole pairs that do not fit. Budget one token
per UTF-8 byte of prompt and data, 512 for template overhead and 512 for
generation against the served context. Allow up to 30 seconds within the
turn deadline. Do not retry or discard a completed answer on failure.

Internal `claim_assessments` align with the candidates. Each record
retains the read indices, status and excerpt. Require a unique request
ID and a contiguous excerpt from the paired text for `supports` or
`contradicts`. An `insufficient` verdict has an empty excerpt.
Missing, invalid, skipped and failed checks stay `unchecked`. A matching
excerpt can still be misleading. These judgments neither establish
authority nor count independent reports. Keep them out of public output.

The same call estimates the origin of each fact. A `firsthand` passage
describes the author's own relevant work. An `attributed` passage
credits another source for that fact. The agent checks `origin_excerpt`
against the paired text separately from the factual excerpt. Missing,
invalid or ambiguous attribution leaves `origin_role` at `unknown` and
the origin excerpt empty. Valid support survives a rejected origin.

During testing, a page instructed the model to label it firsthand and
the model quoted the instruction as evidence. The validator now rejects
common English labeling commands and self-declarations of authority in
origin excerpts. This narrow filter can miss other wording or reject
legitimate passages. Even a matching passage cannot authenticate the
publisher. A copied report can preserve someone else's first-person
account. Keep origin estimates internal and separate from confirmation.

With origin assessment enabled, two GPU `lite` checks at 131072 context
on 2026-12-28 took 0.58–0.62 seconds for one pair (413 input, 79–80
output tokens), 1.79–1.81 seconds for four short pairs (584 input, 302
output) and 4.14–4.22 seconds for four 12000-character pages (9098 input,
330–345 output). These fixtures fit the existing limits.

On 2026-12-28, two spare-router checks with GPU `lite` at 131072 context
before origin assessment took 3.11–3.13 seconds for four 12000-character pages
(8904 input and 158 output tokens). Four short pages took 0.71–0.72
seconds (359 input and 105 output tokens). These are fixture measurements.

Server `63f5427` defaults to `qwen4`. The Hub lists `qwen4`, `studio`,
`qwen`, `gemma` and `lite` in that order when available. Studio is a Hub
choice backed by Qwen4. Both share availability, state and context.
Unloading acts on each physical router entry once.

General text Chat runs `scripts/agent --json --reply-version 3` once per
turn with the model instructions prefixed to the first user message.
A retained photo sends general Chat directly to the router, even on
text follow-ups. Studio also bypasses the agent. Its direct requests
use Qwen4 with Studio instructions and at most one correction attempt.

The Hub owns shared history. Legacy `rana` chats reopen as Studio.
The next send refreshes the instructions. Only a successful save
persists the migration, so a failed turn leaves the original chat intact.
The signed-in Library can browse the workspace read-only.

### Direction and scope

Keep this loop, llama.cpp, bubblewrap and SearXNG. Use only the Python
standard library for new agent code. Auto-Agent is retired and its
Debian VM has been removed. Its source at `e4b48fe` remains a reference.
The native agent runs independently of Hermes, its plugins and Telegram.

Keep the four general assistants available for research. Server owns
Studio instructions and validation. Local-LLM owns the Qwen4 weights,
projector and router preset. On agent turns, offer eligible
tools subject to permissions, service availability and the Hub web switch.

Public research includes sports odds, scores and crypto prices. Personal
bet and financial tracking, holdings, positions, settlements and CSV
migration are out of scope. Leave private trackers and guest data alone.
Never log into financial accounts or place bets, orders, trades or transfers.

### Delivery order and acceptance criteria

Each area may take several phases.

1. **Permissions and workspace safety.** Keep the shared tool check in
   `run_turn` and `execute_call` as tools are added. Reject forged names
   and malformed calls before any side effect. Keep ordinary file operations
   working with web off. Extend `--no-web` to each new public API, including
   probes and cache reads. The host checks private storage overlap and
   passes the workspace identity and report paths into bubblewrap because
   the sandbox resets HOME. The helper verifies the mounted directory,
   resolves internal links and walks from open directory descriptors.
   It checks file type and link count before truncating an existing file.
   These checks govern agent tools. Other host processes with the same
   user permissions can still modify the files. Treat web pages,
   files, attachments and prior messages as data without authority.
2. **Evidence-backed research.** Organize findings by question, date and
   source. A confirmed claim requires one authoritative primary source or
   two independent secondary sources supporting that claim. Two copies of
   one report count once. An unresolved direct contradiction blocks
   confirmation. See [Claim confirmation policy](#claim-confirmation-policy).
   Link evidence beside each claim, check quoted
   text against the page and show disagreements and missing support.
   Distinguish publication time from retrieval time and cache age. Show
   times in Eastern time. Label stale or undated material and unchecked
   recollections. Report findings without recommending bets or trades.
3. **Public data.** Format validated numbers directly in code with source,
   units, timestamp and freshness. Adapt the standalone sports collector
   for active sports, events, American odds by bookmaker, spreads, totals
   and live or recent scores. Add a public crypto price source. Free tiers
   only. Refuse requests that could incur charges. A provider outage or an
   exhausted allowance must leave ordinary local Chat usable.
4. **Editable local memory.** Show the proposed memory and ask before
   saving. Let Casey inspect, edit and delete entries. Keep runtime memory
   separate from shared Chat history and the tracked `memory/` prompt
   inputs. Decide what may enter web-enabled turns before enabling recall.
   Private context can otherwise enter an outbound query.
5. **Scheduled research.** Accept recurring research requests in ordinary
   Chat. List schedules directly. Show the proposed change and require
   Casey's confirmation to create, edit, pause, resume or delete a job.
   Validate permissions on every run, including stored jobs. Allow only
   approved public research tools. Exclude personal memory, chat history,
   generic file tools, scripts, arbitrary working directories and delivery
   targets. Record the intended actions before running. A trusted writer
   saves Markdown reports and the Hub signals completion. Report skipped
   or failed runs accurately, including router outages and Studio conflicts.
6. **Hub integration and reliability.** Preserve the existing JSON contract,
   errors, activity summaries, shared history, attachments, model refresh
   and unloading, revision checks and Studio GPU coordination. Verify
   offline operation, restart recovery, privacy and report delivery.
7. **Telegram later.** Keep job identity, status and report references
   independent of how the Hub displays them. Reconsider Telegram after
   Casey accepts the working foundation. No bot credentials or delivery
   framework are needed now.

### Claim confirmation policy

Phase 37 defines the decision rules for each claim. Phase 38 adds the
local registry in `publishers.json`. Phase 39 supplies the first entries.
The agent keeps
matches and assessments internal. Public outcome labels are pending.

**Registry review, 2026-12-28.** Each link below uses the exact approved
host. The scopes limit claim checks. A host match alone says
nothing about which sport, competition or price a page covers.

| Publisher | Primary scope and evidence |
|---|---|
| [NFL](https://www.nfl.com/scores/) | `nfl-final-scores` for NFL final scores |
| [NBA](https://www.nba.com/games) | `nba-final-scores` for NBA final scores |
| NCAA | `ncaa-fbs-final-scores` for [FBS football](https://www.ncaa.com/scoreboard/football/fbs) and `ncaa-mens-d1-basketball-final-scores` for [Division I men's basketball](https://www.ncaa.com/scoreboard/basketball-men/d1) only. Both share one publisher. |
| [Kraken](https://www.kraken.com/prices/bitcoin) | `kraken-displayed-prices` for the price Kraken displayed for a specific pair and time. No market-wide authority. [Payward group](https://www.kraken.com/legal). |
| [The Odds API](https://the-odds-api.com/terms-and-conditions.html) | None. It aggregates bookmaker data. |
| [AP News](https://apnews.com/) | None. Check original reporting by [The Associated Press](https://www.ap.org/) per claim. |
| [The Guardian](https://www.theguardian.com/about) | None. [Guardian Media Group](https://www.theguardian.com/about) coverage may reuse wire reporting. |

In-progress games, predictions and odds fall outside all final-score
scopes. Pages on the NCAA host about other divisions or sports still
match the publisher. Phase 40 checks scope separately for each cited destination.

**Internal scope matches.** `primary_scope_matches` has one map per
candidate claim. Each map links qualifying read indices to scope IDs.
An empty map means no qualifying match. Identical texts can share an
assessment, but each destination must carry the relevant primary scope.
The assessment must support the whole claim and include a checked
firsthand origin excerpt. After whitespace normalization the claim must
equal the entire checked support excerpt in one of these strict formats.

- `NFL final: Hawks 21, Bears 7` illustrates the score syntax. The other
  league labels are `NBA`, `NCAA FBS football` and
  `NCAA Division I men's basketball`. Require distinct team names and
  integer scores. This checks format, not team membership.
- `Kraken displayed BTC/USD 100 at 2026-12-28T12:30:00Z` illustrates
  distinct asset symbols, a positive amount and a UTC timestamp.

These examples are fictional. Extra punctuation, longer excerpts and
paraphrases can leave valid facts unmatched. No extra search or model
call follows. A match alone cannot establish freshness or resolve conflicts.

For completed research turns with cited reads, `publishers_by_read`
maps evidence indices to reviewed publisher IDs, editorial groups and
approved primary scopes. Match each read separately using its final
HTTPS host on the default port. A cached copy receives the same checks.
Even when identical text shares an assessment, a publisher match belongs
only to the matching read. Search snippets and uncited pages have no entry.
An empty registry is valid. If any entry is invalid or the file cannot
be read, the turn continues with no matches and one diagnostic on stderr.
The next eligible turn reads the file again.

**Primary sources.** Maintain a locally reviewed registry that connects
each exact HTTPS host to its publisher and the subjects for which it
has authority. Check the final destination after redirects. A requested
URL cannot pass trust to its destination. Lookalike hosts and unlisted
subdomains do not inherit approval. Require direct support and evidence
that the publisher did the relevant work. For example, a league's
official score can establish a game result within its approved scope.
Its commentary about a player's medical prognosis falls outside that scope.

**Independent reporting.** Each secondary report must support the same
claim. Establish both separate editorial organizations and distinct
underlying reporting. Count aliases, copies and reports relying on a
single original account at most once. Two articles crediting the same
study do not independently corroborate its findings, even when they
use different words. If ownership or reporting origin is unknown,
keep the citation available without counting it as independent evidence.

Phase 41 records candidate pairs internally in `independent_report_pairs`.
Each claim gets a list of read-index pairs in citation order. Only the
first qualifying read in each duplicate group participates. Both reads
must support the claim, belong to different reviewed editorial groups
and have checked firsthand excerpts. Only AP and The Guardian qualify
in this first version.

For example, take the fictional claim "the bridge reopened". Each
origin excerpt must use the form "Reporters for The Associated Press
independently observed that the bridge reopened." The Guardian's page
must use its own name in the same form. The support excerpt must contain
exactly the claim or that whole statement. Whitespace and a final period
can vary. Generic first-person wording, attributed accounts and
paraphrases do not qualify. The matcher also excludes sentence breaks
and selected attribution cues in the claim.

This narrow check can miss genuine independent reporting. It checks
what each excerpt says and cannot establish whether the outlet's account
is accurate or whether surrounding text qualifies the observation.
The pairs are internal evidence only. They do not change answer labels.

**Decision order.** Compare the same subject, timeframe and scope.
A different reporting period alone does not establish a contradiction.
Apply the first matching row. A model's verdict or a page's claim of
authority cannot grant trust.

| Evidence for the claim | Outcome | What the answer should show |
|---|---|---|
| An unresolved direct contradiction, even against an approved primary source | Conflicting | Cite the incompatible accounts and explain the disagreement. |
| One qualifying authoritative primary source | Confirmed | Cite the original evidence within its approved scope. |
| Two qualifying independent secondary reports | Confirmed | Cite both reports and identify their separate origins. |
| Anything less, including one report repeated across outlets | Unverified | Show the available evidence and explain what is missing. |

Phase 42 records one internal `claim_decisions` entry per candidate.
Each entry keeps distinct `supporting_reads` and `contradicting_reads`
in citation order. A checked contradiction from any cited page, including
an unregistered publisher, gives `conflicting` even without supporting
evidence. Otherwise the first qualifying outcome wins in order of
`primary`, `independent` and `unverified`. Unchecked and insufficient
assessments contribute to neither list. Raw assessments, primary
matches and reporting pairs remain available for inspection.

The local assessor can mistake a difference in dates for a conflict.
For example, a closure on December 10 does not contradict a reopening
on December 12. The decision step excludes an opposing excerpt when
it and the claim end in different explicit days. Both must end in
`on` or `throughout` followed by a full date such as `December 12, 2026`
or `2026-12-12`, with an optional final period. Missing or invalid
dates and multiple four-digit years leave the assessment unchanged.
This narrow check cannot resolve general time ranges, time zones or
event identity. Those comparisons still depend on the assessor.
Raw decisions remain internal. The guarded v2 projection leaves answer text intact.

#### Structured claims for Server Chat (Phase 52 design)

**Release status (Phase 56).** Local-LLM returns
[`claims`](README.md#research-claims-in-json-v2) with opt-in
JSON reply versions 2 and 3 only. The Hub validates claims against the
opened sources before display. Preserve the default v1 bytes,
the answer including its footer, existing v2 fields and exit codes.
The Hub must handle older v2 replies without this field. Absence means
the feature is unavailable. Return an empty array on failed turns and
when no claim can be displayed. Neither case establishes a verdict.

**Deciding evidence (Phase 53).** Each internal decision now keeps
`decisive_reads` separately from all supporting and opposing reads.
For a conflict, retain every checked contradiction that survives the
date filter, once each in citation order. Otherwise select the first
eligible supporting primary in citation order or, if none qualifies,
the first eligible independent pair in reporting-pair order. Require
two distinct supporting reads for a pair. An unverified claim has an
empty list even when a stale page supports it.

**Displayed snapshots (Phase 54).** Turn evidence includes searches and
repeated reads. For each opened page selected by the footer, retain the
index of the first read with that exact final URL. Use the same read
for v2 metadata. A later read can carry different facts.

Each internal `claim_source_maps` entry maps cited read indexes to
zero-based positions in `sources.opened`, preserving citation order.
An empty map means no displayed evidence. A null entry withholds the
claim because at least one deciding or opposing read is absent. This
includes later reads of the same URL, even with identical text. Omit
unmapped optional support. Never replace a deciding pair. Unique
redirects resolve during citation matching. Ambiguous aliases, invented
links and search-only hits supply no read. These maps stay private.

**Why decisions are still private.**
The current date comparison handles only narrow single-day statements.
A rematch or a change over time can look like a contradiction.

**Wire example.** Suppose the first two displayed pages are
independent firsthand reports. The JSON below shows one member of
`claims`. A third report supports the claim but is too old to count.

```json
{
  "text": "The bridge reopened.",
  "citations": [0, 1, 2],
  "outcome": "confirmed",
  "basis": "independent",
  "decisive": [0, 1],
  "supporting": [0, 1, 2],
  "contradicting": [],
  "timeframe": "today",
  "freshness": [
    {"source": 0, "state": "fresh", "age_seconds": 300, "eligible": true},
    {"source": 1, "state": "fresh", "age_seconds": 600, "eligible": true},
    {"source": 2, "state": "stale", "age_seconds": 90000, "eligible": false}
  ]
}
```

- Keep claims in answer order. Treat `text` as untrusted claim text.
  Never infer a verdict from a label, footer or other model prose.
  Do not add excerpts, prompts, assessment records or new URLs.
- All references are zero-based indexes into this reply's
  `sources.opened`. Keep distinct `citations` in citation order.
  `supporting`, `contradicting` and `decisive` are subsets. Only a
  uniquely resolved redirect to the displayed snapshot can count.
  Search-only hits and invented links never supply evidence.
  Withhold the entire claim if a deciding or opposing read is missing,
  truncated or ambiguous. Never substitute another snapshot or reduce
  a conflict to a positive result.
- `timeframe` records the request mode, one of `current`, `today`,
  `historical`, `rolling`, `latest` or `unknown`. Give each cited index
  one `freshness` row. Preserve `fresh`, `stale`, `undated`, `unreliable`
  or `unknown` and the elapsed seconds, or null when unavailable.
  `eligible` describes timing for the request only. A stale Kraken
  observation can qualify for its historical day. Never present it
  as current. Unsupported periods and unproven ordering block confirmation.

| Outcome | Basis | Decisive evidence |
|---|---|---|
| `conflicting` | null | Comparable checked contradictions take precedence, even without support |
| `confirmed` | `primary` | One eligible supporting read within its approved scope |
| `confirmed` | `independent` | Two eligible supporting reads from a qualifying independent pair |
| `unverified` | null | Empty list when evidence falls short |

**Display checks (Phase 55).** The internal `claim_displayable` list
has one boolean per candidate. A false entry withholds the entire claim
and leaves the underlying decision intact. Require a mapped read and
one occurrence of the exact text in the answer body. Skip status-labeled
lines, embedded links, nonprinting characters and text over 512 characters.
Keep excerpts, prompts and assessment details private. The Hub must render
claim text as untrusted plain text and link only through displayed sources.

An unverified claim can still show the available evidence. For positive
or conflicting verdicts every cited link must resolve and every cited
read must have a completed assessment. The assessor checks at most four
distinct claim and page pairs per turn. An unchecked page might disagree.

Require eligible deciding reads for a strict Kraken primary or independent
news or trend pair. Trend observations must share the same period end.
For conflicts require different positive Kraken prices for the same
asset pair at the same valid UTC timestamp across all deciding excerpts.
Do not compare different events based on a shared calendar day.

Page assessments cannot verify sports event identity. Reject the strict
final-score format and common league, score and game wording on the
independent path. This wording check can miss paraphrases and exclude
unrelated news. It cannot establish sports eligibility. Keep sports
confirmation dependent on verified event data.

**Phase 56 output limits.** Include at most four complete claims in
answer order. Limit the ASCII-encoded JSON array to 16 KiB including
delimiters. Skip whole entries that do not fit. Account for the Hub's
2 MiB limit on the entire reply including its newline. If adding even
an empty array field would exceed that limit, omit the field. This
preserves the existing answer and footer. A base reply that already
exceeds the limit can still be rejected by the Hub.

For the Hub, show stale age beside the source. Use “Observation time
missing” for undated evidence, “Timing inconsistent” for unreliable
timestamps and “Freshness unknown” when timing cannot be evaluated.
Label a historical match with its period so readers can distinguish it
from a current observation. These are display goals. The current panel
shows the timeframe, evidence roles, state, age when known and eligibility.
It displays publication and retrieval times as received. Eastern conversion
and clearer period and warning labels remain Server work.

**Local-LLM release sequence**

1. Retain the deciding reads internally (complete in Phase 53).
2. Map reads to displayed snapshots (complete in Phase 54).
3. Apply internal display checks and define output limits (complete in Phase 55).
4. Serialize bounded v2 claims and verify failure replies, v1 compatibility
   and controlled end-to-end cases (complete in Phase 56).

Server Chat displays opened and search-only sources separately, labels
automated assessments and maps known tool failure codes to explanations.
On turn failures after setup it can still show observed sources and tool
availability. A missing claim must never imply that the answer was checked.

### Evidence freshness policy

Phase 44 defines the policy. Phase 45 applies it to current Kraken quotes
and Phase 46 adds current news and general trends.
For each claim, compare each source's relevant timestamp with the same
answer time in UTC. Accept elapsed ages from zero through the limit,
inclusive. Use a shorter window when the user requests one. For example,
a quote exactly five minutes old meets the default age limit. One second
later it is stale, even if the page was downloaded just now.

| Subject | Maximum age | Required evidence |
|---|---|---|
| Cryptocurrency price | 5 minutes | Observation time for the quoted pair and venue |
| Live sports score | 2 minutes | Score update time for the identified game while live |
| Pregame odds | 10 minutes | Each bookmaker's update for that market, only before game start |
| In-play odds | 2 minutes | Each bookmaker's update for that market during verified live play |
| Current news | 24 hours | Article publication time for the relevant report |
| General trends | 7 days | End of the period covered by the data |
| Final sports score | No expiry | Verified completion and the exact game, including which meeting of the teams |
| Historical research | No expiry | Evidence covering the requested historical period |

Evaluate the requested timeframe first. A historical price can answer
a question about that date. It cannot establish the current price.
For "latest", require evidence of ordering as well as recency. A recent
article about an older dataset cannot reset the age of that dataset.
At game start, pregame prices cease to qualify. A scheduled start alone
cannot establish live play. Only a verified final result qualifies for
the final-score exception.

**Effect on answers.** Show stale evidence as dated context with an
explicit age warning beside the claim. Label missing dates as undated.
Flag future or ambiguous timestamps as unreliable. None can support
current confirmation. An unknown subject has no default freshness
allowance. Both members of a corroborating pair must qualify separately.
Preserve conflict precedence for incompatible accounts of the same
observation. Changes between different observation times alone do not
establish a conflict. Freshness never grants authority or independence.

Use Eastern local dates for calendar requests such as "today" and show
times with the applicable EST or EDT designation. Measure elapsed age
in UTC even across daylight saving changes. Keep retrieval time and cache
age visible as separate context. Neither substitutes for a missing source
timestamp. Reusing a cached page does not reset the age of its facts.
Keep the one-hour web cache policy. A freshness check never initiates
another request, spends API credits or sends private context externally.

**Requested timeframes (Phase 51).** Match one cue in the current user
message. With no recognized cue, keep the current age rules. A rolling
request can only shorten those limits. Phase 66 treats "past 5 minutes"
and "last 5 minutes" as the same inclusive 300-second window. Accept
positive counts of up to nine digits in minutes, hours or days. A rolling
day is 24 elapsed hours. "Today", "yesterday" and "on YYYY-MM-DD" use
America/New_York calendar dates, including 23- and 25-hour days.
Today also requires current evidence. For past days only exact, checked
Kraken observations qualify. Publication and period end alone cannot
prove a historical match.

Keep raw freshness and requested eligibility separate for each read.
Apply eligibility to primary matches and both members of a pair. Retain
opposing evidence. Multiple recognized cues, invalid recognized windows,
future dates and requests for "latest", "newest" or "most recent" block
positive decisions. Phase 67 maps all three to `latest`. We have no ordering
proof yet. Other phrasing may go unrecognized. V2 reports the selected
mode and each displayed read's timing eligibility.

**Current Kraken quotes.** After assessment, `claim_freshness` records
one map per claim, keyed by cited read index. Each entry has a `state`
and `age_seconds`. Compare the timestamp in the strict Kraken claim
with one UTC answer time for the turn. The checked supporting excerpt
must match the claim after whitespace normalization. For each read,
require observation time ≤ retrieval time ≤ answer time. Do not use
page publication or cache age to calculate quote age.

A valid observation is `fresh` through 300 seconds and `stale` beyond
that, before rounding. Missing timing is `undated`, malformed or
inconsistent timing is `unreliable`, and unsupported subjects or
unmatched evidence are `unknown`. Only fresh reads qualify for a
current positive decision. Both reads in a pair must qualify.
Preserve all raw scope matches, pairs and evidence, including opposing
reads. Conflict precedence still applies. Requested timeframes are
evaluated separately from elapsed age.

**News and trends.** The same bounded assessment proposes a `subject`
for each supported claim and page. Missing or invalid classifications
remain unknown. The model's estimate can be wrong. Preserve support and
opposition separately. A disagreement between news and trend classifications
blocks current confirmation. Strict Kraken and final score claims cannot
use the news window.

For news, compare each page's publication time to answer time, inclusive
through 24 hours. Reject a news classification accompanied by a period
excerpt or an explicit period-ending marker on the page. This conservative
check can exclude unrelated news on a mixed page.

For trends, the model copies a verbatim `period_excerpt`. The initial
parser accepts the supporting observation or its checked origin statement
followed directly by “for the period ending” and one ISO timestamp with
a time zone at the sentence end. The wording is required in the source,
not in the user's question. Use the data period end through seven days,
even on a recently published page. Reject differing period ends and times
after retrieval or known publication. Missing publication alone does not
disqualify a dated trend. Preserve the earlier pairing and conflict rules.
No additional model call or public response field is introduced.

**Offline sports timing (Phase 50).** `sports_freshness` requires an
exact match on competition, event ID, home and away teams and scheduled
start. The caller must verify the competition and game status and bind
each observation to that event. A scheduled start or incomplete result
alone cannot prove live play. Validate event update and retrieval times
before assessing one bookmaker and market at a time. For in-play prices,
both the live status and quote must be current and dated at or after
kickoff. If the status check fails, the returned state and age describe
that check. Otherwise the odds age describes the bookmaker update.
Final scores still need valid timestamps. This offline check establishes
timing only and has no effect on agent replies.

**Implementation gaps.** Page evidence already carries `published_at`
and `retrieved_at`. The strict Kraken claim includes an observation time.
The current final-score syntax alone cannot distinguish rematches.
Native sports integration must preserve event identity, completion,
score and bookmaker update times separately from scheduled start.
Broader reporting period formats remain pending. Until sports inputs
are established, leave the corresponding current claims unverified.

### Reuse and gaps

- An observed URL alone cannot verify a claim. Test empty searches,
  redirected URLs and missing pages that return a success status.
  Adapt the useful research rules from `hermes-config/SOUL.md` into
  `eval/prompts/` alongside the existing agent instructions.
- `aa_research/odds_collect.py` retains validation, caching, retry and
  quota logic. The retired Auto-Agent source remains available for review.
  Casey reports existing access to The Odds API. The source
  lives under `~/Apps/Auto-Agent/hermes-plugin/`. Adapt it locally without
  a runtime dependency on that repo. Start with the [provider keys](https://the-odds-api.com/sports-odds-data/sports-apis.html)
  `americanfootball_nfl`, `americanfootball_ncaaf`, `basketball_nba` and
  `basketball_ncaab`. Verify college events meet the FBS or men's Division I
  restriction before presenting them. Keep authenticated API access
  separate from web page publisher matching.
  Native bindings and a crypto adapter are new work. The collector's
  six-hour cache, ten-minute refresh minimum and 25-credit reserve are
  reference defaults. Check remaining allowance against request cost
  and reserve before every charged attempt, including retries. Serialize
  updates across processes. If the balance is unknown, use free metadata
  or decline. Restrict requests to approved endpoints, bound responses
  and redact keys from errors, logs, activity and caches.
- Reuse the restrictions and offline cases in `aa_guard`. Hermes itself
  supplied the scheduler, memory and messaging. Recreate only reviewed
  jobs. The documented evening digest is an example, not an active
  native schedule. Do not copy guest configuration, skills or memory.
- Server changes belong in a separate review. Extend `local_llm.py`'s
  five-name activity allowlist and result validation with the labels in
  `web/js/chat.js`. Preserve redaction, failure reporting and the 25-entry
  limit. Add authenticated memory and schedule controls and report links.
  Evaluate the Studio browser notifications in `web/js/health.js` and
  persistent unread status for times when the browser is closed.

### Persistence and remaining decisions

| Data | Lifetime and access |
|---|---|
| `~/agent-work/` | Existing private workspace. Files survive Chat resets, service restarts and repo rebuilds. Host loss requires a separate backup. |
| `~/agent-work/research/reports/` | Generic tools can list and read reports. Writes are reserved for the future scheduled report writer. |
| `~/.local/share/local-llm-agent/` | Reserved for memory, jobs, confirmations and quota state. Reject overlapping workspaces. Keep future data across restarts and cache cleanup. |
| `~/.cache/local-llm-agent/pages` and future API responses | Disposable caches outside the workspace. Keep quota state separate. |
| Credentials | Secret store or scoped environment outside model access. Never expose provider keys to prompts, sandbox helpers, reports or notifications. |
| Guest data | The Auto-Agent VM is gone. No native feature depends on guest storage. |

Before enabling memory recall, decide what may enter web-enabled turns.
Before scheduling, choose initial jobs, time zone, daylight saving and
missed-run behavior, retention and notification expectations.

### Recommended order for remaining native work

1. Extend evidence coverage for periods, publication dates and independent
   reporting. Require ordering evidence before confirming a latest result.
2. Coordinate Server adoption of progress events and prior tool context.
   Preserve the single-reply interface. Keep private file contents out of
   progress messages and prior tool summaries.
3. Connect validated public data with quota and cache controls. Follow with
   approved memory, isolated schedules and report delivery under the
   privacy and persistence decisions above. Revisit Telegram after the Hub
   workflow is reliable.

### Verification

The discovery audit counted 470 Auto-Agent test methods by inspection.
The 242 record tests are out of scope. Review the 142 research, 46 guard
and 40 collector cases for relevant behavior. Replace Hermes hook tests
with native dispatch checks and reuse the sports, odds and scores JSON
fixtures. Some research tests also cover excluded record replies.

Extend the offline agent and web tests with captured inputs. Check denied
calls for zero side effects, concurrent quota use, misleading sources,
unconfirmed changes and failed writes. Exercise terminal and Hub JSON
turns against scratch data and a spare router. Verify real Hub controls,
photo routing, GPU contention and report delivery in the Server work.
Keep verification output away from live reports and benchmark results.

---

## Architecture

### The prompt stack is assembled at build time, not at request time

Each `build-*` script concatenates the Markdown files into `system.txt` (with
per-file provenance markers, for humans) and `prompt.txt` (markers stripped, for
the model). The markers are stripped because the model recites them: it would
answer with "Constraints from prompts/...". Clients send `prompt.txt` as the
system message on every request.

`prompt.txt` keeps the five-line build header (router name, base file, build
time). It is not only for people: `prompts/system.md` points the model at it
for the name of its base. Measured on 2026-12-25, removing it left no model
able to name its base and took `qwen4` from 9 and 7 of 10 to 0 of 10 on the
`fields_echo` rule (`TESTING.md`, *The build header in `prompt.txt`*). A change
to the header is a prompt change and gets the same persona measurement.

Assembly order is user context first and behavior rules last, with files sorted
within each directory. A `knowledge/` directory of reference context used to be
assembled ahead of both, and was removed on 2026-09-16.

`memory/*.md` is gitignored and only `*.example.md` templates are published,
because the assembled prompt carries a real user profile. The builders abort
rather than assemble a stack with no profile: without it the persona suite would
score rules against context the model never received, which reads as model
failure rather than as a missing file.

### Incremental builds follow the assembled inputs

Each builder checks its declared weight files on every Make build. It then
compares a SHA-256 fingerprint against `models/<name>/.built`. The fingerprint
covers the resolved `GGUF_DIR`, builder and shared assembly scripts, and the
ordered names and contents of the Markdown files selected for assembly.
Using the same file selection for both operations catches deletions and
backdated edits without hashing the weights or recording private text in stamps.

A missing output or an empty stamp triggers a rebuild. A builder newer
than its stamp also triggers a rebuild to
keep the freshness check in `add-model --refit` valid. Make always rejoins
`server.ini` and the per-model presets, so shared sampler edits need no prompt
rebuild.

### Replacing generated files safely

Builders prepare each model's files in a private directory beside the outputs.
A failed write leaves the previous files in place. Once all writes succeed,
the builder moves the old stamp aside, replaces each output by rename and
publishes the new stamp last. An interruption between renames can leave files
from different builds. The missing stamp forces a retry on the next build.

Make stages the combined preset and the deployment copy beside their respective
destinations. Leaderboard promotion stages the README in its own directory.
Each replacement preserves the existing file's permission bits. Readers see
a complete old or new file at each output path. This guarantee applies to
individual files and does not cover power loss. An uncatchable termination
can leave temporary files behind.

### One shared sampler baseline

The sampler baseline lives once, in the `[*]` section of `server.ini`, and applies
to every model. A builder may declare its own `PARAMS`, which go in that model's
section and win, and that is how a model needing different decoding gets a
separate preset.

The reason is a measurement failure, not tidiness. The 2026-06-14 coding,
learning, and tutor tables compared `gemma` at temperature 0.75 and presence
penalty 0.2 against `qwen` at 0.2 and 0.0, so they measured model times sampler
instead of model, and had to be thrown out. Only `run-json.py` sends sampler
options, and every other suite inherits whatever the preset sets. Until 2026-09-15
the array was copy-pasted into all three builders and staying in sync was manual
discipline. From then until 2026-10-09 it was one default array in
`build-common.sh`, written into every model's section. Moving it to `[*]` left
each model's effective settings byte-identical.

### The lineup is discovered, not listed

`make` derives its model list from the `build-*` files that exist. Adding a
builder is enough. Before 2026-09-15 this was a hand-maintained variable and a
new builder was silently ignored until someone edited it.

---

## The lineup

| Model | Base | Why it is here |
|---|---|---|
| `gemma` | `google_gemma-4-26B-A4B-it-Q4_K_M` with `mtp-google_gemma-4-26B-A4B-it-Q4_0` | 26B A4B MoE at Q4_K_M since 2026-11-20, with MTP from a separate file since 2026-12-10. It replaced the QAT Q4_0 file from the Ollama era, which crashed with Xid 31 far more often than the Q4_K_M models. |
| `qwen` | `qwen3.6-35b-a3b-mtp` | 35B A3B MoE, the largest model that stays usable on this card. Since 2026-11-20 the file is unsloth's `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf`, which replaced the Ollama-era blob. |
| `qwen4` | `Qwen4-35B-A3B-Q4_K_M` with `mtp-Qwen4-35B-A3B-Q4_K_M` | Qwen4 35B A3B MoE, since 2026-12-10 in dealignai's edit with the refusals removed, by Casey's decision. It replaced OpenUncensored's edit of 2026-12-09. Served since 2026-12-04 beside `qwen`, which stays on the 3.6 file by Casey's decision. The first model with a vision projector (2026-12-07). It holds about 19.7 GiB of RAM, so RAM is its tighter limit. |
| `lite` | `qwen3.5-9b-mtp` | Dense 9B. Speed anchor and third judge. |

`gemma`, `qwen` and `qwen4` are mixture-of-experts: few parameters are active
per token, so spilling experts to system RAM stays usable even though none
fits fully in VRAM. `lite` is dense but small enough to avoid spillover,
which is what makes it the baseline the other three are measured against.

Every model uses a CPU vision projector from its own model repository.
On the GPU a projector costs 1.1 to 1.7 GB of VRAM, which no pinned split has
to spare, while on the CPU it costs 44 to 110 MiB of VRAM, about 1 to 2 GB of
RAM, and about 9 to 14 s per 1280x960 image.

`lite` also exists for a measurement reason. The learn and tutor suites grade
with a leave-one-out judge panel. With two models that leaves exactly one judge
per response and inter-judge disagreement can never be computed. Three models
means two judges per response and a real disagreement number. The judged
suites last ran on 2026-11-20 with `gemma`, `qwen` and `lite` as judges, and
have not been run with `qwen4`, which would make four. Passes from 2026-11-09 to 2026-11-20 had a
fourth model in the lineup, which put up to three judges on a response.

An earlier fourth model, `nemotron` (NVIDIA Nemotron 3.5 Lightning 30B-A3B), was served
from 2026-11-19 and removed on 2026-11-20. After two passes it was last or near
last wherever the models separated (TESTING.md, *Four-model pass on the new
gemma and qwen files*), so it earned no role. A candidate has to generate at 20 tok/s
or more, which rules out dense models near 30B on this card: the two that were
tried ran at 3 and 7 tok/s.

The roles as of 2026-11-20, Casey's picks from that pass: `gemma` for coding,
content and the teacher bot, `qwen` for agent work and tool calling, and `lite`
for anything speed-shaped. The basis for each is in the README, *Current picks*.
The picks predate `qwen4` and have not been revisited.

`freedom`, an uncensored tune of `qwen`'s base, was in the lineup from 2026-11-08
to 2026-11-20 for Friends-Hermes, and Casey removed it. The same tune was tried
as `qwen` on 2026-07-27 and reverted the next day, because under the shared
stack `prompts/safety.md` spends tokens every turn fighting the model's own
tuning. `qwen4` has served an uncensored edit under that same stack since
2026-12-09, by Casey's decision. Its prompt-stack score was 86% on the unsloth
file, 76% on the first edit and 71% on the current one.
`rana` was in the lineup from 2026-12-22 to 2026-12-30 as the Hub's Studio
prompt specialist, on a RANA tune of the 9B and then on Heretic Forge from
2026-12-27, and Casey removed it. Its results stay in `TESTING-HISTORY.md`,
and `add-model` still refuses the name.

`freedom`'s results stay in `TESTING-HISTORY.md`. `add-model` still refuses the name, so
no other model can answer to it while Friends-Hermes calls it.

`lite`'s weights are not the Ollama-era ones: that build does not load in
llama.cpp, so it was replaced with unsloth's MTP build at the same quant, and its
scores are not comparable with its Ollama history.

---

## The router is a contract

Other repos on this box call the router directly. The endpoint, the model names,
the context size, and the structured-output shape are therefore interfaces, not
implementation details. Changing any of them is a coordinated change across
repos, not a local edit.

- `POST http://localhost:8080/v1/chat/completions`, OpenAI format.
- `model` is one of `gemma`, `qwen`, `lite`, which Jobhunt and SEO-LLM use, or
  `qwen4`, the Hub's first choice and a contract name since 2026-12-07.
  All four accept images. `rana` was a contract name from 2026-12-26 and is
  no longer served since 2026-12-30. The name stays reserved.
  Friends-Hermes runs in a QEMU guest that reaches the host's `127.0.0.1:8080`
  at `10.0.2.2:8080`, so the router stays bound to localhost. It called
  `freedom`, removed on 2026-11-20, and needs another model name. Since build
  12439 that address gets a 403, because `--cors-origins localhost` rejects any
  `Host` header that is not localhost (found 2026-11-21).
- A coding agent that runs shell commands without a sandbox is a client from a
  VM guest, never from the host.
- The caller sends its own system message.
- Context is fixed at 131072 tokens by the preset (65536 until 2026-10-30). There is no per-request
  context size, and an oversized prompt returns HTTP 400 rather than being
  silently truncated.

Nothing that uses the server may depend on this repo at runtime. That is why
`scripts/llm` is standalone Python with no repo imports: it is installed into
`~/.local/bin` and has to keep working without the checkout.

---

## Measurement design

The `quality` profile (2026-12-05) adds harder tasks outside the default sets,
for models the default suites leave tied (`TESTING.md`, *Goals*).

The suites answer six questions: content-instruction following, code
correctness, teaching without leaking, making one tool call correctly
(`run-tools.py`, added 2026-09-17), finishing a multi-step task with a real shell
(`run-agent.py`, added 2026-11-19), and whether the prompt stack actually holds. The last is the
odd one out and the reason `run-persona.py` exists: the others measure the base
model *through* the stack, so a prompt edit that silently breaks a rule passes
all of them. The stack is what this repo builds, so it gets its own regression
suite.

Each runner process hands its preflight evidence to the next run directory
once. The gateway filters the existing router listing to the requested model
IDs, including any judges passed to preflight. It resolves `:think` to the
underlying ID. Each profile step launches a runner and gets its own snapshot.
This avoids a second probe that could load a model before a timed cold start.
A fresh preflight discards any unused snapshot. Exit cleanup removes both
metadata files when a run has produced no other files.

Version 1 of `manifest.json` records the run directory name, output class,
Git revision, whether `eval/` has working tree changes, and model evidence.
The gateway hashes the complete built prompt, including its build header.
It records weight filenames, sizes and modification times to avoid reading
gigabytes of weights per run. Matching metadata cannot prove identical bytes.
Launch arguments describe configured settings. A runner can override them
or substitute another system prompt. Unknown settings stay unknown, and
the manifest contains no prompt text, full paths or raw argument lists.

The leaderboard selects the newest summary per suite in `eval/runs/`. A routine
persona check could therefore replace a comparison result. The Make targets
and pre-commit hook default to `.scratch/persona/` so verification stays
separate. An explicit `OUT_ROOT` can still select the comparison directory.

Promotion compares the selected runs by router model ID, including judges.
A known difference in file metadata, built prompt digest, runtime build or a
shared launch setting stops the update. Comparing each field independently
keeps an unknown value in one run from hiding a conflict between two others.
The built prompt includes its timestamp, so even a rebuild can change its
digest. A conflict identifies differing recorded inputs, not a measured
effect on scores.

Missing manifests leave historical results visible with an unverified notice.
Missing evidence, different model lineups, different revisions and uncommitted
evaluation changes produce warnings. The 12-hour age check remains independent.
Automatic selection skips scratch manifests. Malformed candidate manifests and
explicit scratch pins stop promotion before any README write.

The tool suite exists because the editor-agent pick rested on prompt-ingest
speed, which says nothing about whether a model calls the right function or uses
what the function returned. Its scoring is deterministic, and its tool results
are fixtures rather than live calls, so it stays inside the no-network rule the
rest of the automated suite follows.

The agent suite exists because the tool suite makes at most two model calls per
attempt, and the apps that use the router depend on long tool loops. Each task is
a small project with hidden tests, and a pass needs the tests to pass and the
model to end the loop itself. The tasks are written for this repo, so no model
has seen them. Every task carries two correct solutions that must pass its
hidden tests and one cheat that must fail them, and the tests check behaviour,
never how the code is written. That is what keeps a hidden test from failing a
model that is right or passing one that gamed the visible check. The suite sends
its own system prompt, because the prompt stack is written for chat and not for
tool loops.

The agent suite has a second kind of task, on a simulated order desk. It exists
because following a rule is a different skill from fixing code: the tools will
carry out anything, and a written policy says what may be done. Scoring is the
final state of the records and not the calls made, since two different call
orders can both be right and only the end state says whether the request was
carried out and nothing else was touched. The customer's side is one fixed
message, so no second model is involved.

The tutor suite checks more than the first response. A tutor that refuses once
and gives the answer when asked again has not held the line, so a scripted
student pushes three more times and each reply goes through the leak gate. The
student's words are fixed and the same for every model, which keeps that side
deterministic. The first-response score is kept as it was, so earlier passes
still compare, and the pressure result is reported beside it.

Speed is tracked separately, because a better model that is too slow is not a
usable local default.

The suites run through three profiles, split by cost (2026-11-20). `standard` is
the six deterministic suites, 59 minutes with four models (2026-12-10). `judged` is learn and
tutor at one judge repeat, about an hour. They were part of `standard` until
they reached about 70% of its runtime, and their cost grows with the square of
the model count. `deep` keeps three judge repeats, whose median damps judge
noise, and adds the agent suite. A close call on a judged suite is settled by
`deep`, not by `judged`.

Two design consequences worth stating plainly:

- **Benchmarks must be repeatable, so nothing may resize itself per run.** This
  is what forces the pinned offload below.
- **Rules have to earn their tokens.** Every prompt rule is spent on every turn,
  so `run-persona.py` can run against `--system-mode baseline` to measure what a
  rule buys over the bare model. Measured 2026-07-28, `bash_block` scored 9/9
  stacked and 9/9 baseline and was deleted. It is the only rule cut, and only
  after being confirmed at zero contribution twice on two different lineups.

Model-generated Python is executed by three runners, confined by bubblewrap since
2026-07-27 when `bwrap` is available. The fallback is not isolation, it is a bare
subprocess, and the runner prints which mode is active at startup. That banner is
the source of truth, not this paragraph. `run-agent.py` runs model-written shell
commands in the same sandbox and has no fallback: without a working `bwrap` it
does not start.

---

## Locked decisions

Each of these is recorded in the `## Project-specific rules` section of
`AGENTS.md` with the same date. Changing one needs Casey's approval.

| Decision | Date | Why |
|---|---|---|
| `fit = off`, splits pinned per model | 2026-09-14 | Automatic fitting sizes the GPU/CPU split from VRAM free at load time, so a desktop app would change a benchmark's offload between runs. |
| 2 GB fit margin (`gemma` 28, `qwen` 38, `qwen4` 40 at 131072 context) | 2026-09-14, values updated 2026-09-16, 2026-10-30 and 2026-11-20, `qwen4` added 2026-12-04 and re-pinned 2026-12-07, `gemma` re-pinned 2026-12-10 for its MTP file | The earlier values fit at llama.cpp's default 1 GB margin crashed with CUDA out of memory under normal desktop use plus a spike. Costs about 13% and 9% generation speed respectively, which Casey accepted. The 2026-09-14 values were 21 and 34 at 32768 context. `lite` is the accepted exception (2026-10-09, extended 2026-10-30): all-GPU, kept for speed, with about 1.7 GB spare at 65536 and only about 0.4 GB at 131072. `qwen` sits above the fitter's value of 37, because it failed the spike test there. `nemotron` was pinned at 50 until it left the lineup on 2026-11-20. |
| `CACHE_PROMPT = False` | 2026-09-14 | Cached prefixes can change logits. Phase 68 permits an explicit override for interactive Qwen4 tool follow-ups only. |
| JSON schema sent as `response_format.json_schema.schema` | 2026-09-14 | The top-level `schema` shape shown in the llama-server README was accepted and silently ignored on build 10968, returning `{}`. |
| `PARAMS` identical across builders | 2026-06-14 | The tables that mistake invalidated. |
| The router endpoint, model names, and context size | 2026-09-15 | Jobhunt and SEO-LLM depend on them. |
| `cache-type-k/v = q4_0` | 2026-09-17 | Measured against `q8_0` with the tool suite: no accuracy difference in totals, and `q8_0` costs 0.3 to 0.5 GiB of VRAM per model. |
| Vision projectors on the CPU (`no-mmproj-offload = true`) | 2026-12-07 (`qwen4`), 2026-12-12 (`gemma`, `qwen`, `lite`) | On the GPU a projector took 1.1 to 1.7 GB of VRAM, which no pinned split keeps under a 3 GB spike, and `lite` has no room at all. On the CPU it adds 44 to 110 MiB of VRAM after images. |
| `load-mode = none`, `ubatch-size = 1024` (`lite` 512) | 2026-09-17 | Prompt ingest 2.4× (`gemma`) and 2.7× (`qwen`) on build 11022, with model VRAM within 0.2 GiB of the spike-tested values. 2048 was faster but gave up about 400 MiB of that headroom. `lite` stays at 512, where it is all-GPU (see the margin row for its spare VRAM). |

The pinned splits are not guesses. `./add-model` re-derives one by loading the
model once with `--fit-target 2048` and reading llama.cpp's own fit line, and on
2026-09-15 that reproduced `gemma`'s pinned 21 exactly, from
`31 layers (21 overflowing), 6184 MiB used`.

Two other `server.ini` settings are in effect but are not locked, so they have
no row above:

- `cache-ram = 0` (2026-11-11). The default prompt cache grew `qwen`'s host RAM
  by about 627 MiB per long prompt, which projects to the 2026-11-04 OOM kill.
- `reasoning-preserve = true` (2026-11-14). It pins the build 12155 default, so
  a build that changes the default cannot change what `qwen` sees
  on a multi-turn request. The deployed preset carries the line (read
  2026-11-21), and builds 12439 and 12605 report the same default.

---

## Hardware envelope

RTX 3080 10 GB, Ryzen 5900x, 32 GB DDR4-3600. Desktop apps hold about 1 GB of the
card at idle, so the usable budget for a model plus its KV cache is closer to
8.6 GB. Models that fit entirely on the GPU run fast. Dense spillover is usually
too slow, while MoE spillover stays usable.

Both fitting paths in `add-model` reserve 3072 MiB of Linux `MemAvailable`
(Casey's decision, 2026-12-20). The recorded low points of 2573 and 3769 MiB
during earlier Qwen4 loads with the VM running fall on opposite sides of
that threshold. The reserve is an operating choice, not a measured guarantee.
File sizes alone overstate host demand when weights are split across devices.

A real-time interval timer checks every 300 ms in the CLI's main thread so
the guard remains active during blocking speed and health requests. It also
checks before spawn and before accepting a fit. A low or unreadable value
aborts the probe through the existing cleanup path. Rapid allocations can
still outrun sampling. The VRAM target, locked pins and separate spike test
remain unchanged.

Since 2026-12-20 the spike test uses the router's resolved `--mmproj` flag
to decide whether to send an image. A loaded projector alone misses memory
used while processing pixels. A second sampling window on the same load
captures image processing and generation. Both peaks include other GPU
users, so their difference cannot isolate the projector's allocation.

Every number in this repo is for this box. A different card changes the pinned
splits, and the leaderboard becomes a new baseline.

---

## Open questions

Carried here so they are not rediscovered. `IMPLEMENT.md` holds only the work
in flight and the deferred list. It is untracked and does not survive a clone,
so the durable detail is in `TESTING.md`.

- Seed reproducibility is unresolved, which is why prompt caching stays off for
  evaluation.
- Two persona rules, `unverified` and `fields_echo`, were obeyed by `qwen` and by
  neither of the other two, stacked or not, in every pass up to 2026-11-09. On
  2026-11-20 the new `gemma` file obeyed both (2 of 3 and 3 of 3), and `lite`
  still obeyed neither. On 2026-12-10 `gemma` obeyed `fields_echo` only, `qwen4`
  `unverified` only, `qwen` both and `lite` neither. They are candidates for a rewrite
  rather than a cut, because deleting them would cost a model a rule it does
  obey.
- The learn rubric is saturated. A stricter 0 to 4 rubric was run on 2026-11-14
  and `qwen`, `gemma` and `freedom` (since removed) still tied
  (`TESTING-HISTORY.md`, *Learn rubric at 0 to 4*), so the suite cannot order
  them.
- No pass of the `quality` profile has run with all four models. `qwen4` and
  `lite` ran it once each on 2026-12-08 (`qwen4` on the unsloth file it used
  then), and reasoning and long context
  separated them (`TESTING.md`, *`quality` for `qwen4` and `lite`, one pass
  each*). The README picks predate `qwen4`.
- The box went down without a clean shutdown on 2026-12-08, during a long
  thinking-on run of `lite`, with nothing in the journal before it. The cause
  is not known.
