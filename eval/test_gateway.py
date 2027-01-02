#!/usr/bin/env python3
"""
Unit tests for the model-call gateway in _gateway.py.

No live server: urlopen is patched, and the response bodies below are trimmed
captures from the llama-server router (build 10968, commit 41abbfd59) taken on
2026-09-14. Run with:

    python3 -m unittest eval/test_gateway.py -v
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _gateway as gw  # noqa: E402

# POST /v1/chat/completions, model "lite", thinking off, max_tokens 16.
CHAT_RESPONSE = {
    "choices": [{"finish_reason": "stop", "index": 0,
                 "message": {"role": "assistant", "content": "2"}}],
    "model": "lite",
    "object": "chat.completion",
    "usage": {"completion_tokens": 2, "prompt_tokens": 26, "total_tokens": 28},
    "timings": {"cache_n": 0, "prompt_n": 26, "prompt_ms": 119.027,
                "predicted_n": 2, "predicted_ms": 46.019,
                "draft_n": 3, "draft_n_accepted": 3},
}

# GET /models, trimmed to the fields the gateway reads.
MODELS_RESPONSE = {
    "object": "list",
    "data": [
        {"id": "gemma", "status": {"value": "unloaded"}},
        {"id": "lite", "status": {"value": "loaded"}},
        {"id": "qwen", "status": {"value": "unloaded"}},
    ],
}


class FakeResponse(io.BytesIO):
    def __init__(self, body: dict, status: int = 200):
        super().__init__(json.dumps(body).encode("utf-8"))
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DroppedBodyResponse(FakeResponse):
    """Status line arrived, then the server died while the body was being read."""

    def read(self, *args):
        raise ConnectionResetError(104, "Connection reset by peer")


class GatewayCase(unittest.TestCase):
    """Points MODELS_DIR at a temp dir holding a built prompt for `lite`."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        models_dir = Path(self._tmp.name)
        (models_dir / "lite").mkdir()
        (models_dir / "lite" / "prompt.txt").write_text("STACK PROMPT\n", encoding="utf-8")
        patcher = mock.patch.object(gw, "MODELS_DIR", models_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)
        self.requests: list = []

    def serve(self, *bodies):
        """Patch urlopen to record each request and answer with `bodies` in order."""
        replies = list(bodies)

        def fake_urlopen(req, timeout=None):
            self.requests.append(req)
            reply = replies.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            if isinstance(reply, FakeResponse):
                return reply
            return FakeResponse(reply)

        patcher = mock.patch.object(gw.urllib.request, "urlopen", side_effect=fake_urlopen)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sent(self, i: int = 0) -> dict:
        return json.loads(self.requests[i].data.decode("utf-8"))

    def url(self, i: int = 0) -> str:
        """urlopen gets a Request for POSTs and a plain URL string for GETs."""
        req = self.requests[i]
        return req if isinstance(req, str) else req.full_url


class GenerateTests(GatewayCase):
    def test_cached_prompt(self):
        self.serve(CHAT_RESPONSE, CHAT_RESPONSE)
        gw.chat("lite", [], 30, cache_prompt=True)
        gw.chat("lite", [], 30)
        self.assertIs(self.sent(0)["cache_prompt"], True)
        self.assertIs(self.sent(1)["cache_prompt"], False)

    def test_plain_call_shapes_request_and_normalizes_meta(self):
        self.serve(CHAT_RESPONSE)
        text, meta = gw.generate("lite", "Name one prime number.", timeout=30)

        self.assertEqual(self.url(0), "http://localhost:8080/v1/chat/completions")
        body = self.sent()
        self.assertEqual(body["model"], "lite")
        self.assertEqual(body["messages"], [
            {"role": "system", "content": "STACK PROMPT\n"},
            {"role": "user", "content": "Name one prime number."},
        ])
        self.assertIs(body["stream"], False)
        self.assertIs(body["cache_prompt"], False)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("response_format", body)

        self.assertEqual(text, "2")
        self.assertEqual(meta["eval_count"], 2)
        self.assertAlmostEqual(meta["eval_duration"], 46.019e6)
        self.assertEqual(meta["prompt_eval_count"], 26)
        self.assertAlmostEqual(meta["prompt_eval_duration"], 119.027e6)
        self.assertNotIn("load_duration", meta)
        self.assertEqual(meta["raw"], CHAT_RESPONSE)
        self.assertAlmostEqual(gw.tok_per_s(meta), 2 / 0.046019)

    def test_system_override_replaces_the_stack_prompt(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "hi", timeout=30, system="You are a helpful assistant.")
        self.assertEqual(self.sent()["messages"][0],
                         {"role": "system", "content": "You are a helpful assistant."})

    def test_system_override_does_not_need_a_built_prompt(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("unbuilt", "hi", timeout=30, system="baseline")
        self.assertEqual(self.sent()["messages"][0]["content"], "baseline")

    def test_think_on_is_sent_as_template_kwarg(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "hi", timeout=30, think=True)
        self.assertEqual(self.sent()["chat_template_kwargs"], {"enable_thinking": True})

    def test_schema_uses_the_openai_json_schema_shape(self):
        # The top-level {"type": "json_schema", "schema": ...} shape shown in the
        # server README was silently ignored on this build (it returned "{}");
        # only this nested shape constrained decode when probed 2026-09-14.
        schema = {"type": "object", "properties": {"prime": {"type": "integer"}}}
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "hi", timeout=30, fmt=schema)
        self.assertEqual(self.sent()["response_format"],
                         {"type": "json_schema", "json_schema": {"name": "output", "schema": schema}})

    def test_free_json_uses_json_object(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "hi", timeout=30, fmt="json")
        self.assertEqual(self.sent()["response_format"], {"type": "json_object"})

    def test_options_are_mapped_to_llama_server_fields(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "hi", timeout=30,
                    options={"num_predict": 200, "seed": 1003, "temperature": 0.0})
        body = self.sent()
        self.assertEqual(body["max_tokens"], 200)
        self.assertEqual(body["seed"], 1003)
        self.assertEqual(body["temperature"], 0.0)
        self.assertNotIn("num_predict", body)
        self.assertNotIn("options", body)

    def test_num_ctx_is_rejected_before_any_request(self):
        self.serve(CHAT_RESPONSE)
        with self.assertRaisesRegex(ValueError, "num_ctx"):
            gw.generate("lite", "hi", timeout=30, options={"num_ctx": 65536})
        self.assertEqual(self.requests, [])

    def test_unknown_option_is_rejected_before_any_request(self):
        self.serve(CHAT_RESPONSE)
        with self.assertRaisesRegex(ValueError, "mirostat"):
            gw.generate("lite", "hi", timeout=30, options={"mirostat": 2})
        self.assertEqual(self.requests, [])

    def test_response_without_timings_gives_zero_counts(self):
        body = {k: v for k, v in CHAT_RESPONSE.items() if k != "timings"}
        self.serve(body)
        text, meta = gw.generate("lite", "hi", timeout=30)
        self.assertEqual(text, "2")
        self.assertEqual(meta["eval_count"], 0)
        self.assertEqual(meta["prompt_eval_count"], 0)
        self.assertEqual(gw.tok_per_s(meta), 0.0)
        self.assertEqual(gw.prompt_tok_per_s(meta), 0.0)

    def test_one_token_reply_has_no_speed(self):
        # 2026-10-20: a qwen reply that stopped on its first token reported
        # predicted_ms near 0 and about 500,000 tok/s, which swamped the average.
        self.assertEqual(gw.tok_per_s({"eval_count": 1, "eval_duration": 0.002e6}), 0.0)
        self.assertEqual(gw.tok_per_s({"eval_count": 5}), 0.0)
        self.assertEqual(gw.tok_per_s({"eval_count": 5, "eval_duration": 0}), 0.0)

    def test_avg_tps_skips_replies_with_no_speed(self):
        # A 0.0 from tok_per_s() means "not measurable", not "infinitely slow".
        self.assertEqual(gw.avg_tps([{"tok_per_s": 40.0}, {"tok_per_s": 0.0},
                                     {"tok_per_s": 60.0}]), 50.0)
        self.assertEqual(gw.avg_tps([{"tok_per_s": 30.0}, {}]), 30.0)

    def test_avg_tps_is_zero_with_no_measurable_reply(self):
        self.assertEqual(gw.avg_tps([{"tok_per_s": 0.0}, {"tok_per_s": 0.0}]), 0.0)
        self.assertEqual(gw.avg_tps([]), 0.0)

    def test_missing_built_prompt_raises_instead_of_sending_no_stack(self):
        self.serve(CHAT_RESPONSE)
        with self.assertRaises(FileNotFoundError):
            gw.generate("unbuilt", "hi", timeout=30)
        self.assertEqual(self.requests, [])


