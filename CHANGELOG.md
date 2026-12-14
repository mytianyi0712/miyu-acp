# 变更记录

## 0.2.8 — 2026-12-14

- 按目标数据根的核心 socket 对端识别运行二进制，只有确认支持时才补三个 PH-3 请求头。标准核心或无法检测时保留两条基础 ACP 头。
- 精确移除旧版本写入的不兼容模板，保留自定义普通头与同名常量值，避免整个供应商及其思考强度列表加载失败。
- 新增真实 Unix socket 对端识别、旧模板清理及能力降级测试。

## 0.2.7 — 2026-12-14

- 配合 miyu-codexcli 0.1.16，优先读取脚本设置，开关未知时不删除路由。通过宿主传递的状态或会话目录定位配置，适配独立的 MIYU_HOME。
- 已识别的 CodexCLI 会话在直连、会话摘要或地址不一致时拒绝写入旧账本。窗口由请求头提供，工具不再用静态上限覆盖。明确报告未创建压缩块的情况。

## 0.2.6 — 2026-12-13

- CodexCLI 默认不再走 ACP：Codex App Server 重启后把线程历史重放成不透明消息，billion-context 无法匹配这份投影，请求会以 288k token 直接越过 272k 窗口。默认删除 `providers.codexcli.base_url`，由 Miyu 原生压缩处理；设置 `acp.codexcli = true` 才恢复试验路由。
- 新增 `unset_config()`，`tests/test_adapt.py` 覆盖默认直连与显式开启两种结果。

## 0.2.5 — 2026-12-13

- 适配全部供应商：遍历系统配置里的所有供应商，HTTP 供应商自动把 `base_url` 包成 `${代理}/bili/${上游}` 并补 `x-bili-plugin` / conversation / model / context-window / max-output 五条头；回环网关只补头、不改地址；CodexCLI 只写 `base_url` 到 `/bili/https://chatgpt.com/backend-api/codex`，请求头由驱动从 `session`/`context_window` 写。`acp.provider` 保留为兼容项，不再限制适配范围。
- 新增 `tests/test_adapt.py`：用假 `miyu` 验证 Magpie 不被改写、手动 HTTPS 供应商被包装补头、CodexCLI 只写 base_url。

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
