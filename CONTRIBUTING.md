# 贡献指南

感谢参与三思而行的开发。

## 开发环境

- Python 3.11 或更新版本
- AstrBot 4.30，用于验证实际消息管道
- Git

## 提交前检查

```powershell
python -m py_compile main.py
python -B tests/test_merge_logic.py
python -c "import json, pathlib; json.loads(pathlib.Path('_conf_schema.json').read_text(encoding='utf-8'))"
```

请保持配置字段说明与 README 同步，新增模型调用必须有超时、失败回退和成本上限。涉及其他插件联动时，请保留兼容标记并增加回归测试。

## Pull Request

描述行为变化、配置变化和测试结果。避免把本机配置、访问令牌、会话内容或运行日志提交到仓库。