# POST /v1/chat/completions with two tools, model "lite", captured 2026-09-17
# from build 11022 (f172be756). All three models answered this shape.
TOOL_CALL_RESPONSE = {
    "choices": [{"finish_reason": "tool_calls", "index": 0,
                 "message": {"role": "assistant", "content": "",
                             "tool_calls": [
                                 {"type": "function", "id": "KMKmfqx78KuU6MbldYL8kWvevehBPLZI",
                                  "function": {"name": "get_weather",
                                               "arguments": "{\"city\":\"Toronto\",\"unit\":\"c\"}"}},
                                 {"type": "function", "id": "ZNH7bx4fGv4Tm3Vg0RivoWGAQ0Tqwyj5",
                                  "function": {"name": "get_weather",
                                               "arguments": "{\"city\":\"Oslo\",\"unit\":\"c\"}"}}]}}],
    "model": "lite",
    "object": "chat.completion",
    "timings": {"prompt_n": 900, "prompt_ms": 300.0, "predicted_n": 40, "predicted_ms": 350.0},
}

WEATHER_TOOL = {
    "type": "function",
    "function": {"name": "get_weather", "description": "Current weather for a city",
                 "parameters": {"type": "object",
                                "properties": {"city": {"type": "string"},
                                               "unit": {"type": "string", "enum": ["c", "f"]}},
                                "required": ["city"]}},
}


