"""
Shared plumbing for the eval runners (run-content.py = content, run-code.py = coding).
Stdlib-only; talks to the local llama-server router started by `make serve`.
No task scoring lives here — each runner owns its own scorer and summary. This
file is the transport plus the
helpers the runners share, including the uncertainty-reporting helpers (Wilson
confidence interval, small-sample caveats, close-result notes, per-task spread)
that keep small runs from being over-read. Those helpers are scoring-agnostic:
they format counts/rates a runner already computed, they don't decide pass/fail.
"""

from __future__ import annotations

import argparse
import atexit
import base64
import hashlib
import http.client
import json
import math
import os
import re
import resource
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import _workstation

LLM_URL = os.environ.get("LLM_URL", "http://localhost:8080").rstrip("/")
CHAT_URL = f"{LLM_URL}/v1/chat/completions"
MODELS_URL = f"{LLM_URL}/models"
REPO_ROOT = Path(__file__).resolve().parent.parent
# Built by `make build`: models/<name>/prompt.txt is the assembled prompt stack.
MODELS_DIR = REPO_ROOT / "models"
# Prompt caching reuses KV from the previous request, and the server docs warn the
# logits are then not bit-identical to an uncached run. Reproducibility is already
# the weak spot here (see TESTING.md, Reproducibility), so every call re-processes
# its whole prompt. Costs the ~3k-token system prompt on each call; flip this to
# trade determinism for speed.
CACHE_PROMPT = False
# Ollama option names the runners use, mapped to llama-server request fields.
OPTION_FIELDS = {
    "num_predict": "max_tokens",
    "seed": "seed",
    "temperature": "temperature",
    "top_p": "top_p",
    "top_k": "top_k",
    "min_p": "min_p",
    "repeat_penalty": "repeat_penalty",
    "presence_penalty": "presence_penalty",
}
# A ```lang fenced block (group 1 = body). Greedy-safe, handles missing lang.
FENCE_RE = re.compile(r"```[ \t]*([a-zA-Z0-9_+-]*)[ \t]*\n(.*?)```", re.DOTALL)
THOUGHT_RE = re.compile(r"<thought>.*?</thought>", re.DOTALL | re.IGNORECASE)


def resolve_model(spec: str) -> tuple[str, bool]:
    """Map a leaderboard spec to (model_name, think).

    A trailing `:think` selects thinking mode while keeping the real router
    model name intact, so a model and its `:think` variant can be ranked as
    separate entries. Thinking is a runtime flag, not a Modelfile setting. The
    current bases (gemma4, qwen3.6) both support it; runners default it off for
    deterministic, faster scoring, so tag a spec `:think` only when you want the
    thinking variant ranked separately.
    """
    if spec.endswith(":think"):
        return spec[: -len(":think")], True
    return spec, False


def get_effective_think(mode: str, model_default: bool) -> bool:
    """Determine if thinking should be enabled based on CLI flag and model default."""
    if mode == "on":
        return True
    if mode == "off":
        return False
    return model_default


def _map_options(options: dict | None) -> dict:
    """Translate the runners' Ollama-style option names into request fields.

    Raises ValueError rather than dropping what it cannot send. `num_ctx` is the
    important case: llama.cpp fixes context size when the model loads (it lives
    in the preset), so a silently ignored per-call `num_ctx` would let a long
    prompt truncate while the caller believes it asked for room.
    """
    fields = {}
    for key, value in (options or {}).items():
        if key == "num_ctx":
            raise ValueError(
                "num_ctx cannot be set per request on llama-server; context size "
                "is fixed at load time by ctx-size in the model's preset")
        if key not in OPTION_FIELDS:
            raise ValueError(f"unsupported generate option {key!r}; "
                             f"known: {', '.join(sorted(OPTION_FIELDS))}")
        fields[OPTION_FIELDS[key]] = value
    return fields


def _normalize_meta(body: dict) -> dict:
    """Express llama-server `timings` in the Ollama meta keys the runners read.

    Counts are tokens and durations nanoseconds, as Ollama reported them, so
    tok_per_s() and every runner's `meta.get("eval_count")` work unchanged. A
    response without `timings` yields zeros. `load_duration` is left out rather
    than invented: the chat response does not report it. The full body stays
    available under `raw`.
    """
    t = body.get("timings") or {}
    return {
        "eval_count": t.get("predicted_n", 0),
        "eval_duration": t.get("predicted_ms", 0) * 1e6,
        "prompt_eval_count": t.get("prompt_n", 0),
        "prompt_eval_duration": t.get("prompt_ms", 0) * 1e6,
        "raw": body,
    }


def _parse_tool_calls(message: dict) -> list[dict]:
    """Normalize `message.tool_calls` into {id, name, arguments, ...} dicts.

    llama-server returns `arguments` as a JSON *string*, so it is decoded here
    once rather than in every caller. A model that emits malformed JSON is a
    result the tool suite has to score, not a crash: the raw text is kept and
    `arguments_ok` is False, with `arguments` left as an empty dict so callers
    can index it either way.
    """
    calls = []
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        raw = fn.get("arguments")
        if isinstance(raw, dict):          # already decoded
            args, ok = raw, True
        else:
            try:
                args, ok = json.loads(raw or "{}"), True
            except (TypeError, ValueError):
                args, ok = {}, False
        calls.append({"id": call.get("id"), "name": fn.get("name"),
                      "arguments": args, "arguments_ok": ok,
                      "arguments_raw": raw})
    return calls


