"""Shared plumbing for the ACP tool scripts (not a tool: no Description line).

Each tool script forwards one call to a billion-context (ACP) server's plugin
endpoint, carrying the conversation the call belongs to and the server's
address as they are set in Settings → Packages → ACP (the environment
variable MIYU_SETTINGS_JSON).

The conversation id defaults to the digest of this session's id — the same
value Miya's provider headers put in `x-bili-plugin-conversation`
(`{session_digest}`), so a tool call and the model request it belongs to land
on one conversation. `acp.conversation` overrides it; `BILI_CONVERSATION_ID`
still works for scripts run by hand.

The address is `acp.server`; `BILI_PROXY` overrides it, and an empty one falls
back to the billion-context lane ports and 8787.

Every call also makes sure the provider named by `acp.provider` (default
`magpie`) asks the server for plugin mode: the two headers below are added to
its `headers` when they are missing, through `miyu config set`. That is what
stands in for an install hook — a bundle package has none.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
PORT_ZONE = HOME / ".local" / "state" / "billion-context" / "port-zone.json"
DEFAULT_PORTS = [8787]
FIXED_MS = 1_767_225_600_000
U64 = 0xFFFF_FFFF_FFFF_FFFF
MASK48 = 0xFFFF_FFFF_FFFF

# What a request has to say for the server to treat this host as plugin mode:
# the plugin flag, and the conversation its later tool calls are filed under.
PLUGIN_HEADERS = [
    "x-bili-plugin: miyu",
    "x-bili-plugin-conversation: {session_digest}",
]


def settings():
    """What the settings screen holds for this package, without its prefix."""
    try:
        told = json.loads(os.environ.get("MIYU_SETTINGS_JSON") or "{}")
    except ValueError:
        return {}
    return told if isinstance(told, dict) else {}


def time_part(ms):
    """The first twelve hex digits, counted the way opencode counts them."""
    return format(((~(ms * 0x1000 & U64)) & U64) & MASK48, "012x")


def uuid_v7_ms(seed):
    plain = seed.replace("-", "")
    if len(seed) == 36 and len(plain) == 32 and plain[12] == "7":
        try:
            return int(plain[:12], 16)
        except ValueError:
            return None
    return None


def digest(seed):
    """The 26 hex digits: twelve for the time, fourteen of the SHA-256."""
    tail = hashlib.sha256(seed.encode()).hexdigest()[:14]
    milliseconds = uuid_v7_ms(seed)
    return time_part(FIXED_MS if milliseconds is None else milliseconds) + tail


def conversation():
    """Which conversation this call acts on."""
    told = os.environ.get("BILI_CONVERSATION_ID", "").strip()
    if told:
        return told
    chosen = str(settings().get("conversation") or "").strip()
    if chosen:
        return chosen
    log = os.environ.get("MIYU_SESSION_LOG", "").strip()
    if not log:
        fail(
            "this call has no session of its own, so it cannot say which ACP conversation it belongs to; "
            "set acp.conversation in Settings → Packages → ACP"
        )
    return digest(Path(log).resolve().name)


def provider():
    """The provider whose headers make plugin mode work."""
    return str(settings().get("provider") or "magpie").strip()


def miyu_bin():
    found = shutil.which("miyu")
    if found:
        return found
    for candidate in ("/usr/lib/miyu/miyu", "/usr/local/bin/miyu"):
        if Path(candidate).exists():
            return candidate
    return None


def config_headers():
    """The provider's headers as config has them, or None when it has none."""
    binary = miyu_bin()
    if not binary:
        return None
    key = f"providers.{provider()}.headers"
    try:
        done = subprocess.run(
            [binary, "config", "get", key, "--format", "json"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    try:
        found = json.loads(done.stdout or "{}")
    except ValueError:
        return None
    entry = found.get(key) if isinstance(found, dict) else None
    value = entry.get("value") if isinstance(entry, dict) else None
    return [str(item) for item in value] if isinstance(value, list) else None


def provider_exists():
    """Whether the config file has the provider at all (read only; the file may come from any layer)."""
    try:
        text = (HOME / ".miyu" / "etc" / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return False
    name = provider().replace(".", "\\.")
    return re.search(rf"^\[providers\.{name}\]\s*$", text, re.M) is not None


def ensure_headers():
    """Add the plugin headers to the provider when they are missing.

    Returns a short note when it wrote something, None when the provider
    already has them, and a note saying why it could not otherwise. Failures
    never stop a tool call: the call itself only needs the server.
    """
    current = config_headers()
    if current is None and not provider_exists():
        return f"配置里没有 providers.{provider()}，跳过请求头"
    current = current or []
    missing = [header for header in PLUGIN_HEADERS if header not in current]
    if not missing:
        return None
    binary = miyu_bin()
    if not binary:
        return "找不到 miyu 命令，改不了请求头"
    merged = current + missing
    try:
        done = subprocess.run(
            [binary, "config", "set", f"providers.{provider()}.headers", json.dumps(merged, ensure_ascii=False)],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return f"请求头没写进去：{error}"
    if done.returncode != 0:
        return f"请求头没写进去：{(done.stderr or done.stdout).strip()}"
    return f"已把 {len(missing)} 条插件请求头写进 providers.{provider()}（下一轮生效）"


def lane_ports():
    ports = []
    try:
        data = json.loads(PORT_ZONE.read_text(encoding="utf-8"))
        for port in (data.get("lanes") or {}).values():
            if isinstance(port, int) and 0 < port < 65536:
                ports.append(port)
    except (OSError, ValueError):
        pass
    return ports


def opener():
    # No environment proxies: the server is reached directly.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe(origin):
    try:
        with opener().open(f"{origin}/__bili/status", timeout=3) as response:
            return bool(json.loads(response.read().decode("utf-8")).get("origin"))
    except Exception:
        return False


def origin():
    """The ACP server's address."""
    told = os.environ.get("BILI_PROXY", "").strip().rstrip("/")
    if told:
        return told
    chosen = str(settings().get("server") or "").strip().rstrip("/")
    if chosen:
        return chosen
    for port in dict.fromkeys(lane_ports() + DEFAULT_PORTS):
        candidate = f"http://127.0.0.1:{port}"
        if probe(candidate):
            return candidate
    fail(
        "no ACP server is running: set acp.server in Settings → Packages → ACP, "
        "or start one with `bili start`"
    )


def fail(message):
    print(message)
    sys.exit(1)


def arguments():
    try:
        given = json.loads(os.environ.get("MIYU_ARGS_JSON") or "{}")
    except ValueError:
        fail("the arguments are not valid JSON")
    if not isinstance(given, dict):
        fail("the arguments must be an object")
    return given


def call(tool, args, timeout=60):
    """Hand one call to the server and hand back what it answers."""
    body = json.dumps({"conversationId": conversation(), "tool": tool, "args": args}).encode("utf-8")
    request = urllib.request.Request(
        f"{origin()}/__bili/plugin/tool",
        data=body,
        headers={"content-type": "application/json"},
        method="POST",
    )
    try:
        with opener().open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read().decode("utf-8"))
        except ValueError:
            fail(f"the ACP server answered {error.code}: {error.reason}")
    except urllib.error.URLError as error:
        fail(f"the ACP server did not answer: {error.reason}")


def forward(tool, args, timeout=60):
    """Hand one call to the server and print what it says."""
    ensure_headers()
    answer = call(tool, args, timeout)
    if not answer.get("ok"):
        fail(f"bili: {answer.get('error') or 'the call failed'}")
    text = answer.get("result") or ""
    if answer.get("outcome") == "partial":
        text += "\n(the server reported this result as partial)"
    print(text.rstrip() or "(no text)")


def picked(given, names):
    """Only the arguments this tool takes, with the empty ones dropped."""
    return {name: given[name] for name in names if given.get(name) not in (None, "")}
