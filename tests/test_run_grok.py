import json
import os
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "skills" / "grok-build-delegator" / "scripts" / "run_grok.py"
GUARD = ROOT / "skills" / "grok-build-delegator" / "scripts" / "guard_tool_use.py"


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
        self.guard_dst = self.grok_home / "hooks" / "codex-grok-build-delegator" / "guard_tool_use.py"
        self.guard_dst.parent.mkdir(parents=True)
        shutil.copy2(GUARD, self.guard_dst)
        hook = {
            "hooks": {"PreToolUse": [{"hooks": [{
                "type": "command", "command": f"python3 {self.guard_dst}", "timeout": 5,
            }]}]},
        }
        (self.grok_home / "hooks" / "codex-grok-build-delegator.json").write_text(
            json.dumps(hook), encoding="utf-8"
        )
        self.capture = base / "capture.json"
        self.fake = base / "fake-grok"
        self.fake.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, os, subprocess, sys, time
                from pathlib import Path

                capture = os.environ.get("FAKE_GROK_CAPTURE")
                if capture:
                    Path(capture).write_text(json.dumps({
                        "argv": sys.argv[1:],
                        "delegated": os.environ.get("CODEX_GROK_DELEGATED"),
                        "policy": os.environ.get("CODEX_GROK_POLICY_FILE"),
                        "policy_readable": Path(os.environ.get("CODEX_GROK_POLICY_FILE", "")).is_file(),
                        "secret": os.environ.get("XAI_API_KEY"),
                        "home": os.environ.get("HOME"),
                    }), encoding="utf-8")
                if os.environ.get("FAKE_GROK_HOOK_FAILURE"):
                    print(str(Path(os.environ["GROK_HOME"]) / "hooks" / "codex-grok-build-delegator" / "guard_tool_use.py") + ": Operation not permitted", file=sys.stderr)
                tool_id = "fake-tool-1"
                print(json.dumps({
                    "type": "tool_call", "toolCallId": tool_id, "toolName": "read_file",
                    "rawInput": {"target_file": "src/auth/login.py"},
                }), flush=True)
                if not os.environ.get("FAKE_GROK_HOOK_FAILURE") and not os.environ.get("FAKE_GROK_SKIP_HOOK"):
                    guard = Path(os.environ["GROK_HOME"]) / "hooks" / "codex-grok-build-delegator" / "guard_tool_use.py"
                    event = {
                        "hookEventName": "pre_tool_use", "toolUseId": tool_id,
                        "cwd": os.getcwd(), "workspaceRoot": os.getcwd(),
                        "toolName": "read_file", "toolInput": {"target_file": "src/auth/login.py"},
                    }
                    subprocess.run([sys.executable, str(guard)], input=json.dumps(event), text=True, env=os.environ, check=False)
                target = os.environ.get("FAKE_GROK_WRITE")
                if target:
                    Path(target).write_text("after\\n", encoding="utf-8")
                index_flag = os.environ.get("FAKE_GROK_INDEX_FLAG")
                if index_flag:
                    subprocess.run(["git", "update-index", "--assume-unchanged", index_flag], check=True)
                delay = float(os.environ.get("FAKE_GROK_SLEEP", "0"))
                if delay:
                    time.sleep(delay)
                echo_name = os.environ.get("FAKE_GROK_ECHO_ENV")
                text = os.environ.get(echo_name, "") if echo_name else (os.environ.get("XAI_API_KEY") if os.environ.get("FAKE_GROK_ECHO_SECRET") else "implemented")
                print(json.dumps({"type": "text", "data": text}))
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
                "FAKE_GROK_CAPTURE", "FAKE_GROK_WRITE", "FAKE_GROK_SLEEP", "FAKE_GROK_EXIT",
                "FAKE_GROK_ECHO_SECRET", "FAKE_GROK_INDEX_FLAG",
                "FAKE_GROK_HOOK_FAILURE", "FAKE_GROK_ECHO_ENV",
                "FAKE_GROK_SKIP_HOOK",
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
        self.assertTrue(capture["policy_readable"])
        self.assertTrue(Path(capture["policy"]).resolve().is_relative_to(self.grok_home.resolve()))
        self.assertEqual(stat.S_IMODE(Path(capture["policy"]).stat().st_mode), 0o600)

    def test_missing_installed_guard_blocks_before_cli(self):
        self.guard_dst.unlink()
        result = self.invoke()
        self.assertEqual(result.returncode, 22)
        self.assertEqual(json.loads(result.stdout)["status"], "blocked")
        self.assertFalse(self.capture.exists())

    def test_hook_execution_failure_is_blocked(self):
        result = self.invoke(env_overrides={"FAKE_GROK_HOOK_FAILURE": "1"})
        self.assertEqual(result.returncode, 22)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("Hook", payload["final_message"])

    def test_tool_call_without_guard_audit_is_blocked(self):
        result = self.invoke(env_overrides={"FAKE_GROK_SKIP_HOOK": "1"})
        self.assertEqual(result.returncode, 22)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("审计", payload["final_message"])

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
        result = self.invoke(env_overrides={"XAI_API_KEY": secret, "FAKE_GROK_ECHO_SECRET": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(secret, result.stdout)
        capture = json.loads(self.capture.read_text(encoding="utf-8"))
        self.assertEqual(capture["secret"], secret)
        run_dir = Path(json.loads(result.stdout)["run_directory"])
        for path in run_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret, path.read_text(encoding="utf-8", errors="replace"))

    def test_every_explicitly_allowed_environment_value_is_redacted(self):
        secret = "database-super-secret-654321"
        self.write_request(allowed_env=[
            "FAKE_GROK_CAPTURE", "FAKE_GROK_WRITE", "FAKE_GROK_ECHO_ENV", "DATABASE_PASSWORD",
        ])
        result = self.invoke(env_overrides={
            "DATABASE_PASSWORD": secret,
            "FAKE_GROK_ECHO_ENV": "DATABASE_PASSWORD",
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(secret, result.stdout)
        run_dir = Path(json.loads(result.stdout)["run_directory"])
        for path in run_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret, path.read_text(encoding="utf-8", errors="replace"))

    def test_short_pin_in_sensitive_environment_name_is_redacted(self):
        secret = "482913"
        self.write_request(allowed_env=[
            "FAKE_GROK_CAPTURE", "FAKE_GROK_WRITE", "FAKE_GROK_ECHO_ENV", "ACCESS_PIN",
        ])
        result = self.invoke(env_overrides={"ACCESS_PIN": secret, "FAKE_GROK_ECHO_ENV": "ACCESS_PIN"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(secret, result.stdout)
        run_dir = Path(json.loads(result.stdout)["run_directory"])
        self.assertNotIn(secret, (run_dir / "stdout.ndjson").read_text(encoding="utf-8"))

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

    def test_index_flag_change_is_blocked_even_when_status_hides_content(self):
        result = self.invoke(env_overrides={"FAKE_GROK_INDEX_FLAG": "src/auth/login.py"})
        self.assertEqual(result.returncode, 22)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("index", payload["final_message"].lower())

    def test_timeout_does_not_hide_out_of_scope_change_or_create_resume_state(self):
        outside = self.repo / "outside.txt"
        result = self.invoke(
            extra_args=["--timeout", "1.0"],
            env_overrides={"FAKE_GROK_SLEEP": "5", "FAKE_GROK_WRITE": str(outside)},
        )
        self.assertEqual(result.returncode, 22)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("越界", payload["final_message"])
        self.assertIn("超时", payload["final_message"])
        self.assertFalse((Path(payload["run_directory"]) / "session-state.json").exists())


if __name__ == "__main__":
    unittest.main()
