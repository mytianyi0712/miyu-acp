#!/usr/bin/env python3
# Description: Show what this conversation has compressed so far: the block ledger, the compressible ranges, and what is still uncompressed (ACP acp_status).
# 描述：看这段对话压了什么：块清单、还能压的范围、还没压的部分（ACP 的 acp_status）。
# Display name: ACP status
# 显示名称：ACP 状态
# Timeout: 120
# Parameters:
# {"type": "object", "properties": {"scope": {"type": "string", "enum": ["uncompressed", "compressed"], "description": "uncompressed: history outside the active blocks; compressed: the block ledger; omit for the overview"}, "view": {"type": "string", "enum": ["ranges", "messages"], "description": "ranges (default): the compressible ranges listing; messages: a per-message drill-down"}, "tool": {"type": "string", "description": "With view=messages: only the results of this tool"}, "sort": {"type": "string", "enum": ["size", "time", "tool", "age"], "description": "With view=messages: how to order them"}, "limit": {"type": "number", "description": "How many entries to list"}, "archiveDetail": {"type": "boolean", "description": "List the pre-compaction archived blocks one by one instead of grouped by reason"}, "protectedMass": {"type": "boolean", "description": "Add the protected-mass attribution line: the token mass no compress offer can reach"}}}
import importlib.util
import os

spec = importlib.util.spec_from_file_location(
    "_acp", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_acp.py")
)
acp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acp)

given = acp.arguments()
acp.forward(
    "acp_status",
    acp.picked(
        given,
        ["scope", "view", "tool", "sort", "limit", "archiveDetail", "protectedMass"],
    ),
)
