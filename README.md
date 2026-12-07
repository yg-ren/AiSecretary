# AiSecretary

AiSecretary 是我每天使用和维护的个人助理。我用它从邮件、日历和 Slack 讨论中整理中文日报，并回到原始消息核对决定和待办。这份公开版保留了日报生成、讨论线程分析、结构化模型输出校验和只读 Microsoft Graph 适配器。桌面客户端、个人账户与部署配置保存在本地。

## 跑一份日报

使用 Python 3.12 或更高版本。在仓库根目录运行以下命令，前两份简报使用随包提供的虚构邮件、日历和 Slack 记录。

```shell
python -m pip install -e ".[dev]"
python -m secretary brief
python -m secretary slack
python -m secretary thread
python -m pytest -q
```

在 Slack 示例里，两条消息都提到「整理 Atlas 发布检查表」。输出会合并待办，并保留两条消息的来源 ID。同一个线程里出现的演练建议和正式决定分别展示。邮件或日历中的负责人、截止日期存在冲突时，日报会列出需要确认的字段。

## 讨论分析与模型校验

`python -m secretary thread` 使用本地规则读取样例线程已标注的发言，输出结构化 JSON。模型路径将线程正文发给 DeepSeek，解析返回的事实、决定、待办与引用。程序逐项核对引用是否出现在输入中，把引用无效的条目放入待确认区。该检查验证来源 ID 的存在性，结论是否得到原文支持仍需审阅。

要用模型分析同一个虚构线程，在环境中设置自己的 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_MODEL`，再运行 `python -m secretary thread --provider deepseek`。这个命令只选择随包的 Atlas 线程。离线测试用模拟传输覆盖字段缺失、输出截断、越界引用、邮件地址脱敏和 HTTP 错误。

## 代码入口

- `src/secretary/brief.py` 和 `analyzer.py` 生成带来源、按本地日期划分的日报。
- `src/secretary/slack/` 将跨日回复还原到讨论串，保留编辑与删除状态，并验证模型输出。
- 已配置 Microsoft Entra 公共客户端应用时，可安装 `python -m pip install -e ".[graph]"`、设置自己的 `MICROSOFT_CLIENT_ID`，再运行 `python -m secretary brief --graph`。终端会提示设备登录，授权仅用于读取账户、收件箱和日历，本次运行结束即丢弃令牌。此路径使用本地规则整理简报。
- `python -m secretary slack --database demo.sqlite3` 可将讨论、决定、等待事项和游标保存到独立 SQLite 文件中。
- `src/secretary/examples/` 包含可替换的合成输入。`tests/` 展示上述行为的预期结果。
