#!/usr/bin/env python3
"""
`make build` prunes models/<name>/ when build-<name> is gone. No GGUF or server:
the real Makefile runs in a scratch tree with stub builders. Run with:

    python3 -m unittest eval/test_makefile.py -v

Why this exists: deleting a builder left models/unlocked/ behind (audit
2026-11-10). The Makefile already dropped the model from models.ini, but its
generated folder stayed and looked like a live model.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# A mutation run points this at a scratch copy, never the tracked Makefile (AGENTS.md).
MAKEFILE = Path(os.environ.get("MAKEFILE_SRC", REPO / "Makefile"))

STUB_BUILDER = """#!/usr/bin/env bash
set -euo pipefail
name="${0##*build-}"
mkdir -p "models/$name"
printf '[%s]\\nmodel = stub\\n' "$name" > "models/$name/preset.ini"
"""


class MakeBuildPrunes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copy(MAKEFILE, self.root / "Makefile")
        (self.root / "server.ini").write_text("version = 1\n")
        (self.root / "build-common.sh").write_text("")
        for d in ("prompts", "memory", "models"):
            (self.root / d).mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def builder(self, name: str) -> None:
        path = self.root / f"build-{name}"
        path.write_text(STUB_BUILDER)
        path.chmod(0o755)

    def make_build(self, env=None) -> subprocess.CompletedProcess:
        result = subprocess.run(["make", "-C", str(self.root), "build"], env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def models(self) -> list[str]:
        return sorted(p.name for p in (self.root / "models").iterdir())

    def incremental_fixture(self):
        shutil.copy(REPO / "build-common.sh", self.root)
        (self.root / "memory/user.md").write_text("profile")
        (self.root / "base.gguf").touch()
        for name in ("a", "b"):
            builder = self.root / f"build-{name}"
            builder.write_text(f"""#!/usr/bin/env bash
