# Codex Thread Updates

[English](README.md) · **简体中文**

**你在需求会话里把上传上限从 20 MB 改成了 10 MB。开发会话还记着旧值，怎么办？**

下次你在开发会话发言时，Codex Desktop 会收到一条提醒，告诉它哪个会话有几条消息待查。忙着做别的事？跳过这轮，下次仍会提醒。测试会话有自己的阅读进度。

![跨会话协作示意。需求会话把单文件上限改成 10 MB，开发会话下次发言时收到一条提醒，跳过后仍然待查，执行 changes --mark 取回更正。](thread-updates.gif)

*示意动画使用虚构数据。实际钩子向 Codex 提供中文摘要，界面显示方式取决于客户端。*

适用于同一台电脑、同一项目根目录下的 Codex Desktop 主会话。只用 Python 标准库，无需常驻服务或额外模型调用。每次发言都会运行一次本地检查，即使没有更新也会产生时间和上下文开销。

- **提醒里没有聊天正文。** 需要时用 `changes` 查看节选，用 `changes --mark` 登记成功输出的这一页。
- **交接和已读分开。** 保存共享检查点后，其他会话仍可查阅自己尚未登记的消息。
- **可选的文档和编辑协调。** 只跟踪指定的 Markdown 文档。两边主动登记同一文件时会提示冲突。

