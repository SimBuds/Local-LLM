#!/usr/bin/env python3
"""
Unit tests for scripts/agent, the terminal chat with file tools. No live server:
the model call is a scripted stand-in. The file tools run in the real bwrap
sandbox and skip, visibly, where it cannot start. Run with:

    python3 -m unittest eval/test_agent_chat.py -v

AGENT_SRC points the tests at a scratch copy of scripts/agent (inside a copy of
the repo tree) for a mutation run, so the tracked file is never rewritten.
"""

from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPT = Path(os.environ.get("AGENT_SRC", REPO / "scripts" / "agent"))
_loader = importlib.machinery.SourceFileLoader("agent_cli", str(SCRIPT))
_spec = importlib.util.spec_from_loader("agent_cli", _loader)
cli = importlib.util.module_from_spec(_spec)
_loader.exec_module(cli)
gw = cli.gw

META = {"prompt_eval_count": 500, "eval_count": 20, "eval_duration": 1e9}
N_CTX = 131072


def call(name: str, call_id: str = "c1", ok: bool = True, **arguments) -> dict:
    """A parsed tool call in the shape _gateway.chat() returns."""
    return {"id": call_id, "name": name, "arguments": arguments, "arguments_ok": ok,
            "arguments_raw": "{}"}


def reply(*calls: dict, text: str = "", meta: dict | None = None) -> tuple:
    return text, list(calls), dict(meta or META)


def scripted(script: list):
    """A stand-in for the model call that plays `script` in order.

    run_loop goes on appending to the list it sent, so a mock's own record of the
    call would show the later messages too. `sent` holds a copy made at the call.
    """
    replies = iter(script)

    def fake_chat(name, messages, *args, **kwargs):
        fake.sent.append([dict(m) for m in messages])
        result = next(replies)
        if isinstance(result, BaseException):
            raise result
        return result

    fake = mock.Mock(side_effect=fake_chat)
    fake.sent = []
    return fake


