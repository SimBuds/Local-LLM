#!/usr/bin/env python3
"""
`./add-model` writes a build-* script for a GGUF that is already staged. These
tests drive the real script with subprocess against a temporary GGUF_DIR of
synthetic headers, so nothing here reads a real model or starts a server.

The MTP check is the reason this is tested rather than eyeballed: a wrong
spec-type makes the Phase 24 fit probe size the card for the wrong model, and
the error only shows up as a CUDA out-of-memory much later. Real discriminator,
measured 2026-09-15 across the four staged GGUFs: an MTP build carries a
`<arch>.nextn_predict_layers` metadata key and `blk.N.nextn.*` tensors, and a
non-MTP build carries neither. Grepping the file for the string "mtp" does not
work: gemma4-26b (no MTP) has 4 such byte sequences and granite4.2 has 9.

Run with:

    python3 -m unittest eval/test_add_model.py -v
"""

from __future__ import annotations

import http.server
import json
import os
import re
import runpy
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Which add-model to exercise. Overridable so a mutation harness can point the
# suite at a scratch copy instead of rewriting the tracked file in the working
# tree. On 2026-09-15 a harness that mutated the tracked file in place was caught
# mid-run by a commit, and the injected bug landed in history.
ADD_MODEL = Path(os.environ.get("ADD_MODEL_SRC", REPO / "add-model"))

# GGUF value type ids, from the format spec.
T_UINT32 = 4
T_STRING = 8


def _u64(n: int) -> bytes:
    return struct.pack("<Q", n)


def _gguf_string(s: str) -> bytes:
    raw = s.encode("utf-8")
    return _u64(len(raw)) + raw


def write_gguf(path: Path, arch: str = "testarch", mtp: bool = False) -> None:
    """Write a header-only GGUF: valid magic, version, and metadata, no tensors.

    add-model only ever reads the metadata block, so a file with zero tensors
    exercises the same code path as a 21 GB model.
    """
    kv: list[bytes] = []

    def add_string(key: str, value: str) -> None:
        kv.append(_gguf_string(key) + struct.pack("<I", T_STRING) + _gguf_string(value))

    def add_u32(key: str, value: int) -> None:
        kv.append(_gguf_string(key) + struct.pack("<I", T_UINT32) + struct.pack("<I", value))

    add_string("general.architecture", arch)
    add_string("general.name", path.stem)
    if mtp:
        add_u32(f"{arch}.nextn_predict_layers", 1)

    body = b"GGUF" + struct.pack("<I", 3) + _u64(0) + _u64(len(kv)) + b"".join(kv)
    path.write_bytes(body)


class FakeHttp(http.server.ThreadingHTTPServer):
    """Every HTTP request add-model makes, served from canned values.

    Runs as the subprocess's http_proxy, so the request line carries the full URL
    the script asked for (router or HuggingFace) and tests assert on it unchanged.
    It replaced a fake `curl` on PATH when add-model moved to urllib on
    2026-11-11. With no body configured nothing answers: the connection closes
    without a response, which is what a stopped router looks like.
    """

    body: str | None = None
    code: int = 200
    urls: Path | None = None

    def __init__(self):
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if server.urls is not None:
                    with open(server.urls, "a", encoding="utf-8") as f:
                        f.write(self.path + "\n")
                if server.body is None:
                    self.close_connection = True
                    return
                raw = server.body.encode("utf-8")
                self.send_response(server.code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)

    def configure(self, env: dict[str, str]) -> None:
        """FAKE_BODY, FAKE_CODE and FAKE_URLS, the knobs the fake curl read."""
        self.body = env.get("FAKE_BODY")
        code = env.get("FAKE_CODE", "200")
        if code == "000":
            self.body = None
        self.code = int(code) if code != "000" else 200
        self.urls = Path(env["FAKE_URLS"]) if "FAKE_URLS" in env else None