[试跑离线测试](#先试一下) · [接入项目](#接入一个项目) · [命令表](#怎么用) · [数据范围和限制](#数据范围和限制)

## 先试一下

Windows PowerShell，建议 Python 3.12 或更新版本。在本目录执行。

```powershell
python -I -B -X utf8 .\tools\test_project_context.py
```

测试只使用临时目录和虚构数据，覆盖真实子进程入口、消息分页、分支回退、独立进度、文档增删、检查点和文件登记。无需安装 Codex 即可跑测试。

## 接入一个项目

1. 将 [project_context.py](tools/project_context.py) 放到目标项目根目录的 `tools` 下。先检查是否已有同名文件。脚本以所在目录的上一层作为唯一项目根。
2. 将 [配置样例](examples/context.example.json) 另存为 `tools/context.local.json`，调整 `label`、跟踪文档列表 `documents` 和其中承担当前进度的 `progress`。示例见 [PROGRESS.md](examples/PROGRESS.md)。不提供配置时只做会话查询与文件协调。所有文档路径均相对项目根。
3. 按需合并 [协作规则](examples/AGENTS.example.md) 到已有的 `AGENTS.md`。先备份，保留原项目规则。检查同目录的 `AGENTS.override.md` 是否优先生效。
4. 在目标项目根目录执行下面两条命令。第一条检查本地会话和规则。第二条只打印适配本机的钩子配置。Windows 命令按 PowerShell 引用绝对路径，移动项目或更换 Python 后需要重新生成。

```powershell
python -I -B -X utf8 .\tools\project_context.py status
python -I -B -X utf8 .\tools\project_context.py config
```

5. 审核生成的命令，将单个 `UserPromptSubmit` 处理器合并到目标项目的 `.codex/hooks.json`。先检查全局、项目和插件入口，避免重复注册。按 [Codex 钩子文档](https://learn.chatgpt.com/docs/hooks) 通过 `/hooks` 审核信任。在项目根目录重新打开主会话，检查真实提示。仅信任受控路径中的脚本。
6. 建议用两个无敏感内容的测试会话试运行。A 发一条消息，B 发言时查看待查提示。B 先只执行 `changes`，下一轮仍能查到。B 再执行 `changes --mark`，没有更多消息时应停止提示。确认读写范围正确后再用于实际工作。

## 怎么用

下面参数都接在 `python -I -B -X utf8 .\tools\project_context.py` 后。项目内主会话通过 `CODEX_THREAD_ID` 标识个人身份，手工终端无此身份时不能更新个人进度或登记编辑。

| 参数 | 效果 |
| --- | --- |
| `status` | 核对项目成员、消息数、规则载入证据、钩子运行时间和登记时间 |
| `changes` | 只读查看个人待查消息。加 `--mark` 仅登记本次已输出的节选 |
| `changes --thread ID --limit 5 --mark` | 只登记指定会话本页的节选，下一页继续从旧到新 |
| `recent --thread ID --limit 5` | 查看最近五条，不更新位置 |
| `docs` | 按文件和行号列出新增、修改、移除或顺序变化。可加 `--file PROGRESS.md` 和 `--mark` |
| `checkpoint` | 查看当前进度文档开头和相对共享检查点的增量。没有共享点时按个人进度显示 |
| `checkpoint --save` | 在项目根保存最新的共享消息位置、规则和章节指纹。不能当作全文备份 |
| `claim src/app.py PROGRESS.md` | 一次性登记计划编辑的文件，有冲突时整批不登记 |
| `release src/app.py PROGRESS.md` | 释放自己的登记 |

**两种进度各自独立。** 钩子发现消息后保留待查窗口。第一次只取每个来源最近两条作为起点，以后从尚未登记的最早一条开始，每页默认每会话 10 条，`--limit` 可设 1 到 100。单条节选最多 180 字。开启分支或历史回退时按当前分支重建初始窗口。用 `recent` 或桌面端回查更早内容。成功输出节选或章节位置不证明模型已理解、采纳或验证。

**检查点和正文分开维护。** 项目进度文档保留当前结论、依据和未决事项，检查点只保存对照位置。首次跟踪文档时优先使用已有共享基线，否则以首次检查为基线。支持 Markdown 井号标题、同名标题和反引号或波浪线围栏。改名按删除和新增显示。删除显示旧行号。同名标题插入或重排可能让相邻章节一并显示。只跟踪明确列出的 UTF-8 Markdown 文件，单文件上限 4 MiB。进度预览取前 1200 字。

**编辑提醒依赖参与者主动登记。** 同一会话重复登记会续期，默认 15 分钟后过期。并发写入登记由独立 SQLite 事务串行处理。外部编辑器、未登记的进程或跳过规则的会话仍可改动文件，写前必须复读。提醒只在提交用户消息时触发，不会唤醒其他会话。

## 数据范围和限制

- 面向本机 Codex Desktop。依赖当前本地 `state_5.sqlite`、`thread_history_1.sqlite`、`sessions` 及其字段，均为内部存储，升级可能改变。Codex 数据库只读。CLI、子代理、侧聊和归档会话不属于读取范围。读取失败时按用户授权回到桌面端核对。
- 同一根目录内默认按当前主会话的项目 ID 匹配。没有当前身份且出现多个项目 ID 时拒绝猜测。可配置 `project_id` 固定 UUID，兼容目录相同且 ID 为空的桌面记录。共享目录下 ID 缺失时无法完全区分归属，敏感项目请用独立目录。可选 `index` 指定人工维护的 Markdown 表，首列为简短名称，同一行带会话 UUID。
- 自动报告限制为 8 条会话提示，超出部分只报数量。提示不附加聊天原文。手动查询可能将消息、章节标题或进度片段带入模型上下文，凭据过滤仅为尽力筛查。钩子会在模型处理请求之前运行，若需禁止本地扫描，请先停用。
- 独立缓存位于 `%LOCALAPPDATA%\CodexProjectContext\v2\` 下，按工作目录、Codex Home 和固定项目标识区分。仅保存 ID、时间、位置、指纹、登记信息等元数据。不要提交本地配置、钩子绝对路径、缓存和真实聊天。示例中的数量和时长是可调整的实现默认值，未做跨平台性能保证。
- 返回码 0 成功，1 查询失败，2 用法或身份错误，3 部分来源失败，4 编辑登记冲突。钩子数据不可用时返回提示以允许继续工作，需查看实际输出。停用时通过 `/hooks` 关闭该入口，恢复原协作规则，保留备份。

## 设计参考

参考了 [ACC 的消息回执](https://github.com/automatis-tools/agents-can-communicate/blob/main/docs/design/2026-09-25-receipt-visibility.md)、[sessionFlow 的检查点](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/DELTA_CONTINUATION.md)、[AI Memory Bridge 的章节指纹](https://github.com/xjx228/ai-memory-bridge)、[aisync 的提示上限](https://github.com/MaxonT/aisync/blob/main/ai_sync/hooks.py) 和 [Parallel Sessions 的编辑协调](https://github.com/sezeryavuz/parallel-sessions)。无需安装这些项目。
