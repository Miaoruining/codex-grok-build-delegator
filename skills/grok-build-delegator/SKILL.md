---
name: grok-build-delegator
description: Use when the user explicitly asks Codex to use Grok Build, Grok CLI, or $grok-build-delegator for a coding implementation task.
---

# Grok Build 编码委派

## 核心原则

Codex 决定做什么、允许改哪里以及如何验收；Grok Build 只负责受约束的实现；Codex 必须检查真实差异并独立验收。不要把 Grok 的完成声明当作完成证据。

执行前阅读 [委派契约](references/delegation-contract.md)。

## 工作流

1. 定位 Git 根目录，读取适用的 `AGENTS.md`、源码、测试和构建配置。
2. 检查 `git status --short`。既有改动与拟授权路径重叠时停止，避免覆盖用户工作。
3. 写出决策完备的目标、实现步骤、验收标准、允许路径、逐项删除许可和精确验证命令。
4. 把请求 JSON 写入 `${CODEX_HOME:-$HOME/.codex}/grok-delegation/requests/`，权限 `0600`；不得包含密钥、`.env` 内容或客户数据。
5. 告知用户即将委派，然后运行：

```bash
python3 "${CODEX_HOME:-$HOME/.codex}/skills/grok-build-delegator/scripts/run_grok.py" start \
  --cwd "$(git rev-parse --show-toplevel)" \
  --request "${CODEX_HOME:-$HOME/.codex}/grok-delegation/requests/current-task.json"
```

仅在用户明确指定模型时追加 `--model <model>`；否则沿用 Grok Build 当前默认模型。运行器固定使用 `--no-subagents`。

6. 读取结果 JSON 和 `run_directory`，再执行 `git status --short`、`git diff --check`，完整审查 diff、新文件、HEAD 与分支，并独立运行请求中的验证命令及仓库规定检查。
7. 失败时把确切命令、关键错误、目标文件和期望行为写入返修请求，用 `resume --session-id <id>` 续接。最多返修两轮，仍失败就报告阻塞，不由 Codex 静默接手实现。

## 强制边界

- 仅显式指定 Grok 时使用；用户要求 Codex 亲自编码或选择其他实现者时不使用。
- 非 Git 目录、范围扩大、依赖变化、删除、部署或外部系统写操作都需要对应的明确授权。
- 不让 Grok 执行 Git 写操作、提交、推送、合并、发布或部署。
- Grok 不可用或未认证时报告前置条件，不自动切换模型或供应商。
- Hook 只在运行器设置委派标志时生效，并按 Grok 的 camelCase 事件契约工作。`--sandbox strict`、权限规则与 Hook 都不是完整安全边界；macOS 子进程网络限制尤其有限，仍须依赖窄路径、环境清理和事后差异审查。

最终报告会话 ID、实际模型（若事件可得）、真实改动、独立验收、返修次数与遗留风险。

