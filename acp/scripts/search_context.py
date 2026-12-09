#!/usr/bin/env python3
# Description: Search what this conversation folded away earlier (ACP search_context) and get the matching blocks or messages back.
# 描述：在这段对话已经压掉的内容里搜（ACP 的 search_context），把对上的块或消息找回来。
# Display name: ACP search
# 显示名称：ACP 搜索
# Timeout: 120
# Parameters:
# {"type": "object", "properties": {"query": {"type": "string", "description": "What to look for"}, "limit": {"type": "number", "description": "How many results at most, 5 if left out"}}, "required": ["query"]}
import importlib.util
import os

spec = importlib.util.spec_from_file_location(
    "_acp", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_acp.py")
)
acp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acp)

given = acp.arguments()
if not given.get("query"):
    acp.fail("search_context needs a query")
acp.forward("search_context", acp.picked(given, ["query", "limit"]))
