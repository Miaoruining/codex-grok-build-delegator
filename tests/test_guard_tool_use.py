import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "skills" / "grok-build-delegator" / "scripts" / "guard_tool_use.py"


class GuardToolUseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name) / "repo"
        (self.workspace / "src" / "auth").mkdir(parents=True)
        (self.workspace / "tests" / "auth").mkdir(parents=True)
        (self.workspace / "src" / "auth" / "login.py").write_text("ok\n", encoding="utf-8")
        self.policy = Path(self.temp.name) / "policy.json"
        self.audit = Path(self.temp.name) / "guard-audit.jsonl"
        self.policy.write_text(
            json.dumps(
                {
                    "workspace_root": str(self.workspace),
                    "allowed_paths": ["src/auth/**", "tests/auth/**"],
                    "allowed_deletions": [],
                    "validation_commands": ["pytest tests/auth"],
                    "allow_dependency_changes": False,
                }
            ),
            encoding="utf-8",
        )

    def invoke(self, tool_name, tool_input, delegated=True):
        self.assertTrue(GUARD.is_file(), "guard_tool_use.py 尚未实现")
        event = {
            "hookEventName": "pre_tool_use",
            "sessionId": "session-test",
            "toolUseId": "tool-test",
            "cwd": str(self.workspace),
            "workspaceRoot": str(self.workspace),
            "toolName": tool_name,
            "toolInput": tool_input,
        }
        env = os.environ.copy()
        env["CODEX_GROK_POLICY_FILE"] = str(self.policy)
        env["CODEX_GROK_AUDIT_FILE"] = str(self.audit)
        env["CODEX_GROK_RUN_ID"] = "run-test"
        if delegated:
            env["CODEX_GROK_DELEGATED"] = "1"
        else:
            env.pop("CODEX_GROK_DELEGATED", None)
        return subprocess.run(
            ["python3", str(GUARD)],
            input=json.dumps(event),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def assert_denied(self, result, fragment):
        self.assertEqual(result.returncode, 2, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["decision"], "deny")
        self.assertIn(fragment, payload["reason"])

    def test_manual_grok_session_is_not_intercepted(self):
        result = self.invoke("Bash", {"command": "git commit -am nope"}, delegated=False)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_read_inside_workspace_is_allowed(self):
        result = self.invoke("read_file", {"target_file": "src/auth/login.py"})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_read_outside_workspace_and_sensitive_file_are_denied(self):
        outside = self.invoke("Read", {"file_path": "/etc/passwd"})
        self.assert_denied(outside, "项目外")
        sensitive = self.invoke("Read", {"file_path": ".env"})
        self.assert_denied(sensitive, "敏感")

    def test_real_target_file_field_cannot_bypass_path_policy(self):
        outside = self.invoke("read_file", {"target_file": "/etc/passwd"})
        self.assert_denied(outside, "项目外")
        missing = self.invoke("read_file", {"limit": 30})
        self.assert_denied(missing, "路径")
        write = self.invoke("search_replace", {"target_file": "src/admin.py"})
        self.assert_denied(write, "允许范围")

    def test_edit_requires_allowed_path(self):
        allowed = self.invoke("search_replace", {"file_path": "src/auth/login.py"})
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        denied = self.invoke("Edit", {"file_path": "src/admin.py"})
        self.assert_denied(denied, "允许范围")

    def test_dependency_change_and_delete_need_explicit_permission(self):
        dependency = self.invoke("Edit", {"file_path": "src/auth/package.json"})
        self.assert_denied(dependency, "依赖")
        deletion = self.invoke(
            "Edit", {"file_path": "src/auth/login.py", "new_string": "", "old_string": "ok\n", "is_delete": True}
        )
        self.assert_denied(deletion, "删除")

    def test_exact_validation_command_is_allowed(self):
        result = self.invoke("run_terminal_command", {"command": "pytest tests/auth"})
        self.assertEqual(result.returncode, 0, result.stderr)
        chained = self.invoke("Bash", {"command": "pytest tests/auth && env"})
        self.assert_denied(chained, "未批准")

    def test_unlisted_git_commands_are_denied(self):
        read = self.invoke("Bash", {"command": "git status --short"})
        self.assert_denied(read, "未批准")
        write = self.invoke("Bash", {"command": "git commit -am change"})
        self.assert_denied(write, "未批准")

    def test_read_only_shell_cannot_escape_workspace(self):
        find_outside = self.invoke("Bash", {"command": "find /etc -maxdepth 1"})
        self.assert_denied(find_outside, "未批准")
        git_outside = self.invoke("Bash", {"command": "git diff --no-index /etc/passwd src/auth/login.py"})
        self.assert_denied(git_outside, "未批准")

    def test_read_only_named_tools_with_write_flags_are_denied(self):
        for command in (
            "find . -delete",
            "sed -i.bak 's/x/y/' src/auth/login.py",
            "rg --pre 'touch pwned' needle .",
        ):
            with self.subTest(command=command):
                self.assert_denied(self.invoke("Bash", {"command": command}), "未批准")

    def test_external_actions_and_shell_indirection_are_denied(self):
        external = self.invoke("Bash", {"command": "gh pr create"})
        self.assert_denied(external, "未批准")
        redirect = self.invoke("Bash", {"command": "python -c 'print(1)' > src/auth/out.txt"})
        self.assert_denied(redirect, "未批准")

    def test_unknown_tool_is_denied_by_default(self):
        result = self.invoke("unexpected_tool", {"target_file": "src/auth/login.py"})
        self.assert_denied(result, "未批准的工具")

    def test_each_delegated_tool_call_writes_an_audit_record(self):
        allowed = self.invoke("read_file", {"target_file": "src/auth/login.py"})
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        denied = self.invoke("read_file", {"target_file": "/etc/passwd"})
        self.assertEqual(denied.returncode, 2, denied.stderr)
        records = [json.loads(line) for line in self.audit.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([record["decision"] for record in records], ["allow", "deny"])
        self.assertTrue(all(record["run_id"] == "run-test" for record in records))
        self.assertTrue(all(record["tool_use_id"] == "tool-test" for record in records))
        self.assertTrue(all("reason" not in record for record in records))


if __name__ == "__main__":
    unittest.main()