IMAGE_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


def _image_part(image: bytes | Path) -> dict:
    """One OpenAI `image_url` content part carrying the image as a data URI."""
    data = image if isinstance(image, bytes) else Path(image).read_bytes()
    for magic, mime in IMAGE_TYPES:
        if data.startswith(magic):
            return {"type": "image_url", "image_url": {
                "url": f"data:{mime};base64," + base64.b64encode(data).decode("ascii")}}
    raise ValueError("image is neither PNG nor JPEG")


def _with_images(messages: list[dict], images: list[bytes | Path]) -> list[dict]:
    """Copy of `messages` with `images` added after the text of the last user message."""
    parts = [_image_part(i) for i in images]
    for at in range(len(messages) - 1, -1, -1):
        if messages[at].get("role") == "user":
            break
    else:
        raise ValueError("images= given but there is no user message to carry them")
    out = list(messages)
    out[at] = {**messages[at],
               "content": [{"type": "text", "text": messages[at]["content"]}, *parts]}
    return out


def chat(model: str, messages: list[dict], timeout: int, think: bool = False,
         options: dict | None = None, fmt: dict | str | None = None,
         tools: list[dict] | None = None,
         system: str | None = None,
         images: list[bytes | Path] | None = None) -> tuple[str, list[dict], dict]:
    """Message-list call. Returns (response_text, tool_calls, meta).

    `generate()` is the single-turn wrapper around this, so both share one
    request builder. `messages` is sent after the prompt stack, which is read
    from models/<model>/prompt.txt unless `system` is given or the caller's
    first message is already a system message (the tool suite's multi-turn
    tasks replay their own transcript). `tools` takes the OpenAI shape and is
    omitted entirely when None, so untooled calls keep their previous body
    byte for byte. See _parse_tool_calls() for the returned call shape.

    `images` (PNG or JPEG, as bytes or a path) go on the last user message as
    `image_url` parts. The served model needs a vision projector: a text-only
    model answers HTTP 500. Without images the body is unchanged.
    """
    fields = _map_options(options)
    if images:
        messages = _with_images(messages, images)
    if messages and messages[0].get("role") == "system":
        if system is not None:
            raise ValueError("system= given but messages already start with a system message")
        full = list(messages)
    else:
        if system is None:
            system = (MODELS_DIR / model / "prompt.txt").read_text(encoding="utf-8")
        full = [{"role": "system", "content": system}, *messages]
    body_obj = {
        "model": model,
        "messages": full,
        "stream": False,
        "cache_prompt": CACHE_PROMPT,
        "chat_template_kwargs": {"enable_thinking": think},
        **fields,
    }
    if tools:
        body_obj["tools"] = tools
    if isinstance(fmt, dict):
        # Nested OpenAI shape. The top-level `"schema"` shape in the server README
        # was accepted but ignored on build 10968 (decode came back "{}").
        body_obj["response_format"] = {
            "type": "json_schema", "json_schema": {"name": "output", "schema": fmt}}
    elif fmt == "json":
        body_obj["response_format"] = {"type": "json_object"}
    payload = json.dumps(body_obj).encode("utf-8")
    req = urllib.request.Request(
        CHAT_URL, data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (ConnectionError, http.client.HTTPException) as e:
        # A server that dies mid-request raises RemoteDisconnected or a reset, not
        # URLError, and several runners catch only (URLError, TimeoutError): the
        # run crashed instead of counting a connection failure toward
        # check_alive(). TimeoutError and HTTPError are neither class, so a slow
        # model and a rejected request keep their own classification.
        raise urllib.error.URLError(e) from e
    choices = body.get("choices") or [{}]
    message = choices[0].get("message") or {}
    return message.get("content") or "", _parse_tool_calls(message), _normalize_meta(body)


def generate(model: str, prompt: str, timeout: int, think: bool = False,
             options: dict | None = None, fmt: dict | str | None = None,
             system: str | None = None,
             images: list[bytes | Path] | None = None) -> tuple[str, dict]:
    """Single non-streaming call. Returns (response_text, meta).

    `model` is the router model name (resolve a `:think` spec first). `think`
    sets the chat template's `enable_thinking`; thoughts come back separately
    from the answer, so the returned text is the answer only. `options` takes
    Ollama-style names (e.g. `{"num_predict": 256}` to cap output length), see
    _map_options(). `fmt` requests structured output: `"json"` for free JSON, or
    a JSON schema object for schema-constrained decode (mirrors how jobhunt's
    gateway constrains output) — used by run-json.py. `system` replaces the
    built prompt stack for this call (persona baseline mode); otherwise the
    stack is read from models/<model>/prompt.txt, and a missing file raises
    instead of silently sending no stack. `images` are sent with the prompt,
    see chat().

    Tool calls are not reachable from here: a runner that needs them calls
    chat(), which this delegates to.
    """
    text, _calls, meta = chat(
        model, [{"role": "user", "content": prompt}], timeout,
        think=think, options=options, fmt=fmt, system=system, images=images)
    return text, meta


# --- server liveness ----------------------------------------------------------
# Every runner catches per-call errors and records the attempt as a failure, which
# is right for a model that times out on one prompt and wrong for a server that is
# simply down: the run completes, exits 0, and writes a summary reporting that
# every model scored 0. That happened on 2026-07-28 when `systemctl restart ollama`
# landed mid-run and three suites produced authoritative-looking zeros. A summary
# that cannot tell "the model failed" from "nothing was listening" is worse than no
# summary, so the runners now preflight the server and abort once it is clearly
# gone rather than grinding out a fiction.

# Consecutive connection-level failures before a runner gives up. Above 1 so a
# single dropped socket or a model reload stall doesn't kill a long run.
DEAD_SERVER_STREAK = 5


def server_up(timeout: int = 5) -> bool:
    """True if the llama-server router answers. Used for preflight and abort checks."""
    try:
        with urllib.request.urlopen(MODELS_URL, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


# Each runner process preflights one lineup before creating its run directory.
# Keep only the filtered evidence, never the full router response.
_pending_models: dict[str, dict] = {}


def _model_identity(name: str, entry: dict, build: str | None) -> dict:
    """Snapshot the built prompt and the router's declared launch settings."""
    status = entry.get("status")
    args = status.get("args") if isinstance(status, dict) else None
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        args = []
    files: dict[str, dict | None] = dict.fromkeys(("model", "spec-draft-model", "mmproj"))
    launch = {}
    for i, arg in enumerate(args):
        if not arg.startswith("--"):
            continue
        key, _, value = arg[2:].partition("=")
        if key == "no-mmproj-offload":
            if value in ("", "true", "false"):
                launch[key] = value != "false"
            continue
        if not value and i + 1 < len(args):
            value = args[i + 1]
        if not value or value.startswith("--"):
            continue
        if key in files:
            path = Path(value)
            info = {"name": path.name, "size": None, "mtime_ns": None}
            if path.is_absolute():
                try:
                    stat = path.stat()
                except (OSError, ValueError):
                    pass
                else:
                    info.update(size=stat.st_size, mtime_ns=stat.st_mtime_ns)
            files[key] = info
        elif key in {"ctx-size", "n-cpu-moe", "n-gpu-layers", "temp", "top-p", "top-k",
                     "min-p", "presence-penalty", "repeat-penalty", "spec-draft-n-max",
                     "ubatch-size", "cache-ram", "parallel"}:
            if re.fullmatch(r"-?[0-9]+(?:[.][0-9]+)?", value):
                launch[key] = value
        elif key in {"cache-type-k", "cache-type-v", "fit", "spec-type", "flash-attn",
                     "load-mode"} and re.fullmatch(r"[a-z0-9_-]+", value):
            launch[key] = value
    build = entry.get("build_info") or build
    if not isinstance(build, str) or not re.fullmatch(r"b?[0-9]+(?:-[0-9a-f]+)?", build):
        build = None
    try:
        prompt = hashlib.sha256((MODELS_DIR / name / "prompt.txt").read_bytes()).hexdigest()
    except (OSError, ValueError):
        prompt = None
    return {"build_info": build, "prompt_sha256": prompt, "files": files,
            "launch": launch or None}


def preflight(models: list[str]) -> None:
    """Abort before generating if the server is down or a model is not servable.

    A model must be in the router's preset and have a built prompt stack.
    Mirrors build-common.sh's GGUF preflight: fail loudly and early rather than
    leaving artifacts that look like a completed run.
    """
    _pending_models.clear()
    if not server_up():
        raise SystemExit(
            f"ERROR: no llama-server router at {LLM_URL}.\n"
            f"  Start it:  make serve")
    names = [resolve_model(s)[0] for s in models]
    try:
        with urllib.request.urlopen(MODELS_URL, timeout=10) as resp:
            listing = json.loads(resp.read().decode("utf-8"))
            have = {m.get("id", ""): m for m in listing.get("data", [])}
    except Exception:  # noqa: BLE001
        # Preserve preflight's tolerance for an unavailable second listing.
        for name in names:
            _pending_models[name] = _model_identity(name, {}, None)
        return
    missing = [m for m in names if m not in have]
    if missing:
        raise SystemExit(
            f"ERROR: model(s) not in the router preset: {', '.join(missing)}\n"
            f"  Build them:  make build, then restart make serve\n"
            f"  Available:   {', '.join(sorted(have)) or '(none)'}")
    unbuilt = [m for m in names if not (MODELS_DIR / m / "prompt.txt").is_file()]
    if unbuilt:
        raise SystemExit(
            f"ERROR: no built prompt stack (models/<name>/prompt.txt) for: "
            f"{', '.join(unbuilt)}\n"
            f"  Build them:  make build")
    for name in dict.fromkeys(names):
        _pending_models[name] = _model_identity(name, have[name], listing.get("build_info"))


class DeadServer(SystemExit):
    """Raised when consecutive connection failures mean the server is gone."""


# --- router model control -----------------------------------------------------
# run-speed.py reports load time. The router loads a model on its first request,
# so timing that request would read near zero whenever the model was already
# resident from an earlier run — a fake win. load_model() always unloads first and
# times an explicit load instead. The router's load call returns immediately; the
# model's status then moves loading -> loaded, so the time comes from polling.

LOAD_POLL_S = 0.1


class LoadFailed(RuntimeError):
    """The router could not load a model (not in the preset, or the load died)."""


def _router_status(model: str) -> dict:
    with urllib.request.urlopen(MODELS_URL, timeout=10) as resp:
        listing = json.loads(resp.read().decode("utf-8")).get("data", [])
    for entry in listing:
        if entry.get("id") == model:
            return entry.get("status") or {}
    raise LoadFailed(f"model {model!r} is not in the router preset; "
                     f"available: {', '.join(sorted(e.get('id', '') for e in listing))}")


def _router_post(path: str, model: str) -> None:
    req = urllib.request.Request(
        f"{LLM_URL}{path}", data=json.dumps({"model": model}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


def _wait_for(model: str, value: str, timeout: int) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        status = _router_status(model)
        if status.get("failed"):
            raise LoadFailed(f"router failed to load {model!r} "
                             f"(exit code {status.get('exit_code')})")
        if status.get("value") == value:
            return status
        if time.monotonic() >= deadline:
            raise TimeoutError(f"{model!r} not {value} after {timeout}s "
                               f"(last status {status.get('value')!r})")
        time.sleep(LOAD_POLL_S)


def load_model(model: str, timeout: int) -> tuple[float, list[str]]:
    """Cold-load `model` in the router. Returns (seconds to loaded, server args).

    The model is unloaded first if it is resident, and that wait is not counted.
    The args are the resolved llama-server command line the router started, which
    is where the preset's declared offload can be read back from.
    """
    if _router_status(model).get("value") != "unloaded":
        _router_post("/models/unload", model)
        _wait_for(model, "unloaded", timeout)
    t0 = time.monotonic()
    _router_post("/models/load", model)
    status = _wait_for(model, "loaded", timeout)
    return time.monotonic() - t0, status.get("args", [])


def served_ctx(model: str, timeout: int = 300) -> int:
    """Context size (n_ctx) the router is actually serving for `model`.

    llama.cpp fixes context at load time, so callers that need a minimum context
    check it here instead of requesting one per call. The router loads the model
    to answer, which is why the timeout is a load-sized one.
    """
    url = f"{LLM_URL}/props?model={urllib.parse.quote(model)}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        props = json.loads(resp.read().decode("utf-8"))
    n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx")
    if not isinstance(n_ctx, int):
        raise LoadFailed(f"router /props for {model!r} reported no n_ctx")
    return n_ctx


def require_ctx(models: list[str], required: int) -> dict[str, int]:
    """Served n_ctx per model spec. Aborts when any model serves less than `required`.

    Call it after preflight() and before the run dir exists. A context that is too
    small then stops the run, instead of every attempt failing on the server's
    context-size 400 and the summary reading as a model that cannot do the task.
    """
    served = {spec: served_ctx(resolve_model(spec)[0]) for spec in models}
    short = [f"{spec} ({ctx})" for spec, ctx in served.items() if ctx < required]
    if short:
        raise SystemExit(
            f"ERROR: served context below the {required} this run needs: {', '.join(short)}\n"
            f"  Raise ctx-size in server.ini, then `make build` and restart the router.")
    return served


def has_projector(model: str) -> bool:
    """True if the router starts `model` with a vision projector.

    Read from the spawn arguments in the router's own listing, which are there
    whether or not the model is loaded, so this never causes a load. A text-only
    model answers an image with HTTP 500, which a runner would score as the
    model failing every task.
    """
    return "--mmproj" in (_router_status(model).get("args") or [])


def check_alive(streak: int) -> None:
    """Abort the run when `streak` consecutive calls have failed to connect.

    Called by runners from their per-attempt exception handler. A model that is
    merely slow raises TimeoutError against a live server, so this only fires when
    the server itself stops answering.
    """
    if streak >= DEAD_SERVER_STREAK and not server_up():
        raise DeadServer(
            f"ERROR: aborting — {streak} consecutive connection failures and the "
            f"llama-server router at {LLM_URL} is not responding.\n"
            f"  Nothing was written for this run; results so far would have been "
            f"all-zero and misleading.\n"
            f"  Restart it:  make serve")


# --- crashed model ------------------------------------------------------------
# check_alive() only asks whether the router answers, and the router outlives a
# crashed model instance. On 2026-09-17 qwen died mid-run (CUDA error, Xid 31),
# the router kept answering, and run-tutor.py recorded 53 failed judge calls as
# unparseable and exited 0. The router does know: it records a crashed instance
# as `unloaded` with `failed: true` and its exit code (server-models.cpp,
# on_child_exit), and clears that when the model is next loaded. So a failed call
# asks, before the next attempt can trigger that reload.

# The error can reach the client before the router records the exit: about 30 ms
# on 2026-09-17 13:52, about 5 s at 04:11 while the core dumped. Poll this long.
CRASH_SETTLE_S = 15.0
CRASH_POLL_S = 0.5


class ModelCrashed(SystemExit):
    """The model instance a run was calling died, so its results so far are void."""


def after_failure(model: str, exc: BaseException, streak: int,
                  settle: bool | None = None) -> None:
    """Classify a failed call. Raises when the run must stop, returns otherwise.

    Runners call this from their per-attempt exception handler with the model's
    router name and the consecutive-failure count. A timeout is the model being
    slow and counts against it without asking. An HTTP error or a dropped
    connection makes it poll the router: `failed: true` raises ModelCrashed, a
    router that does not answer falls back to check_alive(), and a model that
    stays loaded (or is reloading) returns, so the attempt counts as the model's.

    `settle` decides whether to wait out CRASH_SETTLE_S or read the router once.
    By default only a streak's first failure waits: a task that 500s on every
    attempt used to pay the window per attempt, and the first poll has already
    seen the model stay loaded. A crash not yet recorded at a later single read
    is counted as the model's answer, which Casey accepted on 2026-10-09. The
    judge passes settle=True, because its streak is the dead-server threshold
    rather than a count, and the 2026-09-17 crash it must catch was recorded
    about 5 s after the error.
    """
    if isinstance(exc, TimeoutError):
        return
    if settle is None:
        settle = streak <= 1
    deadline = time.monotonic() + (CRASH_SETTLE_S if settle else 0.0)
    while True:
        try:
            status = _router_status(model)
        except LoadFailed as e:
            raise ModelCrashed(
                f"ERROR: aborting — {model!r} disappeared from the router listing "
                f"after a failed call ({e}).") from exc
        except (urllib.error.URLError, OSError, ValueError):
            check_alive(streak)
            return
        if status.get("failed"):
            raise ModelCrashed(
                f"ERROR: aborting — model {model!r} crashed in the router "
                f"(exit code {status.get('exit_code')}).\n"
                f"  Results so far would count that crash as the model's answers, "
                f"so no results or summary were written (the empty run folder is removed on exit).\n"
                f"  Check the GPU log:  journalctl -k -b | grep -i xid") from exc
        if time.monotonic() >= deadline:
            return
        time.sleep(CRASH_POLL_S)


# --- Ctrl-C -------------------------------------------------------------------
# Every runner imports this module, so one hook covers all of them. Ctrl-C used to
# print a traceback from wherever the runner was waiting, usually deep inside a
# socket read. Python still exits by SIGINT (130 in a shell) after the hook runs,
# and the atexit hook in new_run_dir() still removes the run's empty folders.
_default_excepthook = sys.excepthook


def _quiet_interrupt(exc_type, exc, tb) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        print("\ninterrupted (Ctrl-C). Finished results stay in the run folder, "
              "and no summary was written.", file=sys.stderr)
        return
    _default_excepthook(exc_type, exc, tb)


sys.excepthook = _quiet_interrupt


def tok_per_s(meta: dict) -> float:
    # A one-token reply has no measurable speed: llama-server reports
    # predicted_ms near 0 for it, and the quotient reads as ~500,000 tok/s.
    n = meta.get("eval_count", 0)
    d = meta.get("eval_duration", 0)
    return n / (d / 1e9) if n >= 2 and d else 0.0


def avg_tps(rows: list[dict]) -> float:
    """Mean `tok_per_s` over the rows that have one. tok_per_s() gives 0.0 when a
    reply has no measurable speed, and averaging those in pulls the mean down by
    1/n and can flip the speed tie-break in a runner's ranking."""
    speeds = [r.get("tok_per_s", 0) for r in rows]
    speeds = [s for s in speeds if s > 0]
    return sum(speeds) / len(speeds) if speeds else 0.0


def prompt_tok_per_s(meta: dict) -> float:
    n = meta.get("prompt_eval_count", 0)
    d = meta.get("prompt_eval_duration", 0)
    return n / (d / 1e9) if n and d else 0.0


# Each run folder records what the workstation was doing when the run began.
WORKSTATION_FILE = "workstation.md"
MANIFEST_FILE = "manifest.json"
# One reading: long enough to measure a CPU share, short enough not to be felt.
STAMP_INTERVAL_S = 1.0


def new_run_dir(out_root: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = out_root / stamp
    n = 1
    while run_dir.exists():  # back-to-back runs can share a second (e.g. ctx sweeps)
        run_dir = out_root / f"{stamp}-{n}"
        n += 1
    run_dir.mkdir(parents=True)
    atexit.register(_prune_empty_dirs, run_dir)
    models = _pending_models.copy()
    _pending_models.clear()
    stamp_workstation(run_dir)
    _write_manifest(run_dir, models)
    return run_dir


def _write_manifest(run_dir: Path, models: dict) -> None:
    """Record what was known at preflight, including an explicit unknown revision."""
    revision = dirty = None
    if (REPO_ROOT / ".git").exists():
        git = ["git", "--no-optional-locks", "-C", str(REPO_ROOT)]
        try:
            head = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True, timeout=5)
            if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", head.strip()):
                revision = head.strip()
            dirty = bool(subprocess.check_output(
                git + ["status", "--porcelain", "--", "eval"], timeout=5))
        except (OSError, subprocess.SubprocessError):
            pass
    official = run_dir.parent.resolve() == (REPO_ROOT / "eval/runs").resolve()
    manifest = {"version": 1, "run_id": run_dir.name,
                "output_class": "official" if official else "scratch",
                "revision": revision, "dirty": dirty, "models": models}
    (run_dir / MANIFEST_FILE).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def stamp_workstation(run_dir: Path) -> None:
    """Write what the workstation was doing as the run began into `run_dir`.

    Locked or in use, and the GPU memory, RAM and CPU that everything except
    llama-server holds: the same row background-usage.py prints. Scores and
    timings are read against it (TESTING.md, *Background use*). A reading that
    fails is recorded as such and never stops a run.
    """
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    try:
        state = _workstation.read_lock_state()
        readings = _workstation.take(1, STAMP_INTERVAL_S)
        text = f"{_workstation.HEADER}\n{_workstation.row(when, state, readings)}\n"
    except (OSError, ValueError) as e:
        text = f"Workstation state not read at {when} UTC: {e}\n"
    (run_dir / WORKSTATION_FILE).write_text(text, encoding="utf-8")


def _prune_empty_dirs(run_dir: Path) -> None:
    """Remove the folders under `run_dir` (and `run_dir` itself) that hold no file.

    Registered at exit by new_run_dir(). An aborted run (crash, dead server,
    Ctrl-C) used to leave `<UTC>/<suite>/<model>/` with nothing in it, which
    promote.py skipped but which cluttered eval/runs/. rmdir() refuses a folder
    with anything in it, so written results are never touched, and the walk never
    climbs above `run_dir` to the out_root the caller passed.

    Neither metadata file counts as a result on its own.
    """
    metadata = {run_dir / WORKSTATION_FILE, run_dir / MANIFEST_FILE}
    if not any(f.is_file() and f not in metadata for f in run_dir.rglob("*")):
        for path in metadata:
            path.unlink(missing_ok=True)
    dirs = sorted((d for d in run_dir.rglob("*") if d.is_dir()),
                  key=lambda d: len(d.parts), reverse=True)
    for d in [*dirs, run_dir]:
        try:
            d.rmdir()
        except OSError:
            pass  # not empty, or already gone


def rel_path(p: Path) -> str:
    """Repo-relative path for display, falling back to the absolute path.

    `Path.relative_to` raises rather than degrading when the target is outside
    REPO_ROOT — which `--out-root /tmp/...` legitimately is. Every runner prints
    its run dir this way, so a bare `relative_to` turns a supported flag into a
    crash.
    """
    try:
        return str(p.relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


def seed_opts(seed: int | None, base: dict | None = None) -> dict | None:
    """Merge `seed` into generate options, or return `base` unchanged.

    llama-server uses `seed` as the sampling seed, which is what lets a run be
    replayed; how far that holds across server restarts is tracked in TESTING.md
    under Reproducibility. Returns None when there is nothing to send, so callers
    can pass the result straight through to `generate(options=...)`.
    """
    opts = dict(base or {})
    if seed is not None:
        opts["seed"] = seed
    return opts or None


def attempt_seed(seed: int | None, attempt: int) -> int | None:
    """Derive a per-attempt seed from the run seed.

    A single fixed seed reused across attempts makes every attempt of a task
    byte-identical, so an N-attempt pass rate would report one sample as though
    it were N — the confidence intervals would be fiction. Offsetting by the
    attempt number keeps the whole run reproducible while preserving the
    between-attempt variance these suites are trying to measure.
    """
    return None if seed is None else seed + attempt


def positive_int(text: str) -> int:
    """argparse type for counts that must be at least 1, such as --attempts.

    `--attempts 0` used to run nothing and still write a summary reading
    "(all failed)", which reads as a model result rather than a typo.
    """
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a whole number, got {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def add_seed_arg(ap) -> None:
    """Register the shared --seed flag on a runner's ArgumentParser."""
    ap.add_argument("--seed", type=int, default=None,
                    help="fix the decode seed so the run is reproducible "
                         "(default: unset, so the server samples freshly each call)")


def extract_code(text: str, prefer_lang: str = "python") -> str:
    """
    Pull source out of a model response. Prefers a fenced block tagged with
    `prefer_lang`, then any fenced block, then (last resort) the raw text —
    a model that ignored the 'code only' instruction still gets executed.
    """
    # Strip thinking traces which often leak into the response text
    clean_text = THOUGHT_RE.sub("", text).strip()

    blocks = FENCE_RE.findall(clean_text)
    if blocks:
        for lang, body in blocks:
            if lang.lower() == prefer_lang:
                return body.strip("\n")
        return blocks[0][1].strip("\n")  # first fenced block, whatever the tag

    # If no fences, use the text stripped of thought blocks
    # Note: We return clean_text even if it's empty to allow the runner
    # to catch 'no-code' failures properly.
    return clean_text


# --- sandboxing ---------------------------------------------------------------
# run-code/run-learn/run-tutor execute model-generated Python. Where bubblewrap is
# available we confine it: read-only /usr, no network, no host PID/IPC namespace,
# no access to $HOME, and write access only to the throwaway CWD. Without bwrap we
# fall back to a bare subprocess — the historical behavior, which has a timeout and
# a fresh CWD but nothing stopping the code reading ~/.ssh or phoning home. The
# fallback is reported by sandbox_note() rather than assumed, because "we ran it
# unsandboxed" must never be silent.

BWRAP = shutil.which("bwrap")
_SANDBOX_OK: bool | None = None


def _bwrap_argv(workdir: str) -> list[str]:
    """bwrap prefix confining a program to `workdir`."""
    argv = [
        BWRAP,
        "--ro-bind", "/usr", "/usr",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",          # before the bind below, so the bind lands inside it
        "--bind", workdir, workdir,
        "--chdir", workdir,
        "--unshare-all",            # no network, no host PID/IPC/UTS
        "--new-session",            # no terminal injection back into the runner
        "--die-with-parent",
    ]
    # Mirror the host's top-level layout: merged-/usr systems (Arch) have these as
    # symlinks into /usr; split layouts need real read-only binds.
    for top in ("/lib", "/lib64", "/bin", "/sbin"):
        p = Path(top)
        if p.is_symlink():
            argv += ["--symlink", os.readlink(top), top]
        elif p.is_dir():
            argv += ["--ro-bind", top, top]
    # A venv/uv interpreter lives outside /usr and needs its own bind.
    base = sys.base_prefix
    if not base.startswith("/usr"):
        argv += ["--ro-bind", base, base]
    for extra in ("/etc/ld.so.cache", "/etc/ld.so.conf"):
        if Path(extra).exists():
            argv += ["--ro-bind", extra, extra]
    return argv


def _sandbox_works() -> bool:
    """Probe bwrap once with a trivial program, caching the result.

    Necessary because a bwrap that cannot set up its namespaces (unprivileged
    userns disabled, for instance) exits nonzero — which would otherwise be
    misread as every model's code failing.
    """
    global _SANDBOX_OK
    if _SANDBOX_OK is not None:
        return _SANDBOX_OK
    _SANDBOX_OK = False
    if BWRAP:
        try:
            with tempfile.TemporaryDirectory() as td:
                proc = subprocess.run(
                    _bwrap_argv(td) + [sys.executable, "-c", "print('ok')"],
                    cwd=td, capture_output=True, text=True, timeout=30,
                )
            _SANDBOX_OK = proc.returncode == 0 and proc.stdout.strip() == "ok"
        except Exception:  # noqa: BLE001
            _SANDBOX_OK = False
    return _SANDBOX_OK


def sandbox_note() -> str:
    """One-line description of how model code will be executed, for run banners."""
    if _sandbox_works():
        return "Sandbox: bwrap (read-only /usr, no network, no $HOME, writable CWD only)"
    if BWRAP:
        return ("Sandbox: NONE — bwrap found but failed to start; model code runs "
                "with your user's full access. Trusted models only.")
    return ("Sandbox: NONE — bwrap not installed; model code runs with your user's "
            "full access. Trusted models only.")


def run_program(source: str, exec_timeout: int) -> tuple[bool, str]:
    """Execute `source` in a throwaway temp dir. Returns (passed, short_reason).

    SAFETY: model-generated code is confined by bubblewrap when it is available
    (see sandbox_note()) — read-only /usr, no network, no $HOME, writable CWD
    only. When bwrap is unavailable this degrades to a bare subprocess with just a
    wall-clock timeout and a fresh CWD, which is NOT isolation: run trusted
    models/tasks only. Runners print sandbox_note() so the active mode is on the
    record for every run.

    A pass needs exit 0 and a random token printed by a line added after the
    source. Exit 0 alone is not enough: code that calls sys.exit(0) before the
    appended asserts would pass without running them.
    """
    token = secrets.token_hex(16)
    with tempfile.TemporaryDirectory() as td:
        prog = Path(td) / "sol.py"
        prog.write_text(f"{source}\nprint({token!r})\n", encoding="utf-8")
        argv = [sys.executable, str(prog)]
        if _sandbox_works():
            argv = _bwrap_argv(td) + argv
        try:
            proc = subprocess.run(
                argv, cwd=td, capture_output=True, text=True, timeout=exec_timeout,
            )
        except subprocess.TimeoutExpired:
            return False, "timeout"
    if proc.returncode == 0:
        reached_end = proc.stdout.splitlines()[-1:] == [token]
        return (True, "pass") if reached_end else (False, "exited-early")
    err = (proc.stderr or proc.stdout).strip().splitlines()
    last = err[-1] if err else f"exit {proc.returncode}"
    if "AssertionError" in last:
        return False, "wrong-answer"
    if "SyntaxError" in last:
        return False, "syntax"
    return False, last[:60]



# --- sandboxed commands over a caller-owned workdir -----------------------------
# run_program() above runs one finished program in a throwaway directory. An agent
# loop needs the opposite: many model-written commands against one directory that
# persists between them. The differences are deliberate. The host environment is
# not passed through, because model-written shell could print it into a transcript.
# Output goes to a size-limited file, because `yes` must not fill the runner's
# memory. And there is no bare-subprocess fallback: model-written shell without a
# sandbox is refused, not reported.

SANDBOX_FILE_MAX = 16 * 1024 * 1024     # RLIMIT_FSIZE for the command and its captured output
SANDBOX_ENV = {"PATH": "/usr/bin", "LANG": "C.UTF-8"}


class SandboxUnavailable(RuntimeError):
    """bwrap is missing or cannot start, so the command was not run."""


def _limit_file_size() -> None:
    resource.setrlimit(resource.RLIMIT_FSIZE, (SANDBOX_FILE_MAX, SANDBOX_FILE_MAX))
    # Without this the limit kills the writer with SIGXFSZ, which the system
    # records as a core dump and the desktop reports as a crash. Ignored, the
    # write fails with EFBIG instead. An ignored signal stays ignored across
    # exec, so it reaches the command inside bwrap.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)


def sandbox_exec(argv: list[str], workdir: str, timeout: int,
                 stdin: str | None = None) -> tuple[int | None, str]:
    """Run `argv` under bwrap with `workdir` as the only writable path.

    Returns (returncode, stdout and stderr merged). returncode is None on a
    timeout. Every process the command started is gone when this returns: the
    sandbox has its own PID namespace, which ends with the call.
    """
    if not _sandbox_works():
        raise SandboxUnavailable(sandbox_note())
    code: int | None
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.run(
                _bwrap_argv(workdir) + argv, cwd=workdir,
                env={**SANDBOX_ENV, "HOME": workdir},
                input=stdin.encode("utf-8") if stdin is not None else None,
                stdin=None if stdin is not None else subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT,
                timeout=timeout, preexec_fn=_limit_file_size,
            )
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code = None
        out.seek(0)
        text = out.read().decode("utf-8", errors="replace")
    return code, text


# --- uncertainty reporting ----------------------------------------------------
# These keep small personal runs from being over-read. The default attempt
# counts here (3–5/task) are tiny: at n=5 a single flipped attempt moves the
# rate 20 points, so a bare "80% vs 100%" headline invites false confidence.
# The helpers below attach a confidence interval, a small-sample flag, and a
# "this was basically a tie" note so the summaries report uncertainty instead of
# hiding it. They format numbers the runner already computed; they do not score.

SMALL_SAMPLE_N = 10  # below this, one attempt swings the rate enough to mislead


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a binomial proportion k/n (z=1.96).

    Returns (low, high) as fractions in [0, 1]. n == 0 returns (0.0, 1.0): no
    data, no constraint. Wilson is used instead of the normal approximation
    because these runs live at small n and extreme p (often 0% or 100%), where
    the normal interval collapses to zero width and lies about certainty.
    """
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2 * n)) / denom
    half = (z * math.sqrt((p * (1 - p) + z2 / (4 * n)) / n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def ci_str(k: int, n: int) -> str:
    """Wilson 95% CI as a compact percent range, e.g. '44–100%' (em dash '—' if n==0)."""
    if n <= 0:
        return "—"
    lo, hi = wilson_interval(k, n)
    return f"{lo*100:.0f}–{hi*100:.0f}%"


def sample_caveat(n: int, threshold: int = SMALL_SAMPLE_N) -> str:
    """Short warning label for an untrustworthy sample size, else ''."""
    if n <= 0:
        return "⚠ no data"
    if n < threshold:
        return f"⚠ small n={n}"
    return ""


def close_call_note(top: float, runner_up: float | None, threshold: float,
                    margin_str: str) -> str:
    """Note when the winner's margin over the runner-up is within `threshold`.

    `top`/`runner_up`/`threshold` are in whatever units the metric uses (0–1
    fractions, /10 scores, …); `margin_str` is the caller-formatted margin for
    display. Returns '' when there is no runner-up or the gap is real. The point
    is to stop a noise-sized lead from reading as a quality win — close results
    should break on speed and other signals, not the headline metric.
    """
    if runner_up is None or (top - runner_up) > threshold:
        return ""
    lead = (f"is tied with the runner-up" if (top - runner_up) < 1e-9
            else f"leads by only {margin_str}")
    return (f"⚠ **Close result:** winner {lead}, within the tie threshold — "
            f"treat the top entries as tied and break on speed or other signals, "
            f"not this metric.")


# A two-sided sign test cannot reach p < 0.05 on fewer differing tasks than
# this: 2 * 0.5**5 is 0.0625, 2 * 0.5**6 is 0.031.
MIN_DIFFERING_TASKS = 6


def paired_note(name_a: str, a: dict[str, tuple[int, int]],
                name_b: str, b: dict[str, tuple[int, int]]) -> str:
    """One line comparing two models task by task: won, lost, tied, sign test.

    `a` and `b` map task -> (passed, attempts). Both models ran the same tasks,
    so the comparison is paired: two separate Wilson intervals overlap at these
    counts even when one model wins most tasks. A task counts as won on the
    higher pass rate, so unequal attempts compare fairly, and a task either
    model never attempted is left out. The p value is the exact two-sided sign
    test over the tasks that differ. Returns '' when no task is shared.
    """
    won, lost, tied = [], [], 0
    for task, (pass_a, n_a) in a.items():
        pass_b, n_b = b.get(task, (0, 0))
        if n_a <= 0 or n_b <= 0:
            continue
        diff = pass_a * n_b - pass_b * n_a   # the sign of rate_a - rate_b, in integers
        if diff > 0:
            won.append(task)
        elif diff < 0:
            lost.append(task)
        else:
            tied += 1
    n = len(won) + len(lost)
    if n + tied == 0:
        return ""
    note = (f"`{name_a}` against `{name_b}`, task by task: "
            f"{len(won)} won, {len(lost)} lost, {tied} tied.")
    if n == 0:
        return note + " No task separates them."
    tail = sum(math.comb(n, i) for i in range(min(len(won), len(lost)) + 1))
    p = min(1.0, 2 * tail / 2 ** n)
    note += f" Exact sign test over {n} differing task{'s' if n != 1 else ''}: p = {p:.3f}."
    if won:
        note += f" Won: {', '.join(won)}."
    if lost:
        note += f" Lost: {', '.join(lost)}."
    if n < MIN_DIFFERING_TASKS:
        note += (f" Fewer than {MIN_DIFFERING_TASKS} differing tasks cannot reach "
                 f"p < 0.05, so read this as a count, not a verdict.")
    return note


def head_to_head_section(entries: list[tuple[str, dict[str, tuple[int, int]]]]) -> list[str]:
    """Summary lines for the top two of `entries`, best first: (model, counts).

    Empty when there is no second model or the two share no task, so a runner
    can add the result to its summary unconditionally.
    """
    if len(entries) < 2:
        return []
    (name_a, a), (name_b, b) = entries[:2]
    note = paired_note(name_a, a, name_b, b)
    return ["", "### Head to head", "", note] if note else []


def spread_note(rates: dict[str, float], scale: float = 100.0, suffix: str = "%") -> str:
    """One-line per-task reliability note: weakest task + min–max spread.

    `rates` maps task name -> rate (any scale; `scale`/`suffix` control display,
    default percent). Surfaces the worst task a model-level average hides — a
    model that is 100% on two tasks and 40% on a third is not a 'mostly 100%'
    model for the thing it is bad at. Returns '' if there is nothing to compare.
    """
    items = [(k, v) for k, v in rates.items() if v is not None]
    if not items:
        return ""
    wk, wv = min(items, key=lambda kv: kv[1])
    vals = [v for _, v in items]
    note = f"weakest `{wk}` at {wv*scale:.0f}{suffix}"
    if len(items) > 1:
        note += f"; spread {min(vals)*scale:.0f}–{max(vals)*scale:.0f}{suffix}"
    return note
