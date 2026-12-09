#!/usr/bin/env python3
# Description: Bring a compressed block back into the conversation, or list/restore the image payloads folded away. By default it restores one tier up.
# 描述：把一个压掉的摘要块恢复回来，或者列出并取回被折叠掉的图片。
# Display name: ACP decompress
# 显示名称：ACP 展开
# Timeout: 120
# Parameters:
# {"type": "object", "properties": {"blockId": {"type": "string", "description": "Block id to decompress, e.g. b5"}, "toFile": {"type": "string", "description": "Write the content to this file instead of into the conversation"}, "full": {"type": "boolean", "description": "Restore all the way to the original messages"}, "imageRef": {"type": "string", "description": "An mNNNNN message ref whose image to restore, or \"list\" to enumerate the restorable images"}}, "required": ["blockId"]}
import importlib.util
import os

spec = importlib.util.spec_from_file_location(
    "_acp", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_acp.py")
)
acp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acp)

given = acp.arguments()
if not given.get("blockId"):
    acp.fail("decompress needs blockId, e.g. b5 (acp_status lists them)")
acp.forward("decompress", acp.picked(given, ["blockId", "toFile", "full", "imageRef"]))
