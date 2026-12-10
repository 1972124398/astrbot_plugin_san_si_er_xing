# 更新日志

## 1.0.0

- 新建独立插件 `astrbot_plugin_san_si_er_xing`，可替代 `astrbot_plugin_reply_merge`。
- 保留滑动窗口合并、附件和图片处理、在途回复保护、卸载交接及其他插件使用的合并消息标记。
- 新增可配置的主模型回复前复盘，最多 3 次，默认 1 次。
- 新增与主模型复盘并行运行的辅助模型，仅接收本轮连续消息。
- 新增可选群聊接话决策，决策失败时遵循原唤醒流程。
- 加入 GitHub Actions 回归测试、问题模板、安全问题说明和贡献指南。

本插件的消息合并实现源自 [astrbot_plugin_reply_merge](https://github.com/1972124398/astrbot_plugin_reply_merge)，保留其 MIT License 授权文本。
