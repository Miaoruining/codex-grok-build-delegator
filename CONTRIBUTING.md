# 贡献指南

感谢你改进 Grok Build Delegator。

## 开发流程

1. 从最新主干创建功能分支，不直接提交到 `main`。
2. 先为行为变化添加失败测试，再实现最小修复。
3. 运行 `python3 -m unittest discover -s tests -v`。
4. 运行 Codex 的 `quick_validate.py skills/grok-build-delegator`。
5. 在 Pull Request 中说明背景、范围、测试证据、安全影响和回滚方式。

请勿提交密钥、令牌、真实运行日志、用户路径、客户代码或其他私有数据。安全问题请按 [安全策略](docs/SECURITY.md) 私下报告。

