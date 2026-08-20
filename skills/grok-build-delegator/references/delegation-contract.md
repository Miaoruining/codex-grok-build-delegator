# 委派契约

## 请求接口

请求文件是 UTF-8 JSON 对象，必须包含全部字段：

```json
{
  "goal": "单一、可验证的任务目标",
  "implementation_plan": ["决策完备的实施步骤"],
  "acceptance_criteria": ["可观察的完成条件"],
  "allowed_paths": ["src/**", "tests/**"],
  "allowed_deletions": [],
  "validation_commands": ["仓库真实验证命令"],
  "execution_mode": "single",
  "allow_dependency_changes": false,
  "allowed_env": []
}
```

- `allowed_paths` 是仓库根相对 glob；`*` 只匹配一段，`**` 才跨目录。
- `allowed_deletions` 不接受 glob，必须逐项声明并同时命中 `allowed_paths`。
- `validation_commands` 是逐项批准的完整 Bash 字符串。守卫不会证明测试脚本或包管理器生命周期脚本内部无副作用。
- `allowed_env` 只含合法变量名。Runner 默认清除云凭据、SSH Agent、Git 语义变量、动态加载器和解释器启动项；`XAI_API_KEY` 可从父进程传入但不会写入请求或清单。
- `execution_mode` 首版只接受 `single`。

## Grok CLI 调用

Runner 以本机 `grok --help` 支持的参数启动：

```text
grok --cwd <repo> --permission-mode dontAsk --sandbox strict \
  --allow Read --allow Grep \
  --allow 'Edit(<每条 allowed_paths>)' \
  --allow 'Bash(<每条 validation_commands>)' \
  --disable-web-search --no-subagents \
  --output-format streaming-json -p <prompt>
```

续接时追加 `--resume <session_id>`。只有显式 `--model` 才传模型覆盖。不要改写用户的 `~/.grok/config.toml`；当前 CLI 若不支持某参数，应停止并报告版本兼容问题，而不是虚构替代参数。

## 结果与退出码

Runner 的标准输出只打印一个结果 JSON：

```json
{
  "status": "completed",
  "session_id": "session-id",
  "model": null,
  "changed_files": [],
  "final_message": "",
  "run_directory": ""
}
```

| 退出码 | 状态 | 含义 |
| --- | --- | --- |
| 0 | `completed` | Grok 轮次正常结束且获得会话 ID；仍需 Codex 验收 |
| 21 | `timeout` | 超时并终止进程组 |
| 22 | `blocked` | 请求、Git 基线、范围或安全预检阻止执行 |
| 23 | `failed` | Grok CLI 非零退出 |
| 24 | `failed` | 事件流缺少有效会话信息或输出不完整 |

## 守卫语义

全局 Hook 位于 `${GROK_HOME:-$HOME/.grok}/hooks/codex-grok-build-delegator.json`，其守卫脚本副本位于同一 `GROK_HOME` 的受管子目录，避免 `strict` 沙箱拒绝读取 `CODEX_HOME`。Runner 设置 `CODEX_GROK_DELEGATED=1` 和私有策略路径后才启用；用户手动运行 Grok 时守卫直接退出 0。

Grok 的 PreToolUse 输入使用 `hookEventName`、`workspaceRoot`、`toolName` 和 `toolInput`。策略违规时守卫在 stdout 返回 `{"decision":"deny","reason":"..."}` 并退出 2；配置错误、崩溃、超时和畸形输出按 Grok 规则 fail-open，因此 Hook 必须与 `dontAsk`、`strict` 沙箱、窄 `allowed_paths`、环境清理和 Codex 事后审查组合使用。

受保护范围：

- `Read`/`Grep` 拒绝仓库外和敏感路径。
- `Edit`/`Write` 只允许命中 `allowed_paths`，依赖清单需要显式批准，删除需要逐项批准。
- `Bash` 允许精确 `validation_commands` 和有限只读命令；拒绝 Git 写操作、部署/发布、外部账号写操作、未批准依赖变更、未批准删除、重定向和命令替换。

## 验收与返修

Codex 根据运行前后 Git 状态、工作树内容与 index 指纹识别变化；HEAD 或分支变化直接判越界。忽略文件的内容变化不保证被 Git 捕获。

每轮后 Codex 必须完整审查 diff 和新增文件、执行 `git diff --check`，再独立运行验证命令。返修最多两轮。运行记录位于 `${CODEX_HOME:-$HOME/.codex}/grok-delegation/runs/`，目录 `0700`、文件 `0600`，默认保留 14 天且最多 50 次。
