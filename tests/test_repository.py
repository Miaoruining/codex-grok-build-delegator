import re
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "grok-build-delegator"


class RepositoryContractTests(unittest.TestCase):
    def test_required_public_files_exist(self):
        required = (
            "README.md",
            "LICENSE",
            "CONTRIBUTING.md",
            ".gitignore",
            "docs/SECURITY.md",
            "skills/grok-build-delegator/SKILL.md",
            "skills/grok-build-delegator/agents/openai.yaml",
            "skills/grok-build-delegator/references/delegation-contract.md",
            "skills/grok-build-delegator/hooks/codex-grok-build-delegator.json",
            "skills/grok-build-delegator/scripts/run_grok.py",
            "skills/grok-build-delegator/scripts/guard_tool_use.py",
            "scripts/install.py",
            "scripts/uninstall.py",
            "scripts/installer_core.py",
        )
        missing = [path for path in required if not (ROOT / path).is_file()]
        self.assertEqual(missing, [])

    def test_skill_metadata_is_explicit_and_discriminating(self):
        path = SKILL / "SKILL.md"
        if not path.exists():
            self.skipTest("SKILL.md 尚未创建")
        text = path.read_text(encoding="utf-8")
        match = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(match)
        frontmatter = match.group(1)
        self.assertIn("name: grok-build-delegator", frontmatter)
        description = next(
            line.removeprefix("description:").strip()
            for line in frontmatter.splitlines()
            if line.startswith("description:")
        )
        self.assertTrue(description.startswith("Use when"))
        self.assertIn("Grok", description)
        self.assertNotIn("Codex 亲自", description)
        self.assertIn("--no-subagents", text)
        self.assertIn("独立验收", text)

    def test_readme_covers_public_usage_and_boundaries(self):
        path = ROOT / "README.md"
        if not path.exists():
            self.skipTest("README 尚未创建")
        text = path.read_text(encoding="utf-8")
        for keyword in (
            "安装",
            "卸载",
            "安全",
            "Grok Build",
            "--model",
            "XAI_API_KEY",
            "English Summary",
        ):
            self.assertIn(keyword, text)
        self.assertIn("明确指定", text)
        self.assertIn("Codex", text)

    def test_public_text_has_no_private_paths_or_secret_values(self):
        private_path = re.compile("/" + r"Users/[^/\s]+|/var/" + "folders/")
        secret = re.compile(r"(?:xai-[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{16,})")
        offenders = []
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts or "__pycache__" in path.parts:
                continue
            if path.suffix not in {".md", ".py", ".yaml", ".yml", ".json", ".txt"} and path.name != ".gitignore":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if private_path.search(text) or secret.search(text):
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_license_is_apache_2(self):
        path = ROOT / "LICENSE"
        if not path.exists():
            self.skipTest("LICENSE 尚未创建")
        text = path.read_text(encoding="utf-8")
        self.assertIn("Apache License", text)
        self.assertIn("Version 2.0", text)

    def test_pre_tool_hook_matches_every_tool_for_default_deny(self):
        hook = json.loads(
            (SKILL / "hooks" / "codex-grok-build-delegator.json").read_text(encoding="utf-8")
        )
        group = hook["hooks"]["PreToolUse"][0]
        self.assertNotIn("matcher", group)


if __name__ == "__main__":
    unittest.main()
