# 三思而行（astrbot_plugin_san_si_er_xing）

[![Tests](https://github.com/1972124398/astrbot_plugin_san_si_er_xing/actions/workflows/tests.yml/badge.svg)](https://github.com/1972124398/astrbot_plugin_san_si_er_xing/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

三思而行用于替代 `astrbot_plugin_reply_merge`，保留同一说话人在同一会话中的滑动合并、图片转发、等待窗口、在途旧回复处理和 `_reply_merge_from_window` 兼容标记，方便自主认知、短期记忆等插件继续读取本轮合并消息。

要求 AstrBot 4.x 与 Python 3.11 或更新版本。现有插件配置项保留，升级替换前建议备份配置。

## 回复质量增强

- 合并窗口期间，原有思考模型会在消息变化后重新判断，连续补充的新消息会再次触发思考。
- 关闭窗口后，可让当前主模型额外执行 0 到 3 次回复准备。默认 1 次，准备内容会作为临时提示传给最终回复。
- 可配置一个辅助模型与主模型复盘并行执行。辅助模型只会收到本轮最近连续消息，不会收到会话历史或人格提示词。它提供精简建议，失败时不影响主回复。
- 辅助模型与配置的复盘模型会接收本轮对话文本。请按你选择的模型服务商的数据处理规则配置，避免向不适合的服务商发送敏感聊天内容。
- 辅助模型调用和每次主模型复盘均会产生额外模型用量。建议主模型复盘设为 1 次，按需启用辅助模型。

## 群聊接话

填写 `group_decision_provider_id` 后，未明确艾特机器人的群消息会由 AstrBot 决策模型选择 `reply` 或 `skip`。只有选择 `reply` 才会进入原有消息合并和回复流程。明确艾特或唤醒机器人的消息沿用原流程。该功能默认关闭，决策模型不可用时不会改变原有唤醒规则。

模型设置入口位于 AstrBot「模型提供商」。主模型复盘可留空以使用当前会话模型，或填独立 Provider ID。辅助模型也使用普通聊天模型 Provider ID，群聊接话配置应使用支持 `context.decision` 的判断提供商。

## 配置

原消息合并设置仍可使用，包括 `min_wait`、`max_wait`、`max_window`、`max_followups`、`forward_images`、`usage_scope`、`disabled_sessions`、`disabled_users` 和 `discard_inflight`。

| 配置项 | 默认值 | 作用 |
| --- | --- | --- |
| `quality_passes` | `1` | 主模型回复准备次数，设为 0 关闭，最多 3 次 |
| `quality_provider_id` | 空 | 回复准备阶段使用的主模型，空值沿用当前会话模型 |
| `auxiliary_provider_id` | 空 | 并行辅助模型，只接收本轮连续消息 |
| `group_decision_provider_id` | 空 | 群聊是否接话的决策模型，空值关闭 |

## 安装替换

将本插件安装并验证后，在 AstrBot 中停用 `astrbot_plugin_reply_merge`，再启用三思而行，避免两个插件同时合并同一批消息。原插件目录和代码不会被本插件修改。

从 AstrBot 插件市场安装时搜索 `astrbot_plugin_san_si_er_xing`。也可使用插件仓库地址安装：`https://github.com/1972124398/astrbot_plugin_san_si_er_xing`。

安装后在 AstrBot 插件设置页配置 Provider ID。普通聊天 Provider 用于主模型复盘和辅助模型，判断 Provider 用于 `group_decision_provider_id`。模型调用故障会跳过增强步骤，原有合并和唤醒流程继续工作。

## 测试

回归测试不需要运行中的 AstrBot 实例，使用标准库模拟宿主接口：

```powershell
python -B tests/test_merge_logic.py
```

提交前请运行上述测试，并确认 `_conf_schema.json` 是有效 JSON。

## 开源与贡献

本项目采用 MIT License。问题反馈和改进建议请通过 GitHub Issues 提交，代码变更请发起 Pull Request。原始消息合并实现基于 [astrbot_plugin_reply_merge](https://github.com/1972124398/astrbot_plugin_reply_merge)，其 MIT 授权文本保留在本仓库的 [LICENSE](LICENSE) 中。
