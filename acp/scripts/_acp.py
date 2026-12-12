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

Every call also makes sure the provider named by `acp.provider` (default
`magpie`) gives its model requests the two plugin headers. It writes
`providers.<id>.headers` (a list of `name: value`) when the core knows that key
— only a core built with the provider-headers patch does; upstream 2026.12.0
does not. Without that key it reads the provider profile in
`models/profiles.toml` of the resources directory (`MIYU_RESOURCES`, else
`/usr/lib/miyu/resources`) and only reports what is missing.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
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
PROFILE_HEADERS = {
    "x-bili-plugin": "miyu",
    "x-bili-plugin-conversation": "{session_digest}",
}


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


def seed_of(directory):
    """The id the request headers are filled with.

    miyu fills `{session_digest}` from the session's seed, and a forked
    session's seed is its source (`ForSession::seed_of`, `crates/miyu-session/
    src/port.rs`): every platform fork sends the headers of the session it was
    forked from, so that is the conversation its traffic lands in. Reading the
    conversation from the fork's own id would look at a conversation the proxy
    never wrote to.
    """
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


def config_headers():
    """`providers.<id>.headers` as the core reads it: the list, or None when the core has no such key."""
    binary = miyu_bin()
    if not binary:
        return None
    key = f"providers.{provider()}.headers"
    try:
        done = subprocess.run(
            [binary, "config", "get", key, "--format", "json"],
            capture_output=True, text=True, timeout=20,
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


def ensure_headers():
    """Make sure the provider's model requests carry both plugin headers.

    The key to write is `providers.<id>.headers`, a list of `name: value`; only a
    core built with the provider-headers patch knows it (upstream 2026.12.0 does
    not). When that key is unknown, a provider profile in `models/profiles.toml`
    can carry the same headers, so the profile is the fallback it reads.
    Returns None when both headers are in place, a note otherwise. Never stops a call.
    """
    current = config_headers()
    if current is not None:
        written = [item.split(":", 1)[0].strip().lower() for item in current]
        missing = [(name, value) for name, value in PROFILE_HEADERS.items() if name.lower() not in written]
        if not missing:
            return None
        binary = miyu_bin()
        merged = current + [f"{name}: {value}" for name, value in missing]
        try:
            done = subprocess.run(
                [binary, "config", "set", f"providers.{provider()}.headers", json.dumps(merged, ensure_ascii=False)],
                capture_output=True, text=True, timeout=20,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return f"请求头没写进去：{error}"
        if done.returncode != 0:
            return f"请求头没写进去：{(done.stderr or done.stdout).strip()}"
        return f"已把 {len(missing)} 条插件头写进 providers.{provider()}（下一轮生效）"

    headers, path = profile_headers()
    if headers and all(headers.get(name) for name in PROFILE_HEADERS):
        return None
    return (
        f"providers.{provider()}.headers 这个键核心不认（只有带 provider-headers 补丁的核心才有），"
        f"{path} 的 [providers.{provider()}] 也没写全 x-bili-plugin 与 x-bili-plugin-conversation，"
        "模型请求会是匿名的"
    )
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
