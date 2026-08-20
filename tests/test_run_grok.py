import json
import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "skills" / "grok-build-delegator" / "scripts" / "run_grok.py"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=True)


class RunGrokTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.repo = base / "repo"
        (self.repo / "src" / "auth").mkdir(parents=True)
        (self.repo / "tests" / "auth").mkdir(parents=True)
        (self.repo / "src" / "auth" / "login.py").write_text("before\n", encoding="utf-8")
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.email", "tests@example.invalid")
        git(self.repo, "config", "user.name", "Tests")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "init")
        self.codex_home = base / "codex-home"
        self.grok_home = base / "grok-home"
        self.capture = base / "capture.json"
        self.fake = base / "fake-grok"
        self.fake.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, os, sys, time
                from pathlib import Path

                capture = os.environ.get("FAKE_GROK_CAPTURE")
                if capture:
                    Path(capture).write_text(json.dumps({
                        "argv": sys.argv[1:],
                        "delegated": os.environ.get("CODEX_GROK_DELEGATED"),
                        "policy": os.environ.get("CODEX_GROK_POLICY_FILE"),
                        "secret": os.environ.get("XAI_API_KEY"),
                        "home": os.environ.get("HOME"),
                    }), encoding="utf-8")
                target = os.environ.get("FAKE_GROK_WRITE")
                if target:
                    Path(target).write_text("after\\n", encoding="utf-8")
                delay = float(os.environ.get("FAKE_GROK_SLEEP", "0"))
                if delay:
                    time.sleep(delay)
                print(json.dumps({"type": "text", "data": "implemented"}))
                print(json.dumps({
                    "type": "end",
                    "stopReason": "end_turn",
                    "sessionId": "session-test-123",
                    "modelUsage": {"grok-4.6-build": {"modelCalls": 1}},
                }))
                raise SystemExit(int(os.environ.get("FAKE_GROK_EXIT", "0")))
                """
            ),
            encoding="utf-8",
        )
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)
        self.request = base / "request.json"
        self.write_request()

    def write_request(self, **overrides):
        request = {
            "goal": "重构登录",
            "implementation_plan": ["读取实现", "修改并测试"],
            "acceptance_criteria": ["登录测试通过"],
            "allowed_paths": ["src/auth/**", "tests/auth/**"],
            "allowed_deletions": [],
            "validation_commands": ["pytest tests/auth"],
            "execution_mode": "single",
            "allow_dependency_changes": False,
            "allowed_env": [
                "FAKE_GROK_CAPTURE", "FAKE_GROK_WRITE", "FAKE_GROK_SLEEP", "FAKE_GROK_EXIT"
            ],
        }
        request.update(overrides)
        self.request.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")

    def invoke(self, action="start", extra_args=None, env_overrides=None):
        self.assertTrue(RUNNER.is_file(), "run_grok.py 尚未实现")
        command = [
            "python3", str(RUNNER), action,
            "--cwd", str(self.repo),
            "--request", str(self.request),
            "--grok-bin", str(self.fake),
        ]
        if action == "resume":
            command.extend(["--session-id", "session-test-123"])
        if extra_args:
            command.extend(extra_args)
        env = os.environ.copy()
        env.update(
            {
                "CODEX_HOME": str(self.codex_home),
                "GROK_HOME": str(self.grok_home),
                "FAKE_GROK_CAPTURE": str(self.capture),
                "FAKE_GROK_WRITE": str(self.repo / "src" / "auth" / "login.py"),
            }
        )
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(command, text=True, capture_output=True, env=env, check=False)

    def test_start_uses_verified_headless_safety_flags(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["session_id"], "session-test-123")
        self.assertEqual(payload["model"], "grok-4.6-build")
        self.assertEqual(payload["changed_files"], ["src/auth/login.py"])
        capture = json.loads(self.capture.read_text(encoding="utf-8"))
        argv = capture["argv"]
        for pair in (
            ("--cwd", str(self.repo.resolve())),
            ("--permission-mode", "dontAsk"),
            ("--sandbox", "strict"),
            ("--output-format", "streaming-json"),
        ):
            index = argv.index(pair[0])
            self.assertEqual(argv[index + 1], pair[1])
        self.assertIn("--disable-web-search", argv)
        self.assertIn("--no-subagents", argv)
        self.assertEqual(argv.count("--allow"), 5)
        allow_values = [argv[index + 1] for index, value in enumerate(argv) if value == "--allow"]
        self.assertIn("Edit(src/auth/**)", allow_values)
        self.assertIn("Edit(tests/auth/**)", allow_values)
        self.assertNotIn("Edit", allow_values)
        self.assertIn("Bash(pytest tests/auth)", allow_values)
        self.assertNotIn("--model", argv)
        self.assertEqual(capture["delegated"], "1")
        self.assertTrue(Path(capture["policy"]).is_file())

    def test_explicit_model_is_passed_and_reported(self):
        result = self.invoke(extra_args=["--model", "grok-4.5"])
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["model"], "grok-4.5")
        argv = json.loads(self.capture.read_text(encoding="utf-8"))["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "grok-4.5")

    def test_resume_uses_session_id_and_accepts_previous_run_changes(self):
        first = self.invoke()
        self.assertEqual(first.returncode, 0, first.stderr)
        resumed = self.invoke(action="resume")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        argv = json.loads(self.capture.read_text(encoding="utf-8"))["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], "session-test-123")

    def test_existing_overlap_blocks_before_grok_runs(self):
        (self.repo / "src" / "auth" / "login.py").write_text("user edit\n", encoding="utf-8")
        result = self.invoke(env_overrides={"FAKE_GROK_CAPTURE": str(self.capture)})
        self.assertEqual(result.returncode, 22)
        self.assertEqual(json.loads(result.stdout)["status"], "blocked")
        self.assertFalse(self.capture.exists())

    def test_timeout_terminates_run_and_returns_21(self):
        result = self.invoke(
            extra_args=["--timeout", "0.1"],
            env_overrides={"FAKE_GROK_SLEEP": "5"},
        )
        self.assertEqual(result.returncode, 21)
        self.assertEqual(json.loads(result.stdout)["status"], "timeout")

    def test_secret_is_passed_but_redacted_from_run_files(self):
        secret = "xai" + "-test-secret-value-123456"
        result = self.invoke(env_overrides={"XAI_API_KEY": secret})
        self.assertEqual(result.returncode, 0, result.stderr)
        capture = json.loads(self.capture.read_text(encoding="utf-8"))
        self.assertEqual(capture["secret"], secret)
        run_dir = Path(json.loads(result.stdout)["run_directory"])
        for path in run_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret, path.read_text(encoding="utf-8", errors="replace"))

    def test_run_records_are_private(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        run_dir = Path(json.loads(result.stdout)["run_directory"])
        self.assertEqual(stat.S_IMODE(run_dir.stat().st_mode), 0o700)
        for path in run_dir.iterdir():
            if path.is_file():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_non_single_request_is_blocked(self):
        self.write_request(execution_mode="swarm")
        result = self.invoke()
        self.assertEqual(result.returncode, 22)
        self.assertIn("single", json.loads(result.stdout)["final_message"])


if __name__ == "__main__":
    unittest.main()