class AddModelTestCase(unittest.TestCase):
    """Base: a temp GGUF_DIR and a temp repo root holding copies of the builders."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.gguf_dir = root / "gguf"
        self.gguf_dir.mkdir()
        self.repo = root / "repo"
        self.repo.mkdir()

        # A working tree that looks like the real one: the script under test,
        # the shared assembly it references, and one builder that claims a GGUF.
        for name, src in (("add-model", ADD_MODEL), ("build-common.sh", REPO / "build-common.sh"),
                          ("server.ini", REPO / "server.ini")):
            if src.exists():
                dst = self.repo / name
                dst.write_bytes(src.read_bytes())
                dst.chmod(0o755)
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "_probe.py").write_bytes(
            (REPO / "scripts" / "_probe.py").read_bytes())

        self.http = FakeHttp()
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

        write_gguf(self.gguf_dir / "claimed.gguf")
        write_gguf(self.gguf_dir / "free-plain.gguf")
        write_gguf(self.gguf_dir / "free-mtp.gguf", arch="qwen35", mtp=True)
        write_gguf(self.gguf_dir / "vision.mmproj.gguf")
        # bartowski and unsloth name projectors with the word first.
        write_gguf(self.gguf_dir / "mmproj-Vision-F16.gguf")

        (self.repo / "build-taken").write_text(
            '#!/usr/bin/env bash\nset -euo pipefail\nMODEL_NAME="taken"\n'
            'BASE_MODEL="claimed.gguf"\nLOAD=()\n'
            'source "$(dirname "${BASH_SOURCE[0]}")/build-common.sh"\n'
        )
        (self.repo / "build-taken").chmod(0o755)
        self.addCleanup(self.tmp.cleanup)

    def run_add_model(self, stdin: str = "", args: list[str] | None = None,
                      probe: bool = False, env_extra: dict[str, str] | None = None):
        """Run the script. Probing is off unless a test asks for it.

        The fixtures are header-only GGUFs with no tensors, so a real probe would
        start a real llama-server against a file with no weights. Tests that want
        the probe path put a fake llama-server on PATH and pass probe=True.
        """
        args = list(args or [])
        if not probe and "--no-probe" not in args:
            args = ["--no-probe", *args]
        # A dead port, so the probe's busy-router check never reads the live
        # service on 8080. Tests that want a busy router put a fake curl on PATH.
        env = dict(os.environ, GGUF_DIR=str(self.gguf_dir), LLM_URL="http://127.0.0.1:9")
        # Every request goes to the fake, never the network: plain http through
        # it as a proxy, and HuggingFace on http so it takes the proxy too.
        for var in ("no_proxy", "NO_PROXY", "https_proxy", "HTTPS_PROXY"):
            env.pop(var, None)
        proxy = f"http://127.0.0.1:{self.http.server_address[1]}"
        env.update(http_proxy=proxy, HTTP_PROXY=proxy,
                   HF_API="http://huggingface.co/api/models")
        env.update(env_extra or {})
        self.http.configure(env_extra or {})
        return subprocess.run(
            [str(self.repo / "add-model"), *args],
            input=stdin, capture_output=True, text=True, env=env, cwd=self.repo, timeout=60,
        )

    def meminfo_fixture(self, text: str) -> Path:
        # Only the temporary script reads this file. No production bypass.
        info = Path(self.tmp.name) / "meminfo"
        info.write_text(text)
        script = self.repo / "add-model"
        script.write_text(script.read_text().replace("/proc/meminfo", str(info)))
        return info

    def builder(self, name: str) -> str:
        return (self.repo / f"build-{name}").read_text()


class MenuTests(AddModelTestCase):
    def test_menu_offers_unclaimed_ggufs_only(self):
        r = self.run_add_model(stdin="1\nnewmodel\n")
        self.assertIn("free-plain.gguf", r.stdout)
        self.assertIn("free-mtp.gguf", r.stdout)
        self.assertNotIn("claimed.gguf", r.stdout)

    def test_menu_hides_mmproj_projectors(self):
        r = self.run_add_model(stdin="1\nnewmodel\n")
        self.assertNotIn("mmproj", r.stdout)

    def test_projector_named_by_filename_is_not_scaffolded_as_a_model(self):
        r = self.run_add_model(stdin="newmodel\n", args=["mmproj-Vision-F16.gguf"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("projector", r.stderr)
        self.assertFalse((self.repo / "build-newmodel").exists())

    def test_filename_argument_skips_the_menu(self):
        r = self.run_add_model(stdin="newmodel\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("1)", r.stdout)
        self.assertIn('BASE_MODEL="free-plain.gguf"', self.builder("newmodel"))

    def test_unknown_filename_argument_exits_naming_the_path(self):
        r = self.run_add_model(args=["nope.gguf"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("nope.gguf", r.stderr)

    def test_empty_gguf_dir_exits_naming_the_directory(self):
        for f in self.gguf_dir.glob("*.gguf"):
            f.unlink()
        r = self.run_add_model()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(str(self.gguf_dir), r.stderr)

    def test_missing_gguf_dir_exits_naming_the_directory(self):
        """A missing GGUF_DIR is reported as missing, not as an empty one.

        Asserting only "exits non-zero naming the path" does not discriminate:
        without the -d check, find fails on the missing directory, the candidate
        list comes back empty, and the 'no unclaimed GGUF in <dir>' message also
        exits non-zero and also names the path. The message has to say the
        directory is absent, or the operator goes looking for the wrong problem.
        """
        missing = str(self.gguf_dir) + "-gone"
        env = dict(os.environ, GGUF_DIR=missing)
        r = subprocess.run([str(self.repo / "add-model")], input="", capture_output=True,
                           text=True, env=env, cwd=self.repo, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(missing, r.stderr)
        self.assertIn("does not exist", r.stderr)


class ClaimedGgufTests(AddModelTestCase):
    """A second builder on one GGUF serves the same weights under two names and
    splits them between two pinned values. The menu already hides claimed files,
    and a file named outright gets the same refusal."""

    def test_claimed_filename_is_refused_naming_its_builder(self):
        r = self.run_add_model(stdin="dup\n", args=["claimed.gguf"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("build-taken", r.stderr)
        self.assertFalse((self.repo / "build-dup").exists())

    def test_unclaimed_filename_still_scaffolds(self):
        r = self.run_add_model(stdin="fresh\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.repo / "build-fresh").exists())


class NameValidationTests(AddModelTestCase):
    def test_invalid_name_is_rejected_then_reprompts(self):
        r = self.run_add_model(stdin="Bad-Name\n9lead\ngoodname\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.repo / "build-goodname").exists())
        self.assertGreaterEqual(r.stdout.count("Router name"), 3)

    def test_name_colliding_with_an_existing_builder_is_rejected(self):
        r = self.run_add_model(stdin="taken\nfresh\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("build-taken", r.stdout + r.stderr)
        self.assertIn('MODEL_NAME="taken"', self.builder("taken"))  # untouched
        self.assertTrue((self.repo / "build-fresh").exists())

    def test_lineup_names_are_rejected_naming_the_contract(self):
        r = self.run_add_model(stdin="gemma\nqwen\nlite\nfresh\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("contract", out.lower())
        self.assertTrue((self.repo / "build-fresh").exists())

    def test_qwen4_is_a_contract_name_even_without_its_builder(self):
        # Auto-Agent's Hermes bot is pinned to `qwen4` since 2026-12-06. This repo
        # has no build-qwen4, so the refusal comes from the contract and would
        # outlive the builder.
        self.assertFalse((self.repo / "build-qwen4").exists())
        r = self.run_add_model(stdin="qwen4\nfresh\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("'qwen4' is part of the router contract", r.stdout + r.stderr)
        self.assertFalse((self.repo / "build-qwen4").exists())
        self.assertTrue((self.repo / "build-fresh").exists())

    def test_rana_is_a_contract_name_even_without_its_builder(self):
        # `rana` served the Hub in ~/Apps/Server from 2026-12-26 and left the lineup
        # on 2026-12-30. The refusal comes from the contract, so it outlives build-rana.
        self.assertFalse((self.repo / "build-rana").exists())
        r = self.run_add_model(stdin="rana\nfresh\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("'rana' is part of the router contract", r.stdout + r.stderr)
        self.assertFalse((self.repo / "build-rana").exists())
        self.assertTrue((self.repo / "build-fresh").exists())

    def test_freedom_is_a_contract_name(self):
        # Friends-Hermes calls the router as `freedom` since 2026-11-09.
        r = self.run_add_model(stdin="freedom\nfresh\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("'freedom' is part of the router contract", r.stdout + r.stderr)
        self.assertFalse((self.repo / "build-freedom").exists())
        self.assertTrue((self.repo / "build-fresh").exists())

    def test_existing_builder_file_is_never_overwritten(self):
        before = self.builder("taken")
        self.run_add_model(stdin="taken\nfresh\n", args=["free-plain.gguf"])
        self.assertEqual(before, self.builder("taken"))


class MtpDetectionTests(AddModelTestCase):
    def test_mtp_gguf_emits_spec_type(self):
        r = self.run_add_model(stdin="speedy\n", args=["free-mtp.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("spec-type = draft-mtp", self.builder("speedy"))

    def test_plain_gguf_emits_no_spec_type(self):
        r = self.run_add_model(stdin="plain\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("spec-type", self.builder("plain"))

    def test_mtp_detection_does_not_match_the_filename(self):
        """A file named *mtp* without the metadata key must not be treated as MTP."""
        write_gguf(self.gguf_dir / "liar-mtp.gguf", mtp=False)
        r = self.run_add_model(stdin="liar\n", args=["liar-mtp.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("spec-type", self.builder("liar"))


class MtpSidecarTests(AddModelTestCase):
    """MTP heads published as a second file, `mtp-<model file>`.

    dealignai's Qwen4 (2026-12-10) keeps them out of the main GGUF. add-model
    read the main header, saw no heads and would have scaffolded the model with
    speculative decoding off and no warning.
    """

    def setUp(self) -> None:
        super().setUp()
        write_gguf(self.gguf_dir / "mtp-free-plain.gguf", arch="qwen35", mtp=True)

    def test_matching_sidecar_is_paired_as_the_draft_model(self):
        r = self.run_add_model(stdin="paired\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        b = self.builder("paired")
        self.assertIn("'spec-type = draft-mtp'", b)
        self.assertIn('"spec-draft-model = ${GGUF_DIR:-$HOME/models/gguf}/mtp-free-plain.gguf"', b)
        self.assertIn("mtp-free-plain.gguf", r.stdout)

    def test_paired_builder_is_valid_bash(self):
        self.run_add_model(stdin="paired\n", args=["free-plain.gguf"])
        r = subprocess.run(["bash", "-n", str(self.repo / "build-paired")], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_sidecar_means_no_mtp(self):
        (self.gguf_dir / "mtp-free-plain.gguf").unlink()
        r = self.run_add_model(stdin="plain\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("spec-", self.builder("plain"))

    def test_sidecar_name_without_heads_is_not_paired(self):
        write_gguf(self.gguf_dir / "mtp-free-plain.gguf", mtp=False)
        r = self.run_add_model(stdin="plain\n", args=["free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("spec-", self.builder("plain"))

    def test_model_with_its_own_heads_ignores_a_sidecar(self):
        write_gguf(self.gguf_dir / "mtp-free-mtp.gguf", arch="qwen35", mtp=True)
        r = self.run_add_model(stdin="own\n", args=["free-mtp.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("spec-type = draft-mtp", self.builder("own"))
        self.assertNotIn("spec-draft-model", self.builder("own"))

    def test_mtp_option_names_a_sidecar_with_another_name(self):
        (self.gguf_dir / "mtp-free-plain.gguf").rename(self.gguf_dir / "mtp-other-Q8_0.gguf")
        r = self.run_add_model(stdin="named\n",
                               args=["free-plain.gguf", "--mtp", "mtp-other-Q8_0.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("/mtp-other-Q8_0.gguf\"", self.builder("named"))

    def test_mtp_option_overrides_the_name_match(self):
        write_gguf(self.gguf_dir / "mtp-other-Q8_0.gguf", arch="qwen35", mtp=True)
        r = self.run_add_model(stdin="named\n",
                               args=["free-plain.gguf", "--mtp", "mtp-other-Q8_0.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("/mtp-other-Q8_0.gguf\"", self.builder("named"))
        self.assertNotIn("mtp-free-plain.gguf", self.builder("named"))

    def test_mtp_option_refuses_a_missing_file(self):
        r = self.run_add_model(stdin="x\n", args=["free-plain.gguf", "--mtp", "mtp-nope.gguf"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mtp-nope.gguf", r.stderr)
        self.assertFalse((self.repo / "build-x").exists())

    def test_mtp_option_refuses_a_file_without_heads(self):
        r = self.run_add_model(stdin="x\n", args=["free-plain.gguf", "--mtp", "claimed.gguf"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no MTP heads", r.stderr)
        self.assertFalse((self.repo / "build-x").exists())

    def test_mtp_option_refuses_a_model_that_has_its_own_heads(self):
        r = self.run_add_model(stdin="x\n",
                               args=["free-mtp.gguf", "--mtp", "mtp-free-plain.gguf"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already carries MTP heads", r.stderr)
        self.assertFalse((self.repo / "build-x").exists())

    def test_mtp_option_without_a_value_is_refused(self):
        r = self.run_add_model(args=["free-plain.gguf", "--mtp"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--mtp needs", r.stderr)

    def test_mtp_option_cannot_be_combined_with_refit(self):
        r = self.run_add_model(args=["--refit", "taken", "--mtp", "mtp-free-plain.gguf"],
                               probe=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--mtp", r.stderr)

    def test_sidecar_is_not_offered_in_the_menu(self):
        r = self.run_add_model(stdin="1\nnewmodel\n")
        self.assertIn("free-plain.gguf", r.stdout)
        self.assertNotIn("mtp-free-plain.gguf", r.stdout)

    def test_sidecar_named_as_the_model_is_refused(self):
        r = self.run_add_model(stdin="x\n", args=["mtp-free-plain.gguf"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("MTP file", r.stderr)
        self.assertIn("free-plain.gguf", r.stderr)
        self.assertFalse((self.repo / "build-x").exists())


class GeneratedBuilderTests(AddModelTestCase):
    def test_generated_builder_is_valid_bash(self):
        self.run_add_model(stdin="checked\n", args=["free-plain.gguf"])
        r = subprocess.run(["bash", "-n", str(self.repo / "build-checked")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_generated_builder_is_executable(self):
        self.run_add_model(stdin="checked\n", args=["free-plain.gguf"])
        self.assertTrue(os.access(self.repo / "build-checked", os.X_OK))

    def test_generated_builder_declares_no_params(self):
        """The shared sampler baseline is server.ini's [*] section (moved from
        build-common.sh on 2026-10-09)."""
        self.run_add_model(stdin="checked\n", args=["free-plain.gguf"])
        self.assertNotIn("PARAMS=(", self.builder("checked"))

    def test_generated_builder_sources_build_common(self):
        self.run_add_model(stdin="checked\n", args=["free-plain.gguf"])
        self.assertIn("build-common.sh", self.builder("checked"))

    def test_load_has_no_n_cpu_moe_and_says_so(self):
        """Phase 23 does not probe fit, so the builder must not invent a split.

        Asserted against active lines only. The builder deliberately mentions
        n-cpu-moe in a comment telling the reader to derive one, and a bare
        substring check matches that comment and passes on a file that really
        does pin a split.
        """
        r = self.run_add_model(stdin="checked\n", args=["free-plain.gguf"])
        active = [ln for ln in self.builder("checked").splitlines()
                  if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertFalse([ln for ln in active if "n-cpu-moe" in ln],
                         f"builder pins a split it never measured: {active}")
        self.assertIn("n-cpu-moe", "\n".join(
            ln for ln in self.builder("checked").splitlines() if ln.lstrip().startswith("#")))
        self.assertIn("n-cpu-moe", r.stdout)  # told the user it still has to be derived


if __name__ == "__main__":
    unittest.main()


FAKE_SERVER = r"""#!/usr/bin/env bash
# Stands in for llama-server during probe tests. Records its argv, emits a canned
# log, and then behaves like the real thing: stays alive until it is killed.
printf '%s\n' "$@" > "$FAKE_ARGS"
case "$FAKE_MODE" in
  spill)
    echo "I llama_model_loader: loading model"
    # The fitter reports an intermediate stage before its decision. Both lines
    # are verbatim from a real gemma4-26b load at 65536 context, 2026-09-16.
    echo "I common_params_fit_impl:   - CUDA0 (NVIDIA GeForce RTX 3080): 31 layers,   2861 MiB used,   5586 MiB free"
    echo "I common_params_fit_impl:   - CUDA0 (NVIDIA GeForce RTX 3080): 31 layers (21 overflowing),   6461 MiB used,   2082 MiB free"
    # The real server prints the fit decision during fitting and the offload
    # count later, during load_tensors. The gap is why the probe waits for the
    # offload line: breaking on the fit line alone reads a log that has no
    # offload count in it yet.
    sleep 3
    # MoE keeps every layer on the GPU and spills experts, so the layer count is
    # full even though the model does not fit. Captured 2026-09-16 from a real
    # gemma4-26b load: `offloaded 31/31 layers to GPU` beside `(20 overflowing)`.
    # An earlier version of this fixture said 10/31, which is not what llama.cpp
    # prints, and it let a probe that checked the layer count first pass while
    # scaffolding every real MoE model as a perfect fit.
    echo "I load_tensors: offloaded 31/31 layers to GPU"
    echo "I srv  llama_server: model loaded"
    ;;
  dense)
    # A dense model: the fitter cuts GPU layers instead of offloading experts,
    # and prints no overflow clause. Captured 2026-09-16 from a real 27B load.
    echo "I common_params_fit_impl: projected to use 18621 MiB of device memory vs 8091 MiB of free device memory"
    echo "I common_params_fit_impl:   - CUDA0 (NVIDIA GeForce RTX 3080): 12 layers,   5940 MiB used,   2150 MiB free"
    sleep 3
    echo "I load_tensors: offloaded 12/66 layers to GPU"
    echo "I srv  llama_server: model loaded"
    ;;
  noinfo)
    echo "I srv  llama_server: model loaded"
    ;;
  fits)
    echo "I load_tensors: offloaded 34/34 layers to GPU"
    echo "I srv  llama_server: model loaded"
    ;;
  crash)
    echo "I llama_model_loader: loading model"
    echo "E error: failed to allocate CUDA0 buffer"
    exit 1
    ;;
  silent)
    ;;  # prints nothing, never becomes ready: the timeout case