set -euo pipefail
MODEL_NAME={name}
BASE_MODEL=base.gguf
LOAD=()
source ./build-common.sh
""")
            builder.chmod(0o755)
        env = dict(os.environ, GGUF_DIR=str(self.root))
        self.make_build(env)
        return env

    def test_failed_writes(self):
        env = self.incremental_fixture()
        deploy = self.root / "deployed"
        deploy.mkdir()
        (deploy / "models.ini").write_text("prior deployment")
        (self.root / "memory/user.md").write_text("changed profile")
        (self.root / "server.ini").write_text("version = 2")
        env["PATH"] = f"{self.root}:{env['PATH']}"
        for command, folder in (("awk", "models/a"), ("cat", "models"), ("cp", "deployed")):
            with self.subTest(command=command):
                stub = self.root / command
                output = ' > "$2"' if command == "cp" else ""
                stub.write_text(f"#!/bin/sh\necho partial{output}\necho injected >&2\nexit 7\n")
                stub.chmod(0o755)
                directory = self.root / folder
                before = {p.name: p.read_bytes() if p.is_file() else None
                          for p in directory.iterdir()}
                result = subprocess.run(["make", "deploy", f"DEPLOY_DIR={deploy}"],
                                        cwd=self.root, env=env, capture_output=True,
                                        text=True, timeout=60)
                stub.unlink()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("injected", result.stderr)
                self.assertEqual(set(before), {p.name for p in directory.iterdir()})
                for name, data in before.items():
                    if data is not None:
                        self.assertEqual((directory / name).read_bytes(), data, name)

    def test_atomic_replacement(self):
        env = self.incremental_fixture()
        deploy = self.root / "deployed"
        args = ["make", "deploy", f"DEPLOY_DIR={deploy}"]
        subprocess.run(args, cwd=self.root, env=env, check=True, capture_output=True, timeout=60)
        models = self.root / "models"
        paths = [models / "models.ini", deploy / "models.ini", *(models / "a").iterdir()]
        for path in paths:
            path.chmod(0o640)
        original = {p: p.stat().st_ino for p in paths}
        (self.root / "memory/user.md").write_text("new profile")
        (self.root / "server.ini").write_text("version = 2\n")
        subprocess.run(args, cwd=self.root, env=env, check=True, capture_output=True, timeout=60)
        self.assertIn("new profile", (models / "a/prompt.txt").read_text())
        self.assertEqual((deploy / "models.ini").read_bytes(), (models / "models.ini").read_bytes())
        self.assertIn("version = 2", (deploy / "models.ini").read_text())
        for path, inode in original.items():
            with self.subTest(path=path.name):
                self.assertNotEqual(path.stat().st_ino, inode)
                self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_incremental_build(self):
        env = self.incremental_fixture()
        models = self.root / "models"
        prompt = models / "a/prompt.txt"
        rule = self.root / "prompts/rule.md"
        stable = prompt.stat().st_mtime_ns
        self.make_build(env)
        self.assertEqual(prompt.stat().st_mtime_ns, stable)

        rule.write_text("original rule")
        os.utime(rule, (1, 1))
        with self.subTest(change="old addition"):
            self.make_build(env)
            self.assertIn("original rule", prompt.read_text())

        rule.write_text("updated rule")
        os.utime(rule, (1, 1))
        with self.subTest(change="backdated edit"):
            self.make_build(env)
            self.assertIn("updated rule", prompt.read_text())
            self.assertIn("updated rule", (models / "b/prompt.txt").read_text())

        renamed = rule.rename(self.root / "prompts/new rule.md")
        with self.subTest(change="rename"):
            self.make_build(env)
            self.assertIn("prompts/new rule.md", (models / "a/system.txt").read_text())
        # Establish a known built rule independently of the rename assertion.
        renamed.unlink()
        rule.write_text("updated rule")
        (models / "a/.built").unlink()
        self.make_build(env)
        self.assertIn("updated rule", prompt.read_text())
        rule.unlink()
        with self.subTest(change="delete"):
            self.make_build(env)
            self.assertNotIn("updated rule", prompt.read_text())

        other = (models / "b/preset.ini").stat().st_mtime_ns
        builder = self.root / "build-a"
        builder.write_text(builder.read_text().replace("LOAD=()", 'LOAD=("threads = 2")'))
        os.utime(builder, (1, 1))
        with self.subTest(change="single builder"):
            self.make_build(env)
            self.assertIn("threads = 2", (models / "a/preset.ini").read_text())
            self.assertEqual((models / "b/preset.ini").stat().st_mtime_ns, other)

        weights = self.root / "new weights"
        weights.mkdir()
        (weights / "base.gguf").touch()
        env["GGUF_DIR"] = str(weights)
        with self.subTest(change="weight directory"):
            self.make_build(env)
            self.assertEqual((models / "models.ini").read_text().count(str(weights / "base.gguf")), 2)

        (self.root / "memory/user.md").unlink()
        result = subprocess.run(["make", "build"], cwd=self.root, env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no personal context", result.stderr)

    def test_missing_generated_files(self):
        env = self.incremental_fixture()
        model = self.root / "models/a"
        for filename, content in (("system.txt", "profile"), ("prompt.txt", "profile"),
                                  ("preset.ini", "base.gguf")):
            with self.subTest(filename=filename):
                output = model / filename
                output.unlink()
                self.make_build(env)
                self.assertTrue(output.is_file())
                self.assertIn(content, output.read_text())

    def test_model_file_dependencies(self):
        shutil.copy(REPO / "build-common.sh", self.root)
        (self.root / "memory/user.md").write_text("fixture")
        weights = self.root / "alternate weights"
        weights.mkdir()
        builder = self.root / "build-a"
        builder.write_text("""#!/usr/bin/env bash
