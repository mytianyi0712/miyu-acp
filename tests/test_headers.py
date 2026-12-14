#!/usr/bin/env python3
"""Header compatibility with standard, patched and unreadable running cores."""
import importlib.util
from pathlib import Path
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('acp_headers', Path(__file__).resolve().parent.parent / 'acp/scripts/_acp.py')
acp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acp)
plain = ['x-bili-plugin: miyu', 'x-bili-plugin-conversation: {session_digest}']
full = [f'{k}: {v}' for k, v in acp.PROFILE_HEADERS.items()]
assert acp.headers_for(plain, False) == plain
assert acp.headers_for(full, False) == plain
assert acp.headers_for(plain, True) == full
assert acp.headers_for(full + ['X-Custom: value'], False) == plain + ['X-Custom: value']
assert 'x-bili-plugin-context-window: 64000' in acp.headers_for(['x-bili-plugin-context-window: 64000'], False)
with patch.object(acp, 'core_binary', return_value=None):
    assert not acp.request_headers_supported()
with patch.object(acp, 'core_binary', return_value=Path('/proc/self/exe')), patch.object(Path, 'read_bytes', return_value=b'{context_window} {max_output}'):
    assert acp.request_headers_supported()
print('PASS standard core, patched core, missing core, legacy repair and custom headers')

import socket
import tempfile
import os
import threading
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "run").mkdir()
    (root / "etc").mkdir()
    address = str(root / "peer.sock")
    (root / "run/socket").write_text(address)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(address)
        server.listen(1)
        def accept_peer():
            peer, _ = server.accept()
            peer.close()
        thread = threading.Thread(target=accept_peer)
        thread.start()
        with patch.object(acp, "config_path", return_value=root / "etc/config.toml"):
            assert acp.core_binary() == Path(f"/proc/{os.getpid()}/exe")
        thread.join()
    with patch.object(acp, "config_path", return_value=root / "etc/config.toml"):
        assert acp.core_binary() is None
print("PASS real Unix peer credentials identify target executable and missing socket fails closed")