class ChatTests(GatewayCase):
    """chat() is the message-list entry point the tool suite needs."""

    def test_final_tool_choice(self):
        self.serve(CHAT_RESPONSE, CHAT_RESPONSE)
        gw.chat("lite", [], 30, tools=[WEATHER_TOOL])
        gw.chat("lite", [], 30, tools=[WEATHER_TOOL], disable_tool_calls=True)
        self.assertNotIn("tool_choice", self.sent(0))
        self.assertEqual(self.sent(1), dict(self.sent(0), tool_choice="none"))

    def test_tools_are_sent_and_calls_come_back_parsed(self):
        self.serve(TOOL_CALL_RESPONSE)
        text, calls, meta = gw.chat(
            "lite", [{"role": "user", "content": "Weather in Toronto and Oslo, celsius?"}],
            timeout=30, tools=[WEATHER_TOOL])

        body = self.sent()
        self.assertEqual(body["tools"], [WEATHER_TOOL])
        self.assertEqual(body["messages"], [
            {"role": "system", "content": "STACK PROMPT\n"},
            {"role": "user", "content": "Weather in Toronto and Oslo, celsius?"},
        ])
        self.assertEqual(text, "")
        self.assertEqual([c["name"] for c in calls], ["get_weather", "get_weather"])
        self.assertEqual(calls[0]["arguments"], {"city": "Toronto", "unit": "c"})
        self.assertEqual(calls[1]["arguments"], {"city": "Oslo", "unit": "c"})
        self.assertEqual(calls[0]["id"], "KMKmfqx78KuU6MbldYL8kWvevehBPLZI")
        self.assertIs(calls[0]["arguments_ok"], True)
        self.assertEqual(meta["eval_count"], 40)

    def test_multi_turn_messages_pass_through_with_the_stack_first(self):
        self.serve(CHAT_RESPONSE)
        turns = [
            {"role": "user", "content": "Weather in Oslo?"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"type": "function", "id": "abc",
                 "function": {"name": "get_weather", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "abc", "content": "{\"temp_c\": 7}"},
        ]
        gw.chat("lite", turns, timeout=30)
        self.assertEqual(self.sent()["messages"][0],
                         {"role": "system", "content": "STACK PROMPT\n"})
        self.assertEqual(self.sent()["messages"][1:], turns)

    def test_caller_supplied_system_message_is_not_duplicated(self):
        self.serve(CHAT_RESPONSE)
        gw.chat("lite", [{"role": "system", "content": "OWN"},
                         {"role": "user", "content": "hi"}], timeout=30)
        roles = [m["role"] for m in self.sent()["messages"]]
        self.assertEqual(roles, ["system", "user"])
        self.assertEqual(self.sent()["messages"][0]["content"], "OWN")

    def test_no_tool_calls_gives_an_empty_list_not_none(self):
        self.serve(CHAT_RESPONSE)
        text, calls, _ = gw.chat("lite", [{"role": "user", "content": "hi"}], timeout=30)
        self.assertEqual(text, "2")
        self.assertEqual(calls, [])

    def test_unparseable_arguments_are_kept_raw_and_flagged(self):
        broken = json.loads(json.dumps(TOOL_CALL_RESPONSE))
        broken["choices"][0]["message"]["tool_calls"] = [
            {"type": "function", "id": "x",
             "function": {"name": "get_weather", "arguments": "{city: Toronto"}}]
        self.serve(broken)
        _, calls, _ = gw.chat("lite", [{"role": "user", "content": "hi"}], timeout=30)
        self.assertIs(calls[0]["arguments_ok"], False)
        self.assertEqual(calls[0]["arguments_raw"], "{city: Toronto")
        self.assertEqual(calls[0]["arguments"], {})

    def test_tools_are_omitted_when_none_are_given(self):
        self.serve(CHAT_RESPONSE)
        gw.chat("lite", [{"role": "user", "content": "hi"}], timeout=30)
        self.assertNotIn("tools", self.sent())

    def test_options_and_thinking_reach_the_request(self):
        self.serve(CHAT_RESPONSE)
        gw.chat("lite", [{"role": "user", "content": "hi"}], timeout=30,
                think=True, options={"num_predict": 64, "seed": 7})
        body = self.sent()
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": True})
        self.assertEqual(body["max_tokens"], 64)
        self.assertEqual(body["seed"], 7)

    def test_num_ctx_is_rejected_before_any_request(self):
        self.serve(CHAT_RESPONSE)
        with self.assertRaises(ValueError):
            gw.chat("lite", [{"role": "user", "content": "hi"}], timeout=30,
                    options={"num_ctx": 4096})
        self.assertEqual(self.requests, [])

    def test_dropped_connection_becomes_urlerror(self):
        self.serve(http.client.RemoteDisconnected("closed"))
        with self.assertRaises(urllib.error.URLError):
            gw.chat("lite", [{"role": "user", "content": "hi"}], timeout=30)


class ImageTests(GatewayCase):
    """Images ride on the last user message as OpenAI `image_url` parts with a
    base64 data URI, the shape llama-server answered on 2026-12-06 (TESTING-HISTORY.md,
    *Image input, first measurement*)."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"
    JPEG = b"\xff\xd8\xff\xe0" + b"pixels"

    @staticmethod
    def part(mime: str, data: bytes) -> dict:
        import base64
        return {"type": "image_url",
                "image_url": {"url": f"data:{mime};base64," + base64.b64encode(data).decode()}}

    def test_no_images_keeps_the_content_a_plain_string(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "hi", timeout=30, images=None)
        self.assertEqual(self.sent()["messages"][-1], {"role": "user", "content": "hi"})
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "hi", timeout=30, images=[])
        self.assertEqual(self.sent(1)["messages"][-1], {"role": "user", "content": "hi"})

    def test_one_image_is_sent_after_the_text(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "what is this", timeout=30, images=[self.PNG])
        self.assertEqual(self.sent()["messages"][-1], {"role": "user", "content": [
            {"type": "text", "text": "what is this"}, self.part("image/png", self.PNG)]})

    def test_two_images_keep_their_order_and_their_types(self):
        self.serve(CHAT_RESPONSE)
        gw.generate("lite", "compare", timeout=30, images=[self.JPEG, self.PNG])
        self.assertEqual(self.sent()["messages"][-1]["content"][1:],
                         [self.part("image/jpeg", self.JPEG), self.part("image/png", self.PNG)])

    def test_an_image_can_be_given_as_a_path(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.png"
            f.write_bytes(self.PNG)
            self.serve(CHAT_RESPONSE)
            gw.generate("lite", "x", timeout=30, images=[f])
        self.assertEqual(self.sent()["messages"][-1]["content"][1], self.part("image/png", self.PNG))

    def test_images_travel_with_a_schema_and_a_system_message(self):
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
        self.serve(CHAT_RESPONSE)
        gw.generate("unbuilt", "x", timeout=30, fmt=schema, system="s", images=[self.PNG])
        body = self.sent()
        self.assertEqual(body["messages"][0], {"role": "system", "content": "s"})
        self.assertEqual(body["messages"][1]["content"][1], self.part("image/png", self.PNG))
        self.assertEqual(body["response_format"]["json_schema"]["schema"], schema)

    def test_chat_puts_images_on_the_last_user_message_only(self):
        self.serve(CHAT_RESPONSE)
        msgs = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "second"}]
        gw.chat("lite", msgs, timeout=30, images=[self.PNG])
        sent = self.sent()["messages"]
        self.assertEqual(sent[1], {"role": "user", "content": "first"})
        self.assertEqual(sent[3]["content"], [{"type": "text", "text": "second"},
                                              self.part("image/png", self.PNG)])
        self.assertEqual(msgs[2], {"role": "user", "content": "second"})  # caller's list untouched

    def test_a_missing_file_raises_before_any_request(self):
        self.serve(CHAT_RESPONSE)
        with self.assertRaises(OSError):
            gw.generate("lite", "x", timeout=30, images=[Path("/nonexistent/a.png")])
        self.assertEqual(self.requests, [])

    def test_bytes_that_are_not_png_or_jpeg_raise_before_any_request(self):
        self.serve(CHAT_RESPONSE)
        with self.assertRaises(ValueError):
            gw.generate("lite", "x", timeout=30, images=[b"GIF89a..."])
        self.assertEqual(self.requests, [])

    def test_images_without_a_user_message_raise(self):
        self.serve(CHAT_RESPONSE)
        with self.assertRaises(ValueError):
            gw.chat("lite", [{"role": "assistant", "content": "hi"}], timeout=30, images=[self.PNG])
        self.assertEqual(self.requests, [])


class TransportErrorTests(GatewayCase):
    """Connection-level failures must reach runners as URLError.

    run-persona, run-content, and run-json catch only (URLError, TimeoutError).
    Stopping `make serve` mid-request raised http.client.RemoteDisconnected on
    2026-09-14, which is neither, so the run crashed instead of counting a
    connection failure toward check_alive()'s dead-server abort.
    """

    def test_disconnect_before_status_line_becomes_urlerror(self):
        dropped = http.client.RemoteDisconnected("Remote end closed connection without response")
        self.serve(dropped)
        with self.assertRaises(urllib.error.URLError) as cm:
            gw.generate("lite", "hi", timeout=30)
        self.assertIs(cm.exception.__cause__, dropped)

    def test_reset_while_reading_body_becomes_urlerror(self):
        self.serve(DroppedBodyResponse(CHAT_RESPONSE))
        with self.assertRaises(urllib.error.URLError) as cm:
            gw.generate("lite", "hi", timeout=30)
        self.assertIsInstance(cm.exception.__cause__, ConnectionResetError)

    def test_timeout_is_not_reclassified(self):
        self.serve(TimeoutError("timed out"))
        with self.assertRaises(TimeoutError) as cm:
            gw.generate("lite", "hi", timeout=30)
        self.assertNotIsInstance(cm.exception, urllib.error.URLError)

    def test_http_error_is_not_reclassified(self):
        bad = urllib.error.HTTPError(gw.CHAT_URL, 400, "model 'nope' not found", {}, None)
        self.serve(bad)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            gw.generate("lite", "hi", timeout=30)
        self.assertIs(cm.exception, bad)


class PreflightTests(GatewayCase):
    def test_server_down_aborts(self):
        self.serve(urllib.error.URLError("connection refused"))
        with self.assertRaises(SystemExit) as cm:
            gw.preflight(["lite"])
        self.assertIn("make serve", str(cm.exception))

    def test_model_missing_from_router_aborts_and_lists_available(self):
        self.serve(MODELS_RESPONSE, MODELS_RESPONSE)
        with self.assertRaises(SystemExit) as cm:
            gw.preflight(["lite", "mystery"])
        msg = str(cm.exception)
        self.assertIn("mystery", msg)
        self.assertIn("gemma, lite, qwen", msg)
        self.assertEqual(self.url(0), "http://localhost:8080/models")

    def test_model_without_built_prompt_aborts(self):
        self.serve(MODELS_RESPONSE, MODELS_RESPONSE)
        with self.assertRaises(SystemExit) as cm:
            gw.preflight(["gemma"])  # in the router, but no models/gemma/prompt.txt
        self.assertIn("prompt.txt", str(cm.exception))

    def test_think_spec_resolves_before_lookup_and_passes(self):
        self.serve(MODELS_RESPONSE, MODELS_RESPONSE)
        gw.preflight(["lite:think"])  # no exception


def router_listing(model: str | None, value: str = "unloaded", **status) -> dict:
    """GET /models body holding `model` in state `value` (None: model absent).

    Shapes captured from the router 2026-09-14: a load returns immediately, the
    status moves loading -> loaded, and a failed load reads unloaded with
    `failed: true` and an `exit_code`.
    """
    data = [{"id": "qwen", "status": {"value": "unloaded"}}]
    if model:
        data.append({"id": model, "status": {"value": value, **status}})
    return {"object": "list", "data": data}


LOADED_ARGS = ["/home/casey/src/llama.cpp/build/bin/llama-server",
               "--model", "/home/casey/models/gguf/gemma4-26b-a4b-it-qat.gguf",
               "--n-cpu-moe", "18", "--n-gpu-layers", "99"]
SUCCESS = {"success": True}


class LoadModelTests(GatewayCase):
    """load_model() must always time a cold load through the router."""

    def setUp(self):
        super().setUp()
        self.clock = 0.0

        def sleep(dt):
            self.clock += dt

        for name, fake in (("sleep", sleep), ("monotonic", lambda: self.clock)):
            patcher = mock.patch.object(gw.time, name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_unloaded_model_is_loaded_and_timed(self):
        self.serve(router_listing("gemma", "unloaded"), SUCCESS,
                   router_listing("gemma", "loading"),
                   router_listing("gemma", "loaded", args=LOADED_ARGS))
        seconds, args = gw.load_model("gemma", timeout=60)

        self.assertAlmostEqual(seconds, gw.LOAD_POLL_S)
        self.assertEqual(args, LOADED_ARGS)
        self.assertEqual(self.url(1), "http://localhost:8080/models/load")
        self.assertEqual(self.sent(1), {"model": "gemma"})
        self.assertEqual([self.url(i) for i in (0, 2, 3)],
                         ["http://localhost:8080/models"] * 3)

    def test_loaded_model_is_unloaded_first_and_unload_wait_is_not_counted(self):
        self.serve(router_listing("gemma", "loaded"), SUCCESS,
                   router_listing("gemma", "loaded"),
                   router_listing("gemma", "unloaded"), SUCCESS,
                   router_listing("gemma", "loaded", args=LOADED_ARGS))
        seconds, _ = gw.load_model("gemma", timeout=60)

        self.assertEqual(self.url(1), "http://localhost:8080/models/unload")
        self.assertEqual(self.sent(1), {"model": "gemma"})
        self.assertEqual(self.url(4), "http://localhost:8080/models/load")
        self.assertGreater(self.clock, 0.0)  # time did pass while unloading
        self.assertEqual(seconds, 0.0)       # none of it counted as load time

    def test_sleeping_model_is_unloaded_before_a_timed_load(self):
        # server.ini sets sleep-idle-seconds, so an idle model reads `sleeping`
        # (observed 2026-09-15). Timing a wake from sleep would report ~1s as a
        # "cold load", so it must be unloaded first like a loaded model.
        self.serve(router_listing("gemma", "sleeping"), SUCCESS,
                   router_listing("gemma", "unloaded"), SUCCESS,
                   router_listing("gemma", "loaded", args=LOADED_ARGS))
        seconds, args = gw.load_model("gemma", timeout=60)

        self.assertEqual(self.url(1), "http://localhost:8080/models/unload")
        self.assertEqual(self.url(3), "http://localhost:8080/models/load")
        self.assertEqual(args, LOADED_ARGS)

    def test_failed_load_raises_with_exit_code(self):
        self.serve(router_listing("gemma", "unloaded"), SUCCESS,
                   router_listing("gemma", "unloaded", failed=True, exit_code=1))
        with self.assertRaisesRegex(gw.LoadFailed, "exit code 1"):
            gw.load_model("gemma", timeout=60)

    def test_model_that_never_loads_times_out(self):
        self.serve(router_listing("gemma", "unloaded"), SUCCESS,
                   *[router_listing("gemma", "loading") for _ in range(50)])
        with self.assertRaises(TimeoutError):
            gw.load_model("gemma", timeout=1)

    def test_model_absent_from_router_raises_without_loading(self):
        self.serve(router_listing(None))
        with self.assertRaisesRegex(gw.LoadFailed, "gemma"):
            gw.load_model("gemma", timeout=60)
        self.assertEqual(len(self.requests), 1)


class ServedCtxTests(GatewayCase):
    """served_ctx() reads the context the router actually serves, not a declared value."""

    # GET /props?model=lite, trimmed (captured 2026-09-14; the call autoloads).
    # n_ctx is the served 65536 since 2026-09-16. A global replace had left it
    # as 3276553668, which failed against the 65536 the assertion expects.
    PROPS = {"build_info": "b10968-41abbfd59", "is_sleeping": False,
             "default_generation_settings": {"n_ctx": 65536, "params": {"temperature": 0.2}}}

    def test_reads_n_ctx_from_props(self):
        self.serve(self.PROPS)
        self.assertEqual(gw.served_ctx("lite"), 65536)
        self.assertEqual(self.url(0), "http://localhost:8080/props?model=lite")

    def test_model_name_is_url_encoded(self):
        self.serve(self.PROPS)
        gw.served_ctx("my model")
        self.assertEqual(self.url(0), "http://localhost:8080/props?model=my%20model")

    def test_props_without_n_ctx_raises(self):
        self.serve({"build_info": "b10968-41abbfd59"})
        with self.assertRaisesRegex(gw.LoadFailed, "n_ctx"):
            gw.served_ctx("lite")


class RequireCtxTests(GatewayCase):
    """require_ctx() stops a run whose models serve less context than it needs."""

    def serving(self, **ctx_by_model):
        patcher = mock.patch.object(gw, "served_ctx", side_effect=lambda m: ctx_by_model[m])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_served_equal_to_required_passes(self):
        self.serving(lite=65536)
        self.assertEqual(gw.require_ctx(["lite"], 65536), {"lite": 65536})

    def test_served_above_required_passes(self):
        self.serving(lite=65536)
        self.assertEqual(gw.require_ctx(["lite"], 32768), {"lite": 65536})

    def test_served_below_required_aborts_with_both_numbers_and_the_fix(self):
        self.serving(lite=32768)
        with self.assertRaises(SystemExit) as cm:
            gw.require_ctx(["lite"], 65536)
        msg = str(cm.exception)
        self.assertTrue(msg.startswith("ERROR: served context below the 65536 this run needs"), msg)
        self.assertIn("lite (32768)", msg)
        # ctx-size left the build-* scripts for server.ini on 2026-10-09.
        self.assertIn("ctx-size in server.ini", msg)
        self.assertNotIn("build-*", msg)

    def test_only_the_short_models_are_named(self):
        self.serving(lite=65536, qwen=32768, gemma=65536, qwen4=4096)
        with self.assertRaises(SystemExit) as cm:
            gw.require_ctx(["gemma", "qwen", "lite", "qwen4"], 65536)
        msg = str(cm.exception)
        self.assertIn("qwen (32768), qwen4 (4096)", msg)
        self.assertNotIn("lite (", msg)
        self.assertNotIn("gemma (", msg)

    def test_every_model_is_reported_when_all_pass(self):
        self.serving(lite=65536, qwen=131072)
        self.assertEqual(gw.require_ctx(["qwen", "lite"], 65536),
                         {"qwen": 131072, "lite": 65536})

    def test_think_spec_is_looked_up_by_model_name(self):
        self.serving(qwen=65536)
        self.assertEqual(gw.require_ctx(["qwen:think"], 65536), {"qwen:think": 65536})

    def test_no_models_passes_with_nothing_read(self):
        self.serve()
        self.assertEqual(gw.require_ctx([], 65536), {})
        self.assertEqual(self.requests, [])

    def test_props_without_n_ctx_is_a_load_failure_not_a_pass(self):
        self.serve({"build_info": "b10968-41abbfd59"})
        with self.assertRaisesRegex(gw.LoadFailed, "n_ctx"):
            gw.require_ctx(["lite"], 65536)

    def test_n_ctx_that_is_not_a_number_is_a_load_failure(self):
        self.serve({"default_generation_settings": {"n_ctx": "65536"}})
        with self.assertRaisesRegex(gw.LoadFailed, "n_ctx"):
            gw.require_ctx(["lite"], 65536)

    def test_router_failure_is_not_reported_as_a_short_context(self):
        self.serve(urllib.error.URLError("connection refused"))
        with self.assertRaises(urllib.error.URLError):
            gw.require_ctx(["lite"], 65536)

    def test_the_runners_use_this_check_and_keep_no_copy(self):
        import importlib.util
        here = Path(__file__).resolve().parent
        loaded = {}
        for name in ("run-agent.py", "run-json.py"):
            spec = importlib.util.spec_from_file_location(f"ctx_caller_{len(loaded)}", here / name)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module   # @dataclass resolves its module here
            self.addCleanup(sys.modules.pop, spec.name, None)
            spec.loader.exec_module(module)
            loaded[name] = module
        self.assertIs(loaded["run-agent.py"].require_ctx, gw.require_ctx)
        self.assertIs(loaded["run-json.py"].require_ctx, gw.require_ctx)


class HasProjectorTests(GatewayCase):
    """has_projector() reads the router's own spawn arguments, so it says what
    the served model will load, not what a builder in the repo declares."""

    @staticmethod
    def listing(**args_by_model):
        return {"data": [{"id": m, "status": {"value": "unloaded", "args": a}}
                         for m, a in args_by_model.items()]}

    def test_model_spawned_with_mmproj_has_a_projector(self):
        self.serve(self.listing(qwen4=["llama-server", "--mmproj", "/g/p.gguf", "--no-mmproj-offload"]))
        self.assertTrue(gw.has_projector("qwen4"))
        self.assertEqual(self.url(0), "http://localhost:8080/models")

    def test_text_only_model_has_none(self):
        # --no-mmproj-auto is what [*] no-mmproj = true becomes, and is not a projector.
        self.serve(self.listing(lite=["llama-server", "--no-mmproj-auto", "--model", "/g/l.gguf"]))
        self.assertFalse(gw.has_projector("lite"))

    def test_listing_without_args_counts_as_none(self):
        self.serve({"data": [{"id": "lite", "status": {"value": "unloaded"}}]})
        self.assertFalse(gw.has_projector("lite"))

    def test_unknown_model_raises(self):
        self.serve(self.listing(lite=[]))
        with self.assertRaises(gw.LoadFailed):
            gw.has_projector("nope")


class CheckAliveTests(GatewayCase):
    def test_below_streak_does_not_probe(self):
        self.serve()  # any request would pop from an empty list and fail the test
        gw.check_alive(gw.DEAD_SERVER_STREAK - 1)
        self.assertEqual(self.requests, [])

    def test_at_streak_with_server_down_aborts(self):
        self.serve(urllib.error.URLError("connection refused"))
        with self.assertRaises(gw.DeadServer) as cm:
            gw.check_alive(gw.DEAD_SERVER_STREAK)
        self.assertIn("make serve", str(cm.exception))

    def test_at_streak_with_server_up_continues(self):
        self.serve(MODELS_RESPONSE)
        gw.check_alive(gw.DEAD_SERVER_STREAK)  # no exception


def http_500() -> urllib.error.HTTPError:
    """What a runner sees when the router proxies to a model instance that died."""
    return urllib.error.HTTPError(gw.CHAT_URL, 500, "Internal Server Error", {}, io.BytesIO(b""))


class AfterFailureTests(GatewayCase):
    """after_failure() tells a crashed model apart from a model that answered badly.

    The router records a crashed instance as `unloaded` with `failed: true` and
    its exit code (server-models.cpp, on_child_exit), and clears that when the
    model reloads. The error can reach the client before the exit is recorded, so
    a server-side failure is followed by a short poll rather than a single read.
    """

    def setUp(self):
        super().setUp()
        self.clock = 0.0

        def sleep(dt):
            self.clock += dt

        for name, fake in (("sleep", sleep), ("monotonic", lambda: self.clock)):
            patcher = mock.patch.object(gw.time, name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_crashed_model_aborts_naming_the_model_and_exit_code(self):
        self.serve(router_listing("gemma", "unloaded", failed=True, exit_code=134))
        with self.assertRaises(gw.ModelCrashed) as cm:
            gw.after_failure("gemma", http_500(), streak=1)
        self.assertIn("gemma", str(cm.exception))
        self.assertIn("134", str(cm.exception))

    def test_crash_recorded_after_the_error_is_still_caught(self):
        # 2026-09-17 04:11: the 500s went out while the core dumped, and the
        # router recorded the exit about 5 s later.
        self.serve(router_listing("gemma", "loaded"), router_listing("gemma", "loaded"),
                   router_listing("gemma", "unloaded", failed=True, exit_code=1))
        with self.assertRaises(gw.ModelCrashed):
            gw.after_failure("gemma", http_500(), streak=1)

    def test_model_that_stays_loaded_counts_as_its_own_failure(self):
        steady = router_listing("gemma", "loaded")
        polls = int(gw.CRASH_SETTLE_S / gw.CRASH_POLL_S) + 5
        self.serve(*[steady] * polls)
        gw.after_failure("gemma", http_500(), streak=1)  # no exception
        self.assertLessEqual(self.clock, gw.CRASH_SETTLE_S + gw.CRASH_POLL_S)

    def test_first_failure_of_a_streak_polls_the_whole_window(self):
        steady = router_listing("gemma", "loaded")
        polls = int(gw.CRASH_SETTLE_S / gw.CRASH_POLL_S) + 5
        self.serve(*[steady] * polls)
        gw.after_failure("gemma", http_500(), streak=1)
        self.assertGreaterEqual(self.clock, gw.CRASH_SETTLE_S)

    def test_later_failure_in_a_streak_reads_the_router_once(self):
        # A task that 500s on every attempt cost CRASH_SETTLE_S per attempt. The
        # streak's first failure already waited out the window with the model
        # still loaded, so later ones take a single read.
        self.serve(router_listing("gemma", "loaded"))
        gw.after_failure("gemma", http_500(), streak=2)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.clock, 0.0)

    def test_crash_recorded_by_a_later_failure_still_aborts(self):
        self.serve(router_listing("gemma", "unloaded", failed=True, exit_code=134))
        with self.assertRaises(gw.ModelCrashed):
            gw.after_failure("gemma", http_500(), streak=3)

    def test_settle_keeps_the_whole_window_at_any_streak(self):
        # The judge passes the dead-server threshold as its streak and has no
        # loop to count in, so it asks for the window explicitly.
        steady = router_listing("gemma", "loaded")
        polls = int(gw.CRASH_SETTLE_S / gw.CRASH_POLL_S) + 5
        self.serve(*[steady] * polls)
        gw.after_failure("gemma", http_500(), streak=gw.DEAD_SERVER_STREAK, settle=True)
        self.assertGreaterEqual(self.clock, gw.CRASH_SETTLE_S)

    def test_model_mid_reload_counts_as_its_own_failure(self):
        loading = router_listing("gemma", "loading")
        polls = int(gw.CRASH_SETTLE_S / gw.CRASH_POLL_S) + 5
        self.serve(*[loading] * polls)
        gw.after_failure("gemma", http_500(), streak=1)

    def test_timeout_is_counted_without_asking_the_router(self):
        self.serve()  # any request would pop from an empty list and fail the test
        gw.after_failure("gemma", TimeoutError("timed out"), streak=1)
        self.assertEqual(self.requests, [])

    def test_router_down_below_the_streak_continues(self):
        self.serve(urllib.error.URLError("connection refused"))
        gw.after_failure("gemma", urllib.error.URLError("refused"),
                         streak=gw.DEAD_SERVER_STREAK - 1)

    def test_router_down_at_the_streak_aborts_as_dead_server(self):
        self.serve(urllib.error.URLError("connection refused"),
                   urllib.error.URLError("connection refused"))
        with self.assertRaises(gw.DeadServer):
            gw.after_failure("gemma", urllib.error.URLError("refused"),
                             streak=gw.DEAD_SERVER_STREAK)

    def test_model_missing_from_the_listing_aborts_instead_of_guessing(self):
        self.serve(router_listing(None))
        with self.assertRaises(gw.ModelCrashed) as cm:
            gw.after_failure("gemma", http_500(), streak=1)
        self.assertIn("gemma", str(cm.exception))

    def test_abort_types_are_system_exits_so_runners_do_not_count_them(self):
        self.assertTrue(issubclass(gw.ModelCrashed, SystemExit))


class RunProgramTests(unittest.TestCase):
    """run_program on real programs. It scores the coding suite, the learn code
    gate, and the tutor leak check, so a wrong pass here is a wrong published
    number in three places."""

    TESTS = "\n# --- hidden tests ---\nassert add(2, 2) == 4\n"
    GOOD = "def add(a, b):\n    return a + b\n"

    def test_program_that_passes_its_asserts_passes(self):
        self.assertEqual(gw.run_program(self.GOOD + self.TESTS, 10), (True, "pass"))

    def test_failing_assert_is_a_wrong_answer(self):
        bad = "def add(a, b):\n    return a - b\n"
        self.assertEqual(gw.run_program(bad + self.TESTS, 10), (False, "wrong-answer"))

    def test_syntax_error_is_reported_as_syntax(self):
        self.assertEqual(gw.run_program("def add(a, b:\n" + self.TESTS, 10), (False, "syntax"))

    def test_endless_loop_times_out(self):
        self.assertEqual(gw.run_program("while True:\n    pass\n" + self.TESTS, 1),
                         (False, "timeout"))

    def test_exiting_zero_before_the_asserts_does_not_pass(self):
        # Exit 0 alone used to pass, so a wrong answer followed by sys.exit(0)
        # scored as correct. Closed 2026-11-19.
        dodge = "import sys\ndef add(a, b):\n    return 0\nsys.exit(0)\n"
        self.assertEqual(gw.run_program(dodge + self.TESTS, 10), (False, "exited-early"))

    def test_hard_exit_before_the_asserts_does_not_pass(self):
        dodge = "import os\ndef add(a, b):\n    return 0\nos._exit(0)\n"
        self.assertEqual(gw.run_program(dodge + self.TESTS, 10), (False, "exited-early"))

    def test_program_that_prints_its_own_output_still_passes(self):
        chatty = self.GOOD + "print('adding')\n" + self.TESTS + "print('all done')\n"
        self.assertEqual(gw.run_program(chatty, 10), (True, "pass"))

    def test_source_ending_inside_a_block_still_passes(self):
        nested = self.GOOD + "if True:\n    assert add(1, 1) == 2"
        self.assertEqual(gw.run_program(nested, 10), (True, "pass"))

    def test_empty_source_passes(self):
        self.assertEqual(gw.run_program("", 10), (True, "pass"))

    def test_source_is_run_as_given_with_nothing_added_to_the_callers_copy(self):
        source = self.GOOD + self.TESTS
        gw.run_program(source, 10)
        self.assertEqual(source, self.GOOD + self.TESTS)


class SandboxExecTests(unittest.TestCase):
    """sandbox_exec against real bwrap. No model, no network."""

    def setUp(self):
        if not gw._sandbox_works():
            self.skipTest("bwrap is not usable on this machine")
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.wd = td.name

    def run_sh(self, script, timeout=20, stdin=None):
        return gw.sandbox_exec(["sh", "-c", script], self.wd, timeout, stdin=stdin)

    def host_has(self, marker):
        """True while any host process carries `marker` on its command line."""
        for _ in range(20):
            proc = subprocess.run(["pgrep", "-f", marker], capture_output=True)
            if proc.returncode == 1:
                return False
            time.sleep(0.1)
        return True

    def test_workdir_persists_between_calls(self):
        self.assertEqual(self.run_sh("echo hi > note.txt"), (0, ""))
        self.assertEqual(gw.sandbox_exec(["cat", "note.txt"], self.wd, 20), (0, "hi\n"))

    def test_exit_code_and_merged_output(self):
        code, out = self.run_sh("echo to-out; echo to-err >&2; exit 3")
        self.assertEqual(code, 3)
        self.assertIn("to-out", out)
        self.assertIn("to-err", out)

    def test_stdin_is_delivered(self):
        code, out = gw.sandbox_exec([sys.executable, "-"], self.wd, 20, stdin="print(6 * 7)\n")
        self.assertEqual((code, out), (0, "42\n"))

    def test_timeout_returns_none_and_leaves_no_process(self):
        marker = f"sbx-timeout-{os.getpid()}"
        code, _ = gw.sandbox_exec(
            [sys.executable, "-c", "import time; time.sleep(300)", marker], self.wd, 1)
        self.assertIsNone(code)
        self.assertFalse(self.host_has(marker))

    def test_background_process_dies_with_the_call(self):
        marker = f"sbx-bg-{os.getpid()}"
        code, out = self.run_sh(
            f"{sys.executable} -c 'import time; time.sleep(300)' {marker} & echo started")
        self.assertEqual((code, out), (0, "started\n"))
        self.assertFalse(self.host_has(marker))

    def test_host_environment_is_not_passed_through(self):
        with mock.patch.dict(os.environ, {"SBX_PLANTED_SECRET": "leak-me"}):
            code, out = gw.sandbox_exec(["env"], self.wd, 20)
        self.assertEqual(code, 0)
        self.assertNotIn("leak-me", out)
        self.assertIn(f"HOME={self.wd}", out)

    def test_host_sibling_is_inaccessible(self):
        # A bind under /home creates its ancestors even in an isolated sandbox.
        inside = Path(self.wd) / "visible"
        inside.write_text("inside", encoding="utf-8")
        with tempfile.NamedTemporaryFile(dir=inside.parent.parent) as sibling:
            sibling.write(b"outside")
            sibling.flush()
            self.assertEqual(Path(sibling.name).read_bytes(), b"outside")
            self.assertEqual(gw.sandbox_exec(["cat", str(inside)], self.wd, 20), (0, "inside"))
            code, output = gw.sandbox_exec(["cat", sibling.name], self.wd, 20)
            self.assertEqual(code, 1)
            self.assertNotEqual(output, "outside")

    def test_host_network_is_unreachable(self):
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            probe = (f"import socket\ntry:\n    socket.create_connection(('127.0.0.1', {port}), 2)\n"
                     "    print('connected')\nexcept OSError:\n    print('blocked')\n")
            code, out = gw.sandbox_exec([sys.executable, "-"], self.wd, 20, stdin=probe)
        self.assertEqual((code, out), (0, "blocked\n"))

    def test_runaway_output_is_cut_off(self):
        code, out = self.run_sh("yes")
        self.assertNotEqual(code, 0)
        self.assertLessEqual(len(out.encode()), gw.SANDBOX_FILE_MAX)

    def test_hitting_the_size_limit_is_a_write_error_not_a_signal_death(self):
        # Death by SIGXFSZ makes the system record a core dump and the desktop
        # show a crash notice, once per unit-suite run. 153 is 128 + SIGXFSZ.
        code, out = self.run_sh("yes > big; echo rc=$?")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[-1], "rc=1", out)
        self.assertLessEqual((Path(self.wd) / "big").stat().st_size, gw.SANDBOX_FILE_MAX)

    def test_oversized_file_write_is_cut_off(self):
        code, _ = gw.sandbox_exec(
            [sys.executable, "-c", "open('big', 'wb').write(b'x' * (64 << 20))"], self.wd, 20)
        self.assertNotEqual(code, 0)
        self.assertLessEqual((Path(self.wd) / "big").stat().st_size, gw.SANDBOX_FILE_MAX)

    def test_unusable_sandbox_raises_and_runs_nothing(self):
        with mock.patch.object(gw, "_sandbox_works", return_value=False), \
                mock.patch.object(gw.subprocess, "run") as run:
            with self.assertRaises(gw.SandboxUnavailable):
                gw.sandbox_exec(["true"], self.wd, 5)
        run.assert_not_called()


class RunStampTests(unittest.TestCase):
    """new_run_dir() stamps each run with the workstation state it started in.
    The reading itself is tested in test_background_usage.py, so it is patched
    here: no nvidia-smi, no loginctl, no one-second wait."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.hooks: list = []
        self.patch(gw.atexit, "register", lambda fn, *a: self.hooks.append((fn, a)))
        self.patch(gw._workstation, "read_lock_state", lambda: "locked")
        self.take = self.patch(gw._workstation, "take", mock.Mock(return_value=[self.reading()]))

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def reading(self, gpu=784):
        return gw._workstation.Reading(gpu_other_mib=gpu, ram_other_mib=2480,
                                       cpu_other_pct=0.15, swap_used_mib=3410)

    def stamp(self, run_dir: Path) -> str:
        return (run_dir / gw.WORKSTATION_FILE).read_text()

    def run_exit_hooks(self):
        for fn, a in self.hooks:
            fn(*a)

    def manifest(self, listing, root=None):
        responses = [FakeResponse(MODELS_RESPONSE), listing]
        with mock.patch.object(gw.urllib.request, "urlopen", side_effect=responses) as opened:
            gw.preflight(["lite:think"])
            folder = gw.new_run_dir(root or self.out)
        self.assertEqual([c.args[0] for c in opened.call_args_list], [gw.MODELS_URL] * 2)
        data = json.loads((folder / "manifest.json").read_text())
        self.assertEqual(data["run_id"], folder.name)
        return data

    def test_manifest_uses_only_selected_launch_evidence(self):
        self.patch(gw, "MODELS_DIR", self.out)
        model = self.out / "lite"
        model.mkdir()
        prompt = model / "prompt.txt"
        prompt.write_text("private fixture")
        args = ["server", "--temp", "0.2", "--ctx-size", "131072", "--n-cpu-moe", "28",
                "--cache-type-k", "q4_0", "--no-mmproj-offload", "--other", "omit-me"]
        files = {"model": "base.gguf", "spec-draft-model": "draft.gguf", "mmproj": "vision.gguf"}
        for key, name in files.items():
            (model / name).write_bytes(b"fixture")
            args.extend(["--" + key, str(model / name)])
        listing = router_listing("lite", args=args)
        listing["build_info"] = "b10968-41abbfd59"
        data = self.manifest(FakeResponse(listing))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["output_class"], "scratch")
        self.assertEqual(set(data["models"]), {"lite"})
        item = data["models"]["lite"]
        self.assertEqual(item["build_info"], listing["build_info"])
        self.assertEqual(item["prompt_sha256"], hashlib.sha256(prompt.read_bytes()).hexdigest())
        self.assertEqual(item["launch"], {"temp": "0.2", "ctx-size": "131072",
                                         "n-cpu-moe": "28", "cache-type-k": "q4_0",
                                         "no-mmproj-offload": True})
        for key, name in files.items():
            self.assertEqual(item["files"][key], {"name": name, "size": 7,
                                                   "mtime_ns": (model / name).stat().st_mtime_ns})
        for private in ("private fixture", str(self.out), "omit-me", "--other"):
            self.assertNotIn(private, json.dumps(data))
        prompt.write_text("changed")
        for name in files.values():
            (model / name).write_bytes(b"replacement")
        args[2], args[6] = "0.4", "30"
        listing["build_info"] = "b11022"
        changed = self.manifest(FakeResponse(listing))["models"]["lite"]
        for key in files:
            self.assertNotEqual(changed["files"][key], item["files"][key])
        for key in ("prompt_sha256", "build_info"):
            self.assertNotEqual(changed[key], item[key])
        for key in ("temp", "n-cpu-moe"):
            self.assertNotEqual(changed["launch"][key], item["launch"][key])

    def test_manifest_unknowns_and_one_shot_snapshot(self):
        self.patch(gw, "MODELS_DIR", self.out)
        self.patch(gw, "REPO_ROOT", self.out)
        (self.out / "lite").mkdir()
        (self.out / "lite/prompt.txt").touch()
        data = self.manifest(FakeResponse(MODELS_RESPONSE), self.out / "eval/runs")
        self.assertEqual(data["output_class"], "official")
        self.assertIsNone(data["revision"])
        self.assertIsNone(data["dirty"])
        item = data["models"]["lite"]
        self.assertIsNone(item["build_info"])
        self.assertIsNone(item["launch"])
        self.assertIsNone(item["files"]["model"])
        again = gw.new_run_dir(self.out)
        self.assertEqual(json.loads((again / "manifest.json").read_text())["models"], {})
        flaky = self.manifest(OSError("unavailable"))
        self.assertIsNone(flaky["models"]["lite"]["launch"])
        self.run_exit_hooks()
        self.assertFalse(again.exists())

    def test_manifest_revision_and_result_retention(self):
        self.patch(gw, "REPO_ROOT", self.out)
        (self.out / ".git").mkdir()
        for revision, status in (("a" * 40, ""), ("b" * 40, " M eval/run-speed.py")):
            with mock.patch.object(gw.subprocess, "check_output", side_effect=[revision, status]):
                run = gw.new_run_dir(self.out)
            (run / "summary.md").touch()
            self.run_exit_hooks()
            data = json.loads((run / "manifest.json").read_text())
            self.assertEqual(data["revision"], revision)
            self.assertIs(data["dirty"], bool(status))
            self.assertNotIn("run-speed.py", json.dumps(data))

    def test_a_locked_start_is_recorded_as_the_tools_table(self):
        text = self.stamp(gw.new_run_dir(self.out))
        self.assertTrue(text.startswith(gw._workstation.HEADER + "\n| "), text)
        self.assertIn("| locked | 1 | 784 / 784 / 784 | 2480 / 2480 / 2480 | "
                      "0.15 / 0.15 / 0.15 | 3410 / 3410 / 3410 |", text)

    def test_an_in_use_start_is_recorded(self):
        self.patch(gw._workstation, "read_lock_state", lambda: "in use")
        self.assertIn("| in use | 1 |", self.stamp(gw.new_run_dir(self.out)))

    def test_one_short_reading_is_taken(self):
        gw.new_run_dir(self.out)
        self.take.assert_called_once_with(1, gw.STAMP_INTERVAL_S)

    def test_an_unreadable_gpu_and_session_are_said(self):
        self.patch(gw._workstation, "read_lock_state", lambda: "unknown")
        self.take.return_value = [self.reading(gpu=None)]
        text = self.stamp(gw.new_run_dir(self.out))
        self.assertIn("| unknown | 1 | unreadable | 2480", text)

    def test_a_failed_reading_is_said_and_the_run_still_starts(self):
        self.take.side_effect = OSError("no /proc here")
        run_dir = gw.new_run_dir(self.out)
        self.assertTrue(run_dir.is_dir())
        text = self.stamp(run_dir)
        self.assertIn("not read", text)
        self.assertIn("no /proc here", text)
        self.assertNotIn("| locked |", text)

    def test_an_aborted_run_leaves_no_stamp_behind(self):
        run_dir = gw.new_run_dir(self.out)
        (run_dir / "code" / "qwen").mkdir(parents=True)
        self.run_exit_hooks()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_run_with_results_keeps_its_stamp(self):
        run_dir = gw.new_run_dir(self.out)
        (run_dir / "code").mkdir()
        (run_dir / "code" / "summary.md").write_text("# Coding benchmark\n")
        self.run_exit_hooks()
        self.assertTrue((run_dir / gw.WORKSTATION_FILE).is_file())
        self.assertTrue((run_dir / "code" / "summary.md").is_file())


