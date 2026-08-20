#!/usr/bin/env python3
"""Execute a bounded Grok Build coding delegation and emit one result JSON."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


EXIT_TIMEOUT = 21
EXIT_BLOCKED = 22
EXIT_FAILED = 23
EXIT_INCOMPLETE = 24
REQUIRED_FIELDS = {
    "goal", "implementation_plan", "acceptance_criteria", "allowed_paths",
    "allowed_deletions", "validation_commands", "execution_mode",
    "allow_dependency_changes", "allowed_env",
}
SAFE_ENV = {"HOME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "SHELL", "TERM", "TMPDIR", "TZ"}
FORBIDDEN_ENV = re.compile(
    r"^(?:GIT_|SSH_|AWS_|AZURE_|GOOGLE_|GITHUB_|GH_|NPM_TOKEN|PYPI_|PIP_|"
    r"LD_|DYLD_|PYTHONPATH$|PYTHONHOME$|RIPGREP_CONFIG_PATH$)", re.IGNORECASE
)
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SENSITIVE_ENV_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASS|PIN|CREDENTIAL|AUTH", re.IGNORECASE)
MANAGED_MARKER = ".codex-grok-delegation-run"


class RequestError(ValueError):
    pass


def resolve_codex_home() -> Path:
    value = os.environ.get("CODEX_HOME")
    return Path(value).expanduser() if value else Path.home() / ".codex"


def resolve_grok_home() -> Path:
    value = os.environ.get("GROK_HOME")
    return Path(value).expanduser() if value else Path.home() / ".grok"


def resolve_grok_binary(explicit: Optional[str], grok_home: Path) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
    else:
        discovered = shutil.which("grok")
        path = Path(discovered) if discovered else grok_home / "bin" / "grok"
    if not path.is_file() or not os.access(path, os.X_OK):
        raise RequestError(f"找不到可执行的 Grok CLI：{path}")
    return path.resolve()


def write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
    path.chmod(0o600)


def write_json_private(path: Path, value: Any) -> None:
    write_private(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def validate_policy_path(value: str, allow_glob: bool) -> None:
    if not value or "\x00" in value or Path(value).is_absolute():
        raise RequestError(f"路径必须是非空项目相对路径：{value!r}")
    pure = PurePosixPath(value)
    if ".." in pure.parts or "." in pure.parts:
        raise RequestError(f"路径不得包含 . 或 ..：{value}")
    if not allow_glob and any(char in value for char in "*?["):
        raise RequestError(f"删除白名单不接受 glob：{value}")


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


def path_matches(path: str, patterns: Iterable[str]) -> bool:
    return any(glob_regex(pattern).fullmatch(path) for pattern in patterns)


def validate_request(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise RequestError("请求必须是 JSON 对象")
    missing = REQUIRED_FIELDS - value.keys()
    extra = value.keys() - REQUIRED_FIELDS
    if missing or extra:
        raise RequestError(f"请求字段不完整；缺少={sorted(missing)}，多余={sorted(extra)}")
    for field in ("goal",):
        if not isinstance(value[field], str) or not value[field].strip():
            raise RequestError(f"{field} 必须是非空字符串")
    for field in ("implementation_plan", "acceptance_criteria", "allowed_paths", "allowed_deletions", "validation_commands", "allowed_env"):
        items = value[field]
        if not isinstance(items, list) or any(not isinstance(item, str) or not item.strip() for item in items):
            raise RequestError(f"{field} 必须是非空字符串数组或允许为空的字符串数组")
    if not value["implementation_plan"] or not value["acceptance_criteria"] or not value["allowed_paths"]:
        raise RequestError("implementation_plan、acceptance_criteria 和 allowed_paths 不得为空")
    if value["execution_mode"] != "single":
        raise RequestError("首版 execution_mode 只允许 single")
    if not isinstance(value["allow_dependency_changes"], bool):
        raise RequestError("allow_dependency_changes 必须是布尔值")
    for pattern in value["allowed_paths"]:
        validate_policy_path(pattern, allow_glob=True)
    for path in value["allowed_deletions"]:
        validate_policy_path(path, allow_glob=False)
        if not path_matches(path, value["allowed_paths"]):
            raise RequestError(f"删除项不在 allowed_paths：{path}")
    for name in value["allowed_env"]:
        if not ENV_NAME.fullmatch(name) or FORBIDDEN_ENV.match(name) or name in {"CODEX_GROK_DELEGATED", "CODEX_GROK_POLICY_FILE"}:
            raise RequestError(f"环境变量不允许传递：{name}")
    return value


def load_request(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RequestError(f"无法读取请求：{exc}") from exc
    return validate_request(value)


def run_git(cwd: Path, args: Sequence[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=False)
    if check and result.returncode:
        raise RequestError(result.stderr.strip() or "Git 命令失败")
    return result


def git_root(cwd: Path) -> Path:
    result = run_git(cwd, ["rev-parse", "--show-toplevel"])
    return Path(result.stdout.strip()).resolve()


def git_identity(cwd: Path) -> Tuple[str, str]:
    head = run_git(cwd, ["rev-parse", "HEAD"]).stdout.strip()
    branch = run_git(cwd, ["branch", "--show-current"]).stdout.strip()
    return head, branch


def status_paths(cwd: Path) -> List[str]:
    raw = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=cwd, capture_output=True, check=True,
    ).stdout
    entries = raw.split(b"\0")
    paths: List[str] = []
    index = 0
    while index < len(entries):
        entry = entries[index]
        if not entry:
            index += 1
            continue
        text = entry.decode("utf-8", errors="surrogateescape")
        paths.append(text[3:])
        if text[:2] in {"R ", "C ", "RM", "CM", "RD", "CD"} and index + 1 < len(entries):
            index += 1
            source = entries[index].decode("utf-8", errors="surrogateescape")
            if source:
                paths.append(source)
        index += 1
    return sorted(set(paths))


def file_digest(path: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return "absent"
    if path.is_symlink():
        return "symlink:" + os.readlink(path)
    if not path.is_file():
        return "other"
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(cwd: Path) -> Dict[str, Dict[str, str]]:
    result: Dict[str, Dict[str, str]] = {}
    for relative in status_paths(cwd):
        index = run_git(cwd, ["ls-files", "--stage", "--", relative], check=False).stdout.strip()
        result[relative] = {"worktree": file_digest(cwd / relative), "index": index}
    return result


def index_state_fingerprint(cwd: Path) -> str:
    digest = hashlib.sha256()
    for args in (("ls-files", "--stage", "-z"), ("ls-files", "-v", "-z")):
        output = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True).stdout
        digest.update(output)
        digest.update(b"\0")
    return digest.hexdigest()


def changed_since(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    return sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))


def prepare_runs_root(root: Path) -> None:
    if root.is_symlink():
        raise RequestError(f"运行记录目录不得是符号链接：{root}")
    if root.exists():
        mode = stat.S_IMODE(root.stat().st_mode)
        if not root.is_dir() or mode & 0o077:
            raise RequestError(f"运行记录目录权限不安全：{root} ({oct(mode)})")
    else:
        root.mkdir(parents=True, mode=0o700)
    root.chmod(0o700)


def make_run_dir(root: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = root / f"{stamp}-{uuid.uuid4().hex[:10]}"
    path.mkdir(mode=0o700)
    write_private(path / MANAGED_MARKER, "managed\n")
    return path


def cleanup_runs(root: Path, keep_days: int = 14, keep_count: int = 50) -> None:
    candidates = [path for path in root.iterdir() if path.is_dir() and (path / MANAGED_MARKER).is_file()]
    candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    cutoff = time.time() - keep_days * 86400
    for index, path in enumerate(candidates):
        if index >= keep_count or path.stat().st_mtime < cutoff:
            shutil.rmtree(path)


def find_session_state(runs_root: Path, session_id: str) -> Dict[str, Any]:
    matches: List[Tuple[float, Dict[str, Any]]] = []
    for path in runs_root.glob(f"*/session-state.json"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if value.get("session_id") == session_id:
            matches.append((path.stat().st_mtime, value))
    if not matches:
        raise RequestError(f"找不到会话 {session_id} 的受管运行状态")
    return max(matches, key=lambda item: item[0])[1]


def build_prompt(request: Dict[str, Any], action: str) -> str:
    label = "继续修复上一轮实现" if action == "resume" else "完成本轮编码实现"
    return (
        f"你由 Codex 受约束委派来{label}。\n\n"
        f"目标：\n{request['goal']}\n\n"
        "实施步骤：\n- " + "\n- ".join(request["implementation_plan"]) + "\n\n"
        "验收标准：\n- " + "\n- ".join(request["acceptance_criteria"]) + "\n\n"
        "允许修改路径：\n- " + "\n- ".join(request["allowed_paths"]) + "\n\n"
        "允许删除：\n- " + ("\n- ".join(request["allowed_deletions"]) or "无") + "\n\n"
        "允许执行的验证命令：\n- " + ("\n- ".join(request["validation_commands"]) or "无") + "\n\n"
        "不要修改范围外文件，不要执行 Git 写操作、提交、推送、部署或外部账号写操作。"
        "不要启用子代理或 Web 搜索。范围不足时停止并说明，不要自行扩大权限。"
        "完成后列出实际修改、真实验证结果和遗留风险。"
    )


def sanitized_environment(request: Dict[str, Any], grok_home: Path, policy_file: Path) -> Dict[str, str]:
    environment: Dict[str, str] = {}
    for name in SAFE_ENV:
        if name in os.environ:
            environment[name] = os.environ[name]
    for name in request["allowed_env"]:
        if name in os.environ:
            environment[name] = os.environ[name]
    if "XAI_API_KEY" in os.environ:
        environment["XAI_API_KEY"] = os.environ["XAI_API_KEY"]
    environment["GROK_HOME"] = str(grok_home)
    environment["CODEX_GROK_DELEGATED"] = "1"
    environment["CODEX_GROK_POLICY_FILE"] = str(policy_file)
    return environment


def guard_paths(grok_home: Path) -> Tuple[Path, Path]:
    hook = grok_home / "hooks" / "codex-grok-build-delegator.json"
    guard = grok_home / "hooks" / "codex-grok-build-delegator" / "guard_tool_use.py"
    return hook, guard


def preflight_guard(grok_home: Path, environment: Dict[str, str], root: Path) -> Path:
    hook_path, guard_path = guard_paths(grok_home)
    if hook_path.is_symlink() or guard_path.is_symlink() or not hook_path.is_file() or not guard_path.is_file():
        raise RequestError("Grok 委派 Hook 未完整安装；请重新运行安装器")
    try:
        hook = json.loads(hook_path.read_text(encoding="utf-8"))
        command = hook["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        tokens = shlex.split(command)
    except (OSError, json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise RequestError(f"Grok 委派 Hook 配置无效：{exc}") from exc
    if len(tokens) != 2 or Path(tokens[0]).name not in {"python", "python3"} or Path(tokens[1]).resolve() != guard_path.resolve():
        raise RequestError("Grok 委派 Hook 未指向受管守卫脚本")
    event = {
        "hookEventName": "pre_tool_use", "cwd": str(root), "workspaceRoot": str(root),
        "toolName": "read_file", "toolInput": {"target_file": ".env"},
    }
    event["toolUseId"] = "__preflight__"
    result = subprocess.run(
        tokens, input=json.dumps(event), text=True,
        capture_output=True, env=environment, check=False,
    )
    try:
        decision = json.loads(result.stdout.strip())
    except json.JSONDecodeError as exc:
        raise RequestError("Grok 委派守卫预检未返回有效拒绝结果") from exc
    if result.returncode != 2 or decision.get("decision") != "deny":
        raise RequestError("Grok 委派守卫预检失败；拒绝启动 Grok")
    return guard_path


def hook_execution_failed(stdout: str, stderr: str, guard_path: Path) -> bool:
    combined = stdout + "\n" + stderr
    if str(guard_path) not in combined:
        return False
    return bool(re.search(
        r"operation not permitted|permission denied|no such file|can't open|cannot open|hook.+(?:failed|error)",
        combined,
        flags=re.IGNORECASE,
    ))


def tool_call_ids(stdout: str) -> List[str]:
    result: List[str] = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") != "tool_call":
            continue
        value = event.get("toolCallId") or event.get("tool_call_id")
        if isinstance(value, str) and value:
            result.append(value)
    return result


def load_guard_audit(path: Path, run_id: str) -> List[Dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines if line.strip()]
    except (OSError, json.JSONDecodeError) as exc:
        raise RequestError(f"无法读取守卫审计记录：{exc}") from exc
    if any(not isinstance(record, dict) or record.get("run_id") != run_id for record in records):
        raise RequestError("守卫审计记录包含无效运行 ID 或格式")
    return records


def guard_audit_violation(stdout: str, audit: List[Dict[str, Any]]) -> Optional[str]:
    calls = tool_call_ids(stdout)
    audited = [record.get("tool_use_id") for record in audit]
    if sorted(calls) != sorted(audited):
        return "Grok 工具调用与守卫审计记录不一致"
    if any(record.get("decision") not in {"allow", "deny"} for record in audit):
        return "守卫审计记录包含配置错误或未知决策"
    return None


def redact(text: str, secrets: Iterable[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


def parse_stream(stdout: str) -> Tuple[Optional[str], str, Optional[str]]:
    session_id: Optional[str] = None
    model: Optional[str] = None
    text_parts: List[str] = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "text" and isinstance(event.get("data"), str):
            text_parts.append(event["data"])
        value = event.get("sessionId") or event.get("session_id")
        if isinstance(value, str) and value:
            session_id = value
        usage = event.get("modelUsage")
        if isinstance(usage, dict) and usage:
            model = next(iter(usage))
    return session_id, "".join(text_parts).strip(), model


def terminate_process_group(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def emit_result(result: Dict[str, Any], code: int, run_dir: Optional[Path] = None) -> int:
    if run_dir:
        write_json_private(run_dir / "result.json", result)
    print(json.dumps(result, ensure_ascii=False))
    return code


def blocked(message: str, run_dir: Optional[Path] = None) -> int:
    return emit_result(
        {
            "status": "blocked", "session_id": None, "model": None,
            "changed_files": [], "final_message": message,
            "run_directory": str(run_dir) if run_dir else "",
        },
        EXIT_BLOCKED,
        run_dir,
    )


def execute(args: argparse.Namespace) -> int:
    runs_root = resolve_codex_home() / "grok-delegation" / "runs"
    try:
        request = load_request(Path(args.request).expanduser().resolve())
        prepare_runs_root(runs_root)
        cleanup_runs(runs_root)
        run_dir = make_run_dir(runs_root)
        root = git_root(Path(args.cwd).expanduser().resolve())
        grok_home = resolve_grok_home().resolve()
        policy_runs_root = grok_home / "codex-grok-build-delegator" / "runs"
        prepare_runs_root(policy_runs_root)
        cleanup_runs(policy_runs_root)
        policy_run_dir = make_run_dir(policy_runs_root)
        grok_bin = resolve_grok_binary(args.grok_bin, grok_home)
    except RequestError as exc:
        return blocked(str(exc))

    try:
        head, branch = git_identity(root)
        before = snapshot(root)
        before_index_state = index_state_fingerprint(root)
        if args.action == "start":
            overlaps = [path for path in before if path_matches(path, request["allowed_paths"])]
            if overlaps:
                return blocked("已有改动与允许范围重叠：" + ", ".join(overlaps), run_dir)
        else:
            previous = find_session_state(runs_root, args.session_id)
            if previous.get("root") != str(root) or previous.get("head") != head or previous.get("branch") != branch:
                return blocked("上一轮后 Git HEAD、分支或仓库根发生变化，拒绝续接", run_dir)
            if previous.get("after_snapshot") != before:
                return blocked("上一轮后工作区又发生变化，拒绝续接", run_dir)
            if previous.get("index_state") != before_index_state:
                return blocked("上一轮后 Git index 内容或 flags 发生变化，拒绝续接", run_dir)

        policy = dict(request)
        policy["workspace_root"] = str(root)
        write_json_private(run_dir / "policy.json", policy)
        policy_file = policy_run_dir / "policy.json"
        audit_file = policy_run_dir / "guard-audit.jsonl"
        write_json_private(policy_file, policy)
        write_private(audit_file, "")
        write_json_private(run_dir / "request.json", request)
        prompt = build_prompt(request, args.action)
        write_private(run_dir / "prompt.txt", prompt)

        command = [
            str(grok_bin), "--cwd", str(root),
            "--permission-mode", "dontAsk", "--sandbox", "strict",
            "--allow", "Read", "--allow", "Grep",
        ]
        for pattern in request["allowed_paths"]:
            command.extend(["--allow", f"Edit({pattern})"])
        for validation in request["validation_commands"]:
            command.extend(["--allow", f"Bash({validation})"])
        command.extend(["--disable-web-search", "--no-subagents", "--output-format", "streaming-json"])
        if args.model:
            command.extend(["--model", args.model])
        if args.action == "resume":
            command.extend(["--resume", args.session_id])
        command.extend(["-p", prompt])

        environment = sanitized_environment(request, grok_home, policy_file)
        environment["CODEX_GROK_AUDIT_FILE"] = str(audit_file)
        environment["CODEX_GROK_RUN_ID"] = policy_run_dir.name
        guard_path = preflight_guard(grok_home, environment, root)
        write_private(audit_file, "")
        write_json_private(
            run_dir / "manifest.json",
            {
                "action": args.action, "cwd": str(root), "head": head, "branch": branch,
                "grok_binary": str(grok_bin), "model_override": args.model,
                "environment_names": sorted(environment),
                "command": command[:-1] + ["[PROMPT]"],
            },
        )
        process = subprocess.Popen(
            command, cwd=root, env=environment, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        )
        try:
            stdout, stderr = process.communicate(timeout=args.timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            terminate_process_group(process)
            stdout, stderr = process.communicate()
            timed_out = True

        secret_values = sorted(
            {
                environment[name]
                for name in set(request["allowed_env"]) | {"XAI_API_KEY"}
                if name in environment and (
                    len(environment[name]) >= 8 or SENSITIVE_ENV_NAME.search(name)
                )
            },
            key=len,
            reverse=True,
        )
        write_private(run_dir / "stdout.ndjson", redact(stdout, secret_values))
        write_private(run_dir / "stderr.log", redact(stderr, secret_values))
        audit = load_guard_audit(audit_file, policy_run_dir.name)
        write_private(
            run_dir / "guard-audit.jsonl",
            redact(audit_file.read_text(encoding="utf-8"), secret_values),
        )
        after = snapshot(root)
        after_index_state = index_state_fingerprint(root)
        after_head, after_branch = git_identity(root)
        changes = changed_since(before, after)
        violations = [path for path in changes if not path_matches(path, request["allowed_paths"])]
        deleted = [path for path in changes if not (root / path).exists()]
        unapproved_deletions = [path for path in deleted if path not in request["allowed_deletions"]]
        session_id, final_message, detected_model = parse_stream(stdout)
        final_message = redact(final_message, secret_values)
        model = args.model or detected_model

        base_result = {
            "session_id": session_id, "model": model, "changed_files": changes,
            "final_message": final_message, "run_directory": str(run_dir),
        }
        if after_head != head or after_branch != branch:
            reason = "Grok 改变了 Git HEAD 或分支" + ("；进程同时超时" if timed_out else "")
            return emit_result({"status": "blocked", **base_result, "final_message": reason}, EXIT_BLOCKED, run_dir)
        if after_index_state != before_index_state:
            reason = "Grok 改变了 Git index 内容或 flags" + ("；进程同时超时" if timed_out else "")
            return emit_result({"status": "blocked", **base_result, "final_message": reason}, EXIT_BLOCKED, run_dir)
        if violations or unapproved_deletions:
            reason = "检测到越界改动：" + ", ".join(sorted(set(violations + unapproved_deletions)))
            if timed_out:
                reason += "；进程同时超时"
            return emit_result({"status": "blocked", **base_result, "final_message": reason}, EXIT_BLOCKED, run_dir)
        if hook_execution_failed(stdout, stderr, guard_path):
            return emit_result(
                {"status": "blocked", **base_result, "final_message": "检测到 Grok 委派 Hook 执行失败"},
                EXIT_BLOCKED,
                run_dir,
            )
        audit_reason = guard_audit_violation(stdout, audit)
        if audit_reason:
            return emit_result(
                {"status": "blocked", **base_result, "final_message": audit_reason},
                EXIT_BLOCKED,
                run_dir,
            )
        if timed_out:
            return emit_result({"status": "timeout", **base_result}, EXIT_TIMEOUT, run_dir)
        if process.returncode != 0:
            message = final_message or redact(stderr.strip(), secret_values)
            return emit_result({"status": "failed", **base_result, "final_message": message}, EXIT_FAILED, run_dir)
        if not session_id:
            return emit_result({"status": "failed", **base_result, "final_message": "Grok 事件流缺少 sessionId"}, EXIT_INCOMPLETE, run_dir)
        state = {
            "session_id": session_id, "root": str(root), "head": after_head,
            "branch": after_branch, "after_snapshot": after, "index_state": after_index_state,
        }
        write_json_private(run_dir / "session-state.json", state)
        return emit_result({"status": "completed", **base_result}, 0, run_dir)
    except RequestError as exc:
        return blocked(str(exc), run_dir)
    except (OSError, subprocess.SubprocessError) as exc:
        return emit_result(
            {
                "status": "failed", "session_id": None, "model": args.model,
                "changed_files": [], "final_message": str(exc), "run_directory": str(run_dir),
            },
            EXIT_FAILED,
            run_dir,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a bounded Grok Build coding delegation")
    subparsers = parser.add_subparsers(dest="action", required=True)
    for action, timeout in (("start", 2700.0), ("resume", 1200.0)):
        subparser = subparsers.add_parser(action)
        subparser.add_argument("--cwd", required=True)
        subparser.add_argument("--request", required=True)
        subparser.add_argument("--grok-bin")
        subparser.add_argument("--model")
        subparser.add_argument("--timeout", type=float, default=timeout)
        if action == "resume":
            subparser.add_argument("--session-id", required=True)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    return execute(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