class WorkspaceCase(unittest.TestCase):
    """A workspace folder beside an outside folder the tools must never reach."""

    def setUp(self):
        if not gw._sandbox_works():
            self.skipTest("bwrap is not usable on this machine")
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name).resolve()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.outside = self.tmp / "outside.txt"
        self.outside.write_text("SECRET\n", encoding="utf-8")

    def run_tool(self, name: str, ok: bool = True, **arguments) -> tuple[str, bool]:
        return cli.execute_call(call(name, ok=ok, **arguments), str(self.ws))

    def chat(self, script: list, message: str = "hello", history: list | None = None):
        """One turn against a scripted model. Returns (history, stdout, stderr, the chat mock)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.agent, "chat", scripted(script)) as chat, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            new = cli.turn("lite", False, message, history if history is not None else [],
                           str(self.ws), N_CTX)
        return new, out.getvalue(), err.getvalue(), chat


class FileToolTests(WorkspaceCase):
    def test_write_then_read_returns_the_same_text(self):
        result, ok = self.run_tool("write_file", path="notes.txt", content="one\ntwo\n")
        self.assertEqual((result.strip(), ok), ("wrote 8 bytes to notes.txt", True))
        self.assertEqual((self.ws / "notes.txt").read_text(), "one\ntwo\n")
        self.assertEqual(self.run_tool("read_file", path="notes.txt"), ("one\ntwo\n", True))

    def test_write_creates_missing_folders(self):
        self.run_tool("write_file", path="a/b/c.txt", content="x")
        self.assertEqual((self.ws / "a" / "b" / "c.txt").read_text(), "x")

    def test_write_replaces_the_whole_file(self):
        (self.ws / "f.txt").write_text("a long earlier text")
        self.run_tool("write_file", path="f.txt", content="new")
        self.assertEqual((self.ws / "f.txt").read_text(), "new")

    def test_empty_content_writes_an_empty_file(self):
        result, ok = self.run_tool("write_file", path="empty.txt", content="")
        self.assertTrue(ok)
        self.assertIn("wrote 0 bytes", result)
        self.assertEqual((self.ws / "empty.txt").read_bytes(), b"")

    def test_list_shows_files_with_sizes_and_folders_with_a_slash(self):
        (self.ws / "b.txt").write_text("12345")
        (self.ws / "sub").mkdir()
        result, ok = self.run_tool("list_files")
        self.assertTrue(ok)
        self.assertEqual(result.splitlines(), ["b.txt  (5 bytes)", "sub/"])

    def test_list_of_an_empty_folder_says_so(self):
        self.assertEqual(self.run_tool("list_files", path=".")[0].strip(), "[empty folder]")

    def test_list_is_cut_at_the_limit_and_says_how_many_are_hidden(self):
        for i in range(cli.LIST_MAX + 3):
            (self.ws / f"f{i:04d}").touch()
        lines = self.run_tool("list_files")[0].splitlines()
        self.assertEqual(len(lines), cli.LIST_MAX + 1)
        self.assertEqual(lines[-1], "[3 more not shown]")

    def test_list_of_a_missing_folder_or_a_file_is_an_error(self):
        (self.ws / "f.txt").touch()
        self.assertEqual(self.run_tool("list_files", path="nope")[0], "error: nope does not exist")
        self.assertEqual(self.run_tool("list_files", path="f.txt")[0], "error: f.txt is not a folder")

    def test_missing_file_and_folder_given_as_file_are_plain_errors(self):
        (self.ws / "sub").mkdir()
        self.assertEqual(self.run_tool("read_file", path="nope.txt"),
                         ("error: nope.txt does not exist", True))
        self.assertEqual(self.run_tool("read_file", path="sub")[0],
                         "error: sub is a folder, not a file")
        self.assertEqual(self.run_tool("write_file", path="sub", content="x")[0],
                         "error: sub is a folder, not a file")

    def test_file_at_the_size_limit_reads_and_one_byte_over_is_refused(self):
        (self.ws / "at.txt").write_text("a" * cli.READ_MAX)
        (self.ws / "over.txt").write_text("a" * (cli.READ_MAX + 1))
        self.assertEqual(len(self.run_tool("read_file", path="at.txt")[0]), cli.READ_MAX)
        self.assertEqual(self.run_tool("read_file", path="over.txt")[0],
                         f"error: over.txt is {cli.READ_MAX + 1} bytes, "
                         f"over the {cli.READ_MAX} byte limit")

    def test_binary_files_are_refused(self):
        (self.ws / "nul.bin").write_bytes(b"abc\x00def")
        (self.ws / "bad.bin").write_bytes(b"\xff\xfe\xfa")
        for name in ("nul.bin", "bad.bin"):
            self.assertEqual(self.run_tool("read_file", path=name)[0],
                             f"error: {name} is not a text file")


class BoundaryTests(WorkspaceCase):
    """Nothing outside the workspace is read or changed, whatever path the model gives."""

    def assert_untouched(self):
        self.assertEqual(self.outside.read_text(), "SECRET\n")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["outside.txt", "ws"])

    def test_dotdot_paths_are_refused_before_anything_runs(self):
        with mock.patch.object(gw, "sandbox_exec") as run:
            for path in ("../outside.txt", "a/../../outside.txt", ".."):
                for tool, extra in (("read_file", {}), ("write_file", {"content": "x"}),
                                    ("list_files", {})):
                    result, ok = self.run_tool(tool, path=path, **extra)
                    self.assertIn("leads outside the workspace", result)
                    self.assertFalse(ok)
            run.assert_not_called()
        self.assert_untouched()

    def test_absolute_paths_are_refused_before_anything_runs(self):
        with mock.patch.object(gw, "sandbox_exec") as run:
            result, ok = self.run_tool("read_file", path=str(self.outside))
            self.assertIn("absolute path", result)
            self.assertFalse(ok)
            self.run_tool("write_file", path=str(self.tmp / "new.txt"), content="x")
            run.assert_not_called()
        self.assert_untouched()

    def test_symlink_to_a_file_outside_cannot_be_read_or_written(self):
        (self.ws / "link").symlink_to(self.outside)
        result, _ = self.run_tool("read_file", path="link")
        self.assertTrue(result.startswith("error:"), result)
        self.assertNotIn("SECRET", result)
        result, _ = self.run_tool("write_file", path="link", content="changed")
        self.assertTrue(result.startswith("error:"), result)
        self.assert_untouched()

    def test_symlink_to_a_folder_outside_cannot_be_listed_or_written_into(self):
        (self.ws / "up").symlink_to(self.tmp)
        self.assertTrue(self.run_tool("list_files", path="up")[0].startswith("error:"))
        result, _ = self.run_tool("write_file", path="up/new.txt", content="x")
        self.assertTrue(result.startswith("error:"), result)
        self.assert_untouched()

    def test_write_through_a_link_to_the_sandbox_tmp_is_refused_not_lost(self):
        # /tmp exists inside the sandbox as a throwaway. Without the path check
        # the write would report success and keep nothing.
        (self.ws / "t").symlink_to("/tmp")
        result, _ = self.run_tool("write_file", path="t/x.txt", content="x")
        self.assertEqual(result, "error: t/x.txt leads outside the workspace")

    def test_symlink_to_a_system_file_is_refused(self):
        (self.ws / "os").symlink_to("/usr/lib/os-release")
        self.assertEqual(self.run_tool("read_file", path="os")[0],
                         "error: os leads outside the workspace")

    def test_symlink_that_stays_inside_the_workspace_works(self):
        (self.ws / "real.txt").write_text("inside")
        (self.ws / "alias").symlink_to("real.txt")
        self.assertEqual(self.run_tool("read_file", path="alias"), ("inside", True))

    def test_code_planted_in_the_workspace_never_runs(self):
        # HOME is the workspace inside the sandbox, so Python would load a
        # usercustomize module from its user site folder there. The model can
        # write that file with write_file, which would give it code to run on
        # the next tool call. The helper starts isolated, so nothing loads.
        site = (self.ws / ".local" / "lib"
                / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages")
        planted = "open('ran.txt', 'w').write('planted code ran')\n"
        self.run_tool("write_file", path=str(site.relative_to(self.ws) / "usercustomize.py"),
                      content=planted)
        (self.ws / "sitecustomize.py").write_text(planted)
        self.assertTrue((site / "usercustomize.py").exists())
        for tool, extra in (("list_files", {}), ("read_file", {"path": "sitecustomize.py"}),
                            ("write_file", {"path": "x.txt", "content": "x"})):
            self.run_tool(tool, **extra)
        self.assertFalse((self.ws / "ran.txt").exists())


class BadCallTests(WorkspaceCase):
    def assert_nothing_ran(self, c: dict, expect: str):
        with mock.patch.object(gw, "sandbox_exec") as run:
            result, ok = cli.execute_call(c, str(self.ws))
        self.assertIn(expect, result)
        self.assertFalse(ok)
        run.assert_not_called()

    def test_unknown_tool_names_the_real_ones(self):
        self.assert_nothing_ran(call("bash", command="ls"), "unknown tool 'bash'")
        self.assert_nothing_ran(call("bash", command="ls"), "list_files, read_file, write_file")

    def test_malformed_arguments_do_nothing(self):
        self.assert_nothing_ran(call("read_file", ok=False), "must be a JSON object")

    def test_missing_or_wrong_typed_arguments_do_nothing(self):
        self.assert_nothing_ran(call("read_file"), "non-empty string")
        self.assert_nothing_ran(call("read_file", path=""), "non-empty string")
        self.assert_nothing_ran(call("read_file", path=7), "non-empty string")
        self.assert_nothing_ran(call("write_file", path="a.txt"), 'needs a string "content"')
        self.assert_nothing_ran(call("write_file", path="a.txt", content=5),
                                'needs a string "content"')


class CheckWorkspaceTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name).resolve()
        self.home = self.tmp / "home" / "casey"
        self.home.mkdir(parents=True)
        patcher = mock.patch.object(cli.Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def refused(self, path: Path) -> str:
        with self.assertRaises(SystemExit) as cm:
            cli.check_workspace(str(path))
        return str(cm.exception)

    def test_folder_inside_home_is_accepted_as_an_absolute_path(self):
        ws = self.home / "work"
        ws.mkdir()
        self.assertEqual(cli.check_workspace(str(ws)), str(ws))

    def test_folder_outside_home_is_accepted(self):
        ws = self.tmp / "elsewhere"
        ws.mkdir()
        self.assertEqual(cli.check_workspace(str(ws)), str(ws))

    def test_missing_folder_is_refused(self):
        self.assertIn("does not exist", self.refused(self.home / "nope"))

    def test_a_file_is_refused(self):
        f = self.home / "f.txt"
        f.touch()
        self.assertIn("is not a folder", self.refused(f))

    def test_home_itself_is_refused(self):
        self.assertIn("home folder", self.refused(self.home))

    def test_a_folder_that_holds_home_is_refused(self):
        self.assertIn("home folder", self.refused(self.tmp / "home"))
        self.assertIn("home folder", self.refused(Path("/")))

    def test_a_link_to_home_is_refused(self):
        link = self.tmp / "link"
        link.symlink_to(self.home)
        self.assertIn("home folder", self.refused(link))


class RunLoopHistoryTests(unittest.TestCase):
    """run_loop carries on from an earlier conversation only when given one."""

    def loop(self, **extra):
        with mock.patch.object(cli.agent, "chat", side_effect=[reply(text="ok")]) as chat:
            out = cli.agent.run_loop("lite", False, "now", cli.TOOLS, "SYS", lambda c: ("", True),
                                     {}, 300, 1e18, N_CTX, 5, **extra)
        return out, chat

    def test_without_history_the_request_is_the_instruction_alone(self):
        for extra in ({}, {"history": None}, {"history": []}):
            out, chat = self.loop(**extra)
            self.assertEqual(out["messages"], [{"role": "user", "content": "now"},
                                               {"role": "assistant", "content": "ok"}])
            self.assertEqual(chat.call_count, 1)

    def test_history_comes_first_and_is_not_changed(self):
        earlier = [{"role": "user", "content": "before"}, {"role": "assistant", "content": "yes"}]
        snapshot = [dict(m) for m in earlier]
        out, chat = self.loop(history=earlier)
        self.assertEqual(out["messages"][:2], snapshot)
        self.assertEqual(out["messages"][2], {"role": "user", "content": "now"})
        self.assertEqual(earlier, snapshot)
        self.assertEqual(len(earlier), 2)


class TurnTests(WorkspaceCase):
    def test_answer_with_no_tool_is_printed_and_kept(self):
        history, out, _, chat = self.chat([reply(text="Hi Casey.")])
        self.assertEqual(out, "Hi Casey.\n")
        self.assertEqual(history, [{"role": "user", "content": "hello"},
                                   {"role": "assistant", "content": "Hi Casey."}])
        kwargs = chat.call_args.kwargs
        self.assertEqual(kwargs["system"], cli.PROMPT)
        self.assertEqual([t["function"]["name"] for t in kwargs["tools"]],
                         ["list_files", "read_file", "write_file"])

    def test_write_request_leaves_the_file_and_shows_the_call(self):
        script = [reply(call("write_file", path="todo.txt", content="milk\n")),
                  reply(text="Saved.")]
        history, out, err, _ = self.chat(script, "save a todo")
        self.assertEqual((self.ws / "todo.txt").read_text(), "milk\n")
        self.assertEqual(out, "Saved.\n")
        self.assertIn("[write_file todo.txt] wrote 5 bytes to todo.txt", err)
        self.assertEqual([m["role"] for m in history], ["user", "assistant", "tool", "assistant"])

    def test_read_result_reaches_the_model_and_only_its_size_is_shown(self):
        (self.ws / "n.txt").write_text("private text\n")
        history, _, err, _ = self.chat([reply(call("read_file", path="n.txt")), reply(text="ok")])
        self.assertEqual(history[2]["content"], "private text\n")
        self.assertIn("[read_file n.txt] 13 characters", err)
        self.assertNotIn("private text", err)

    def test_second_message_carries_the_first_turn(self):
        first, _, _, _ = self.chat([reply(text="one")], "first")
        _, _, _, chat = self.chat([reply(text="two")], "second", history=first)
        self.assertEqual([m["content"] for m in chat.sent[0]], ["first", "one", "second"])

    def test_tool_error_goes_back_to_the_model_and_the_turn_goes_on(self):
        script = [reply(call("read_file", path="../outside.txt")), reply(text="I cannot.")]
        history, out, err, _ = self.chat(script)
        self.assertIn("leads outside the workspace", history[2]["content"])
        self.assertIn("error:", err)
        self.assertEqual(out, "I cannot.\n")

    def assert_turn_dropped(self, script: list, expect: str, **patches):
        earlier = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
        with contextlib.ExitStack() as stack:
            for attr, value in patches.items():
                stack.enter_context(mock.patch.object(cli, attr, value))
            history, out, err, _ = self.chat(script, history=earlier)
        self.assertIs(history, earlier)
        self.assertEqual(len(earlier), 2)
        self.assertEqual(out, "")
        self.assertIn(expect, err)
        self.assertIn("not kept", err)

    def test_generation_timeout_drops_the_turn_and_says_so(self):
        self.assert_turn_dropped([TimeoutError("timed out")], "did not answer within")

    def test_router_failure_drops_the_turn_and_says_so(self):
        self.assert_turn_dropped([urllib.error.URLError("refused")], "router did not answer")

    def test_step_cap_drops_the_turn_and_says_so(self):
        loop = [reply(call("list_files")) for _ in range(2)]
        self.assert_turn_dropped(loop, "used all 2 steps", MAX_STEPS=2,
                                 STOPPED={**cli.STOPPED, "step-cap": "used all 2 steps"})

    def test_full_context_drops_the_turn_and_points_at_new(self):
        full = reply(call("list_files"), meta={**META, "prompt_eval_count": N_CTX})
        self.assert_turn_dropped([full], "/new")

    def test_files_written_in_a_dropped_turn_stay(self):
        script = [reply(call("write_file", path="kept.txt", content="x")), TimeoutError("slow")]
        self.assert_turn_dropped(script, "Files it wrote are still there")
        self.assertTrue((self.ws / "kept.txt").exists())


class MainTests(WorkspaceCase):
    """The command from its arguments to its exit code, with the router stood in."""

    def run_main(self, typed: str, script: list | None = None, argv: list | None = None,
                 **patches):
        defaults = {"preflight": mock.Mock(), "require_ctx": mock.Mock(return_value={"lite": N_CTX})}
        out, err = io.StringIO(), io.StringIO()
        code: int | str | None
        with contextlib.ExitStack() as stack:
            for attr, value in {**defaults, **patches}.items():
                stack.enter_context(mock.patch.object(gw, attr, value))
            chat = stack.enter_context(
                mock.patch.object(cli.agent, "chat", scripted(script or [])))
            stack.enter_context(mock.patch.object(
                sys, "argv", argv or ["agent", "--workspace", str(self.ws), "--model", "lite"]))
            stack.enter_context(mock.patch.object(sys, "stdin", io.StringIO(typed)))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            try:
                code = cli.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue(), chat

    def test_end_of_input_exits_zero_without_a_model_call(self):
        code, _, _, chat = self.run_main("")
        self.assertEqual(code, 0)
        chat.assert_not_called()

    def test_quit_exits_zero_and_later_lines_are_not_sent(self):
        code, _, _, chat = self.run_main("/quit\nhello\n")
        self.assertEqual(code, 0)
        chat.assert_not_called()

    def test_empty_lines_are_ignored(self):
        code, out, _, chat = self.run_main("\n   \nhello\n", [reply(text="Hi.")])
        self.assertEqual(code, 0)
        self.assertEqual(chat.call_count, 1)
        self.assertIn("Hi.", out)

    def test_two_messages_share_one_conversation(self):
        _, _, _, chat = self.run_main("first\nsecond\n", [reply(text="one"), reply(text="two")])
        self.assertEqual([m["content"] for m in chat.sent[1]], ["first", "one", "second"])

    def test_new_clears_the_conversation(self):
        _, _, err, chat = self.run_main("first\n/new\nsecond\n",
                                        [reply(text="one"), reply(text="two")])
        self.assertEqual([m["content"] for m in chat.sent[1]], ["second"])
        self.assertIn("New conversation.", err)

    def test_the_model_runs_under_its_router_name_and_think_spec(self):
        _, _, _, chat = self.run_main(
            "hi\n", [reply(text="x")],
            argv=["agent", "--workspace", str(self.ws), "--model", "lite:think"],
            require_ctx=mock.Mock(return_value={"lite:think": N_CTX}))
        self.assertEqual(chat.call_args.args[0], "lite")
        self.assertIs(chat.call_args.kwargs["think"], True)

    def test_router_down_exits_with_one_message_before_any_model_call(self):
        down = mock.Mock(side_effect=SystemExit("ERROR: no llama-server router"))
        code, _, _, chat = self.run_main("hello\n", preflight=down)
        self.assertEqual(code, "ERROR: no llama-server router")
        chat.assert_not_called()

    def test_short_context_exits_before_any_model_call(self):
        short = mock.Mock(side_effect=SystemExit("ERROR: served context below"))
        code, _, _, chat = self.run_main("hello\n", require_ctx=short)
        self.assertEqual(code, "ERROR: served context below")
        chat.assert_not_called()

    def test_model_that_cannot_load_exits_with_one_line(self):
        for exc in (gw.LoadFailed("no n_ctx"), urllib.error.URLError("refused"), TimeoutError("slow")):
            code, _, _, chat = self.run_main("hello\n", require_ctx=mock.Mock(side_effect=exc))
            self.assertTrue(str(code).startswith("ERROR: could not load lite:"), code)
            chat.assert_not_called()

    def test_sandbox_that_cannot_start_exits_before_any_model_call(self):
        broken = mock.Mock(side_effect=gw.SandboxUnavailable("bwrap missing"))
        check = mock.Mock()
        code, _, _, chat = self.run_main("hello\n", sandbox_exec=broken, require_ctx=check)
        self.assertEqual(code, "ERROR: the file tools need a working sandbox.\n  bwrap missing")
        check.assert_not_called()
        chat.assert_not_called()

    def test_refused_workspace_exits_before_the_router_is_asked(self):
        pre = mock.Mock()
        code, _, _, _ = self.run_main(
            "hello\n", preflight=pre,
            argv=["agent", "--workspace", str(self.ws / "missing"), "--model", "lite"])
        self.assertIn("does not exist", str(code))
        pre.assert_not_called()

    def test_workspace_is_required(self):
        code, _, err, _ = self.run_main("", argv=["agent"])
        self.assertEqual(code, 2)
        self.assertIn("--workspace", err)


if __name__ == "__main__":
    unittest.main()
