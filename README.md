# ACP — Miyu 的上下文压缩工具包

让 Miyu 自己管理这段对话的上下文：把压得动的部分折叠成摘要、按需取回、在被压掉的历史里搜索，
并把插件请求头写进供应商配置，让模型流量走 billion-context（ACP）服务器的插件模式。

这不是一个只读的观察工具：`compress` 会真的改动会话历史。

## 装

```sh
miyu pkg install ./acp      # 本地文件夹
# 或发布以后
miyu pkg install acp
```

装好后在「设置 → 软件包 → ACP」里调整设置：

| 设置 | 默认 | 说明 |
|---|---|---|
| `acp.server` | `http://127.0.0.1:8787` | billion-context 代理的地址。`bili start` 起一个，或填别的 agent 已经在跑的。 |
| `acp.provider` | `magpie` | 兼容保留。插件现在会适配全部供应商，不再只改这一家。 |
| `acp.codexcli` | `false` | 配合 miyu-codexcli 0.1.16 或更新版，开启后运行 `acp_check` 同步路由。 |
| `acp.conversation` | 空 | 留空即用本会话编号的摘要，与请求头 `x-bili-plugin-conversation` 一致。 |

插件会把所有 HTTP 供应商的 `base_url` 自动包成 `http://<代理>/bili/<上游>`：
回环网关（例如 Magpie 的 `127.0.0.1:3425`）只加请求头、不改地址，避免二次代理；
CodexCLI 默认直连。启用后驱动自己带头，插件管理它的 ACP `base_url`。用户手动加的供应商也走同一套。

## CodexCLI 联动

启用前确认 `driver.call` 提供会话摘要、窗口及供应商地址，Codex CLI 支持 `thread/inject_items`。自定义 Codex 模型目录时，先把 `miyu-codexcli.acp_catalog` 设置为原 `model_catalog_json` 的绝对路径。驱动只为 ACP 子进程生成原生工具目录副本。

启用 `acp.codexcli` 后执行 `acp_check`，检查路由更新结果。也可以显式设置 `providers.codexcli.base_url` 为 `${acp.server}/bili/https://chatgpt.com/backend-api/codex`。路由从下一次请求开始生效。不要设置固定的 `acp.conversation`。新建会话后，用 `acp_status` 检查工具结果是否分条。压缩后检查块数，并确认重启后摘要仍然可见。旧版已经打包成一段文本的历史或 `exec` 工具块无法保证迁移。

关闭时将 `acp.codexcli` 设为 `false` 后运行 `acp_check`，或自行撤销上述 `base_url`。无法读取开关或发现自定义地址时会保留现有配置。识别出当前 CodexCLI 会话直连、会话编号不符或地址不一致时，压缩和解压会停止，状态查询会提醒可能是旧账本。

## 工具

| 工具 | 作用 |
|---|---|
| `compress` | 把一段对话折叠成一个摘要块。一次调用只交一段文本，里面可以放好几段，每段以 `m00150–m00220 主题` 这样的头开始。 |
| `decompress` | 把压掉的块取回来，默认只回到上一档摘要。 |
| `search_context` | 在已经压掉的内容里按词找块。 |
| `acp_status` | 看块清单、还能压的范围、还没压的部分。 |
| `acp_check` | 自检：服务器、会话、供应商路由三项。 |

## 请求头

Miyu 的模型请求要自己去请 ACP 服务器开插件模式，靠两条头：

```
x-bili-plugin: miyu
x-bili-plugin-conversation: {session_digest}
```

两条路都认，工具会先看配置、再看档案：

```toml
# 一、配置（需要带 provider-headers 补丁的核心；上游 2026.12.0 没有这一格）
[providers.magpie]
headers = ["x-bili-plugin: miyu", "x-bili-plugin-conversation: {session_digest}"]
```

```toml
# 二、供应商档案（资源目录的 models/profiles.toml，`MIYU_RESOURCES` 指的那个目录）
[providers.magpie]
headers = { "x-bili-plugin" = "miyu", "x-bili-plugin-conversation" = "{session_digest}" }
```

