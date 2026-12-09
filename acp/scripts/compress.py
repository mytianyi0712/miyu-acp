#!/usr/bin/env python3
# Description: Fold part of this conversation into a summary block (ACP compress, on the ACP server set in Settings → Packages → ACP). Pass ONE plain string holding every range to fold.
# 描述：把这段对话的一部分折叠成一个摘要块（ACP 的 compress）。一次调用只交一段字，里面可以放好几段。
# Display name: ACP compress
# 显示名称：ACP 压缩
# Timeout: 900
# Parameters:
# {"type": "object", "properties": {"content": {"type": "string", "description": "ONE plain string holding ALL ranges to compress: each block starts with its 'm00150-m00220 optional topic' header line followed by that block's summary markdown."}}, "required": ["content"]}
import importlib.util
import os

spec = importlib.util.spec_from_file_location(
    "_acp", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_acp.py")
)
acp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acp)

given = acp.arguments()
content = given.get("content")
if not isinstance(content, str) or not content.strip():
    acp.fail("compress needs content: one string holding the block header and summary of every range to fold")
acp.forward("compress", {"content": content}, timeout=860)