class PairedNoteTests(unittest.TestCase):
    """Two models on the same tasks are a paired comparison: count the tasks one
    wins, not two separate pass rates."""

    def counts(self, **tasks) -> dict:
        return dict(tasks)

    def test_one_sided_result_reports_the_exact_sign_test(self):
        a = {f"t{i}": (3, 3) for i in range(6)}
        b = {f"t{i}": (0, 3) for i in range(6)}
        note = gw.paired_note("qwen4", a, "qwen", b)
        self.assertIn("`qwen4` against `qwen`", note)
        self.assertIn("6 won, 0 lost, 0 tied", note)
        self.assertIn("p = 0.031", note)          # 2 * 0.5**6
        self.assertNotIn("cannot reach", note)

    def test_mixed_result_names_the_tasks(self):
        a = self.counts(a=(3, 3), b=(2, 3), c=(3, 3), d=(0, 3), e=(1, 3), f=(3, 3))
        b = self.counts(a=(0, 3), b=(1, 3), c=(2, 3), d=(3, 3), e=(1, 3), f=(3, 3))
        note = gw.paired_note("x", a, "y", b)
        self.assertIn("3 won, 1 lost, 2 tied", note)
        self.assertIn("p = 0.625", note)          # 2 * (1 + 4) / 16
        self.assertIn("Won: a, b, c.", note)
        self.assertIn("Lost: d.", note)
        self.assertIn("cannot reach p < 0.05", note)

    def test_all_ties_say_no_task_separates_them(self):
        same = self.counts(a=(3, 3), b=(0, 3), c=(1, 3))
        note = gw.paired_note("x", same, "y", dict(same))
        self.assertIn("0 won, 0 lost, 3 tied", note)
        self.assertIn("No task separates them", note)
        self.assertNotIn("p =", note)

    def test_one_task_is_a_count_not_a_verdict(self):
        note = gw.paired_note("x", {"a": (1, 1)}, "y", {"a": (0, 1)})
        self.assertIn("1 won, 0 lost, 0 tied", note)
        self.assertIn("p = 1.000", note)
        self.assertIn("cannot reach p < 0.05", note)

    def test_no_shared_task_gives_no_note(self):
        self.assertEqual(gw.paired_note("x", {}, "y", {}), "")
        self.assertEqual(gw.paired_note("x", {"a": (1, 1)}, "y", {"b": (1, 1)}), "")

    def test_a_task_one_model_never_attempted_is_left_out(self):
        note = gw.paired_note("x", {"a": (1, 1), "b": (1, 1)}, "y", {"a": (0, 1), "b": (0, 0)})
        self.assertIn("1 won, 0 lost, 0 tied", note)

    def test_unequal_attempts_compare_pass_rates(self):
        note = gw.paired_note("x", {"a": (2, 2), "b": (1, 2)}, "y", {"a": (2, 3), "b": (2, 4)})
        self.assertIn("1 won, 0 lost, 1 tied", note)

    def test_section_needs_two_models_and_uses_the_top_two(self):
        one = ("x", {"a": (1, 1)})
        self.assertEqual(gw.head_to_head_section([]), [])
        self.assertEqual(gw.head_to_head_section([one]), [])
        lines = gw.head_to_head_section([one, ("y", {"a": (0, 1)}), ("z", {"a": (1, 1)})])
        self.assertEqual(lines[:3], ["", "### Head to head", ""])
        self.assertIn("`x` against `y`", lines[3])
        self.assertNotIn("`z`", "\n".join(lines))

    def test_section_is_absent_when_the_top_two_share_no_task(self):
        self.assertEqual(gw.head_to_head_section([("x", {}), ("y", {})]), [])


