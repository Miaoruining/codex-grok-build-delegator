# Codex Grok Build Delegator

让 Codex 在你明确指定 Grok Build 时，把编码实现交给本机 Grok CLI，并保留规划、范围控制、差异审查和独立验收责任。

它适合“用 Grok Build 实现这个功能”“让 Grok CLI 修复这些测试”一类请求；普通编码任务不会因为安装了本 Skill 就自动改用 Grok。

## 工作方式

1. Codex 阅读真实仓库，定义目标、允许路径和验收命令。
2. 受管运行器以单代理、无 Web 搜索、严格沙箱和非交互权限模式启动 Grok Build。
3. 全局 Hook 只在本次委派期间约束读取、编辑和 Bash 调用。
4. Codex 检查真实 Git 差异并重新执行验证；Grok 的完成声明不等于验收通过。

## 前置条件

- macOS、Linux 或 WSL
- Python 3.9+
- Git
- 已安装并认证的 Grok Build CLI（命令名为 `grok`）
- Codex 可读取本仓库和目标代码仓库

认证可使用 `grok login` 的本地会话，或在启动 Codex 的环境中提供 `XAI_API_KEY`。安装器和运行器不会把密钥值写进请求、命令参数或清单；日志还会对密钥及显式放行环境变量中的潜在敏感值做脱敏。

## 安装

```bash
python3 scripts/install.py --dry-run
python3 scripts/install.py
```

默认安装到：

- `${CODEX_HOME:-$HOME/.codex}/skills/grok-build-delegator`
- `${GROK_HOME:-$HOME/.grok}/hooks/codex-grok-build-delegator.json`
- `${GROK_HOME:-$HOME/.grok}/hooks/codex-grok-build-delegator/guard_tool_use.py`

安装后重启 Codex。守卫脚本在 `GROK_HOME` 内保留受管副本，以便 `strict` 沙箱中的 Hook 进程读取；Grok 全局 Hook 在普通手动会话中保持空操作，只有受管运行器设置委派标志时才启用。

## 使用

直接说：

```text
使用 $grok-build-delegator，让 Grok Build 实现当前仓库的登录重构；只允许修改 src/auth/** 和 tests/auth/**。
```

Codex 默认沿用 Grok Build 自身的当前默认模型。只有你明确要求时才在运行器命令中追加 `--model <模型名>`；这避免仓库把易变化的默认模型写死。

## 卸载

```bash
python3 scripts/uninstall.py --dry-run
python3 scripts/uninstall.py
```

卸载器只删除清单中受管且摘要未被修改的文件；检测到用户修改会停止，避免静默丢失内容。运行记录默认保留，可显式使用 `--purge-data` 清除受管数据。

## 安全边界

安全机制与已知限制见 [安全策略](docs/SECURITY.md)。核心原则是：权限规则、`strict` 沙箱和 Hook 都不是单独充分的安全边界；请保持 `allowed_paths` 尽可能窄，并由 Codex 独立验收。

## 开发与测试

```bash
python3 -m unittest discover -s tests -v
python3 "$HOME/.codex/skills/.system/skill-creator/scripts/quick_validate.py" skills/grok-build-delegator
```

## English Summary

Codex Grok Build Delegator is an explicit opt-in Codex skill that delegates local coding implementation to Grok Build CLI while keeping repository analysis, scope control, diff review, and independent verification with Codex. It installs a run-scoped safety hook, never hard-codes Grok's default model, and does not let Grok commit, push, merge, deploy, or mutate external accounts.

## License

Apache-2.0. See [LICENSE](LICENSE).
