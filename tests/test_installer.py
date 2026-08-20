import importlib.util
import json
import os
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CORE_PATH = ROOT / "scripts" / "installer_core.py"
INSTALL = ROOT / "scripts" / "install.py"
UNINSTALL = ROOT / "scripts" / "uninstall.py"


def load_core():
    if not CORE_PATH.is_file():
        raise AssertionError("installer_core.py 尚未实现")
    spec = importlib.util.spec_from_file_location("installer_core", CORE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


def snapshot(root):
    if not root.exists():
        return {}
    result = {}
    for path in root.rglob("*"):
        if path.is_file():
            result[str(path.relative_to(root))] = path.read_bytes()
    return result


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.codex_home = base / "codex"
        self.grok_home = base / "grok"

    @property
    def skill_dst(self):
        return self.codex_home / "skills" / "grok-build-delegator"

    @property
    def hook_dst(self):
        return self.grok_home / "hooks" / "codex-grok-build-delegator.json"

    @property
    def guard_dst(self):
        return self.grok_home / "hooks" / "codex-grok-build-delegator" / "guard_tool_use.py"

    @property
    def manifest(self):
        return self.codex_home / "grok-delegation" / "install-manifest.json"

    def test_install_copies_skill_renders_hook_and_writes_manifest(self):
        core = load_core()
        result = core.install(ROOT, self.codex_home, self.grok_home, dry_run=False)
        self.assertTrue(result["changed"])
        self.assertTrue((self.skill_dst / "SKILL.md").is_file())
        hook = self.hook_dst.read_text(encoding="utf-8")
        self.assertNotIn("__GUARD_PATH__", hook)
        self.assertTrue(self.guard_dst.is_file())
        self.assertIn(str(self.guard_dst), hook)
        self.assertNotIn(str(self.skill_dst), hook)
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(manifest["skill_name"], "grok-build-delegator")
        self.assertIn("files", manifest)
        self.assertIn("guard", manifest["files"])
        self.assertEqual(stat.S_IMODE(self.manifest.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.hook_dst.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.guard_dst.stat().st_mode), 0o600)

    def test_reinstall_is_true_noop(self):
        core = load_core()
        core.install(ROOT, self.codex_home, self.grok_home, dry_run=False)
        paths = [self.manifest, self.hook_dst, self.skill_dst / "SKILL.md"]
        before = {path: path.stat().st_mtime_ns for path in paths}
        time.sleep(0.01)
        result = core.install(ROOT, self.codex_home, self.grok_home, dry_run=False)
        after = {path: path.stat().st_mtime_ns for path in paths}
        self.assertFalse(result["changed"])
        self.assertEqual(before, after)

    def test_foreign_targets_are_backed_up_before_install(self):
        core = load_core()
        self.skill_dst.mkdir(parents=True)
        (self.skill_dst / "private.txt").write_text("keep me", encoding="utf-8")
        self.hook_dst.parent.mkdir(parents=True)
        self.hook_dst.write_text('{"foreign": true}\n', encoding="utf-8")
        core.install(ROOT, self.codex_home, self.grok_home, dry_run=False)
        backups = list((self.codex_home / "grok-delegation" / "backups").glob("*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "skill" / "private.txt").read_text(), "keep me")
        self.assertEqual((backups[0] / "hook.json").read_text(), '{"foreign": true}\n')

    def test_dry_run_changes_nothing(self):
        core = load_core()
        before_codex = snapshot(self.codex_home)
        before_grok = snapshot(self.grok_home)
        result = core.install(ROOT, self.codex_home, self.grok_home, dry_run=True)
        self.assertTrue(result["changed"])
        self.assertEqual(snapshot(self.codex_home), before_codex)
        self.assertEqual(snapshot(self.grok_home), before_grok)

    def test_uninstall_removes_managed_files(self):
        core = load_core()
        core.install(ROOT, self.codex_home, self.grok_home, dry_run=False)
        result = core.uninstall(self.codex_home, self.grok_home, dry_run=False, purge_data=False)
        self.assertTrue(result["changed"])
        self.assertFalse(self.skill_dst.exists())
        self.assertFalse(self.hook_dst.exists())
        self.assertFalse(self.guard_dst.exists())
        self.assertFalse(self.manifest.exists())

    def test_uninstall_refuses_modified_managed_file(self):
        core = load_core()
        core.install(ROOT, self.codex_home, self.grok_home, dry_run=False)
        with (self.skill_dst / "SKILL.md").open("a", encoding="utf-8") as handle:
            handle.write("\n用户修改\n")
        with self.assertRaises(core.InstallerError):
            core.uninstall(self.codex_home, self.grok_home, dry_run=False, purge_data=False)
        self.assertTrue(self.skill_dst.exists())

    def test_cli_supports_explicit_homes(self):
        self.assertTrue(INSTALL.is_file(), "install.py 尚未实现")
        install = subprocess.run(
            ["python3", str(INSTALL), "--codex-home", str(self.codex_home), "--grok-home", str(self.grok_home)],
            cwd=ROOT, text=True, capture_output=True, check=False,
        )
        self.assertEqual(install.returncode, 0, install.stderr)
        uninstall = subprocess.run(
            ["python3", str(UNINSTALL), "--codex-home", str(self.codex_home), "--grok-home", str(self.grok_home)],
            cwd=ROOT, text=True, capture_output=True, check=False,
        )
        self.assertEqual(uninstall.returncode, 0, uninstall.stderr)


if __name__ == "__main__":
    unittest.main()