class HeadToHeadInSummaries(unittest.TestCase):
    """Each runner's summary carries the readout for its top two models. `win`
    passes both tasks and `lose` passes only the first, one attempt each."""

    EXPECT = ("`win` against `lose`", "1 won, 0 lost, 1 tied", "Won: t2.")

    def load(self, filename: str):
        from test_failure_paths import load_runner
        return load_runner(filename)

    def summary(self, write) -> str:
        with tempfile.TemporaryDirectory() as td, mock.patch("builtins.print"):
            write(Path(td))
            return (Path(td) / "summary.md").read_text()

    def check(self, text: str) -> None:
        self.assertIn("### Head to head", text)
        body = text.split("### Head to head", 1)[1].split("\n### ", 1)[0]
        for want in self.EXPECT:
            self.assertIn(want, body)

    def rows(self, flag: str, **extra) -> dict:
        """{model: [row for t1, row for t2]} with `flag` as the pass field."""
        base = {"ok": True, "elapsed_s": 1.0, "tok_per_s": 50.0, **extra}
        return {"lose": [{**base, "task": "t1", flag: True}, {**base, "task": "t2", flag: False}],
                "win": [{**base, "task": "t1", flag: True}, {**base, "task": "t2", flag: True}]}

    def by_task(self, rows: dict) -> dict:
        return {m: {r["task"]: [r] for r in rs} for m, rs in rows.items()}

    def test_code(self):
        runner = self.load("run-code.py")
        tasks = [argparse.Namespace(name="t1"), argparse.Namespace(name="t2")]
        self.check(self.summary(lambda d: runner.write_summary(d, self.rows("passed"), tasks, 1)))

    def test_content(self):
        runner = self.load("run-content.py")
        tasks = [argparse.Namespace(key="t1"), argparse.Namespace(key="t2")]
        rows = self.rows("clean", words=200)
        self.check(self.summary(lambda d: runner.write_summary(d, rows, tasks, 1)))

    def test_json(self):
        runner = self.load("run-json.py")
        tasks = [argparse.Namespace(key="t1"), argparse.Namespace(key="t2")]
        args = argparse.Namespace(attempts=1, context_pressure="normal", position="default",
                                  num_ctx=65536)
        rows = self.rows("facts_ok", valid_json=True, schema_ok=True, n_pass=1, n_checks=1,
                         prompt_tokens=6000)
        self.check(self.summary(
            lambda d: runner.write_summary(d, self.by_task(rows), args, tasks)))

    def test_tools(self):
        runner = self.load("run-tools.py")
        tasks = [argparse.Namespace(key=k, results=None, why="w") for k in ("t1", "t2")]
        rows = self.rows("passed", reasons=[])
        self.check(self.summary(lambda d: runner.write_summary(
            d, self.by_task(rows), argparse.Namespace(attempts=1), tasks)))

    def test_agent(self):
        runner = self.load("run-agent.py")
        tasks = [argparse.Namespace(key=k, why="w") for k in ("t1", "t2")]
        rows = self.rows("passed", steps=3, bad_calls=0, prompt_tokens=2000, tests_ok=True,
                         reason="pass")
        self.check(self.summary(lambda d: runner.write_summary(d, rows, tasks, 1, 30)))


