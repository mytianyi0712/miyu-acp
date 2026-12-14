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

Owner and local sessions get `MIYU_SESSION_LOG`, whose directory name IS the
id. Confined venue sessions (groups, strangers' chats) do not: there the id is
recovered from the data root's `root/sessions/` (RD-1 lets them read it), as
the session under the caller's venue whose newest `message.assistant` event
calls this very tool.

The address is `acp.server`; `BILI_PROXY` overrides it, and an empty one falls
back to the billion-context lane ports and 8787.

Every call adapts every provider, not just `acp.provider`: HTTP providers get
their `base_url` wrapped as `${origin}/bili/${upstream}` (loopback gateways
only get headers, because they are assumed to forward to ACP already) and the
plugin header templates. The CodexCLI provider only gets a `base_url`; its
driver writes the headers from the `session`/`context_window` the core hands
it. `acp.provider` is kept for compatibility and no longer limits adaptation.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import socket
import struct
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

HOME = Path(os.path.expanduser("~"))
PORT_ZONE = HOME / ".local" / "state" / "billion-context" / "port-zone.json"
DEFAULT_PORTS = [8787]
FIXED_MS = 1_767_225_600_000
U64 = 0xFFFF_FFFF_FFFF_FFFF
MASK48 = 0xFFFF_FFFF_FFFF
CODEX_UPSTREAM = "https://chatgpt.com/backend-api/codex"
HTTP_DRIVERS = {"", "openai-chat", "openai-responses"}

# What a request has to say for the server to treat this host as plugin mode:
# the plugin flag, the conversation its later tool calls are filed under, and the
# window it was built against. The three sizing headers are not decoration: the
# proxy sizes every conversation against them, and a lenient guess (a vendor
# catalogue saying 1M for a model the host caps at 272k) lets a request grow far
# past what the model can take before any compression is due. The core fills
# `{model}`, `{context_window}` and `{max_output}` on PH-3 capable builds.
# Standard or unidentified cores receive the two basic headers.
PROFILE_HEADERS = {
    "x-bili-plugin": "miyu",
    "x-bili-plugin-conversation": "{session_digest}",
    "x-bili-plugin-model": "{model}",
    "x-bili-plugin-context-window": "{context_window}",
    "x-bili-plugin-max-output": "{max_output}",
}

REQUEST_HEADERS = {"x-bili-plugin-model", "x-bili-plugin-context-window", "x-bili-plugin-max-output"}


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
    return digest(session_id())


# How far apart two candidates' last writes must be before the newer one is
# taken as this session.
QUIET_SECONDS = 0.5

# How recently a tool-call match must have been written to count as this turn's.
FRESH_SECONDS = 120


def session_id():
    """This session's full id (the dashed 36-digit form), or stop with why not.

    `MIYU_SESSION_LOG` names the log directory, so its basename is exact.
    Confined venue sessions do not get it, and script tools cannot reach the
    `miyu call` channel, so the id is read from the data root instead. The
    session running this tool is the one whose newest `message.assistant` event
    calls this very tool (that event is written just before the call runs) and
    whose `session.created` event names the caller's venue. When no such
    session exists, the newest write among the venue's sessions stands in.
    Ties are refused, not guessed.
    """
    log = os.environ.get("MIYU_SESSION_LOG", "").strip()
    if log:
        return seed_of(Path(log).resolve())

    venue = os.environ.get("MIYU_CALLER_VENUE", "").strip()
    if not venue:
        fail(no_session("this call has no session log and no caller venue to look the session up by"))
    dirs = session_dirs()
    if not dirs:
        fail(no_session("the data root has no root/sessions/ to look in"))

    venues = {d: created_body(d).get("venue") for d in dirs}
    mine = [d for d in dirs if venues[d] == venue]
    if not mine:
        fail(no_session(f"no session directory was created by venue {venue}"))

    tool = tool_name()
    if tool:
        fresh = time.time() - FRESH_SECONDS
        called = []
        for directory in mine:
            last = last_assistant(directory)
            if last and tool in last[1] and directory_mtime(directory) >= fresh:
                called.append(directory)
        if called:
            called.sort(key=directory_mtime, reverse=True)
            if len(called) == 1 or directory_mtime(called[0]) - directory_mtime(called[1]) >= QUIET_SECONDS:
                return seed_of(called[0])
            fail(no_session(f"{len(called)} sessions of venue {venue} are running {tool} at the same time"))

    newest = sorted(mine, key=directory_mtime, reverse=True)
    if len(newest) == 1 or directory_mtime(newest[0]) - directory_mtime(newest[1]) >= QUIET_SECONDS:
        return seed_of(newest[0])
    fail(no_session(f"the two newest sessions of venue {venue} were written to at about the same time"))


SEED_DIR = {"path": None}


def seed_of(directory):
    """The id the request headers are filled with.

    miyu fills `{session_digest}` from the session's seed, and a forked
    session's seed is its source (`ForSession::seed_of`, `crates/miyu-session/
    src/port.rs`): every platform fork sends the headers of the session it was
    forked from, so that is the conversation its traffic lands in. Reading the
    conversation from the fork's own id would look at a conversation the proxy
    never wrote to.
    """
    SEED_DIR["path"] = directory
    forked = created_body(directory).get("forked")
    source = forked.get("from") if isinstance(forked, dict) else None
    if isinstance(source, str) and source:
        return source
    return directory.name


def tool_name():
    """The name this tool is called by (`compress` for scripts/compress.py)."""
    told = os.environ.get("MIYU_ACP_TOOL", "").strip()
    if told:
        return told
    stem = Path(sys.argv[0]).stem
    return stem if stem not in ("", "_acp", "driver", "python", "python3") else None


def no_session(detail):
    return (
        f"this call cannot tell which ACP conversation it belongs to: {detail}; "
        "run it from a session, or set acp.conversation in Settings → Packages → ACP"
    )


def data_root():
    """The data root: the directory under which `root/sessions/` lives."""
    for name in ("MIYU_STATE_DIR", "MIYU_CACHE_DIR", "MIYU_SESSION_LOG"):
        told = os.environ.get(name, "").strip()
        if not told:
            continue
        here = Path(os.path.expanduser(told)).resolve()
        for parent in (here, *here.parents):
            if (parent / "root" / "sessions").is_dir():
                return parent
    # A confined session's working directory is a workspace under the data root
    # (the fork's is its parent's workspace, which is still under it).
    here = Path.cwd()
    for parent in (here, *here.parents):
        if (parent / "root" / "sessions").is_dir():
            return parent
    return None


def session_dirs():
    root = data_root()
    if not root:
        return []
    try:
        return [p for p in sorted((root / "root" / "sessions").iterdir()) if p.is_dir()]
    except OSError:
        return []


def created_body(directory):
    """The `session.created` body (venue, confined, ...) of the session in `directory`."""
    try:
        segments = sorted(directory.glob("*.jsonl"))[:2]
    except OSError:
        return {}
    for segment in segments:
        try:
            with segment.open(encoding="utf-8") as stream:
                for line in stream:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    body = event.get("body") if isinstance(event, dict) else None
                    if isinstance(body, dict) and ("venue" in body or "confined" in body):
                        return body
        except OSError:
            continue
    return {}


def directory_mtime(directory):
    newest = 0.0
    try:
        newest = directory.stat().st_mtime
        for file in directory.glob("*.jsonl"):
            newest = max(newest, file.stat().st_mtime)
    except OSError:
        pass
    return newest


TAIL_BYTES = 65536
REPORT_TTL = 300


def last_assistant(directory):
    """The newest `message.assistant` event: (its `at`, the tools it called).

    Read from the tail of the newest log segment (the whole file only when the
    event is further back than `TAIL_BYTES`). A line cut by the tail read fails
    to parse and is skipped; the whole-file retry covers it.
    """
    try:
        segments = sorted(directory.glob("*.jsonl"))
    except OSError:
        return None
    if not segments:
        return None
    segment = segments[-1]
    try:
        whole = segment.read_bytes()
    except OSError:
        return None
    start = max(0, len(whole) - TAIL_BYTES)
    for chunk in (whole[start:], whole if start else b""):
        for raw in reversed(chunk.splitlines()):
            if not raw.strip():
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("kind") != "message.assistant":
                continue
            body = event.get("body") or {}
            names = [
                block.get("name")
                for block in body.get("blocks") or []
                if isinstance(block, dict) and block.get("type") == "tool_call"
            ]
            return event.get("at"), names
    return None


def provider():
    """The provider whose headers make plugin mode work."""
    return str(settings().get("provider") or "magpie").strip()


def resources_root():
    """Where the core's resources live (`models/profiles.toml` is among them)."""
    told = os.environ.get("MIYU_RESOURCES", "").strip()
    if told:
        return Path(os.path.expanduser(told))
    return Path("/usr/lib/miyu/resources")


def profile_headers():
    """The headers the provider's profile gives model requests, and the file they come from."""
    path = resources_root() / "models" / "profiles.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, path
    profile = (data.get("providers") or {}).get(provider()) or {}
    found = profile.get("headers") or {}
    return {str(name): str(value) for name, value in found.items()}, path


def miyu_bin():
    found = shutil.which("miyu")
    if found:
        return found
    for candidate in ("/usr/lib/miyu/miyu", "/usr/local/bin/miyu"):
        if Path(candidate).exists():
            return candidate
    return None


def config_root():
    # Script sandboxes may omit MIYU_HOME. Only trust directories supplied
    # by the host, never a workspace that happens to contain root/sessions.
    for name in ("MIYU_STATE_DIR", "MIYU_CACHE_DIR", "MIYU_SESSION_LOG"):
        path = os.environ.get(name)
        if path:
            for parent in Path(path).resolve().parents:
                if (parent / "root/sessions").is_dir() and (parent / "etc/config.toml").is_file():
                    return parent
    return None


def config_env():
    root = config_root()
    return dict(os.environ, MIYU_HOME=str(root)) if root else None


def config_headers():
    """`providers.<id>.headers` as the core reads it: the list, or None when the core has no such key."""
    binary = miyu_bin()
    if not binary:
        return None
    key = f"providers.{provider()}.headers"
    try:
        done = subprocess.run(
            [binary, "config", "get", key, "--format", "json"],
            capture_output=True, text=True, timeout=20, env=config_env(),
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


def config_path():
    """Locate the active core's system config, including non-default data roots."""
    root = config_root()
    if root:
        return root / "etc/config.toml"
    binary = miyu_bin()
    if binary:
        try:
            done = subprocess.run(
                [binary, "config", "path"], capture_output=True, text=True, timeout=20, env=config_env(),
            )
            if done.returncode == 0 and done.stdout.strip():
                return Path(done.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    home = os.environ.get("MIYU_HOME", "").strip()
    return Path(home) / "etc" / "config.toml" if home else HOME / ".miyu" / "etc" / "config.toml"


def providers_table():
    """User/provider entries from the system config, plus the known package provider."""
    path = config_path()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, path
    providers = data.get("providers") or {}
    if not isinstance(providers, dict):
        return {}, path
    if config_value("miyu-codexcli.window_cap") is not None:
        providers.setdefault(
            "codexcli",
            {"driver": "miyu-codexcli/codex", "base_url": "none"},
        )
    return providers, path


def write_config(key, value):
    """Write one config row; returns None or the reason it failed."""
    binary = miyu_bin()
    if not binary:
        return "miyu not found"
    try:
        done = subprocess.run(
            [binary, "config", "set", key, value],
            capture_output=True, text=True, timeout=20, env=config_env(),
        )
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)
    if done.returncode != 0:
        return (done.stderr or done.stdout).strip()
    return None


def unset_config(key):
    """Remove one system-config row; returns None or the reason it failed."""
    binary = miyu_bin()
    if not binary:
        return "miyu not found"
    try:
        done = subprocess.run(
            [binary, "config", "unset", key],
            capture_output=True, text=True, timeout=20, env=config_env(),
        )
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)
    if done.returncode != 0:
        return (done.stderr or done.stdout).strip()
    return None


def core_binary():
    """Read the executable of the core serving this data root, including old inodes."""
    try:
        root = config_path().parent.parent
        address = (root / "run/socket").read_text().strip()
        with socket.socket(socket.AF_UNIX) as peer:
            peer.settimeout(2)
            peer.connect(address)
            pid, _, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return Path(f"/proc/{pid}/exe")
    except (OSError, ValueError, AttributeError):
        return None


def request_headers_supported():
    """Unknown or unreadable cores get only the standard plugin headers."""
    binary = core_binary()
    try:
        data = binary.read_bytes() if binary else b""
        return all(marker in data for marker in (b"{context_window}", b"{max_output}"))
    except OSError:
        return False


def headers_for(existing, supported=None):
    """Keep custom headers and remove unsupported ACP request templates."""
    if supported is None:
        supported = request_headers_supported()
    merged = {}
    for item in existing or []:
        if not isinstance(item, str) or ":" not in item:
            continue
        name, value = item.split(":", 1)
        name, value = name.strip(), value.strip()
        if name:
            if not supported and name.lower() in REQUEST_HEADERS and value == PROFILE_HEADERS[name.lower()]:
                continue
            merged[name.lower()] = f"{name}: {value}"
    for name, value in PROFILE_HEADERS.items():
        if supported or name not in REQUEST_HEADERS:
            merged.setdefault(name.lower(), f"{name}: {value}")
    return list(merged.values())


def codex_enabled():
    """Unknown must never be treated as a request to remove a working route."""
    value = settings().get("codexcli")
    if value is None:
        value = config_value("acp.codexcli")
    return value if isinstance(value, bool) else None


def codex_problem():
    """Check the route *before* adaptation. A config write only affects future requests."""
    log = os.environ.get("MIYU_SESSION_LOG", "").strip()
    directory = Path(log).resolve() if log else SEED_DIR["path"]
    if directory is None and os.environ.get("MIYU_CALLER_VENUE"):
        session_id()
        directory = SEED_DIR["path"]
    if directory is None:
        return None
    called = last_model_call(directory)
    if not called or called[0] != "codexcli":
        return None
    if codex_enabled() is not True:
        return "CodexCLI 的 ACP 路由已关闭或无法确认。旧账本不代表本轮已接入。"
    if conversation() != digest(seed_of(directory)):
        return "CodexCLI 的请求使用会话摘要，工具会话编号不匹配。请清空固定的 acp.conversation。"
    providers, _ = providers_table()
    base = (providers.get("codexcli") or {}).get("base_url")
    if base != f"{origin()}/bili/{CODEX_UPSTREAM}":
        return "CodexCLI 本轮路由与 ACP 地址不一致。运行 acp_check，下一次模型请求后再检查 acp_status。"
    return None


def adapt_providers():
    """Point every usable provider at the ACP proxy and add the plugin headers.

    HTTP providers get `base_url` wrapped as `${origin}/bili/${upstream}` (unless
    they are a loopback gateway, which is assumed to forward to ACP already) and
    the same headers the core fills from the route. The CodexCLI provider only
    gets a `base_url`: its driver writes the headers itself from `session` and
    `context_window`. Returns `(changes, notes)`; never raises.
    """
    providers, path = providers_table()
    try:
        base_origin = origin()
    except SystemExit:
        return [], ["ACP server is unreachable; no provider was changed"]
    changed, notes = [], []
    # A standard core rejects PH-3 templates for the entire provider.
    codex_acp = codex_enabled()
    supported = request_headers_supported()
    for provider_id, provider in sorted(providers.items()):
        if not isinstance(provider, dict):
            continue
        driver = str(provider.get("driver") or "")
        base = provider.get("base_url")
        if isinstance(base, str):
            base = base.strip()

        if provider_id == "codexcli" or driver.endswith("/codex") or "codexcli/" in driver:
            if codex_acp is None:
                notes.append(f"{provider_id}: acp.codexcli unknown, preserving base_url")
                continue
            if base and base not in ("none", CODEX_UPSTREAM) and not base.endswith(f"/bili/{CODEX_UPSTREAM}"):
                notes.append(f"{provider_id}: preserving custom base_url")
                continue
            if not codex_acp:
                if base and base != "none":
                    error = unset_config(f"providers.{provider_id}.base_url")
                    if error:
                        notes.append(f"{provider_id}: base_url not unset: {error}")
                    else:
                        changed.append(f"{provider_id}: base_url unset (ACP for CodexCLI is off)")
                continue
            desired = f"{base_origin}/bili/{CODEX_UPSTREAM}"
            if base != desired:
                error = write_config(f"providers.{provider_id}.base_url", desired)
                if error:
                    notes.append(f"{provider_id}: base_url not written: {error}")
                else:
                    changed.append(f"{provider_id}: base_url -> {desired}")
            continue

        if not base or base == "none":
            notes.append(f"{provider_id}: no base_url, skipped")
            continue
        if driver not in HTTP_DRIVERS:
            notes.append(f"{provider_id}: driver {driver} is not HTTP, skipped")
            continue

        desired = base
        host = (urlsplit(base).hostname or "").lower()
        if not base.startswith(f"{base_origin}/bili/") and host not in ("127.0.0.1", "localhost", "::1"):
            desired = f"{base_origin}/bili/{base}"
        if desired != base:
            error = write_config(f"providers.{provider_id}.base_url", desired)
            if error:
                notes.append(f"{provider_id}: base_url not written: {error}")
                continue
            changed.append(f"{provider_id}: base_url -> {desired}")

        headers = headers_for(provider.get("headers"), supported)
        if headers != provider.get("headers"):
            error = write_config(
                f"providers.{provider_id}.headers",
                json.dumps(headers, ensure_ascii=False),
            )
            if error:
                notes.append(f"{provider_id}: headers not written: {error}")
            else:
                changed.append(f"{provider_id}: headers")
    return changed, notes


def ensure_headers():
    """Adapt every provider; kept as the name the tools call.

    Returns a short summary for `acp_check`, or None when everything was
    already in place. Never stops a call.
    """
    changed, notes = adapt_providers()
    if changed:
        return "已更新：" + "；".join(changed + notes)
    if notes:
        return "；".join(notes)
    return None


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


CONFIG_CACHE = {}


def config_value(key):
    """One `miyu config get` value, or None when the core has no such key."""
    if key in CONFIG_CACHE:
        return CONFIG_CACHE[key]
    binary = miyu_bin()
    value = None
    if binary:
        try:
            done = subprocess.run(
                [binary, "config", "get", key, "--format", "json"],
                capture_output=True, text=True, timeout=20, env=config_env(),
            )
            if done.returncode == 0:
                found = json.loads(done.stdout or "{}")
                entry = found.get(key) if isinstance(found, dict) else None
                value = entry.get("value") if isinstance(entry, dict) and "value" in entry else entry
        except (OSError, subprocess.SubprocessError, ValueError):
            value = None
    CONFIG_CACHE[key] = value
    return value


def last_model_call(directory):
    """The newest `model.called` event: (endpoint, model), or None."""
    try:
        segments = sorted(directory.glob("*.jsonl"))
    except OSError:
        return None
    if not segments:
        return None
    try:
        whole = segments[-1].read_bytes()
    except OSError:
        return None
    start = max(0, len(whole) - TAIL_BYTES)
    for chunk in (whole[start:], whole if start else b""):
        for raw in reversed(chunk.splitlines()):
            if b'"model.called"' not in raw:
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            body = event.get("body") if isinstance(event, dict) else None
            if not isinstance(body, dict):
                continue
            endpoint, model = body.get("endpoint"), body.get("model")
            if isinstance(endpoint, str) and endpoint and isinstance(model, str) and model:
                return endpoint, model
    return None


def model_window(endpoint, model):
    """Configured HTTP model window, if known."""
    declared = config_value(f"providers.{endpoint}.models.{model}.window")
    return declared if isinstance(declared, int) and declared > 0 else None


def report_runtime():
    """Supplement HTTP provider metadata. Codex stamps its actual per-call window."""
    try:
        directory = SEED_DIR["path"]
        if directory is None:
            conversation()
            directory = SEED_DIR["path"]
        if directory is None:
            return None
        called = last_model_call(directory)
        if not called:
            return None
        endpoint, model = called
        if endpoint == "codexcli":
            return None
        window = model_window(endpoint, model)
        if not window:
            return None
        digest, raw = conversation(), directory.name
        stamp = {"at": time.time(), "window": window}
        for name in dict.fromkeys([digest, raw]):
            key = f"runtime:{name}:{model}"
            seen = CONFIG_CACHE.get(key)
            if isinstance(seen, dict) and seen.get("window") == window and stamp["at"] - seen.get("at", 0) < REPORT_TTL:
                continue
            body = json.dumps({
                "agent": "miyu",
                "conversationId": name,
                "model": model,
                "contextWindow": window,
            }).encode("utf-8")
            request = urllib.request.Request(
                f"{origin()}/__bili/plugin/runtime-info",
                data=body,
                headers={"content-type": "application/json"},
                method="POST",
            )
            try:
                with opener().open(request, timeout=10) as response:
                    response.read()
                CONFIG_CACHE[key] = stamp
            except (urllib.error.URLError, OSError):
                return None
        return {"model": model, "window": window}
    except SystemExit:
        return None


def forward(tool, args, timeout=60):
    """Hand one call to the server and print what it says."""
    problem = codex_problem()
    if problem:
        if tool in ("compress", "decompress"):
            fail(problem + " 本次未改动账本。")
        print(problem + " 以下仅为代理保存的历史。")
    ensure_headers()
    report_runtime()
    answer = call(tool, args, timeout)
    if not answer.get("ok"):
        fail(f"bili: {answer.get('error') or 'the call failed'}")
    text = answer.get("result") or ""
    if tool == "compress" and (answer.get("blocksCreated") == 0 or answer.get("outcome") in ("failed", "rejected", "noop")):
        fail("ACP 未创建压缩块。" + text)
    if answer.get("outcome") == "partial":
        text += "\n(the server reported this result as partial)"
    print(text.rstrip() or "(no text)")


def picked(given, names):
    """Only the arguments this tool takes, with the empty ones dropped."""
    return {name: given[name] for name in names if given.get(name) not in (None, "")}
