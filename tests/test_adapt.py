#!/usr/bin/env python3
"""Check that every provider is adapted, without touching the live config.

A fake `miyu` answers `config path`, `config get` and records `config set`
calls. The config has a loopback gateway (Magpie), a manual HTTPS provider and
a CodexCLI entry; the expected outcome is:

* Magpie only keeps its existing complete headers (no write);
* the manual provider's base_url is wrapped as <proxy>/bili/<upstream> and its
  five plugin headers are added;
* CodexCLI is direct by default: its existing ACP base_url is removed.
  With `acp.codexcli = true` it gets the Codex upstream base_url instead.
"""

import importlib.util
import json
import os
import stat
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "acp" / "scripts" / "_acp.py"


def main():
    root = Path(tempfile.mkdtemp(prefix="acp-adapt-"))
    for name in ("MIYU_SESSION_LOG", "MIYU_STATE_DIR", "MIYU_CACHE_DIR", "MIYU_SETTINGS_JSON", "BILI_CONVERSATION_ID"):
        os.environ.pop(name, None)
    config = root / "config.toml"
    config.write_text(
        """
[providers.magpie]
base_url = "http://127.0.0.1:3425/v1"
driver = "openai-chat"
headers = ["x-bili-plugin: miyu", "x-bili-plugin-conversation: {session_digest}", "x-bili-plugin-model: {model}", "x-bili-plugin-context-window: {context_window}", "x-bili-plugin-max-output: {max_output}"]

[providers.manual]
base_url = "https://api.example.com/v1"
driver = "openai-responses"

[providers.codexcli]
base_url = "https://chatgpt.com/backend-api/codex"
driver = "miyu-codexcli/codex"
""",
        encoding="utf-8",
    )
    record = root / "sets.jsonl"
    fake = root / "miyu"
    fake.write_text(
        f"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["config", "path"]:
    print({str(config)!r})
    raise SystemExit(0)
if args[:2] == ["config", "get"]:
    value = (os.environ.get("ACP_CODEXCLI") == "1") if args[2] == "acp.codexcli" else 272000
    print(json.dumps({{args[2]: {{"value": value}}}}))
    raise SystemExit(0)
if args[:2] == ["config", "set"]:
    with open({str(record)!r}, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"action": "set", "key": args[2], "value": args[3]}}) + "\\n")
    raise SystemExit(0)
if args[:2] == ["config", "unset"]:
    with open({str(record)!r}, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"action": "unset", "key": args[2]}}) + "\\n")
    raise SystemExit(0)
raise SystemExit(1)
""",
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    os.environ["BILI_PROXY"] = "http://127.0.0.1:8787"
    spec = importlib.util.spec_from_file_location("acp_shared", SHARED)
    acp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(acp)
    acp.miyu_bin = lambda: str(fake)
    acp.request_headers_supported = lambda: True

    changed, notes = acp.adapt_providers()
    assert not notes, notes
    sets = [json.loads(line) for line in record.read_text().splitlines() if line.strip()]
    by_key = {entry["key"]: entry["value"] for entry in sets if entry["action"] == "set"}

    actions = {(entry["action"], entry["key"]) for entry in sets}
    assert ("unset", "providers.codexcli.base_url") in actions, actions
    assert "providers.codexcli.base_url" not in by_key, by_key
    assert (
        by_key.get("providers.manual.base_url")
        == "http://127.0.0.1:8787/bili/https://api.example.com/v1"
    ), by_key
    headers = json.loads(by_key["providers.manual.headers"])
    assert "x-bili-plugin: miyu" in headers, headers
    assert "x-bili-plugin-context-window: {context_window}" in headers, headers
    assert "providers.magpie.headers" not in by_key, by_key
    assert "providers.magpie.base_url" not in by_key, by_key
    assert any("codexcli" in item for item in changed), changed
    os.environ["ACP_CODEXCLI"] = "1"
    acp.CONFIG_CACHE.clear()
    record.write_text("", encoding="utf-8")
    changed, notes = acp.adapt_providers()
    assert not notes, notes
    sets = [json.loads(line) for line in record.read_text().splitlines() if line.strip()]
    by_key = {entry["key"]: entry["value"] for entry in sets if entry["action"] == "set"}
    assert (
        by_key.get("providers.codexcli.base_url")
        == "http://127.0.0.1:8787/bili/https://chatgpt.com/backend-api/codex"
    ), by_key
    os.environ.pop("ACP_CODEXCLI", None)
    session = root / "root/sessions/01a27269-0153-70d4-9b28-fcd74f03299b"
    session.mkdir(parents=True)
    (session / "1.jsonl").write_text(json.dumps({"kind":"model.called", "body":{"endpoint":"codexcli", "model":"gpt-6-luna"}}))
    os.environ["MIYU_SESSION_LOG"] = str(session)
    (root / "etc").mkdir()
    cfg = root / "etc/config.toml"
    cfg.write_text('[providers.codexcli]\nbase_url="' + by_key["providers.codexcli.base_url"] + '"\n')
    assert acp.config_path() == cfg and acp.config_env()["MIYU_HOME"] == str(root)
    os.environ["MIYU_SETTINGS_JSON"] = '{"codexcli": true}'
    assert acp.codex_problem() is None
    assert acp.report_runtime() is None
    os.environ["BILI_CONVERSATION_ID"] = "wrong"
    assert acp.codex_problem()
    os.environ.pop("BILI_CONVERSATION_ID")
    os.environ["MIYU_SETTINGS_JSON"] = '{"codexcli": false}'
    acp.call = lambda *args: (_ for _ in ()).throw(AssertionError("touched a stale ledger"))
    for tool in ("compress", "decompress"):
        try:
            acp.forward(tool, {})
        except SystemExit as exc:
            assert exc.code == 1
        else:
            raise AssertionError("a direct request must not mutate ACP")
    os.environ["MIYU_SETTINGS_JSON"] = '{"codexcli": true}'
    acp.call = lambda *args: {"ok":True, "blocksCreated":0, "result":"no change"}
    try:
        acp.forward("compress", {})
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("zero blocks reported as success")
    cfg.write_text('[providers.codexcli]\nbase_url="https://custom.example/v1"\n')
    assert acp.codex_problem()
    assert not acp.adapt_providers()[0]
    os.environ.pop("MIYU_SETTINGS_JSON")
    acp.CONFIG_CACHE["acp.codexcli"] = None
    assert acp.codex_enabled() is None
    assert not acp.adapt_providers()[0]
    print("PASS CodexCLI settings, session identity, stale ledger, zero blocks and isolated root")


if __name__ == "__main__":
    main()
