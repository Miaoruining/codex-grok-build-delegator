#!/usr/bin/env python3
"""Run-scoped PreToolUse policy for Grok Build delegation."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Sequence


class PolicyViolation(ValueError):
    """A tool call violates the delegated request."""


class HookConfigurationError(ValueError):
    """The hook cannot evaluate the policy safely."""


READ_TOOLS = {"Read", "Grep", "Glob", "ListDir", "read_file", "grep", "list_dir"}
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "search_replace", "write_file"}
BASH_TOOLS = {"Bash", "run_terminal_command"}
PATH_KEYS = ("file_path", "filePath", "path", "target", "directory")
DEPENDENCY_FILES = {
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "pyproject.toml", "poetry.lock", "requirements.txt", "pdm.lock",
    "pom.xml", "build.gradle", "build.gradle.kts", "gradle.lockfile",
    "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "Gemfile", "Gemfile.lock",
}
SENSITIVE_NAMES = {
    ".env", ".git", ".ssh", ".aws", ".gnupg", ".npmrc", ".pypirc",
    "id_rsa", "id_ed25519", "credentials", "auth.json",
}
READ_ONLY_COMMANDS = {
    "pwd", "ls", "find", "rg", "grep", "sed", "head", "tail", "wc",
    "stat", "file", "tree", "test", "which", "true", "false",
}
GIT_READ_SUBCOMMANDS = {
    "status", "diff", "log", "show", "rev-parse", "ls-files", "grep",
    "describe", "name-rev", "cat-file", "branch",
}
EXTERNAL_COMMANDS = {
    "gh", "curl", "wget", "ssh", "scp", "sftp", "rsync", "ftp",
    "kubectl", "helm", "terraform", "pulumi", "vercel", "netlify",
    "aws", "gcloud", "az", "docker", "podman",
}


def deny(reason: str) -> int:
    print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
    print(reason, file=sys.stderr)
    return 2


def load_json(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HookConfigurationError(f"无法读取委派策略：{exc}") from exc
    if not isinstance(value, dict):
        raise HookConfigurationError("委派策略必须是 JSON 对象")
    return value


def ensure_inside(target: Path, workspace: Path) -> Path:
    resolved = target.resolve(strict=False)
    try:
        return resolved.relative_to(workspace)
    except ValueError as exc:
        raise PolicyViolation(f"拒绝访问项目外路径：{target}") from exc


def resolve_relative(value: str, workspace: Path, cwd: Path) -> PurePosixPath:
    if not value or "\x00" in value:
        raise PolicyViolation("路径为空或无效")
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = cwd / candidate
    relative = ensure_inside(candidate, workspace)
    return PurePosixPath(relative.as_posix())


def glob_regex(pattern: str) -> re.Pattern[str]:
    pieces: List[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                pieces.append(".*")
                index += 2
                continue
            pieces.append("[^/]*")
        elif char == "?":
            pieces.append("[^/]")
        else:
            pieces.append(re.escape(char))
        index += 1
    return re.compile("^" + "".join(pieces) + "$")


def path_matches(path: PurePosixPath, patterns: Iterable[str]) -> bool:
    text = path.as_posix()
    return any(glob_regex(pattern).fullmatch(text) for pattern in patterns)


def is_sensitive(path: PurePosixPath) -> bool:
    lowered = [part.lower() for part in path.parts]
    for part in lowered:
        if part in SENSITIVE_NAMES or part.startswith(".env."):
            return True
        if part.endswith((".pem", ".key", ".p12", ".pfx")):
            return True
    return False


def extract_paths(tool_input: Dict[str, Any]) -> List[str]:
    paths: List[str] = []
    for key in PATH_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str):
            paths.append(value)
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                paths.extend(extract_paths(item))
    return paths


def validate_read(tool_input: Dict[str, Any], workspace: Path, cwd: Path) -> None:
    paths = extract_paths(tool_input)
    if not paths:
        return
    for value in paths:
        relative = resolve_relative(value, workspace, cwd)
        if is_sensitive(relative):
            raise PolicyViolation(f"拒绝读取敏感路径：{relative}")


def is_delete(tool_input: Dict[str, Any]) -> bool:
    operation = str(tool_input.get("operation", "")).lower()
    return bool(tool_input.get("is_delete") or tool_input.get("isDelete") or operation in {"delete", "remove", "unlink"})


def validate_write(tool_input: Dict[str, Any], policy: Dict[str, Any], workspace: Path, cwd: Path) -> None:
    paths = extract_paths(tool_input)
    if not paths:
        raise PolicyViolation("编辑工具未提供可验证路径")
    patterns = policy.get("allowed_paths", [])
    deletions = set(policy.get("allowed_deletions", []))
    for value in paths:
        relative = resolve_relative(value, workspace, cwd)
        if is_sensitive(relative):
            raise PolicyViolation(f"拒绝修改敏感路径：{relative}")
        if not path_matches(relative, patterns):
            raise PolicyViolation(f"路径不在允许范围：{relative}")
        if relative.name in DEPENDENCY_FILES and not policy.get("allow_dependency_changes", False):
            raise PolicyViolation(f"依赖文件修改未获批准：{relative}")
        if is_delete(tool_input) and relative.as_posix() not in deletions:
            raise PolicyViolation(f"删除未获逐项批准：{relative}")


def has_shell_indirection(command: str) -> bool:
    return bool(re.search(r"\$\(|`|(^|[^|])\|([^|]|$)|&&|\|\||;|>|<|\n|\r|(?<!&)&(?!&)", command))


def shell_tokens(command: str) -> List[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError as exc:
        raise PolicyViolation(f"无法安全解析 Bash 命令：{exc}") from exc


def command_name(tokens: Sequence[str]) -> str:
    index = 0
    while index < len(tokens) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[index]):
        index += 1
    if index >= len(tokens):
        return ""
    if tokens[index] == "env":
        index += 1
        while index < len(tokens) and (tokens[index].startswith("-") or "=" in tokens[index]):
            index += 1
    return Path(tokens[index]).name if index < len(tokens) else ""


def validate_git(tokens: Sequence[str]) -> None:
    try:
        index = next(i for i, token in enumerate(tokens) if Path(token).name == "git")
    except StopIteration:
        raise PolicyViolation("无法解析 Git 命令")
    args = list(tokens[index + 1 :])
    while args and args[0].startswith("-"):
        if args[0] in {"-C", "--git-dir", "--work-tree", "-c"}:
            raise PolicyViolation("Git 路径或配置覆盖未获批准")
        args.pop(0)
    if not args or args[0] not in GIT_READ_SUBCOMMANDS:
        raise PolicyViolation("拒绝 Git 写操作")
    if args[0] == "branch" and args[1:] not in ([], ["--show-current"]):
        raise PolicyViolation("拒绝 Git 写操作")


def validate_shell_paths(tokens: Sequence[str], workspace: Path, cwd: Path) -> None:
    for token in tokens[1:]:
        if token == "--":
            continue
        candidate = token.split("=", 1)[1] if token.startswith("-") and "=" in token else token
        if candidate.startswith("-") or not candidate:
            continue
        relative = resolve_relative(candidate, workspace, cwd)
        if is_sensitive(relative):
            raise PolicyViolation(f"拒绝读取敏感路径：{relative}")


def validate_bash(tool_input: Dict[str, Any], policy: Dict[str, Any], workspace: Path, cwd: Path) -> None:
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        raise PolicyViolation("Bash 命令为空")
    command = command.strip()
    if command in policy.get("validation_commands", []):
        return
    if has_shell_indirection(command):
        raise PolicyViolation("未批准的命令串联、替换或重定向")
    tokens = shell_tokens(command)
    name = command_name(tokens)
    if name in EXTERNAL_COMMANDS:
        raise PolicyViolation(f"拒绝外部系统操作：{name}")
    if name == "git":
        validate_shell_paths(tokens, workspace, cwd)
        validate_git(tokens)
        return
    if name in READ_ONLY_COMMANDS:
        validate_shell_paths(tokens, workspace, cwd)
        return
    if name in {"rm", "rmdir", "unlink", "mv"}:
        raise PolicyViolation("删除或移动命令未获批准")
    raise PolicyViolation(f"Bash 命令未批准：{name or command}")


def evaluate(event: Dict[str, Any], policy: Dict[str, Any]) -> None:
    workspace_value = policy.get("workspace_root") or event.get("workspaceRoot")
    if not isinstance(workspace_value, str):
        raise HookConfigurationError("缺少 workspace_root")
    workspace = Path(workspace_value).resolve(strict=True)
    cwd_value = event.get("cwd", workspace_value)
    if not isinstance(cwd_value, str):
        raise HookConfigurationError("Hook cwd 无效")
    cwd = Path(cwd_value).resolve(strict=False)
    ensure_inside(cwd, workspace)
    tool_name = event.get("toolName")
    tool_input = event.get("toolInput", {})
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        raise HookConfigurationError("Hook toolName 或 toolInput 无效")
    if tool_name in READ_TOOLS:
        validate_read(tool_input, workspace, cwd)
    elif tool_name in WRITE_TOOLS:
        validate_write(tool_input, policy, workspace, cwd)
    elif tool_name in BASH_TOOLS:
        validate_bash(tool_input, policy, workspace, cwd)


def main() -> int:
    if os.environ.get("CODEX_GROK_DELEGATED") != "1":
        return 0
    policy_file = os.environ.get("CODEX_GROK_POLICY_FILE")
    if not policy_file:
        print("缺少 CODEX_GROK_POLICY_FILE", file=sys.stderr)
        return 1
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            raise HookConfigurationError("Hook 输入必须是 JSON 对象")
        policy = load_json(Path(policy_file))
        evaluate(event, policy)
        return 0
    except PolicyViolation as exc:
        return deny(str(exc))
    except (HookConfigurationError, OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"守卫配置错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
