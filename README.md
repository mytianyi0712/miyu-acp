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

装好后在「设置 → 软件包 → ACP」里改三项：

| 设置 | 默认 | 说明 |
|---|---|---|
| `acp.server` | `http://127.0.0.1:8787` | billion-context 代理的地址。`bili start` 起一个，或填别的 agent 已经在跑的。 |
| `acp.provider` | `magpie` | 要在请求头里请服务器开插件模式的供应商。 |
| `acp.conversation` | 空 | 留空即用本会话编号的摘要，与请求头 `x-bili-plugin-conversation` 一致。 |

供应商要把 `base_url` 指向 `http://<代理>/bili/<上游>`，插件模式才有用武之地：

```toml
[providers.magpie]
base_url = "http://127.0.0.1:8787/bili/http://127.0.0.1:3425/v1"
driver = "openai-chat"
key = { secret = "magpie" }
```

## 工具

| 工具 | 作用 |
|---|---|
| `compress` | 把一段对话折叠成一个摘要块。一次调用只交一段文本，里面可以放好几段，每段以 `m00150–m00220 主题` 这样的头开始。 |
| `decompress` | 把压掉的块取回来，默认只回到上一档摘要。 |
| `search_context` | 在已经压掉的内容里按词找块。 |
| `acp_status` | 看块清单、还能压的范围、还没压的部分。 |
| `acp_check` | 自检：服务器、会话、请求头三项。 |

## 请求头

每次调用前都会检查 `providers.<acp.provider>.headers`，缺了就补上这两条，其余请求头保持不动：

```
x-bili-plugin: miyu
x-bili-plugin-conversation: {session_digest}
```

`{session_digest}` 由 Miyu 在发请求时按当次会话填入，工具这边用同一种算法算出席会话编号，
两边落到同一个 ACP 会话上。供应商表不存在时只跳过，不凭空建一个。

## 需要什么

- 一个在跑的 billion-context 代理（`bili start`，或任何装了它的 agent 起的 lane）。
- Miyu 至少支持 `providers.<编号>.headers` 这一项（早期版本没有，写了会被忽略）。

## 许可

MIT。