class PositiveIntTests(unittest.TestCase):
    """--attempts 0 used to run nothing and write a summary reading "(all failed)"."""

    def test_one_is_accepted(self):
        self.assertEqual(gw.positive_int("1"), 1)

    def test_larger_values_are_accepted(self):
        self.assertEqual(gw.positive_int("12"), 12)

    def test_zero_is_rejected_with_a_clear_message(self):
        with self.assertRaises(argparse.ArgumentTypeError) as cm:
            gw.positive_int("0")
        self.assertIn("at least 1", str(cm.exception))

    def test_negative_is_rejected(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            gw.positive_int("-3")

    def test_non_integer_is_rejected(self):
        with self.assertRaises(argparse.ArgumentTypeError) as cm:
            gw.positive_int("two")
        self.assertIn("'two'", str(cm.exception))

    def test_argparse_turns_it_into_a_usage_error(self):
        ap = argparse.ArgumentParser(prog="run-x.py")
        ap.add_argument("--attempts", type=gw.positive_int, default=3)
        with mock.patch.object(sys, "stderr", io.StringIO()) as err, \
                self.assertRaises(SystemExit) as cm:
            ap.parse_args(["--attempts", "0"])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("--attempts", err.getvalue())


if __name__ == "__main__":
    unittest.main()
