# Grok Build Delegator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建、验证并本机安装一个由 Codex 安全调用 Grok Build CLI 完成编码实现的可开源 Skill。

**Architecture:** Python 标准库运行器负责 Git 基线、请求契约、Grok 进程与私有运行记录；独立 PreToolUse Hook 在委派标志存在时限制工具调用；安装器以清单和摘要实现幂等、可回滚安装。Codex 保留最终差异审查与独立验收责任。

**Tech Stack:** Python 3 标准库、`unittest`、Git、Grok Build CLI、Codex Agent Skills。

**Spec:** `docs/superpowers/specs/2026-08-20-grok-build-delegator-design.md`

## Global Constraints

- Skill 名称固定为 `grok-build-delegator`。
- 仅在用户明确指定 Grok Build、Grok CLI 或 `$grok-build-delegator` 时触发。
- 首版 `execution_mode` 只允许 `single`，命令必须包含 `--no-subagents`。
- 默认不传模型参数；显式 `--model` 时才覆盖 Grok 自身默认模型。
- 运行器必须使用 `--permission-mode dontAsk --sandbox strict --disable-web-search --output-format streaming-json`。
- 不修改现有 Kimi 仓库或用户既有 Grok 配置。
- 生产代码只在对应测试按预期失败后实现。

---

### Task 1: 仓库骨架与公开契约

**Files:**
- Create: `README.md`
- Create: `LICENSE`
- Create: `CONTRIBUTING.md`
- Create: `docs/SECURITY.md`
- Create: `.gitignore`
- Test: `tests/test_repository.py`

**Interfaces:**
- Produces: 公开安装入口、触发边界、安全说明和 Apache-2.0 授权。

- [ ] **Step 1: Write the failing test** — 断言必需文件、Skill 元数据、显式触发语义、无私有绝对路径和常见密钥模式。
- [ ] **Step 2: Run test to verify it fails** — `python3 -m unittest tests.test_repository -v`；预期因文件缺失失败。
- [ ] **Step 3: Write minimal implementation** — 创建公开文档与元数据，明确安装、卸载、安全、模型覆盖和真人 Grok 登录前置条件。
- [ ] **Step 4: Run test to verify it passes** — 同一命令预期全部通过。
- [ ] **Step 5: Commit** — `git add ... && git commit -m "docs(repo): 建立 Grok 委派器公开仓库契约"`。

### Task 2: 委派请求守卫

**Files:**
- Create: `skills/grok-build-delegator/scripts/guard_tool_use.py`
- Create: `tests/test_guard_tool_use.py`

**Interfaces:**
- Consumes: `CODEX_GROK_DELEGATED`、`CODEX_GROK_POLICY_FILE`、Grok hook JSON。
- Produces: `main() -> int`；允许时退出 0，策略拒绝时输出 deny JSON 并退出 2，配置/解析异常退出 1。

- [ ] **Step 1: Write the failing test** — 覆盖未委派不干预、camelCase 输入、读写范围、敏感路径、Git 写操作、依赖、删除、外部写操作和精确验证命令。
- [ ] **Step 2: Run test to verify it fails** — `python3 -m unittest tests.test_guard_tool_use -v`；预期因模块缺失失败。
- [ ] **Step 3: Write minimal implementation** — 实现路径规范化、策略读取和三个工具类别的判定。
- [ ] **Step 4: Run test to verify it passes** — 同一命令预期全部通过。
- [ ] **Step 5: Commit** — `git commit -m "feat(guard): 限制 Grok 委派工具调用"`。

### Task 3: Grok Build 运行器

**Files:**
- Create: `skills/grok-build-delegator/scripts/run_grok.py`
- Create: `tests/test_run_grok.py`

**Interfaces:**
- Consumes: 请求 JSON、Git 仓库、Grok CLI streaming-json、可选 `XAI_API_KEY`。
- Produces: stdout 单个结果 JSON，退出码 `0/21/22/23/24`，私有 `run_directory`，可恢复 `session_id`。