esac
# After loading, the real server listens on --port. The speed measurement needs
# that, so the fake answers /health and one chat completion. FAKE_SPEED is the
# generation speed it reports: a number, "missing" for a reply with no timings,
# "error" for a 500, or "down" for a server that never listens.
port=""; prev=""
for a in "$@"; do [ "$prev" = "--port" ] && port="$a"; prev="$a"; done
# "gone" is a server that exits once it has loaded, before anything is read from it.
if [ "${FAKE_SPEED:-40}" = "gone" ]; then exit 0; fi
if [ "${FAKE_SPEED:-40}" = "down" ] || [ "$FAKE_MODE" = "silent" ] || [ -z "$port" ]; then
  while true; do sleep 1; done
fi
exec python3 - "$port" <<'PYFAKE'
import http.server, json, os, sys
speed = os.environ.get("FAKE_SPEED", "40")
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        self._send(200, {"status": "ok"})
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if os.environ.get("FAKE_POSTS"):
            open(os.environ["FAKE_POSTS"], "a").write(raw + "\n")
        if speed == "error":
            return self._send(500, {"error": "boom"})
        reply = {"choices": [{"message": {"role": "assistant", "content": "text"}}]}
        if speed != "missing":
            reply["timings"] = {"predicted_n": 128, "predicted_per_second": float(speed)}
        self._send(200, reply)
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
PYFAKE
"""


class ProbeFitTests(AddModelTestCase):
    """The fit probe, driven against a fake llama-server.

    The real one is exercised once by hand (see the phase report); these pin the
    parsing, the flags, and the failure modes, none of which need a GPU.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        fake = self.bin / "llama-server"
        fake.write_text(FAKE_SERVER)
        fake.chmod(0o755)
        self.args_file = Path(self.tmp.name) / "argv.txt"

    def probe_run(self, mode: str, stdin: str, gguf: str, extra: dict | None = None):
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_MODE": mode,
            "FAKE_ARGS": str(self.args_file),
            "FIT_TIMEOUT": "10",
            **(extra or {}),
        }
        return self.run_add_model(stdin=stdin, args=[gguf], probe=True, env_extra=env)

    def spawned_args(self) -> list[str]:
        return self.args_file.read_text().split("\n")

    def test_ram_parser_requires_one_complete_kib_line(self):
        original = sys.path.copy()
        try:
            kib = runpy.run_path(str(ADD_MODEL))["kib"]
        finally:
            sys.path[:] = original
        info = Path(self.tmp.name) / "meminfo"
        self.assertIsNone(kib(str(info), "MemAvailable"))
        for value, expected in ((" 3145728 kB", 3145728), (" 0 kB", 0),
                                (" 42 MB", None), (" 12 kB junk", None),
                                ("\n 3145728 kB", None)):
            with self.subTest(value=value):
                info.write_text(f"MemAvailable:{value}\nSwapFree: 9999999 kB\n")
                self.assertEqual(kib(str(info), "MemAvailable"), expected)

    def test_ram_guard_refuses_low_or_unknown_before_spawn(self):
        info = self.meminfo_fixture("")
        for name, text in (("lowram", "MemAvailable: 3145727 kB\nSwapFree: 9999999 kB\n"),
                           ("missingram", None), ("badram", "MemAvailable: unknown\n")):
            with self.subTest(name=name):
                if text is None:
                    info.unlink()
                else:
                    info.write_text(text)
                write_gguf(self.gguf_dir / f"{name}.gguf")
                result = self.probe_run("fits", name + "\n", name + ".gguf")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("MemAvailable", result.stderr)
                self.assertFalse(self.args_file.exists())
                self.assertFalse((self.repo / f"build-{name}").exists())

    def test_ram_guard_allows_exact_reserve_without_certifying_split(self):
        self.meminfo_fixture("MemAvailable: 3145728 kB\n")
        result = self.probe_run("fits", "edge\n", "free-plain.gguf")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("3072 MiB still available", result.stdout)
        self.assertIn("not spike-tested", result.stdout)
        self.assertIn("not spike-tested", self.builder("edge"))

    def test_ram_drop_during_blocking_speed_call_stops_probe(self):
        info = self.meminfo_fixture("MemAvailable: 4194304 kB\n")
        server = self.bin / "llama-server"
        pid = self.bin / "probe.pid"
        server.write_text(FAKE_SERVER.replace("        if speed == \"error\":", f"""
        import time
        from pathlib import Path
        Path({str(pid)!r}).write_text(str(os.getpid()))
        Path({str(info)!r}).write_text("MemAvailable: 1024 kB")
        time.sleep(4)
        Path({str(info)!r}).write_text("MemAvailable: 4194304 kB")
        if speed == "error":"""))
        result = self.probe_run("fits", "guarded\n", "free-plain.gguf")
        self.assertTrue(pid.exists(), result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MemAvailable", result.stderr)
        self.assertFalse((self.repo / "build-guarded").exists())
        self.assertFalse(Path("/proc", pid.read_text()).exists())

    def test_new_model_with_a_sidecar_is_probed_with_it_loaded(self):
        write_gguf(self.gguf_dir / "mtp-free-plain.gguf", arch="qwen35", mtp=True)
        r = self.probe_run("spill", "paired\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args[args.index("--spec-draft-model") + 1],
                         str(self.gguf_dir / "mtp-free-plain.gguf"))
        self.assertEqual(args[args.index("--spec-type") + 1], "draft-mtp")

    def test_overflow_count_becomes_n_cpu_moe(self):
        r = self.probe_run("spill", "spilly\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("'n-cpu-moe = 21'", self.builder("spilly"))

    def test_model_that_fits_entirely_gets_no_n_cpu_moe(self):
        r = self.probe_run("fits", "fitty\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        active = [ln for ln in self.builder("fitty").splitlines()
                  if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertFalse([ln for ln in active if "n-cpu-moe" in ln])

    def test_crashed_server_is_reported_with_the_log_path_not_read_as_zero(self):
        r = self.probe_run("crash", "crashy\n", "free-plain.gguf")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("n-cpu-moe = 0", r.stdout + r.stderr)
        self.assertRegex(r.stderr, r"/\S+\.log")
        self.assertFalse((self.repo / "build-crashy").exists(),
                         "a failed probe must not leave a half-written builder")

    def test_probe_that_never_reports_times_out_with_the_log_path(self):
        r = self.probe_run("silent", "slowy\n", "free-plain.gguf")
        self.assertNotEqual(r.returncode, 0)
        self.assertRegex(r.stderr, r"/\S+\.log")
        self.assertIn("timed out", r.stderr.lower())

    def test_probe_sends_the_two_gb_fit_target(self):
        self.probe_run("spill", "flagged\n", "free-plain.gguf")
        self.assertIn("--fit-target", self.spawned_args())
        self.assertIn("2048", self.spawned_args())

    def test_probe_sends_spec_type_only_for_an_mtp_gguf(self):
        self.probe_run("spill", "withmtp\n", "free-mtp.gguf")
        self.assertIn("--spec-type", self.spawned_args())
        self.assertIn("draft-mtp", self.spawned_args())
        self.args_file.unlink()
        self.probe_run("spill", "nomtp\n", "free-plain.gguf")
        self.assertNotIn("--spec-type", self.spawned_args())

    def test_probe_sends_the_physical_batch_server_ini_sets(self):
        # The compute buffer grows with the physical batch, so a split probed at
        # the default 512 under-counts VRAM for a router that serves at 1024.
        (self.repo / "server.ini").write_text(
            "[*]\nfit = off\nubatch-size = 1024\nctx-size = 131072\n")
        r = self.probe_run("spill", "batched\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertIn("-ub", args)
        self.assertEqual(args[args.index("-ub") + 1], "1024")

    def test_probe_sends_the_cache_types_and_flash_attention_server_ini_sets(self):
        # The probe hardcoded q4_0 and flash attention on until 2026-11-11, so a
        # preset change to either would size the split for a cache the router
        # does not build.
        (self.repo / "server.ini").write_text(
            "[*]\nctx-size = 131072\ncache-type-k = q8_0\ncache-type-v = f16\nflash-attn = off\n")
        r = self.probe_run("spill", "cached\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args[args.index("-ctk") + 1], "q8_0")
        self.assertEqual(args[args.index("-ctv") + 1], "f16")
        self.assertEqual(args[args.index("-fa") + 1], "off")

    def test_probe_sends_no_cache_type_server_ini_does_not_set(self):
        # The router then builds llama-server's default cache, so the probe must too.
        (self.repo / "server.ini").write_text("[*]\nctx-size = 131072\n")
        r = self.probe_run("spill", "plaincache\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        for flag in ("-ctk", "-ctv", "-fa"):
            self.assertNotIn(flag, args)

    def test_probe_sends_the_load_mode_server_ini_sets(self):
        # The router reads the weights into RAM (load-mode = none). A probe left
        # on llama-server's default memory-maps them, so it says nothing about
        # whether the model fits in RAM the way it will be served (2026-12-04).
        (self.repo / "server.ini").write_text(
            "[*]\nctx-size = 131072\nload-mode = none\n")
        r = self.probe_run("spill", "loaded\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertIn("-lm", args)
        self.assertEqual(args[args.index("-lm") + 1], "none")

    def test_probe_sends_no_load_mode_server_ini_does_not_set(self):
        # The router then loads with llama-server's default, so the probe must too.
        (self.repo / "server.ini").write_text("[*]\nctx-size = 131072\n")
        r = self.probe_run("spill", "defaultload\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        for flag in ("-lm", "--load-mode"):
            self.assertNotIn(flag, self.spawned_args())

    def test_probe_never_passes_the_pinning_keys(self):
        # Guard, not a regression test: server.ini pins fit = off and
        # n-gpu-layers = 99 for serving, and passing either would stop the fitter
        # from choosing the split the probe exists to measure.
        (self.repo / "server.ini").write_text(
            "[*]\nctx-size = 131072\nfit = off\nn-gpu-layers = 99\n")
        r = self.probe_run("spill", "unpinned\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        for flag in ("--fit", "-fit", "-ngl", "--n-gpu-layers", "99"):
            self.assertNotIn(flag, args)

    def test_settings_are_read_from_the_shared_section_only(self):
        # Guard: a key in a commented line must not count. The sed this replaced
        # was anchored too, so this passed before as well.
        (self.repo / "server.ini").write_text(
            "; ctx-size = 4096 was the old value\n[*]\nctx-size = 65536\n")
        r = self.probe_run("spill", "sectioned\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args[args.index("-c") + 1], "65536")

    def test_probe_sends_no_batch_when_server_ini_sets_none(self):
        # The router then serves at its own default, and so does the probe.
        (self.repo / "server.ini").write_text("[*]\nfit = off\nctx-size = 131072\n")
        r = self.probe_run("spill", "unbatched\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("-ub", self.spawned_args())

    def test_probe_sends_the_context_server_ini_sets(self):
        # The KV cache, the largest VRAM term after the weights, is sized from the
        # context, so a split probed at another context is sized for another cache.
        (self.repo / "server.ini").write_text("[*]\nfit = off\nctx-size = 65536\n")
        r = self.probe_run("spill", "ctxed\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args.count("-c"), 1, args)
        self.assertEqual(args[args.index("-c") + 1], "65536")

    def test_probe_context_matches_the_repo_server_ini(self):
        served = re.search(r"^\s*ctx-size\s*=\s*(\d+)",
                           (REPO / "server.ini").read_text(), re.MULTILINE).group(1)
        r = self.probe_run("spill", "realctx\n", "free-plain.gguf")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args[args.index("-c") + 1], served)

    def test_missing_ctx_size_fails_before_probing(self):
        # llama-server's default is the trained context (262144 for this lineup),
        # which would size the split for a cache twice the one the router serves.
        (self.repo / "server.ini").write_text("[*]\nfit = off\nubatch-size = 1024\n")
        r = self.probe_run("spill", "noctx\n", "free-plain.gguf")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ctx-size", r.stderr)
        self.assertFalse(self.args_file.exists(), "probed without knowing the context")
        self.assertFalse((self.repo / "build-noctx").exists())

    def test_missing_server_ini_fails_before_probing(self):
        (self.repo / "server.ini").unlink()
        r = self.probe_run("spill", "noini\n", "free-plain.gguf")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("server.ini", r.stderr)
        self.assertFalse(self.args_file.exists(), "probed without knowing the batch")
        self.assertFalse((self.repo / "build-noini").exists())

    def test_probe_leaves_no_server_running_on_success(self):
        self.probe_run("spill", "tidy\n", "free-plain.gguf")
        left = subprocess.run(["pgrep", "-f", "FAKE_MODE|llama-server -m"],
                              capture_output=True, text=True)
        self.assertNotIn(str(self.bin), left.stdout)

    # --- the speed floor ------------------------------------------------------
    # Casey, 2026-11-19: a model under 20 tok/s is not a candidate. qwen38, a
    # dense 27B model, was scaffolded and spike-tested before anyone measured
    # that it generates at 6.7 tok/s.

    def speed_run(self, speed: str, name: str = "paced", extra: dict | None = None):
        self.body_file = Path(self.tmp.name) / "body.jsonl"
        # Its own file each time: a GGUF that already has a builder is refused.
        write_gguf(self.gguf_dir / f"{name}.gguf")
        return self.probe_run("spill", f"{name}\n", f"{name}.gguf",
                              {"FAKE_SPEED": speed, "FAKE_POSTS": str(self.body_file),
                               "SPEED_TIMEOUT": "5", **(extra or {})})

    def test_model_above_the_floor_is_added_with_its_speed_recorded(self):
        r = self.speed_run("43.2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("speed:     43.2 tok/s", r.stdout)
        self.assertNotIn("WARNING", r.stdout + r.stderr)
        self.assertIn("# Speed at probe time: 43.2 tok/s generation, thinking off (floor 20).",
                      self.builder("paced"))

    def test_model_below_the_floor_gets_a_warning_and_is_still_written(self):
        r = self.speed_run("6.7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("speed:     6.7 tok/s", r.stdout)
        self.assertIn("WARNING: 6.7 tok/s is below the 20 tok/s floor", r.stderr)
        self.assertIn("build-paced", r.stderr)
        self.assertIn("# Speed at probe time: 6.7 tok/s generation, thinking off. "
                      "BELOW the 20 tok/s floor.", self.builder("paced"))

    def test_exactly_the_floor_passes_and_just_under_it_warns(self):
        at = self.speed_run("20", name="atfloor")
        self.assertNotIn("WARNING", at.stdout + at.stderr)
        under = self.speed_run("19.9", name="under")
        self.assertIn("WARNING: 19.9 tok/s is below the 20 tok/s floor", under.stderr)

    def test_unmeasured_speed_is_a_warning_and_never_read_as_fast(self):
        for speed, extra in (("missing", {}), ("error", {}), ("down", {"FIT_TIMEOUT": "4"})):
            with self.subTest(speed):
                name = f"blind{speed}"
                r = self.speed_run(speed, name=name, extra=extra)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("speed:     not measured", r.stdout)
                self.assertIn("WARNING: the generation speed was not measured", r.stderr)
                self.assertIn("# Speed not measured at probe time", self.builder(name))
                self.assertNotIn("tok/s generation", self.builder(name))

    def test_split_is_still_pinned_when_the_speed_is_low_or_unknown(self):
        for speed in ("6.7", "error"):
            with self.subTest(speed):
                name = "kept" + speed.replace(".", "")
                self.speed_run(speed, name=name)
                self.assertIn("'n-cpu-moe = 21'", self.builder(name))

    def test_speed_request_is_one_short_untooled_call_with_thinking_off(self):
        self.speed_run("40")
        bodies = [json.loads(ln) for ln in self.body_file.read_text().splitlines()]
        self.assertEqual(len(bodies), 1)
        body = bodies[0]
        self.assertEqual(body["max_tokens"], 128)
        self.assertIs(body["stream"], False)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual([m["role"] for m in body["messages"]], ["user"])
        self.assertNotIn("tools", body)

    def test_no_probe_says_the_speed_was_not_measured(self):
        r = self.run_add_model(stdin="unprobed\n", args=["--no-probe", "free-plain.gguf"])
        self.assertIn("speed:     not measured (--no-probe)", r.stdout)
        self.assertNotIn("Speed at probe time", self.builder("unprobed"))

    # --- RAM at probe time ----------------------------------------------------
    # 2026-12-04: Qwen4 ships a 10.7 GiB table that has to sit in system RAM, and
    # the probe reported VRAM and speed only.

    RAM_LINE = re.compile(r"ram:       (\d+) MiB resident, (\d+) MiB swapped, "
                          r"(\d+) MiB still available")

    def test_ram_reading_is_printed_and_recorded_in_the_builder(self):
        r = self.speed_run("40", name="weighed")
        self.assertEqual(r.returncode, 0, r.stderr)
        m = self.RAM_LINE.search(r.stdout)
        self.assertIsNotNone(m, r.stdout)
        # The fake server is a live Python process, so a real reading is above 0.
        self.assertGreater(int(m.group(1)), 0)
        self.assertGreater(int(m.group(3)), 0)
        self.assertRegex(self.builder("weighed"),
                         rf"# RAM at probe time: {m.group(1)} MiB resident, {m.group(2)} MiB "
                         rf"swapped, {m.group(3)} MiB still available on the box\.")

    def test_unmeasured_ram_is_said_and_never_shown_as_a_number(self):
        # "down" never listens, so its memory may still be filling. "gone" has
        # exited, so there is no process to read.
        for speed, why in (("down", "not ready"), ("gone", "exited")):
            with self.subTest(speed):
                name = f"unweighed{speed}"
                r = self.speed_run(speed, name=name, extra={"FIT_TIMEOUT": "4"})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("ram:       not measured", r.stdout)
                self.assertIn(why, r.stdout.split("ram:       not measured", 1)[1].splitlines()[0])
                self.assertNotIn("MiB resident", r.stdout)
                self.assertIn("# RAM not measured at probe time", self.builder(name))
                self.assertNotIn("MiB resident", self.builder(name))

    def test_no_probe_says_the_ram_was_not_measured(self):
        r = self.run_add_model(stdin="unweighed\n", args=["--no-probe", "free-plain.gguf"])
        self.assertIn("ram:       not measured (--no-probe)", r.stdout)
        # "# RAM", because PARAMS contains the bare letters.
        self.assertNotIn("# RAM", self.builder("unweighed"))

    def test_no_probe_flag_skips_the_probe_entirely(self):
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_MODE": "spill",
               "FAKE_ARGS": str(self.args_file)}
        r = self.run_add_model(stdin="skipped\n", args=["--no-probe", "free-plain.gguf"],
                               probe=True, env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.args_file.exists(), "llama-server was started despite --no-probe")


# Trimmed from the real response for
# DavidAU/Qwen3.8-27B-...-MTP-GGUF/tree/main, fetched 2026-09-15, with a sharded
# set and an mmproj added so those paths are covered. Entry shape is verbatim:
# the tree endpoint carries `path` and `size`, while /api/models/<repo> siblings
# carry only `rfilename` and no size, which is why the tree endpoint is used.
OID_IQ2 = "1" * 64
OID_IQ4 = "2" * 64
OID_BIG = ["a" * 64, "b" * 64, "c" * 64]

# Menu order is by size: 1) IQ2_M, 2) IQ4_XS, 3) Q6_K, 4) Big-Q8_0 (3 shards).
# Q6_K deliberately has no `lfs` object, the case where HuggingFace publishes no
# checksum. The `lfs.oid` of an LFS file is its sha256, confirmed 2026-09-16 by
# checking a real 18.5 GB download against it.
HF_TREE = f"""[
 {{"type":"file","size":1519,"path":".gitattributes"}},
 {{"type":"file","size":11673303648,"path":"Model-IQ2_M.gguf","lfs":{{"oid":"{OID_IQ2}","size":11673303648}}}},
 {{"type":"file","size":16582359648,"path":"Model-IQ4_XS.gguf","lfs":{{"oid":"{OID_IQ4}","size":16582359648}}}},
 {{"type":"file","size":22431000096,"path":"Model-Q6_K.gguf"}},
 {{"type":"file","size":900000000,"path":"Model.mmproj.gguf","lfs":{{"oid":"{"d" * 64}","size":900000000}}}},
 {{"type":"file","size":15000000000,"path":"Big-Q8_0-00001-of-00003.gguf","lfs":{{"oid":"{OID_BIG[0]}","size":15000000000}}}},
 {{"type":"file","size":15000000000,"path":"Big-Q8_0-00002-of-00003.gguf","lfs":{{"oid":"{OID_BIG[1]}","size":15000000000}}}},
 {{"type":"file","size":12000000000,"path":"Big-Q8_0-00003-of-00003.gguf","lfs":{{"oid":"{OID_BIG[2]}","size":12000000000}}}},
 {{"type":"file","size":7100,"path":"README.md"}}
]"""

# dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF keeps the MTP heads in `mtp-` files
# beside the models (listing read 2026-12-10). Sizes are the real ones.
HF_TREE_MTP = f"""[
 {{"type":"file","size":1300971488,"path":"mtp-Model-Q4_K_M.gguf","lfs":{{"oid":"{"e" * 64}","size":1300971488}}}},
 {{"type":"file","size":2026528736,"path":"mtp-Model-Q8_0.gguf","lfs":{{"oid":"{"f" * 64}","size":2026528736}}}},
 {{"type":"file","size":37449203072,"path":"Model-Q4_K_M.gguf","lfs":{{"oid":"{OID_IQ4}","size":37449203072}}}},
 {{"type":"file","size":51280670080,"path":"Model-Q6_K.gguf","lfs":{{"oid":"{OID_IQ2}","size":51280670080}}}}
]"""

# unsloth/Qwen4-35B-A3B-GGUF keeps each quant in a folder (listing read
# 2026-12-11 with ?recursive=true: 96 entries, no paging header). Trimmed to two
# quants, the MTP folder, a projector and the non-GGUF entries. Paths, types and
# sizes are the real ones, the oids are stand-ins.
HF_TREE_FOLDERS = f"""[
 {{"type":"directory","size":0,"path":"MTP"}},
 {{"type":"directory","size":0,"path":"Q8_0"}},
 {{"type":"directory","size":0,"path":"UD-Q4_K_M"}},
 {{"type":"directory","size":0,"path":"engram"}},
 {{"type":"file","size":9927,"path":".gitattributes"}},
 {{"type":"file","size":240357440,"path":"MTP/dflash-Qwen4-35B-A3B-Q4_K_M.gguf","lfs":{{"oid":"{"0" * 64}","size":240357440}}}},
 {{"type":"file","size":1578429920,"path":"MTP/mtp-Qwen4-35B-A3B-Q4_K.gguf","lfs":{{"oid":"{"3" * 64}","size":1578429920}}}},
 {{"type":"file","size":2006805984,"path":"MTP/mtp-Qwen4-35B-A3B-Q8_0.gguf","lfs":{{"oid":"{"4" * 64}","size":2006805984}}}},
 {{"type":"file","size":2261,"path":"MTP/README.md"}},
 {{"type":"file","size":38232743776,"path":"Q8_0/Qwen4-35B-A3B-Q8_0-00001-of-00002.gguf","lfs":{{"oid":"{"5" * 64}","size":38232743776}}}},
 {{"type":"file","size":21760487616,"path":"Q8_0/Qwen4-35B-A3B-Q8_0-00002-of-00002.gguf","lfs":{{"oid":"{"6" * 64}","size":21760487616}}}},
 {{"type":"file","size":23664328800,"path":"UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf","lfs":{{"oid":"{"7" * 64}","size":23664328800}}}},
 {{"type":"file","size":11520258240,"path":"UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf","lfs":{{"oid":"{"8" * 64}","size":11520258240}}}},
 {{"type":"file","size":11520258240,"path":"engram/Qwen4-35B-A3B-engram-IQ4_NL.gguf_file","lfs":{{"oid":"{"9" * 64}","size":11520258240}}}},
 {{"type":"file","size":899283200,"path":"mmproj-F16.gguf","lfs":{{"oid":"{"a" * 64}","size":899283200}}}}
]"""

HF_NO_GGUF = """[
 {"type":"file","size":1519,"path":".gitattributes"},
 {"type":"file","size":7100,"path":"README.md"}
]"""

class BusyRouterTests(AddModelTestCase):
    """The probe sizes the split from free VRAM, so a model the live router holds
    would shrink it. Same rule as scripts/verify-build's service_busy()."""

    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        fake = self.bin / "llama-server"
        fake.write_text(FAKE_SERVER)
        fake.chmod(0o755)
        self.args_file = Path(self.tmp.name) / "argv.txt"

    def listing(self, *states: str) -> str:
        return json.dumps({"data": [{"id": f"m{i}", "status": {"value": s}}
                                    for i, s in enumerate(states)]})

    def busy_run(self, body: str, name: str, code: str = "200", args: list[str] | None = None):
        self.urls_file = Path(self.tmp.name) / "urls.txt"
        self.urls_file.touch()
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_MODE": "spill",
               "FAKE_ARGS": str(self.args_file), "FIT_TIMEOUT": "10",
               "FAKE_BODY": body, "FAKE_CODE": code, "FAKE_URLS": str(self.urls_file),
               "LLM_URL": "http://router.test:8080"}
        return self.run_add_model(stdin=f"{name}\n", args=args or ["free-plain.gguf"],
                                  probe=True, env_extra=env)

    def test_loaded_model_refuses_the_probe_naming_it(self):
        r = self.busy_run(self.listing("unloaded", "loaded"), "busy")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("m1", r.stderr)
        self.assertIn("llm unload", r.stderr)
        self.assertFalse(self.args_file.exists(), "probed beside a loaded model")
        self.assertFalse((self.repo / "build-busy").exists())

    def test_loading_model_refuses_the_probe(self):
        r = self.busy_run(self.listing("loading"), "loady")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("m0", r.stderr)
        self.assertFalse(self.args_file.exists())

    def test_sleeping_and_unloaded_models_do_not_block(self):
        r = self.busy_run(self.listing("sleeping", "unloaded"), "idle")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("http://router.test:8080/models", self.urls_file.read_text())
        self.assertTrue(self.args_file.exists())

    def test_router_that_is_down_does_not_block(self):
        r = self.busy_run("", "down", code="000")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.args_file.exists())

    def test_unreadable_listing_refuses_rather_than_guessing(self):
        r = self.busy_run("<html>not json</html>", "garbled")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.args_file.exists())

    def test_no_probe_does_not_ask_the_router(self):
        r = self.busy_run(self.listing("loaded"), "skipped", args=["--no-probe", "free-plain.gguf"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.urls_file.read_text(), "")


class HuggingFaceCase(AddModelTestCase):
    """A fake curl that serves a captured fixture. No live network.

    Holds no tests. The classes below share this setup, and until 2026-12-25 two
    of them inherited it from HuggingFaceLookupTests, so each of its 27 tests ran
    three times.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        self.urls_file = Path(self.tmp.name) / "urls.txt"
        self.urls_file.touch()

    def lookup(self, target: str, body: str = HF_TREE, code: str = "200", stdin: str = ""):
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_BODY": body,
            "FAKE_CODE": code,
            "FAKE_URLS": str(self.urls_file),
        }
        return self.run_add_model(stdin=stdin, args=[target], env_extra=env)

    def urls(self) -> str:
        return self.urls_file.read_text()


class HuggingFaceLookupTests(HuggingFaceCase):
    """The repo lookup."""

    def test_bare_org_repo_hits_the_tree_endpoint(self):
        self.lookup("DavidAU/Some-GGUF")
        self.assertIn("huggingface.co/api/models/DavidAU/Some-GGUF/tree/main", self.urls())

    def test_full_url_resolves_to_the_same_repo(self):
        self.lookup("https://huggingface.co/DavidAU/Some-GGUF")
        self.assertIn("huggingface.co/api/models/DavidAU/Some-GGUF/tree/main", self.urls())

    def test_url_with_query_string_resolves_to_the_same_repo(self):
        self.lookup("https://huggingface.co/DavidAU/Some-GGUF?clone=true")
        self.assertIn("/api/models/DavidAU/Some-GGUF/tree/main", self.urls())
        self.assertNotIn("clone=true", self.urls())

    def test_menu_lists_gguf_files_with_human_sizes(self):
        r = self.lookup("DavidAU/Some-GGUF")
        self.assertIn("Model-IQ4_XS.gguf", r.stdout)
        self.assertIn("GB", r.stdout)
        self.assertNotIn("README.md", r.stdout)
        self.assertNotIn(".gitattributes", r.stdout)

    def test_sharded_set_appears_once_not_per_shard(self):
        r = self.lookup("DavidAU/Some-GGUF")
        self.assertEqual(r.stdout.count("Big-Q8_0"), 1, r.stdout)
        self.assertIn("3 shards", r.stdout)

    def test_mmproj_is_flagged_not_offered_as_a_model(self):
        r = self.lookup("DavidAU/Some-GGUF")
        listed = [ln for ln in r.stdout.splitlines() if ln.strip().startswith(tuple("123456789"))]
        self.assertFalse([ln for ln in listed if "mmproj" in ln],
                         f"mmproj offered as a model: {listed}")
        self.assertIn("mmproj", r.stdout)  # still mentioned, since it may be needed

    def test_missing_repo_exits_with_the_reason_and_no_menu(self):
        r = self.lookup("DavidAU/Nope", body="", code="404")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("404", r.stderr + r.stdout)
        self.assertNotIn("1)", r.stdout)

    def test_mtp_files_are_flagged_not_offered_as_models(self):
        r = self.lookup("Org/Split-GGUF", body=HF_TREE_MTP, stdin="1\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        listed = [ln for ln in r.stdout.splitlines() if re.match(r"\s+[0-9]+\) ", ln)]
        self.assertEqual(len(listed), 2, listed)
        self.assertFalse([ln for ln in listed if "mtp-" in ln], listed)
        self.assertIn("separate MTP file", r.stdout)

    def test_matching_mtp_file_joins_the_download_and_the_checksums(self):
        r = self.lookup("Org/Split-GGUF", body=HF_TREE_MTP, stdin="1\n")
        self.assertIn('-o "$GGUF_DIR/Model-Q4_K_M.gguf"', r.stdout)
        self.assertIn('-o "$GGUF_DIR/mtp-Model-Q4_K_M.gguf"', r.stdout)
        self.assertIn(f'echo "{"e" * 64}  $GGUF_DIR/mtp-Model-Q4_K_M.gguf"', r.stdout)
        self.assertNotIn('-o "$GGUF_DIR/mtp-Model-Q8_0.gguf"', r.stdout)

    def test_quant_with_no_matching_mtp_file_says_how_to_pair_one(self):
        r = self.lookup("Org/Split-GGUF", body=HF_TREE_MTP, stdin="2\n")
        self.assertIn('-o "$GGUF_DIR/Model-Q6_K.gguf"', r.stdout)
        self.assertNotIn('-o "$GGUF_DIR/mtp-', r.stdout)
        self.assertIn("--mtp", r.stdout)

    def test_repo_with_only_mtp_files_exits_with_the_reason(self):
        only = "[" + ",".join(ln.rstrip(",") for ln in HF_TREE_MTP.splitlines()[1:3]) + "]"
        r = self.lookup("Org/Split-GGUF", body=only, stdin="1\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no GGUF files", r.stderr)

    def test_gated_repo_exits_saying_so(self):
        r = self.lookup("meta/Gated", body="", code="401")
        self.assertNotEqual(r.returncode, 0)
        self.assertRegex(r.stderr.lower(), r"gated|access|terms")

    def test_401_names_a_misspelling_as_a_possible_cause(self):
        # HuggingFace's API answers a repo that does not exist with 401, the same
        # as a gated one (seen 2026-10-09 with Org/Repo-GGUF), so the message must
        # not claim the repo is gated.
        for code in ("401", "403"):
            with self.subTest(code=code):
                r = self.lookup("Org/Misspelt-GGUF", body="", code=code)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("not found", r.stderr)
                self.assertIn("spelling", r.stderr)
                self.assertIn("huggingface.co/Org/Misspelt-GGUF", r.stderr)
                self.assertIn("terms", r.stderr)

    def test_repo_with_no_gguf_exits_with_the_reason(self):
        r = self.lookup("DavidAU/Empty", body=HF_NO_GGUF)
        self.assertNotEqual(r.returncode, 0)
        self.assertRegex(r.stderr.lower(), r"no gguf")

    def test_printed_download_uses_the_resumable_failing_curl_form(self):
        r = self.lookup("DavidAU/Some-GGUF", stdin="2\n")
        self.assertIn("curl -L --fail -C -", r.stdout)
        self.assertIn("/resolve/main/", r.stdout)
        self.assertIn("sha256sum", r.stdout)

    def test_download_is_printed_not_run(self):
        """The target is ~/models/gguf, outside the repo, so it stays Casey's."""
        r = self.lookup("DavidAU/Some-GGUF", stdin="2\n")
        downloads = [u for u in self.urls().splitlines() if "/resolve/main/" in u]
        self.assertFalse(downloads, f"add-model fetched the weights itself: {downloads}")

    def test_local_filename_makes_no_network_call(self):
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_BODY": HF_TREE,
               "FAKE_URLS": str(self.urls_file)}
        r = self.run_add_model(stdin="localname\n", args=["free-plain.gguf"], env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.urls().strip(), "")

    # A repo that keeps its quants in folders. On 2026-12-07 add-model read only
    # the top level of unsloth/Qwen4-35B-A3B-GGUF, saw just the projectors and
    # stopped. Menu order is by size: 1) UD-Q4_K_M, 2) Q8_0. The dflash draft
    # is noted beside the menu, not offered in it.
    UD = "Qwen4-35B-A3B-UD-Q4_K_M"

    def folders(self, stdin: str = "1\n"):
        return self.lookup("unsloth/Qwen4-35B-A3B-GGUF", body=HF_TREE_FOLDERS, stdin=stdin)

    def menu(self, out: str) -> list[str]:
        return [ln for ln in out.splitlines() if re.match(r"\s+[0-9]+\) ", ln)]

    def test_listing_asks_for_the_whole_tree(self):
        self.folders()
        self.assertIn("/unsloth/Qwen4-35B-A3B-GGUF/tree/main?recursive=true", self.urls())

    def test_quant_in_a_folder_is_listed_once_by_its_file_name(self):
        r = self.folders()
        self.assertEqual(r.returncode, 0, r.stderr)
        listed = self.menu(r.stdout)
        ud = [ln for ln in listed if self.UD in ln]
        self.assertEqual(len(ud), 1, listed)
        self.assertIn(f"{self.UD}.gguf", ud[0])
        self.assertNotIn("UD-Q4_K_M/", ud[0])
        self.assertIn("2 shards", ud[0])

    def test_download_saves_under_the_file_name_and_fetches_the_folder_path(self):
        r = self.folders()
        for n in (1, 2):
            shard = f"{self.UD}-0000{n}-of-00002.gguf"
            self.assertIn(f'-o "$GGUF_DIR/{shard}"', r.stdout)
            self.assertIn(f"/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-Q4_K_M/{shard}", r.stdout)

    def test_checksum_line_names_the_file_where_it_was_saved(self):
        r = self.folders()
        self.assertIn(f'echo "{"7" * 64}  $GGUF_DIR/{self.UD}-00001-of-00002.gguf"', r.stdout)

    def test_rerun_finds_the_staged_quant_by_its_file_name(self):
        write_gguf(self.gguf_dir / f"{self.UD}-00001-of-00002.gguf")
        r = self.folders(stdin="1\nfolderquant\n")
        self.assertIn("is already staged, carrying on", r.stdout)

    def test_mtp_file_in_a_folder_is_a_sidecar_not_a_model(self):
        r = self.folders()
        self.assertFalse([ln for ln in self.menu(r.stdout) if "mtp-" in ln], r.stdout)
        self.assertIn("separate MTP file", r.stdout)

    def test_mtp_file_in_a_folder_pairs_with_its_quant_by_file_name(self):
        r = self.folders(stdin="2\n")
        self.assertIn('-o "$GGUF_DIR/mtp-Qwen4-35B-A3B-Q8_0.gguf"', r.stdout)
        self.assertIn("/resolve/main/MTP/mtp-Qwen4-35B-A3B-Q8_0.gguf", r.stdout)

    def test_draft_files_are_noted_not_offered_as_models(self):
        """unsloth's dflash- files are 0.2 to 0.4 GB draft models for
        speculative decoding. As the two smallest files they topped the menu."""
        r = self.folders()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse([ln for ln in self.menu(r.stdout) if "dflash-" in ln], r.stdout)
        self.assertIn("dflash-Qwen4-35B-A3B-Q4_K_M.gguf", r.stdout)
        self.assertEqual(len(self.menu(r.stdout)), 2, r.stdout)

    def test_repo_with_only_draft_files_exits_with_the_reason(self):
        drafts = [ln.rstrip(",") for ln in HF_TREE_FOLDERS.splitlines() if "dflash-" in ln]
        r = self.lookup("unsloth/Drafts-GGUF", body="[" + ",".join(drafts) + "]", stdin="1\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no GGUF files", r.stderr)
        self.assertIn("draft", r.stderr)

    def test_directories_and_non_gguf_files_are_not_offered(self):
        listed = "\n".join(self.menu(self.folders().stdout))
        for name in ("engram", "README", ".gitattributes", "mmproj"):
            self.assertNotIn(name, listed)


class RefitTests(AddModelTestCase):
    """`--refit NAME...` re-derives an existing model's split and reports it.

    Every context change (2026-09-16, 2026-10-30) re-derived the pinned splits
    with the README hand recipe, because add-model refused any GGUF a builder
    already claimed. Pinned values are locked, so refit reports and writes
    nothing: changing a pin stays Casey's edit.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        fake = self.bin / "llama-server"
        fake.write_text(FAKE_SERVER)
        fake.chmod(0o755)
        self.args_file = Path(self.tmp.name) / "argv.txt"
        g = self.gguf_dir
        sections = {
            "moe": f"model = {g}/claimed.gguf\nn-cpu-moe = 21\n",
            "moetwo": f"model = {g}/free-plain.gguf\nn-cpu-moe = 30\n",
            "small": f"model = {g}/free-mtp.gguf\nspec-type = draft-mtp\nubatch-size = 512\n",
            "dense": f"model = {g}/free-plain.gguf\nn-gpu-layers = 12\n",
            "vis": f"model = {g}/free-plain.gguf\nn-cpu-moe = 21\n"
                   f"mmproj = {g}/mmproj-Vision-F16.gguf\n",
            "viscpu": f"model = {g}/free-plain.gguf\nn-cpu-moe = 21\n"
                      f"mmproj = {g}/mmproj-Vision-F16.gguf\nno-mmproj-offload = true\n",
            "gone": f"model = {g}/free-plain.gguf\nn-cpu-moe = 21\n"
                    f"mmproj = {g}/mmproj-Missing.gguf\n",
            "drafted": f"model = {g}/free-plain.gguf\nn-cpu-moe = 21\nspec-type = draft-mtp\n"
                       f"spec-draft-model = {g}/free-mtp.gguf\n",
            "draftgone": f"model = {g}/free-plain.gguf\nn-cpu-moe = 21\nspec-type = draft-mtp\n"
                         f"spec-draft-model = {g}/mtp-Missing.gguf\n",
        }
        models = self.repo / "models"
        models.mkdir()
        (models / "models.ini").write_text(
            "version = 1\n\n[*]\nctx-size = 131072\nubatch-size = 1024\nfit = off\n"
            "no-mmproj = true\nn-gpu-layers = 99\ncache-type-k = q4_0\ncache-type-v = q4_0\nflash-attn = on\n"
            + "".join(f"[{n}]\n{body}\n" for n, body in sections.items()))
        for n in sections:
            (self.repo / f"build-{n}").write_text(f'MODEL_NAME="{n}"\n')
            (models / n).mkdir()
            (models / n / ".built").touch()
        old = time.time() - 60
        for f in [self.repo / "server.ini", *(self.repo / f"build-{n}" for n in sections)]:
            os.utime(f, (old, old))

    def refit(self, mode: str, *names: str, env: dict | None = None):
        extra = {"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_MODE": mode,
                 "FAKE_ARGS": str(self.args_file), "FIT_TIMEOUT": "10", **(env or {})}
        return self.run_add_model(args=["--refit", *names], probe=True, env_extra=extra)

    def tree(self) -> dict[str, bytes]:
        # __pycache__ is the interpreter caching _probe's bytecode, not a write
        # by refit, and it is gitignored.
        return {str(f.relative_to(self.repo)): f.read_bytes()
                for f in sorted(self.repo.rglob("*"))
                if f.is_file() and "__pycache__" not in f.parts}

    def spawned(self) -> list[str]:
        return self.args_file.read_text().split("\n")

    def test_refit_lost_memory_reading_stops_loading_and_preserves_pins(self):
        info = self.meminfo_fixture("MemAvailable: 4194304 kB\n")
        pid = self.bin / "probe.pid"
        (self.bin / "llama-server").write_text(f"""#!/usr/bin/env bash
echo $$ > "{pid}"
printf '%s\\n' "$@" > "$FAKE_ARGS"
echo invalid > "{info}"
exec sleep 15
""")
        before = self.tree()
        result = self.refit("fits", "viscpu", "drafted", env={"FIT_TIMEOUT": "3"})
        self.assertIn("--mmproj", self.spawned())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MemAvailable", result.stderr)
        self.assertNotIn("fitter now picks", result.stdout)
        self.assertEqual(self.tree(), before)
        self.assertFalse(Path("/proc", pid.read_text().strip()).exists())

    def test_refit_checks_reserve_before_loading_draft(self):
        self.meminfo_fixture("MemAvailable: 0 kB\n")
        before = self.tree()
        result = self.refit("fits", "drafted")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("3072 MiB", result.stderr)
        self.assertFalse(self.args_file.exists())
        self.assertEqual(self.tree(), before)

    def test_text_only_model_is_probed_without_a_projector(self):
        self.assertEqual(self.refit("spill", "moe").returncode, 0)
        self.assertIn("--no-mmproj", self.spawned())
        self.assertNotIn("--mmproj", self.spawned())
        self.assertNotIn("--no-mmproj-offload", self.spawned())

    def test_model_with_a_projector_is_probed_with_it_loaded(self):
        # The projector takes VRAM the fitter must count, as the MTP layer does.
        r = self.refit("spill", "vis")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned()
        self.assertEqual(args[args.index("--mmproj") + 1],
                         str(self.gguf_dir / "mmproj-Vision-F16.gguf"))
        self.assertNotIn("--no-mmproj", args)
        self.assertNotIn("--no-mmproj-offload", args)
        self.assertIn("projector", r.stdout)

    def test_projector_kept_on_the_cpu_is_probed_on_the_cpu(self):
        self.assertEqual(self.refit("spill", "viscpu").returncode, 0)
        args = self.spawned()
        self.assertIn("--mmproj", args)
        self.assertIn("--no-mmproj-offload", args)
        self.assertNotIn("--no-mmproj", args)

    def test_missing_projector_file_stops_before_any_load(self):
        r = self.refit("spill", "gone")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mmproj-Missing.gguf", r.stderr)
        self.assertFalse(self.args_file.exists(), "a server was started")

    def test_separate_draft_model_is_probed_with_it_loaded(self):
        # dealignai's Qwen4 keeps its MTP heads in a second file (2026-12-10).
        # It took 1.9 GiB of VRAM, which a split fitted without it does not leave.
        r = self.refit("spill", "drafted")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned()
        self.assertEqual(args[args.index("--spec-draft-model") + 1],
                         str(self.gguf_dir / "free-mtp.gguf"))
        self.assertEqual(args[args.index("--spec-type") + 1], "draft-mtp")
        self.assertIn("separate MTP file", r.stdout)

    def test_model_without_a_draft_model_is_probed_without_one(self):
        self.assertEqual(self.refit("fits", "small").returncode, 0)
        self.assertNotIn("--spec-draft-model", self.spawned())

    def test_missing_draft_model_file_stops_before_any_load(self):
        r = self.refit("spill", "draftgone")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mtp-Missing.gguf", r.stderr)
        self.assertFalse(self.args_file.exists(), "a server was started")

    def test_unchanged_moe_split_is_reported_as_unchanged(self):
        r = self.refit("spill", "moe")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("moe: pinned n-cpu-moe = 21, the fitter now picks n-cpu-moe = 21", r.stdout)
        self.assertIn("Unchanged", r.stdout)
        self.assertIn("(21 overflowing)", r.stdout)

    def test_changed_moe_split_shows_both_values_and_says_the_pin_is_locked(self):
        r = self.refit("spill", "moetwo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pinned n-cpu-moe = 30, the fitter now picks n-cpu-moe = 21", r.stdout)
        self.assertIn("Changed", r.stdout)
        self.assertIn("locked", r.stdout)

    def test_refit_does_not_measure_speed(self):
        posts = Path(self.tmp.name) / "posts.jsonl"
        r = self.refit("spill", "moe", env={"FAKE_POSTS": str(posts)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(posts.exists(), "a refit sent a generation request")
        self.assertNotIn("speed", r.stdout)

    def test_refit_writes_nothing(self):
        before = self.tree()
        self.refit("spill", "moetwo")
        self.assertEqual(before, self.tree())

    def test_full_fit_uses_the_models_own_batch_and_spec_type(self):
        r = self.refit("fits", "small")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("fits entirely", r.stdout)
        args = self.spawned_args()
        self.assertEqual(args[args.index("-ub") + 1], "512")
        self.assertEqual(args[args.index("--spec-type") + 1], "draft-mtp")
        self.assertEqual(args[args.index("-m") + 1], str(self.gguf_dir / "free-mtp.gguf"))

    def test_refit_probes_with_the_models_moe_cache(self):
        # The cache takes its own size in VRAM (measured 2026-11-11), so a
        # split fitted without it is about 1 GB too generous.
        ini = self.repo / "models" / "models.ini"
        ini.write_text(ini.read_text().replace(
            "n-cpu-moe = 21\n", "n-cpu-moe = 21\nmoe-cache-mib = 1024\n", 1))
        old = time.time() - 30
        os.utime(ini, (old, old))
        r = self.refit("spill", "moe")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args[args.index("--moe-cache-mib") + 1], "1024")

    def test_refit_sends_no_moe_cache_a_model_does_not_set(self):
        self.refit("spill", "moetwo")
        self.assertNotIn("--moe-cache-mib", self.spawned_args())

    def test_refit_probes_with_the_models_own_load_mode(self):
        # A model's own load-mode wins over the shared one, as it does when served.
        ini = self.repo / "models" / "models.ini"
        text = ini.read_text().replace("fit = off\n", "fit = off\nload-mode = none\n", 1)
        ini.write_text(text.replace("n-cpu-moe = 30\n", "n-cpu-moe = 30\nload-mode = mmap\n", 1))
        old = time.time() - 30
        os.utime(ini, (old, old))
        r = self.refit("spill", "moe")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args[args.index("-lm") + 1], "none")
        self.args_file.unlink()
        r = self.refit("spill", "moetwo")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.spawned_args()
        self.assertEqual(args[args.index("-lm") + 1], "mmap")

    def test_dense_pin_is_compared_as_gpu_layers(self):
        r = self.refit("dense", "dense")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pinned n-gpu-layers = 12, the fitter now picks n-gpu-layers = 12", r.stdout)

    def test_the_pinned_split_is_never_passed_to_the_fitter(self):
        self.refit("spill", "moe")
        args = self.spawned_args()
        for flag in ("--n-cpu-moe", "-ncmoe", "-ngl", "--n-gpu-layers", "--fit"):
            self.assertNotIn(flag, args)

    def test_two_names_are_both_reported(self):
        r = self.refit("spill", "moe", "moetwo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("moe: pinned", r.stdout)
        self.assertIn("moetwo: pinned", r.stdout)

    def test_unknown_name_is_refused_naming_the_preset_models(self):
        r = self.refit("spill", "nope")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("nope", r.stderr)
        self.assertIn("moetwo", r.stderr)
        self.assertFalse(self.args_file.exists(), "probed a model that is not in the preset")

    def test_builder_newer_than_its_build_is_refused(self):
        # The preset would then pin a split the builder no longer declares.
        (self.repo / "build-moe").touch()
        r = self.refit("spill", "moe")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("make build", r.stderr)
        self.assertFalse(self.args_file.exists())

    def test_server_ini_edit_followed_by_make_build_is_not_stale(self):
        # make build rejoins models.ini after a server.ini edit but leaves each
        # model's .built stamp alone. Until 2026-11-11 refit compared server.ini
        # with the stamps and refused a fresh build as stale.
        now = time.time()
        for m in ("moe", "moetwo", "small", "dense"):
            os.utime(self.repo / "models" / m / ".built", (now - 50, now - 50))
        os.utime(self.repo / "server.ini", (now - 20, now - 20))
        os.utime(self.repo / "models" / "models.ini", (now - 10, now - 10))
        r = self.refit("spill", "moe")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_server_ini_newer_than_the_built_preset_is_refused(self):
        (self.repo / "server.ini").touch()
        r = self.refit("spill", "moe")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("make build", r.stderr)
        self.assertFalse(self.args_file.exists())

    def test_missing_built_preset_is_refused(self):
        (self.repo / "models" / "models.ini").unlink()
        r = self.refit("spill", "moe")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("make build", r.stderr)

    def test_busy_router_refuses_the_refit(self):
        body = json.dumps({"data": [{"id": "moe", "status": {"value": "loaded"}}]})
        r = self.refit("spill", "moe", env={"FAKE_BODY": body,
                                             "LLM_URL": "http://router.test:8080"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("llm unload", r.stderr)
        self.assertFalse(self.args_file.exists())

    def test_refit_without_a_name_is_refused(self):
        r = self.refit("spill")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--refit", r.stderr)
        self.assertFalse(self.args_file.exists())

    spawned_args = ProbeFitTests.spawned_args


class DenseOffloadTests(AddModelTestCase):
    """llama.cpp reports three different outcomes. The probe must tell them apart.

    Until 2026-09-16 it recognised only the MoE wording, `N layers (M
    overflowing)`, and read its absence as a perfect fit. A dense model spills by
    reducing GPU layers instead, prints no overflow clause, and was therefore
    written out with no split at all. With `fit = off` and `n-gpu-layers = 99` in
    server.ini, that builder tries to put every layer on the card and fails at
    load, and the discovered lineup picks it up on the next `make build`.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        fake = self.bin / "llama-server"
        fake.write_text(FAKE_SERVER)
        fake.chmod(0o755)
        self.args_file = Path(self.tmp.name) / "argv.txt"

    def probe(self, mode: str, name: str, gguf: str = "free-plain.gguf"):
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_MODE": mode,
               "FAKE_ARGS": str(self.args_file), "FIT_TIMEOUT": "10"}
        return self.run_add_model(stdin=f"{name}\n", args=[gguf], probe=True, env_extra=env)

    def active(self, name: str) -> list[str]:
        return [ln for ln in self.builder(name).splitlines()
                if ln.strip() and not ln.lstrip().startswith("#")]

    def test_dense_spill_pins_n_gpu_layers(self):
        r = self.probe("dense", "densey")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("'n-gpu-layers = 12'", self.builder("densey"))

    def test_dense_spill_does_not_pin_n_cpu_moe(self):
        """There are no experts to offload, so n-cpu-moe would be meaningless."""
        self.probe("dense", "densey2")
        self.assertFalse([ln for ln in self.active("densey2") if "n-cpu-moe" in ln])

    def test_dense_spill_is_not_reported_as_a_full_fit(self):
        r = self.probe("dense", "densey3")
        self.assertNotIn("fits entirely", r.stdout)

    def test_moe_spill_still_pins_n_cpu_moe_and_not_gpu_layers(self):
        r = self.probe("spill", "moey")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("'n-cpu-moe = 21'", self.builder("moey"))
        self.assertFalse([ln for ln in self.active("moey") if "n-gpu-layers" in ln])

    def test_true_full_fit_pins_neither(self):
        r = self.probe("fits", "fitty2")
        self.assertEqual(r.returncode, 0, r.stderr)
        act = self.active("fitty2")
        self.assertFalse([ln for ln in act if "n-cpu-moe" in ln or "n-gpu-layers" in ln])
        self.assertIn("fits entirely", r.stdout)

    def test_missing_offload_line_is_an_error_not_a_guess(self):
        r = self.probe("noinfo", "nothing")
        self.assertNotEqual(r.returncode, 0)
        self.assertRegex(r.stderr, r"/\S+\.log")
        self.assertFalse((self.repo / "build-nothing").exists())


class FitProvenanceTests(AddModelTestCase):
    """The fit line recorded beside the pinned value must be the decision.

    llama.cpp's fitter prints an intermediate stage before its final report, and
    both match a `CUDA0 ... MiB used` pattern. Recording the first one on
    2026-09-16 wrote `31 layers, 2861 MiB used, 5586 MiB free` beside
    `n-cpu-moe = 22`, which is not the split that was pinned and shows a margin
    more than twice the real one.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        fake = self.bin / "llama-server"
        fake.write_text(FAKE_SERVER)
        fake.chmod(0o755)

    def fit_comment(self, mode: str, name: str) -> str:
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_MODE": mode,
               "FAKE_ARGS": str(Path(self.tmp.name) / "argv.txt"), "FIT_TIMEOUT": "10"}
        r = self.run_add_model(stdin=f"{name}\n", args=["free-plain.gguf"], probe=True, env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [ln for ln in self.builder(name).splitlines() if ln.startswith("# Fit line:")]
        self.assertEqual(len(lines), 1, self.builder(name))
        return lines[0]

    def test_moe_records_the_decision_not_the_intermediate_stage(self):
        line = self.fit_comment("spill", "prov")
        self.assertIn("(21 overflowing)", line)
        self.assertIn("2082 MiB free", line)
        self.assertNotIn("5586 MiB free", line)

    def test_dense_records_its_final_line(self):
        line = self.fit_comment("dense", "provd")
        self.assertIn("12 layers", line)
        self.assertIn("2150 MiB free", line)


class StagedRepoPickTests(HuggingFaceCase):
    """ORG/REPO carries straight on into the scaffold when the pick is staged."""

    def stage(self, claimed_by: str | None) -> None:
        write_gguf(self.gguf_dir / "Model-IQ2_M.gguf")
        if claimed_by:
            (self.repo / f"build-{claimed_by}").write_text(
                f'MODEL_NAME="{claimed_by}"\nBASE_MODEL="Model-IQ2_M.gguf"\n')

    def test_staged_pick_claimed_by_a_builder_is_refused(self):
        self.stage(claimed_by="owner")
        r = self.lookup("Org/Some-GGUF", stdin="1\ndup\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("build-owner", r.stderr)
        self.assertFalse((self.repo / "build-dup").exists())

    def test_staged_unclaimed_pick_carries_on(self):
        self.stage(claimed_by=None)
        r = self.lookup("Org/Some-GGUF", stdin="1\nfresh\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.repo / "build-fresh").exists())


class ChecksumHandoffTests(HuggingFaceCase):
    """The download block verifies against HuggingFace's checksum, not by eye."""

    def check_lines(self, out: str) -> list[str]:
        return [ln.strip() for ln in out.splitlines() if "sha256sum -c" in ln]

    def test_block_sets_gguf_dir_before_using_it(self):
        r = self.lookup("DavidAU/Some-GGUF", stdin="2\n")
        lines = r.stdout.splitlines()
        setter = [i for i, ln in enumerate(lines) if 'GGUF_DIR="${GGUF_DIR:-$HOME/models/gguf}"' in ln]
        user = [i for i, ln in enumerate(lines) if "$GGUF_DIR/" in ln]
        self.assertTrue(setter, r.stdout)
        self.assertLess(setter[0], user[0], "GGUF_DIR is used before it is set")

    def test_lfs_file_prints_its_oid_as_a_sha256_check(self):
        r = self.lookup("DavidAU/Some-GGUF", stdin="2\n")
        checks = self.check_lines(r.stdout)
        self.assertEqual(len(checks), 1, r.stdout)
        self.assertIn(OID_IQ4, checks[0])
        self.assertIn("Model-IQ4_XS.gguf", checks[0])

    def test_file_without_lfs_prints_no_checksum_and_says_so(self):
        r = self.lookup("DavidAU/Some-GGUF", stdin="3\n")
        self.assertEqual(self.check_lines(r.stdout), [], r.stdout)
        self.assertRegex(r.stdout.lower(), r"no checksum")

    def test_each_shard_gets_its_own_check(self):
        r = self.lookup("DavidAU/Some-GGUF", stdin="4\n")
        checks = self.check_lines(r.stdout)
        self.assertEqual(len(checks), 3, r.stdout)
        for i, oid in enumerate(OID_BIG, start=1):
            match = [c for c in checks if f"-0000{i}-of-00003.gguf" in c]
            self.assertEqual(len(match), 1, checks)
            self.assertIn(oid, match[0])

    def test_printed_check_really_passes_on_a_match_and_fails_on_a_mismatch(self):
        """Run the emitted command itself, against real files."""
        import hashlib, json
        content = b"not really a gguf, but the bytes are what get hashed"
        good = hashlib.sha256(content).hexdigest()
        body = json.dumps([
            {"type": "file", "size": len(content), "path": "Tiny-Q4.gguf",
             "lfs": {"oid": good, "size": len(content)}},
        ])
        r = self.lookup("Org/Tiny-GGUF", body=body, stdin="1\n")
        checks = self.check_lines(r.stdout)
        self.assertEqual(len(checks), 1, r.stdout)

        target = Path(self.tmp.name) / "dl"
        target.mkdir()
        env = dict(os.environ, GGUF_DIR=str(target))

        (target / "Tiny-Q4.gguf").write_bytes(content)
        ok = subprocess.run(["bash", "-c", checks[0]], capture_output=True, text=True, env=env)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

        (target / "Tiny-Q4.gguf").write_bytes(content + b"truncated or tampered")
        bad = subprocess.run(["bash", "-c", checks[0]], capture_output=True, text=True, env=env)
        self.assertNotEqual(bad.returncode, 0, "the check passed on a file that does not match")
