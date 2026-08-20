# Grok Build Delegator 设计规格

## 目标

创建一个可独立开源、可安装到 Codex 的 `grok-build-delegator` Skill。Codex 负责理解仓库、定义范围与验收；本机 Grok Build CLI 只在批准范围内实施代码；Codex 最终检查真实差异并独立运行验证。

## 适用边界

- 仅在用户明确指定 Grok Build、Grok CLI 或明确调用 `$grok-build-delegator` 时启用。
- 不替代现有 Kimi Skill，不自动在模型之间降级或切换。
- 只处理本地 Git 仓库中的编码实现。提交、推送、合并、部署和外部账号写操作仍由 Codex 或用户执行。
- 首版固定单代理执行，并向 Grok 传递 `--no-subagents`；不承诺 CLI 当前无法强制保证的并发上限。

## 请求契约

请求是 UTF-8 JSON 对象，必须包含：

```json
{
  "goal": "单一、可验证的目标",
  "implementation_plan": ["决策完备的步骤"],
  "acceptance_criteria": ["可观察的完成条件"],
  "allowed_paths": ["src/**", "tests/**"],
  "allowed_deletions": [],
  "validation_commands": ["pytest tests"],
  "execution_mode": "single",
  "allow_dependency_changes": false,
  "allowed_env": []
}
```

`allowed_paths` 使用仓库根相对 glob；删除项必须逐个列入 `allowed_deletions` 且同时命中允许路径；验证命令按完整字符串精确批准；环境变量只列名称，不把值写入请求或日志。

## 执行架构

`run_grok.py` 负责：

1. 验证请求、Git 根、当前 HEAD/分支和工作区基线。
2. 拒绝与本轮允许路径重叠的既有改动；续接时校验上一轮状态。
3. 创建权限为 `0700` 的运行目录和 `0600` 的请求、日志、清单与结果文件。
4. 构造决策完备提示词并启动：

   ```text
   grok --cwd <repo> --permission-mode dontAsk --sandbox strict --disable-web-search --no-subagents --output-format streaming-json -p <prompt>
   ```

   只有用户或调用方显式指定模型时才传 `--model`；默认跟随 Grok Build 自身默认模型。
5. 通过 `CODEX_GROK_DELEGATED=1`、私有策略文件路径及最小化环境启用受管 Hook。
6. 捕获会话 ID、最终消息、退出状态和前后差异；超时终止整个进程组。
7. `resume` 使用 `grok --resume <session_id>`，并拒绝 HEAD、分支或非上一轮产生的工作区变化。

完成状态只表示 Grok 轮次正常结束，不表示实现通过验收。

## 防护模型

安装器把专用 Hook 注册文件写入 `${GROK_HOME:-$HOME/.grok}/hooks/`。Hook 只在委派运行器设置 `CODEX_GROK_DELEGATED=1` 时生效，因此不改变用户手动使用 Grok 的行为。

Hook 接收 Grok 的 camelCase 输入字段并在策略违规时输出 `{"decision":"deny","reason":"..."}`、退出码 2。它约束：

- `Read`：拒绝仓库外路径和敏感路径。
- `Edit`：仅允许 `allowed_paths`；依赖清单修改需显式批准；删除需逐项批准。
- `Bash`：只允许精确验证命令；其他命令默认拒绝。

Hook 不是操作系统沙箱。macOS 上子进程网络隔离能力有限，因此仍必须同时使用窄路径、Grok 权限规则、环境清理和 Codex 事后 diff 验收。Hook 自身异常按 Grok 约定 fail-open；运行器会在启动前验证 Hook 配置中的实际命令可执行且能从 `GROK_HOME` 私有目录读取策略，并将 streaming JSON 的真实工具调用与守卫审计逐项核对。

## 密钥与隐私

- 优先使用 `${GROK_HOME}` 内既有 OAuth 状态。
- 可选择把当前进程已有的 `XAI_API_KEY` 传给 Grok，但不将其值写入请求、命令参数、清单或结果。
- 默认清除云凭据、SSH Agent、Git 凭据辅助变量、动态加载器和解释器启动变量；仅恢复 `allowed_env` 白名单。
- 写日志前对已知敏感值做替换；公开仓库测试只使用假 CLI 与临时 HOME。

## 安装与卸载

安装器将 Skill 复制到 `${CODEX_HOME:-$HOME/.codex}/skills/grok-build-delegator`，将 Hook 配置和守卫脚本副本复制到 `${GROK_HOME:-$HOME/.grok}/hooks/`，确保 `strict` 沙箱中的 Hook 能读取守卫；随后生成受管清单并保留冲突目标备份。支持 `--dry-run`、幂等安装、拒绝静默覆盖非受管 Skill，以及在文件被用户修改后拒绝无提示卸载。

## 验收

- Python 标准库测试覆盖请求验证、命令参数、续接、超时、Git 基线、环境清理、密钥脱敏、Hook 决策、安装/卸载和公开仓库元数据。
- `quick_validate.py` 通过。
- 在临时 `CODEX_HOME`/`GROK_HOME` 中完成安装、重复安装和卸载验证。
- 在真实本机检查 Grok 二进制与认证状态；未认证时明确报告为真人调用的唯一阻塞，不伪造成功。

## Skill 行为测试记录

无 Skill 的只读基线评估主动提出了不存在且未核验的 `grok-build run/resume` 示例，并把隔离副本作为默认架构；它虽提示“不能直接当作已确认命令”，仍无法给出本机可执行调用。这证明 Skill 必须固定“先核验本机 CLI、只使用真实参数、由运行器实现缺失约束”的正向契约。

加入 Skill 后，同一场景能够生成完整请求 JSON，使用 `grok --cwd ... --permission-mode dontAsk --sandbox strict --no-subagents --output-format streaming-json` 的真实调用形态，并明确不扩大范围、不信任 Grok 的完成声明、不自动切换供应商。真实冒烟还发现 `strict` 沙箱不能读取 `CODEX_HOME` 中的 Hook 脚本；回归测试驱动安装器把守卫副本迁入 `GROK_HOME` 后，Grok 成功读取 README、返回真实 sessionId，且工作区无新增变化。
