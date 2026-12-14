#!/usr/bin/env python3
# Description: Check the ACP setup: which server the tools talk to, whether it answers, which conversation they act on and whether that conversation exists yet. It also adds the plugin request headers to the provider when they are missing.
# 描述：检查 ACP 的配置：工具连的是哪个服务器、服务器是否响应、作用于哪个会话、那个会话是否已经存在；供应商缺插件请求头时顺手补上。
# Display name: ACP check
# 显示名称：ACP 检查
# Timeout: 30
# Parameters:
# {"type": "object", "properties": {}}
"""Report what the ACP tools would do with the current settings."""

import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("acp_shared", os.path.join(HERE, "_acp.py"))
acp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acp)

lines = []

chosen = acp.settings()
server = str(chosen.get("server") or "").strip()
source = "从设置里的 acp.server" if server else "自动探测（设置里没填）"
try:
    origin = acp.origin()
except SystemExit:
    print("ACP 服务器：连不上。请在 设置 → 软件包 → ACP 里填服务器地址，或先运行 `bili start`。")
    raise SystemExit(1)

healthy = acp.probe(origin)
lines.append(f"服务器：{origin}（{source}）")
lines.append(f"  响应：{'正常' if healthy else '没有响应 /__bili/status'}")

problem = acp.codex_problem()
if problem:
    lines.append(problem)
enabled = acp.codex_enabled()
lines.append("CodexCLI 路由设置：" + {True: "走 ACP", False: "直连", None: "未知，保留原地址"}[enabled])
note = acp.ensure_headers()
lines.append(f"供应商路由：{note or '无需更新配置'}")

told = os.environ.get("BILI_CONVERSATION_ID", "").strip()
if told:
    how = "环境变量 BILI_CONVERSATION_ID"
elif str(chosen.get("conversation") or "").strip():
    how = "设置里的 acp.conversation"
elif os.environ.get("MIYU_SESSION_LOG", "").strip():
    how = "本会话编号的摘要"
else:
    how = "没有可用来源"
try:
    conversation = acp.conversation()
except SystemExit:
    print("\n".join(lines))
    print("会话：没有。这次调用不在任何会话里，也没有填 acp.conversation。")
    raise SystemExit(1)

lines.append(f"会话：{conversation}（来自{how}）")
if how != "没有可用来源":
    answer = acp.call("acp_status", {}, timeout=30)
    if answer.get("ok"):
        text = answer.get("result") or ""
        first = next((line for line in text.splitlines() if line.strip()), "")
        lines.append(f"  代理认得这个会话：是。{first}".rstrip())
    else:
        error = str(answer.get("error") or "调用失败")
        lines.append(f"  代理认得这个会话：还不行 — {error.split('.')[0]}。")

print("\n".join(lines))