- [ ] **Step 1: Write the failing test** — 使用假 Grok CLI 覆盖固定安全参数、默认模型省略、显式模型、开始/续接、Git 基线、超时、环境白名单、脱敏和目录权限。
- [ ] **Step 2: Run test to verify it fails** — `python3 -m unittest tests.test_run_grok -v`；预期因运行器缺失失败。
- [ ] **Step 3: Write minimal implementation** — 实现契约验证、快照、进程控制、流解析、续接状态和结构化结果。
- [ ] **Step 4: Run test to verify it passes** — 同一命令预期全部通过。
- [ ] **Step 5: Commit** — `git commit -m "feat(runner): 增加受管 Grok Build 执行器"`。

### Task 4: Skill 指令与 Hook 注册

**Files:**
- Create: `skills/grok-build-delegator/SKILL.md`
- Create: `skills/grok-build-delegator/agents/openai.yaml`
- Create: `skills/grok-build-delegator/references/delegation-contract.md`
- Create: `skills/grok-build-delegator/hooks/codex-grok-build-delegator.json`
- Test: `tests/test_repository.py`

**Interfaces:**
- Produces: Codex 可发现的显式 Grok 触发入口和可复制的 Hook 配置。

- [ ] **Step 1: Extend the failing test** — 断言描述只表达触发条件、正文包含 Codex 验收边界、Hook 命令使用安装后绝对路径占位替换。
- [ ] **Step 2: Run test to verify it fails** — 仓库测试预期因 Skill 文件缺失失败。
- [ ] **Step 3: Write minimal implementation** — 用精简 SKILL.md 路由到详细契约；加入 UI 元数据和 Hook 配置模板。
- [ ] **Step 4: Run test to verify it passes** — 仓库测试与 `quick_validate.py` 通过。
- [ ] **Step 5: Commit** — `git commit -m "feat(skill): 定义 Codex 到 Grok 的委派工作流"`。

### Task 5: 安装器与卸载器

**Files:**
- Create: `scripts/installer_core.py`
- Create: `scripts/install.py`
- Create: `scripts/uninstall.py`
- Create: `tests/test_installer.py`

**Interfaces:**
- Produces: `install(repo_root, codex_home, grok_home, dry_run)` 与 `uninstall(codex_home, grok_home, dry_run, purge_data)`；CLI 支持显式 home 覆盖和 `--dry-run`。

- [ ] **Step 1: Write the failing test** — 覆盖首次安装、重复安装真正无操作、冲突备份、Hook 共存、摘要校验、修改后拒绝卸载、dry-run 与权限。
- [ ] **Step 2: Run test to verify it fails** — `python3 -m unittest tests.test_installer -v`；预期因安装器缺失失败。
- [ ] **Step 3: Write minimal implementation** — 原子复制 Skill/Hook、写清单并实现安全卸载。
- [ ] **Step 4: Run test to verify it passes** — 同一命令预期全部通过。
- [ ] **Step 5: Commit** — `git commit -m "feat(installer): 支持幂等安装与安全卸载"`。

### Task 6: 全量验证与本机安装

**Files:**
- Modify only when a failing verification exposes a documented defect.

**Interfaces:**
- Produces: 全量测试证据、本机安装证据、真实 Grok 可用性状态。

- [ ] **Step 1: Run all tests** — `python3 -m unittest discover -s tests -v`，预期 0 失败。
- [ ] **Step 2: Validate the skill** — 运行 `quick_validate.py skills/grok-build-delegator`，预期 `Skill is valid!`。
- [ ] **Step 3: Scan public tree** — 检查密钥、私有绝对路径、未跟踪缓存和 `git diff --check`。
- [ ] **Step 4: Install and verify** — 先 dry-run，再安装到真实 Codex/Grok home，验证受管文件摘要与权限。
- [ ] **Step 5: Check real prerequisite** — 运行 Grok 版本和认证只读检查；未认证则记录阻塞，不启动登录流程。
- [ ] **Step 6: Commit** — `git commit -m "test(release): 完成 Grok 委派器发布验收"`，无实际变更则不创建空提交。