set -euo pipefail
MODEL_NAME=a
BASE_MODEL=base.gguf
LOAD=("mmproj = $GGUF_DIR/vision file.gguf" "spec-draft-model = $GGUF_DIR/draft.gguf")
source ./build-common.sh
""")
        builder.chmod(0o755)
        env = dict(os.environ, GGUF_DIR=str(weights))
        files = ("base.gguf", "vision file.gguf", "draft.gguf")
        for name in files:
            (weights / name).touch()
        preset = self.root / "models/a/preset.ini"
        for warm in (False, True):
            if warm:
                self.make_build(env)
                original = preset.stat().st_mtime_ns
                self.make_build(env)
                self.assertEqual(preset.stat().st_mtime_ns, original)
            for name in files:
                with self.subTest(warm=warm, missing=name):
                    if not warm and preset.parent.exists():
                        shutil.rmtree(preset.parent)
                    missing = weights / name
                    missing.unlink()
                    result = subprocess.run(["make", "build"], cwd=self.root, env=env,
                                            capture_output=True, text=True, timeout=60)
                    missing.touch()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(str(missing), result.stderr)
                    self.assertIn("'a'", result.stderr)
                    self.assertEqual(preset.exists(), warm)
                    if warm:
                        self.assertEqual(preset.stat().st_mtime_ns, original)

    def test_base_only_builder(self):
        shutil.copy(REPO / "build-common.sh", self.root)
        (self.root / "memory/user.md").write_text("fixture")
        (self.root / "base.gguf").touch()
        builder = self.root / "build-a"
        builder.write_text("""#!/usr/bin/env bash
set -euo pipefail
MODEL_NAME=a
BASE_MODEL=base.gguf
LOAD=()
source ./build-common.sh
""")
        builder.chmod(0o755)
        self.make_build(dict(os.environ, GGUF_DIR=str(self.root)))

    def test_verification_output_root(self):
        self.builder("a")
        self.builder("b")
        runner = self.root / "eval" / "run-persona.py"
        runner.parent.mkdir()
        runner.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$@" > args.txt\n'
            'exit "${RUNNER_EXIT:-0}"\n'
        )
        runner.chmod(0o755)
        env = os.environ.copy()
        env.pop("OUT_ROOT", None)
        scratch = ".scratch/persona/"
        for target in ("check", "persona"):
            for value, expected in ((None, scratch), ("", scratch), ("   ", scratch),
                                    ("custom results", "custom results")):
                with self.subTest(target=target, value=value):
                    cmd = ["make", target, "ATTEMPTS=2"]
                    if value is not None:
                        cmd.append(f"OUT_ROOT={value}")
                    result = subprocess.run(cmd, cwd=self.root, env=env, timeout=60,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual((self.root / "args.txt").read_text().splitlines(),
                                     ["--models", "a", "b", "--attempts", "2",
                                      "--out-root", expected])
            with self.subTest(target=target, runner_error=True):
                result = subprocess.run(["make", target], cwd=self.root, timeout=60,
                                        env=dict(env, RUNNER_EXIT="7"), capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"Error 7", result.stderr)

    def test_no_orphan_removes_nothing(self):
        self.builder("a")
        self.builder("b")
        result = self.make_build()
        self.assertEqual(self.models(), ["a", "b", "models.ini"])
        self.assertNotIn("removing", result.stdout)

    def test_orphan_folder_is_removed_and_named(self):
        self.builder("a")
        old = self.root / "models" / "old"
        old.mkdir()
        (old / "preset.ini").write_text("[old]\n")
        result = self.make_build()
        self.assertEqual(self.models(), ["a", "models.ini"])
        self.assertIn("models/old", result.stdout)

    def test_models_ini_and_loose_files_are_kept(self):
        self.builder("a")
        (self.root / "models" / "notes.txt").write_text("keep")
        self.make_build()
        self.assertEqual((self.root / "models" / "notes.txt").read_text(), "keep")
        self.assertIn("[a]", (self.root / "models" / "models.ini").read_text())

    def test_no_model_folders_is_not_a_wildcard(self):
        # An unmatched models/*/ stays a literal string in sh. The prune must skip
        # it, not hand "*" to rm.
        (self.root / "models" / "notes.txt").write_text("keep")
        self.make_build()
        self.assertEqual(self.models(), ["models.ini", "notes.txt"])

    def test_empty_models_folder_builds(self):
        self.builder("a")
        shutil.rmtree(self.root / "models")
        self.make_build()
        self.assertEqual(self.models(), ["a", "models.ini"])


if __name__ == "__main__":
    unittest.main()
