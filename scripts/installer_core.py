"""Idempotent installer for the Grok Build Delegator skill and global hook."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional


SKILL_NAME = "grok-build-delegator"
HOOK_NAME = "codex-grok-build-delegator.json"
MANIFEST_NAME = "install-manifest.json"


class InstallerError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files(root: Path) -> Iterable[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file() and "__pycache__" not in path.parts)


def render_hook(template: Path, guard_path: Path) -> str:
    try:
        value = json.loads(template.read_text(encoding="utf-8"))
        handler = value["hooks"]["PreToolUse"][0]["hooks"][0]
    except (OSError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise InstallerError(f"Hook 模板结构无效：{exc}") from exc
    if "__GUARD_PATH__" not in str(handler.get("command", "")):
        raise InstallerError("Hook 模板缺少 __GUARD_PATH__ 占位符")
    handler["command"] = "python3 " + shlex.quote(str(guard_path))
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
    path.chmod(0o600)


def chmod_private_tree(root: Path) -> None:
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            continue
        if path.is_dir():
            path.chmod(0o700)
        elif path.is_file():
            path.chmod(0o600)
    root.chmod(0o700)


def installed_hashes(skill_dst: Path, hook_dst: Path, guard_dst: Path) -> Dict[str, str]:
    files: Dict[str, str] = {}
    if skill_dst.is_dir():
        for path in iter_files(skill_dst):
            files[f"skill/{path.relative_to(skill_dst).as_posix()}"] = sha256(path)
    if hook_dst.is_file():
        files["hook"] = sha256(hook_dst)
    if guard_dst.is_file():
        files["guard"] = sha256(guard_dst)
    return files


def desired_hashes(skill_src: Path, rendered_hook: str, guard_src: Path) -> Dict[str, str]:
    files = {
        f"skill/{path.relative_to(skill_src).as_posix()}": sha256(path)
        for path in iter_files(skill_src)
    }
    files["hook"] = hashlib.sha256(rendered_hook.encode("utf-8")).hexdigest()
    files["guard"] = sha256(guard_src)
    return files


def read_manifest(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallerError(f"安装清单损坏：{exc}") from exc
    if not isinstance(value, dict) or value.get("skill_name") != SKILL_NAME or not isinstance(value.get("files"), dict):
        raise InstallerError("安装清单不是本项目的受管清单")
    return value


def verify_manifest(manifest: Dict[str, Any], skill_dst: Path, hook_dst: Path, guard_dst: Path) -> None:
    current = installed_hashes(skill_dst, hook_dst, guard_dst)
    if current != manifest["files"]:
        changed = sorted(set(current) ^ set(manifest["files"]) | {key for key in set(current) & set(manifest["files"]) if current[key] != manifest["files"][key]})
        raise InstallerError("受管安装已被修改，拒绝覆盖或卸载：" + ", ".join(changed))


def make_backup(control_root: Path, skill_dst: Path, hook_dst: Path, guard_root: Path) -> Optional[Path]:
    if not skill_dst.exists() and not hook_dst.exists() and not guard_root.exists():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + os.urandom(4).hex()
    backup = control_root / "backups" / stamp
    backup.mkdir(parents=True, mode=0o700)
    if skill_dst.exists():
        shutil.copytree(skill_dst, backup / "skill", symlinks=True)
    if hook_dst.exists():
        shutil.copy2(hook_dst, backup / "hook.json", follow_symlinks=False)
    if guard_root.exists():
        shutil.copytree(guard_root, backup / "guard", symlinks=True)
    chmod_private_tree(backup)
    return backup


def install(repo_root: Path, codex_home: Path, grok_home: Path, dry_run: bool) -> Dict[str, Any]:
    repo_root = Path(repo_root).resolve()
    codex_home = Path(codex_home).expanduser().resolve()
    grok_home = Path(grok_home).expanduser().resolve()
    skill_src = repo_root / "skills" / SKILL_NAME
    template = skill_src / "hooks" / HOOK_NAME
    if not (skill_src / "SKILL.md").is_file() or not template.is_file():
        raise InstallerError("仓库缺少 Skill 或 Hook 模板")

    skill_dst = codex_home / "skills" / SKILL_NAME
    hook_dst = grok_home / "hooks" / HOOK_NAME
    guard_root = grok_home / "hooks" / HOOK_NAME.removesuffix(".json")
    guard_dst = guard_root / "guard_tool_use.py"
    guard_src = skill_src / "scripts" / "guard_tool_use.py"
    control_root = codex_home / "grok-delegation"
    manifest_path = control_root / MANIFEST_NAME
    for target in (skill_dst, hook_dst, guard_root):
        if target.is_symlink():
            raise InstallerError(f"受管安装目标不得是符号链接：{target}")
    rendered = render_hook(template, guard_dst)
    desired = desired_hashes(skill_src, rendered, guard_src)
    manifest = read_manifest(manifest_path)

    if manifest:
        verify_manifest(manifest, skill_dst, hook_dst, guard_dst)
        if installed_hashes(skill_dst, hook_dst, guard_dst) == desired:
            return {"changed": False, "dry_run": dry_run, "skill": str(skill_dst), "hook": str(hook_dst)}

    if dry_run:
        return {"changed": True, "dry_run": True, "skill": str(skill_dst), "hook": str(hook_dst)}

    control_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    control_root.chmod(0o700)
    backup = None if manifest else make_backup(control_root, skill_dst, hook_dst, guard_root)

    skill_dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    hook_dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if skill_dst.exists():
        shutil.rmtree(skill_dst)
    if hook_dst.exists():
        hook_dst.unlink()
    if guard_root.exists():
        shutil.rmtree(guard_root)

    with tempfile.TemporaryDirectory(prefix="grok-skill-", dir=skill_dst.parent) as temp_dir:
        staged = Path(temp_dir) / SKILL_NAME
        shutil.copytree(skill_src, staged, symlinks=False, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        chmod_private_tree(staged)
        os.replace(staged, skill_dst)
    write_private(hook_dst, rendered)
    write_private(guard_dst, guard_src.read_text(encoding="utf-8"))

    files = installed_hashes(skill_dst, hook_dst, guard_dst)
    manifest_value = {
        "schema_version": 1,
        "skill_name": SKILL_NAME,
        "skill_path": str(skill_dst),
        "hook_path": str(hook_dst),
        "guard_path": str(guard_dst),
        "files": files,
        "backup_path": str(backup) if backup else None,
    }
    write_private(manifest_path, json.dumps(manifest_value, ensure_ascii=False, indent=2) + "\n")
    return {"changed": True, "dry_run": False, "skill": str(skill_dst), "hook": str(hook_dst), "backup": str(backup) if backup else None}


def purge_run_directories(runs: Path) -> None:
    if not runs.is_dir():
        return
    for path in runs.iterdir():
        if path.is_dir() and (path / ".codex-grok-delegation-run").is_file():
            shutil.rmtree(path)
    if not any(runs.iterdir()):
        runs.rmdir()


def purge_managed_data(control_root: Path, grok_home: Path) -> None:
    requests = control_root / "requests"
    if requests.is_dir():
        shutil.rmtree(requests)
    purge_run_directories(control_root / "runs")
    purge_run_directories(grok_home / "codex-grok-build-delegator" / "runs")


def uninstall(codex_home: Path, grok_home: Path, dry_run: bool, purge_data: bool) -> Dict[str, Any]:
    codex_home = Path(codex_home).expanduser().resolve()
    grok_home = Path(grok_home).expanduser().resolve()
    skill_dst = codex_home / "skills" / SKILL_NAME
    hook_dst = grok_home / "hooks" / HOOK_NAME
    guard_root = grok_home / "hooks" / HOOK_NAME.removesuffix(".json")
    guard_dst = guard_root / "guard_tool_use.py"
    control_root = codex_home / "grok-delegation"
    manifest_path = control_root / MANIFEST_NAME
    manifest = read_manifest(manifest_path)
    if not manifest:
        return {"changed": False, "dry_run": dry_run}
    verify_manifest(manifest, skill_dst, hook_dst, guard_dst)
    if dry_run:
        return {"changed": True, "dry_run": True, "skill": str(skill_dst), "hook": str(hook_dst)}
    shutil.rmtree(skill_dst)
    hook_dst.unlink()
    if guard_root.exists():
        shutil.rmtree(guard_root)
    manifest_path.unlink()
    if purge_data:
        purge_managed_data(control_root, grok_home)
    return {"changed": True, "dry_run": False, "skill": str(skill_dst), "hook": str(hook_dst)}