`acp_check` 会说当前走的是哪一条、缺什么。核心不认得 `providers.<id>.headers` 时（`miyu config get` 报「配置项不存在」），
只能改档案，改完重启核心。

`{session_digest}` 由 Miyu 在发请求时按当次会话填入，工具这边用同一种算法算出会话编号，两边落到同一个 ACP 会话上——没有这两条头，模型请求就是匿名的，服务器只能靠前缀猜会话，客户端一压缩历史就猜不中，整段重新折一遍。

## 场所会话（群聊、陌生人的私聊）

本机的会话有 `MIYU_SESSION_LOG`，目录名就是编号。聊天平台触发的会话是 confined 的：拿不到这个变量，脚本也调不了 `miyu call`。工具改为只读数据根的 `root/sessions/`：

1. 按 `session.created` 事件里的 `venue` 留下本场所（`MIYU_CALLER_VENUE`）的会话；
2. 其中最新一条 `message.assistant` 事件里调用了本工具、且写入在 120 秒内的那个，就是正在跑的这一轮——这条事件在工具启动前刚写下；
3. 找不到才退回“本场所最近写入的会话”；
4. 认出来的会话如果带 `forked.from`（聊天平台的每条消息都是一个分叉会话），就用来源会话的编号：miyu 的请求头照分叉的来源算（`ForSession::seed_of`，`crates/miyu-session/src/port.rs`），分叉会话的流量全部记在来源会话的对话里。用分叉自己的编号会去一个代理从没写过的对话。

群里的环境消息会不停写进场所的主会话，主会话的写入时间经常比正在执行的分支会话还新，所以只看时间会选错；工具调用名这个信号则只出现在真正执行的那一轮里。

- 已知限制：同一场所两个会话同时调用同一个工具时（极少见）会报错退出，不压到错的会话上，重试即可；手工用 `python3` 直接跑脚本时拿不到工具名，退回“最近写入”。

### 群与分叉会话

一个群对应一个主会话：主会话的 `session.created` 里 `venue` 就是群（如 `qq:3789005915:group:636957577`），`parent` 为空。群里每来一条消息，核心从主会话分叉一个会话（`parent` 指向主会话，`forked.from` 同样指向主会话），分叉带自己的日志和工作区，但请求头照来源会话算（`ForSession::seed_of`）。所以：

```
群 636957577
└─ 主会话 01a259bc…（venue=qq:…:group:636957577）
   └─ 每条消息一个分叉会话（forked.from=01a259bc）
        └─ 请求头 session_digest = digest(01a259bc)
```

- 一个群 = 一个主会话 = 一个 ACP 对话，群里所有消息共享同一份压缩上下文，历史跨消息累积。
- 不同群、同群不同人的私聊，venue 不同，各自独立。
- 想让每条消息独立压缩，得改核心的 `seed_of`；一般不是想要的，上下文会割裂、每次重新压。

## 变更记录

见 [CHANGELOG.md](CHANGELOG.md)。

## 需要什么

- 一个在跑的 billion-context 代理（`bili start`，或任何装了它的 agent 起的 lane）。
- 核心认得 `providers.<编号>.headers`（自带 provider-headers 补丁的构建），或者供应商档案里能写 `headers`（`models/profiles.toml`）。插件会遍历系统配置里的全部供应商；CodexCLI 的 `base_url` 由插件指到 `/bili/https://chatgpt.com/backend-api/codex`，请求头交给驱动。

## 许可

MIT。

## 0.2.8 的核心兼容处理

工具通过当前数据根的核心 socket 识别实际运行的二进制，再检查 PH-3 能力。支持时补入 model、context-window 和 max-output 三条请求头。标准核心或无法检测时只保留 plugin 与 conversation 两条头，并清除旧包写入的三个已知模板。自定义头及同名常量值会保留。

Magpie 适配器 0.3.9 也会在正常同步中清理这些不兼容模板，已被标记为外部修改的供应商仍能恢复，无需断开并重新连接 Miyu。基础头不提供逐请求窗口数据，标准核心下的 HTTP 路由仍有窗口元数据限制。CodexCLI 的窗口头由驱动直接提供。
