# 变更记录

## 0.2.8 — 2026-12-14

0.2.5、0.2.6、0.2.7 只存在于本地，未单独提交或发布，故并入本条一并记录（上一个发布版本为 0.2.4）。

- 适配全部供应商：遍历系统配置里的所有供应商（`acp.provider` 保留为兼容项，不再限制范围）。配了 `base_url`、驱动为 `openai-chat` / `openai-responses` 或未填驱动的供应商，`base_url` 包成 `${代理}/bili/${上游}` 并补插件请求头；回环网关（`127.0.0.1` / `localhost` / `::1`）只补头、不改地址；无 `base_url` 或其它驱动的跳过并在 `acp_check` 里报告。基础头两条（`x-bili-plugin`、`x-bili-plugin-conversation: {session_digest}`）必写；`model` / `context-window` / `max-output` 三条请求头只在确认运行着的核心支持 PH-3 时才写。
- PH-3 能力探测：旧核心只认 `{session_digest}` 模板，写入三条 PH-3 模板会让整家供应商的配置加载失败。按数据根 `run/socket` 的 Unix 对端凭据（`SO_PEERCRED`）识别运行中核心的二进制，读到 `{context_window}` 与 `{max_output}` 才判定支持；标准核心或无法检测（socket 不在、进程不可读）时保守降级、只保留两条基础头，并精确移除旧版本写入的三条模板（头名命中且值与模板原样一致才删），自定义头与同名常量值保留。
- CodexCLI 默认直连：新增 `acp.codexcli` 设置（默认 `false`，需 miyu-codexcli 0.1.16 以上与支持 `thread/inject_items` 的 Codex）。开启时把 `providers.codexcli.base_url` 指向 `${代理}/bili/https://chatgpt.com/backend-api/codex`，请求头由驱动从 `session` / `context_window` 写；关闭时删除该 `base_url`，改走驱动直连与 Miyu 原生压缩。背景：Codex App Server 重启后把线程历史重放成 billion-context 无法逐条匹配的不透明消息，实测一次请求输入 288856 token、超过该模型 272000 的窗口。开关读不到（未知）时保留现有路由不删除，自定义 `base_url` 也不覆盖；开关优先取脚本设置（`MIYU_SETTINGS_JSON`），未给出时才读配置项。
- 旧账本保护：已识别为 CodexCLI 的会话在直连、会话摘要与工具会话编号不一致或路由地址不一致时，`compress` / `decompress` 拒绝执行并说明原因，其余工具只提示结果为代理保存的历史；`compress` 未创建压缩块（`blocksCreated` 为 0 或结果为失败 / 拒绝 / 无操作）时明确报错。
- 独立数据根定位：不直接读 `MIYU_HOME`，改从宿主传入的 `MIYU_STATE_DIR` / `MIYU_CACHE_DIR` / `MIYU_SESSION_LOG` 向上查找同时含 `root/sessions` 与 `etc/config.toml` 的目录来定位配置，并以该目录为 `MIYU_HOME` 调用 `miyu config`。
- 窗口上报：HTTP 供应商按配置 `providers.<id>.models.<model>.window` 经 `runtime-info` 向代理报告窗口；CodexCLI 的窗口由驱动按每轮请求带入。
- 测试：新增 `tests/test_adapt.py`（假 `miyu` 验证回环网关只补头、手动供应商包装补头、CodexCLI 默认直连与显式开启、未知开关保留路由、自定义地址保留、旧账本拒绝）与 `tests/test_headers.py`（标准核心降级、补丁核心全量、无法检测降级、旧模板清理、真实 Unix socket 对端识别），两脚本均通过。

## 0.2.4 — 2026-12-12

- 分叉会话照来源会话认对话：反查出的会话带 `forked.from` 时，用来源会话编号算 digest。聊天平台的每条消息都是一个分叉会话，而 miyu 的请求头照分叉的来源算（`ForSession::seed_of`），用分叉自己的编号会去一个代理从没写过的对话。
- 测试新增一项交叉校验：`digest("01a259bc-…")` 等于代理里这个群对话的编号。
- 文档补「群与分叉会话」：一个群 = 一个主会话 = 一个 ACP 对话。

## 0.2.3 — 2026-12-12

- 场所（confined）会话不再直接失败：拿不到 `MIYU_SESSION_LOG` 时只读扫数据根的 `root/sessions/`，按 venue 过滤，用「最新一条 assistant 事件调用了本工具」认正在跑的这一轮，认不出就退回本场所最近写入的会话，并列超过 0.5 秒间隔就报错而不猜。
- 工具名从 `sys.argv[0]` 取，`MIYU_ACP_TOOL` 可覆盖（测试用）。

## 0.2.2 — 2026-12-11

- `acp_check`、`acp_status` 等工具的常规维护。

## 0.2.0 — 2026-12-09

- 首次发布：`compress` / `decompress` / `search_context` / `acp_status` / `acp_check` 五个工具，插件请求头写进供应商配置。
