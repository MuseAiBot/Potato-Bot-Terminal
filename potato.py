#!/usr/bin/env python3
"""Potato Bot Terminal.

A terminal console for a Potato Chat bot, built on the official Bot API
documented at https://www.potato.im/api/bot

This is a bot console, not a login as you. It reads and posts only as the
bot, in chats the bot has joined. No personal DMs, no chat history.

Safety defaults:
- Mutating commands are dry-run unless --yes is given.
- The bot token is never accepted on the command line, never printed,
  and never written inside this project folder.
- Sends are paced. Fast messaging is a system-ban trigger in Potato's FAQ.

Python 3 standard library only. Nothing to install.
"""

import argparse
import getpass
import json
import mimetypes
import os
import re
import shlex
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

HOSTS = {
    "rct2008": "https://api.rct2008.com:8443",
    "sydney": "https://api.sydney.im:8443",
}
DEFAULT_HOST = HOSTS["rct2008"]

# Methods the docs place on the sydney host.
SYDNEY_METHODS = {"getGroupBlackList", "editGroupBlackList", "lipBlock", "lipUnBlock"}

READ_METHODS = {
    "getMe", "getGroups", "getChat", "getChatMembersCount",
    "getChatAdministrators", "getUpdates", "getFile", "getGroupBlackList",
}

CHAT_WORDS = {"user": 1, "group": 2, "channel": 3, "super": 3, "supergroup": 3}
CHAT_NAMES = {1: "user", 2: "group", 3: "channel"}

TOKEN_SHAPE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")
TOKEN_VALID = re.compile(r"^\d+:[A-Za-z0-9_-]+$")

CONFIG_DIR = Path.home() / ".config" / "potato-bot-terminal"
CONFIG_FILE = CONFIG_DIR / "config.json"
STATE_DIR = Path.home() / ".local" / "state" / "potato-bot-terminal"
STATE_FILE = STATE_DIR / "state.json"

MEDIA_LIMITS = {
    "photo": (2 * 1024 * 1024, {".jpg", ".jpeg", ".png", ".bmp", ".webp"}),
    "document": (50 * 1024 * 1024, None),
    "video": (50 * 1024 * 1024, None),
    "audio": (50 * 1024 * 1024, {".mp3"}),
}
MEDIA_METHODS = {
    "photo": "sendPhoto",
    "document": "sendDocument",
    "video": "sendVideo",
    "audio": "sendAudio",
}


class PotatoError(Exception):
    """An API or config error with token-safe text."""


def redact(text, token=None):
    """Remove the token, and anything token-shaped, from text."""
    if text is None:
        return ""
    out = str(text)
    if token:
        out = out.replace(token, "<redacted>")
        if ":" in token:
            suffix = token.split(":", 1)[1]
            if len(suffix) >= 8:
                out = out.replace(suffix, "<redacted>")
    out = TOKEN_SHAPE.sub("<redacted>", out)
    return out


def resolve_host(value):
    if not value:
        return DEFAULT_HOST
    if value in HOSTS:
        return HOSTS[value]
    host = value.rstrip("/")
    if not host.startswith("https://"):
        raise PotatoError("host must be rct2008, sydney, or an https:// URL")
    return host


def parse_address(value, aliases=None):
    """Parse user:ID / group:ID / channel:ID / super:ID / 2:ID / alias."""
    if aliases and value in aliases:
        value = aliases[value]
    if ":" not in value:
        raise PotatoError(
            "address must look like user:123, group:123, or channel:123 "
            "(run the groups command to get addresses)"
        )
    word, _, raw_id = value.partition(":")
    word = word.strip().lower()
    raw_id = raw_id.strip()
    if word.isdigit():
        chat_type = int(word)
        if chat_type not in (1, 2, 3):
            raise PotatoError("chat_type must be 1 (user), 2 (group), or 3 (channel)")
    elif word in CHAT_WORDS:
        chat_type = CHAT_WORDS[word]
    else:
        raise PotatoError("unknown address type %r, use user, group, or channel" % word)
    try:
        chat_id = int(raw_id)
    except ValueError:
        raise PotatoError("chat id must be a number, got %r" % raw_id)
    return chat_type, chat_id


def format_address(chat_type, chat_id):
    return "%s:%s" % (CHAT_NAMES.get(chat_type, str(chat_type)), chat_id)


# --------------------------------------------------------------------------
# Config and state
# --------------------------------------------------------------------------

def load_config(path=CONFIG_FILE):
    path = Path(path)
    if not path.exists():
        return {}
    if path.is_symlink():
        raise PotatoError("config file is a symlink, refusing to read it: %s" % path)
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise PotatoError(
            "config file permissions are %o, must be 600. Fix: chmod 600 %s"
            % (mode, path)
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise PotatoError("cannot read config: %s" % redact(exc))
    if not isinstance(data, dict):
        raise PotatoError("config file must contain a JSON object")
    return data


def save_config(data, path=CONFIG_FILE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    os.replace(str(tmp), str(path))
    os.chmod(str(path), 0o600)


def load_state(path=STATE_FILE):
    path = Path(path)
    if not path.exists():
        return {"seen": [], "last_update_id": None, "last_poll_at": None, "bot_id": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"seen": [], "last_update_id": None, "last_poll_at": None, "bot_id": None}
    if not isinstance(data, dict):
        return {"seen": [], "last_update_id": None, "last_poll_at": None, "bot_id": None}
    data.setdefault("seen", [])
    return data


def save_state(data, path=STATE_FILE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    data = dict(data)
    data["seen"] = list(data.get("seen", []))[-1000:]
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(str(tmp), str(path))


def get_token(config):
    """Env override wins, then config file. Returns (token, source)."""
    env = os.environ.get("POTATO_BOT_TOKEN", "").strip()
    if env:
        return env, "environment"
    token = str(config.get("token", "")).strip()
    if token:
        return token, "config file"
    return "", "none"


# --------------------------------------------------------------------------
# API client
# --------------------------------------------------------------------------

def _default_transport(method, url, body, headers, timeout):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class Client:
    def __init__(self, token="", host=DEFAULT_HOST, transport=None,
                 dry_run=False, timeout=30, pace_seconds=3.0):
        self.token = (token or "").strip()
        self.host = resolve_host(host) if host in HOSTS or not str(host).startswith("https://") else str(host).rstrip("/")
        self.transport = transport or _default_transport
        self.dry_run = dry_run
        self.timeout = timeout
        self.pace_seconds = pace_seconds
        self._last_send_at = 0.0
        self._send_count = 0

    def __repr__(self):
        return "Client(host=%r, token=<redacted>, dry_run=%r)" % (self.host, self.dry_run)

    __str__ = __repr__

    def url_for(self, method, host=None):
        return "%s/%s/%s" % (host or self.host, self.token, method)

    def redacted_url(self, method, host=None):
        return "%s/<redacted>/%s" % (host or self.host, method)

    def _host_for(self, method):
        if method in SYDNEY_METHODS and self.host == DEFAULT_HOST:
            return HOSTS["sydney"]
        return self.host

    def _pace(self):
        if self.pace_seconds <= 0:
            return
        wait = self.pace_seconds - (time.monotonic() - self._last_send_at)
        if self._last_send_at and wait > 0:
            time.sleep(wait)
        self._last_send_at = time.monotonic()

    def call(self, method, params=None, http_method="POST", files=None,
             mutating=None, query=None):
        """Call a Bot API method. Returns the result value.

        files: {field_name: Path} for multipart upload.
        In dry-run mode for a mutating method, makes no network call and
        returns a {"dry_run": True, ...} dict describing the request.
        """
        if mutating is None:
            mutating = method not in READ_METHODS
        params = dict(params or {})
        host = self._host_for(method)

        if self.dry_run and mutating:
            preview = dict(params)
            if files:
                for field, path in files.items():
                    p = Path(path)
                    preview[field] = "<file %s, %d bytes>" % (
                        p.name, p.stat().st_size if p.exists() else -1)
            return {
                "dry_run": True,
                "method": method,
                "url": self.redacted_url(method, host),
                "params": preview,
            }

        if not self.token:
            raise PotatoError(
                "no bot token. Run setup first, or set POTATO_BOT_TOKEN. "
                "Create the bot in Potato: search @BotFather, send /newbot."
            )
        if not TOKEN_VALID.match(self.token):
            raise PotatoError("bot token shape looks wrong, expected digits, colon, then letters")

        if mutating:
            self._pace()
            self._send_count += 1

        url = self.url_for(method, host)
        if query:
            url += "?" + urllib.parse.urlencode(query)

        if files:
            body, content_type = build_multipart(params, files)
            headers = {"Content-Type": content_type}
        elif http_method == "GET":
            body = None
            headers = {}
            if params:
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        else:
            body = json.dumps(params, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json"}

        try:
            status, raw = self.transport(http_method, url, body, headers, self.timeout)
        except Exception as exc:  # never surface the URL, it holds the token
            raise PotatoError(
                "%s failed: %s" % (method, redact(exc, self.token))
            ) from None

        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise PotatoError(
                "%s returned HTTP %s with a non-JSON body" % (method, status)
            ) from None

        if not isinstance(data, dict) or "ok" not in data:
            raise PotatoError("%s returned an unexpected response shape" % method)
        if not data["ok"]:
            desc = redact(data.get("description", "unknown error"), self.token)
            code = data.get("error_code", status)
            raise PotatoError("%s error %s: %s" % (method, code, desc))
        return data.get("result")


def build_multipart(params, files):
    boundary = "----potato" + uuid.uuid4().hex
    chunks = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False)
        else:
            text = str(value)
        chunks.append(
            ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
             % (boundary, key, text)).encode("utf-8")
        )
    for field, path in files.items():
        p = Path(path)
        filename = p.name.replace('"', "").replace("\r", "").replace("\n", "")
        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        chunks.append(
            ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
             "Content-Type: %s\r\n\r\n" % (boundary, field, filename, ctype)).encode("utf-8")
        )
        chunks.append(p.read_bytes())
        chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(chunks), "multipart/form-data; boundary=%s" % boundary


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def render_update(update):
    uid = update.get("update_id", "?")
    msg = update.get("message") or update.get("edited_message")
    edited = "edited " if update.get("edited_message") else ""
    if msg:
        chat = msg.get("chat") or {}
        chat_type = chat.get("type")
        chat_id = chat.get("id")
        title = chat.get("title") or ""
        sender = msg.get("from") or {}
        name = " ".join(
            x for x in [sender.get("first_name"), sender.get("last_name")] if x
        ) or "unknown"
        username = sender.get("username")
        who = name
        if username:
            who += " (@%s)" % username
        if sender.get("id") is not None:
            who += " user:%s" % sender["id"]
        when = ""
        if msg.get("date"):
            try:
                when = datetime.fromtimestamp(int(msg["date"])).strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, OSError, OverflowError):
                when = str(msg["date"])
        address = format_address(chat_type, chat_id) if chat_id is not None else "chat?"
        if title:
            address += ' "%s"' % title
        head = "[%s] %s | %s | %smsg %s | update %s" % (
            when, address, who, edited, msg.get("message_id", "?"), uid,
        )
        body = msg.get("text") or msg.get("caption") or ""
        media = []
        for kind in ("photo", "video", "document", "audio", "voice"):
            if msg.get(kind):
                media.append("[%s]" % kind)
        text = " ".join(media + ([body] if body else [])) or "[no text]"
        return "%s\n  %s" % (head, text)
    if update.get("inline_query"):
        q = update["inline_query"]
        return "[inline query] update %s\n  %s" % (uid, q.get("query", ""))
    if update.get("callback_query"):
        q = update["callback_query"]
        return "[callback] update %s\n  %s" % (uid, q.get("data", ""))
    return "[update %s] unknown shape, use --json to see it raw" % uid


def render_groups(result):
    lines = []
    if not isinstance(result, dict):
        return ["unexpected getGroups result, use --json"]
    mapping = [("Groups", 2), ("SuperGroups", 3), ("Channels", 3)]
    for key, chat_type in mapping:
        entries = result.get(key) or []
        for entry in entries:
            if isinstance(entry, dict):
                peer_id = entry.get("PeerID", entry.get("id", "?"))
                name = entry.get("PeerName", entry.get("title", ""))
            else:
                peer_id, name = entry, ""
            lines.append("%-18s %s" % (format_address(chat_type, peer_id), name))
    return lines or ["bot is not in any group, supergroup, or channel yet"]


def print_result(result, as_json=False):
    if as_json or not isinstance(result, (str, int, float, bool, type(None))):
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(result)


def print_dry(result):
    print("DRY RUN, nothing sent. Add --yes to execute.")
    print("  %s" % result["url"])
    print("  params: %s" % json.dumps(result["params"], ensure_ascii=False))


DEMO_ME = {"id": 10100427, "first_name": "demo_bot", "last_name": "", "username": "demo_bot"}
DEMO_GROUPS = {
    "Groups": [{"PeerID": 11370003, "PeerName": "group1"}],
    "SuperGroups": [{"PeerID": 12345672, "PeerName": "super1"}],
    "Channels": [{"PeerID": 12345673, "PeerName": "main channel"}],
}
DEMO_UPDATES = [
    {
        "update_id": 1,
        "message": {
            "message_id": 57,
            "chat": {"id": 11370003, "type": 2, "title": "group1"},
            "from": {"id": 22800001, "first_name": "David", "last_name": "Smith", "username": ""},
            "text": "hello from the group",
            "date": 1797251400,
        },
        "lang": "en",
        "os_type": "pc",
    },
    {
        "update_id": 2,
        "message": {
            "message_id": 58,
            "chat": {"id": 20216742, "type": 1, "title": ""},
            "from": {"id": 20216742, "first_name": "Git-FED", "last_name": "", "username": "gitfed"},
            "text": "direct message to the bot",
            "date": 1797251460,
        },
    },
    {
        "update_id": 3,
        "message": {
            "message_id": 59,
            "chat": {"id": 12345673, "type": 3, "title": "main channel"},
            "from": {"id": 20216742, "first_name": "Git-FED", "last_name": "", "username": "gitfed"},
            "caption": "channel photo post",
            "photo": [{"file_id": "demo-photo-file-id"}],
            "date": 1797251520,
        },
    },
    {
        "update_id": 4,
        "edited_message": {
            "message_id": 57,
            "chat": {"id": 11370003, "type": 2, "title": "group1"},
            "from": {"id": 22800001, "first_name": "David", "last_name": "Smith", "username": ""},
            "text": "hello from the group, edited",
            "date": 1797251580,
        },
    },
]


def run_demo():
    print("DEMO MODE. No token, no network, nothing sent.")
    print()
    print("Bot: %s (@%s, id %s)" % (DEMO_ME["first_name"], DEMO_ME["username"], DEMO_ME["id"]))
    print()
    print("Groups the bot is in:")
    for line in render_groups(DEMO_GROUPS):
        print("  " + line)
    print()
    print("Incoming updates:")
    for update in DEMO_UPDATES:
        print(render_update(update))
    print()
    print("Demo send, simulated only:")
    print("  DRY RUN sendTextMessage -> channel:12345673 \"test\"")
    print()
    print("Real use: create a bot with @BotFather in Potato, then run setup.")
    return 0


# --------------------------------------------------------------------------
# Polling with local dedupe
# --------------------------------------------------------------------------

def poll_once(client, state, state_path=STATE_FILE, offset=None, as_json=False,
              chat_filter=None, out=print):
    query = {}
    if offset is not None:
        query["offset"] = offset
    result = client.call("getUpdates", http_method="GET", query=query or None)
    if isinstance(result, dict) and result.get("dry_run"):
        print_dry(result)
        return 0
    updates = result if isinstance(result, list) else []
    seen = set(state.get("seen", []))
    fresh = []
    for update in sorted(
        [u for u in updates if isinstance(u, dict)],
        key=lambda u: u.get("update_id", 0),
    ):
        uid = update.get("update_id")
        if uid is None:
            out("[warning] update with no update_id skipped")
            continue
        if uid in seen:
            continue
        fresh.append(update)
    if as_json:
        out(json.dumps(fresh, indent=2, ensure_ascii=False))
    elif not fresh:
        out("no new updates")
    else:
        for update in fresh:
            if chat_filter:
                msg = update.get("message") or update.get("edited_message") or {}
                chat = msg.get("chat") or {}
                if (chat.get("type"), chat.get("id")) != chat_filter:
                    continue
            out(render_update(update))
    for update in fresh:
        seen.add(update["update_id"])
    state["seen"] = sorted(seen)[-1000:]
    if fresh:
        state["last_update_id"] = max(u["update_id"] for u in fresh)
    state["last_poll_at"] = int(time.time())
    save_state(state, state_path)
    return len(fresh)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def add_common(parser):
    parser.add_argument("--host", default=None,
                        help="rct2008 (default), sydney, or an https:// base URL")
    parser.add_argument("--json", action="store_true", help="raw JSON output")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--pace", type=float, default=3.0,
                        help="minimum seconds between sends (default 3)")
    parser.add_argument("--dry-run", action="store_true",
                        help="force dry-run even for reads")


def add_mutating(parser):
    parser.add_argument("--yes", action="store_true",
                        help="actually execute. Without it, mutating commands dry-run.")


def add_to(parser, required=True):
    parser.add_argument("--to", required=required,
                        help="user:ID, group:ID, channel:ID, or a saved alias")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="potato",
        description="Potato Bot Terminal. A bot console, not a login as you. "
                    "Mutating commands dry-run unless --yes is given.",
    )
    parser.add_argument("--version", action="version", version="potato " + VERSION)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("demo", help="sample data, no token, no network")
    add_common(p)

    p = sub.add_parser("setup", help="store the bot token (hidden prompt, mode 600)")
    add_common(p)
    p.add_argument("--force", action="store_true", help="overwrite an existing config")
    p.add_argument("--no-check", action="store_true", help="skip the getMe test")

    p = sub.add_parser("check", help="getMe: prove the token and host answer")
    add_common(p)

    p = sub.add_parser("config", help="show config path, host, aliases (token never shown)")
    add_common(p)

    p = sub.add_parser("groups", help="list groups, supergroups, channels the bot is in")
    add_common(p)

    p = sub.add_parser("chat", help="getChat for one address")
    add_common(p)
    add_to(p)

    p = sub.add_parser("members", help="member count for one address")
    add_common(p)
    add_to(p)

    p = sub.add_parser("admins", help="administrators for one address")
    add_common(p)
    add_to(p)

    p = sub.add_parser("poll", help="one getUpdates, deduped locally")
    add_common(p)
    add_to(p, required=False)
    p.add_argument("--offset", type=int, default=None,
                   help="experimental, docs do not document an offset parameter")

    p = sub.add_parser("watch", help="keep polling until Ctrl-C")
    add_common(p)
    add_to(p, required=False)
    p.add_argument("--interval", type=float, default=5.0)

    p = sub.add_parser("send", help="sendTextMessage (dry-run unless --yes)")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("text", nargs="*", help="message text")
    p.add_argument("--file", default=None, help="read text from a file, or - for stdin")
    p.add_argument("--markdown", action="store_true")
    p.add_argument("--reply-to", type=int, default=None)

    for kind in ("photo", "video", "audio", "document"):
        p = sub.add_parser(kind, help="send %s (dry-run unless --yes)" % kind)
        add_common(p)
        add_mutating(p)
        add_to(p)
        p.add_argument("path", nargs="?", default=None, help="local file to upload")
        p.add_argument("--file-id", default=None, help="resend an existing file_id")
        p.add_argument("--caption", default=None)
        p.add_argument("--reply-to", type=int, default=None)
        if kind == "audio":
            p.add_argument("--title", default=None)
            p.add_argument("--performer", default=None)
            p.add_argument("--duration", type=int, default=None)
        if kind == "video":
            p.add_argument("--duration", type=int, default=None)
            p.add_argument("--width", type=int, default=None)
            p.add_argument("--height", type=int, default=None)

    p = sub.add_parser("forward", help="forward a message (dry-run unless --yes)")
    add_common(p)
    add_mutating(p)
    p.add_argument("--from", dest="from_addr", required=True)
    add_to(p)
    p.add_argument("--message", type=int, required=True)

    p = sub.add_parser("edit", help="edit the bot's own text message")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("--message", type=int, required=True)
    p.add_argument("text", nargs="+")
    p.add_argument("--markdown", action="store_true")

    p = sub.add_parser("edit-caption", help="edit a caption")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("--message", type=int, required=True)
    p.add_argument("caption", nargs="+")

    p = sub.add_parser("delete", help="delete a message")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("--message", type=int, required=True)

    p = sub.add_parser("pin", help="pin a message")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("--message", type=int, required=True)
    p.add_argument("--quiet", action="store_true", help="disable pin notification")

    p = sub.add_parser("unpin", help="unpin the current pinned message")
    add_common(p)
    add_mutating(p)
    add_to(p)

    p = sub.add_parser("kick", help="kick a user, ban-like, cannot rejoin by link")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("--user", type=int, required=True)

    p = sub.add_parser("kick-soft", help="kick a user, can rejoin by link")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("--user", type=int, required=True)

    p = sub.add_parser("title", help="set chat title")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("title", nargs="+")

    p = sub.add_parser("description", help="set chat description")
    add_common(p)
    add_mutating(p)
    add_to(p)
    p.add_argument("description", nargs="*")

    p = sub.add_parser("leave", help="bot leaves the chat")
    add_common(p)
    add_mutating(p)
    add_to(p)

    p = sub.add_parser("webhook", help="set or delete webhook (poll stops while set)")
    add_common(p)
    add_mutating(p)
    p.add_argument("action", choices=["set", "delete", "status"])
    p.add_argument("url", nargs="?", default=None)

    p = sub.add_parser("alias", help="save short names for addresses")
    add_common(p)
    p.add_argument("action", choices=["add", "list", "remove"])
    p.add_argument("name", nargs="?", default=None)
    p.add_argument("address", nargs="?", default=None)

    p = sub.add_parser("raw", help="call any Bot API method by exact name")
    add_common(p)
    add_mutating(p)
    p.add_argument("method")
    p.add_argument("--data", default=None, help="JSON object of parameters")
    p.add_argument("--get", action="store_true", help="use GET instead of POST")

    p = sub.add_parser("console", help="interactive console, starts in DRY mode")
    add_common(p)

    return parser


def make_client(args, config, mutating_command=False):
    token, source = get_token(config)
    host = resolve_host(args.host or config.get("host"))
    dry = bool(getattr(args, "dry_run", False))
    if mutating_command and not getattr(args, "yes", False):
        dry = True
    client = Client(token=token, host=host, dry_run=dry,
                    timeout=args.timeout, pace_seconds=args.pace)
    return client, source


def finish(result, args, success_line=None):
    if isinstance(result, dict) and result.get("dry_run"):
        print_dry(result)
        return 0
    if success_line:
        print(success_line(result) if callable(success_line) else success_line)
    elif result is not None:
        print_result(result, getattr(args, "json", False))
    else:
        print("ok")
    return 0


def sent_line(result):
    if isinstance(result, dict):
        bits = []
        if result.get("message_id") is not None:
            bits.append("message_id=%s" % result["message_id"])
        if result.get("file_id"):
            bits.append("file_id=%s" % result["file_id"])
        return "sent " + " ".join(bits) if bits else "sent"
    return "sent"


def validate_media(kind, path, caption):
    limit, exts = MEDIA_LIMITS[kind]
    if caption and len(caption) > 200:
        raise PotatoError("caption is %d chars, docs limit is 200" % len(caption))
    if path is None:
        return
    p = Path(path)
    if not p.exists():
        raise PotatoError("file not found: %s" % path)
    if exts and p.suffix.lower() not in exts:
        raise PotatoError(
            "%s must be one of %s, got %s" % (kind, ", ".join(sorted(exts)), p.suffix)
        )
    size = p.stat().st_size
    if size > limit:
        raise PotatoError(
            "%s is %d bytes, docs limit is %d" % (kind, size, limit)
        )


def cmd_setup(args, config):
    if CONFIG_FILE.exists() and not args.force:
        raise PotatoError(
            "config already exists at %s. Re-run with --force to replace it."
            % CONFIG_FILE
        )
    print("Create the bot first, inside Potato:")
    print("  1. Search @BotFather")
    print("  2. Send /newbot")
    print("  3. Send a nick, then a username")
    print("  4. BotFather replies with the token")
    print("Paste the token here. It will not echo and will not be printed.")
    token = getpass.getpass("Bot token: ").strip()
    if not TOKEN_VALID.match(token):
        raise PotatoError("that does not look like a bot token (digits, colon, letters)")
    host = resolve_host(args.host or config.get("host"))
    data = dict(config)
    data["token"] = token
    data["host"] = host
    data.setdefault("aliases", {})
    save_config(data)
    print("Saved to %s (mode 600, outside this project)." % CONFIG_FILE)
    if not args.no_check and not args.dry_run:
        client = Client(token=token, host=host, timeout=args.timeout, pace_seconds=0)
        me = client.call("getMe", http_method="GET")
        print("getMe ok: %s (@%s, id %s) via %s"
              % (me.get("first_name"), me.get("username"), me.get("id"), host))
    return 0


def run_console(args, config):
    aliases = config.get("aliases", {})
    token, source = get_token(config)
    host = resolve_host(args.host or config.get("host"))
    live = False
    current = None  # (chat_type, chat_id, label)
    state = load_state()

    def client():
        return Client(token=token, host=host, dry_run=not live,
                      timeout=args.timeout, pace_seconds=args.pace)

    print("Potato Bot Terminal console. Starts in DRY mode, nothing sends.")
    print("Token source: %s. Host: %s" % (source, host))
    print("Commands: /help /chats /use group:ID /poll /live on /quit")
    print("Plain text sends to the current chat (dry until /live on).")

    while True:
        mode = "LIVE" if live else "DRY"
        where = current[2] if current else "no-chat"
        try:
            line = input("potato[%s %s]> " % (mode, where))
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        line = line.strip()
        if not line:
            continue
        try:
            if not line.startswith("/"):
                if not current:
                    print("No chat selected. Use /chats, then /use group:ID")
                    continue
                result = client().call("sendTextMessage", {
                    "chat_type": current[0], "chat_id": current[1], "text": line,
                })
                if isinstance(result, dict) and result.get("dry_run"):
                    print('DRY RUN sendTextMessage -> %s "%s" (type /live on to send for real)'
                          % (current[2], line))
                else:
                    print(sent_line(result))
                continue

            parts = shlex.split(line)
            cmd, rest = parts[0].lower(), parts[1:]
            if cmd in ("/quit", "/exit"):
                return 0
            elif cmd == "/help":
                print("/whoami /chats /use <address> /poll /watch")
                print("/send <text>  (or plain text)  /reply <msg_id> <text>")
                print("/photo <path> [caption]  /video /audio /document same shape")
                print("/edit <msg_id> <text>  /delete <msg_id>  /pin <msg_id>  /unpin")
                print("/kick <user_id>  /live on|off  /raw <Method> [json]  /quit")
            elif cmd == "/live":
                if rest and rest[0] == "on":
                    live = True
                    print("LIVE mode. Plain text now sends for real.")
                elif rest and rest[0] == "off":
                    live = False
                    print("DRY mode. Nothing sends.")
                else:
                    print("usage: /live on|off")
            elif cmd == "/whoami":
                me = Client(token=token, host=host, timeout=args.timeout,
                            pace_seconds=0).call("getMe", http_method="GET")
                print("%s (@%s, id %s) via %s, mode %s"
                      % (me.get("first_name"), me.get("username"), me.get("id"),
                         host, "LIVE" if live else "DRY"))
            elif cmd == "/chats":
                result = Client(token=token, host=host, timeout=args.timeout,
                                pace_seconds=0).call("getGroups", http_method="GET")
                for entry in render_groups(result):
                    print(entry)
            elif cmd == "/use":
                if not rest:
                    print("usage: /use group:ID")
                    continue
                if rest[0] == "none":
                    current = None
                    continue
                chat_type, chat_id = parse_address(rest[0], aliases)
                current = (chat_type, chat_id, format_address(chat_type, chat_id))
                print("current chat: %s" % current[2])
            elif cmd == "/poll":
                c = Client(token=token, host=host, timeout=args.timeout, pace_seconds=0)
                poll_once(c, state)
            elif cmd == "/watch":
                c = Client(token=token, host=host, timeout=args.timeout, pace_seconds=0)
                print("watching, Ctrl-C to stop")
                try:
                    while True:
                        poll_once(c, state)
                        time.sleep(5)
                except KeyboardInterrupt:
                    print()
            elif cmd in ("/send", "/reply"):
                if not current:
                    print("No chat selected. Use /use group:ID first.")
                    continue
                params = {"chat_type": current[0], "chat_id": current[1]}
                if cmd == "/reply":
                    if len(rest) < 2:
                        print("usage: /reply <msg_id> <text>")
                        continue
                    params["reply_to_message_id"] = int(rest[0])
                    params["text"] = " ".join(rest[1:])
                else:
                    params["text"] = " ".join(rest)
                if not params["text"].strip():
                    print("empty text, nothing sent")
                    continue
                result = client().call("sendTextMessage", params)
                if isinstance(result, dict) and result.get("dry_run"):
                    print('DRY RUN sendTextMessage -> %s "%s"' % (current[2], params["text"]))
                else:
                    print(sent_line(result))
            elif cmd in ("/photo", "/video", "/audio", "/document"):
                if not current or not rest:
                    print("usage: %s <path> [caption], after /use" % cmd)
                    continue
                kind = cmd[1:]
                caption = " ".join(rest[1:]) or None
                validate_media(kind, rest[0], caption)
                params = {"chat_type": current[0], "chat_id": current[1]}
                if caption:
                    params["caption"] = caption
                result = client().call(MEDIA_METHODS[kind], params,
                                       files={kind: rest[0]})
                if isinstance(result, dict) and result.get("dry_run"):
                    print_dry(result)
                else:
                    print(sent_line(result))
            elif cmd in ("/edit", "/delete", "/pin", "/unpin", "/kick"):
                if not current:
                    print("No chat selected. Use /use group:ID first.")
                    continue
                base = {"chat_type": current[0], "chat_id": current[1]}
                if cmd == "/edit":
                    if len(rest) < 2:
                        print("usage: /edit <msg_id> <text>")
                        continue
                    result = client().call("editMessageText", dict(
                        base, message_id=int(rest[0]), text=" ".join(rest[1:])))
                elif cmd == "/delete":
                    if not rest:
                        print("usage: /delete <msg_id>")
                        continue
                    if live and input("type yes to delete: ").strip() != "yes":
                        print("cancelled")
                        continue
                    result = client().call("deleteMessage", dict(
                        base, message_id=int(rest[0])))
                elif cmd == "/pin":
                    if not rest:
                        print("usage: /pin <msg_id>")
                        continue
                    result = client().call("pinChatMessage", dict(
                        base, message_id=int(rest[0])))
                elif cmd == "/unpin":
                    result = client().call("unpinChatMessage", base)
                else:  # /kick
                    if not rest:
                        print("usage: /kick <user_id>")
                        continue
                    if live and input("type yes to kick: ").strip() != "yes":
                        print("cancelled")
                        continue
                    result = client().call("kickChatMember", dict(
                        base, user_id=int(rest[0])))
                if isinstance(result, dict) and result.get("dry_run"):
                    print_dry(result)
                else:
                    print("ok")
            elif cmd == "/raw":
                if not rest:
                    print("usage: /raw <Method> [json]")
                    continue
                method = rest[0]
                params = json.loads(" ".join(rest[1:])) if len(rest) > 1 else {}
                http = "GET" if method in READ_METHODS else "POST"
                c = client()
                if method in READ_METHODS:
                    c.dry_run = False
                result = c.call(method, params, http_method=http)
                if isinstance(result, dict) and result.get("dry_run"):
                    print_dry(result)
                else:
                    print_result(result, True)
            else:
                print("unknown command %s, try /help" % cmd)
        except PotatoError as exc:
            print("error: %s" % redact(exc, token))
        except (ValueError, json.JSONDecodeError) as exc:
            print("error: %s" % redact(exc, token))


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    if args.command == "demo":
        return run_demo()

    try:
        config = load_config()
        aliases = config.get("aliases", {})

        if args.command == "setup":
            return cmd_setup(args, config)

        if args.command == "config":
            token, source = get_token(config)
            print("config file: %s" % CONFIG_FILE)
            print("token: %s (never shown)" % ("loaded from " + source if token else "not set"))
            print("host: %s" % resolve_host(args.host or config.get("host")))
            print("aliases: %s" % json.dumps(aliases))
            return 0

        if args.command == "alias":
            if args.action == "list":
                for name, addr in sorted(aliases.items()):
                    print("%-20s %s" % (name, addr))
                if not aliases:
                    print("no aliases saved")
                return 0
            if not args.name:
                raise PotatoError("alias name required")
            if args.action == "add":
                if not args.address:
                    raise PotatoError("usage: alias add NAME group:ID")
                parse_address(args.address)
                aliases[args.name] = args.address
                config["aliases"] = aliases
                save_config(config)
                print("alias %s -> %s" % (args.name, args.address))
                return 0
            aliases.pop(args.name, None)
            config["aliases"] = aliases
            save_config(config)
            print("alias %s removed" % args.name)
            return 0

        if args.command == "console":
            return run_console(args, config)

        mutating = args.command not in (
            "check", "groups", "chat", "members", "admins", "poll", "watch",
        )
        if args.command == "raw" and args.method in READ_METHODS:
            mutating = False
        client, source = make_client(args, config, mutating_command=mutating)

        def addr(value):
            return parse_address(value, aliases)

        if args.command == "check":
            me = client.call("getMe", http_method="GET")
            if isinstance(me, dict) and me.get("dry_run"):
                return finish(me, args)
            print("getMe ok: %s (@%s, id %s)" % (me.get("first_name"), me.get("username"), me.get("id")))
            print("host: %s, token source: %s" % (client.host, source))
            return 0

        if args.command == "groups":
            result = client.call("getGroups", http_method="GET")
            if args.json:
                return finish(result, args)
            for line in render_groups(result):
                print(line)
            return 0

        if args.command in ("chat", "members", "admins"):
            chat_type, chat_id = addr(args.to)
            method = {"chat": "getChat", "members": "getChatMembersCount",
                      "admins": "getChatAdministrators"}[args.command]
            result = client.call(method, {"chat_type": chat_type, "chat_id": chat_id})
            return finish(result, args)

        if args.command in ("poll", "watch"):
            state = load_state()
            if state.get("last_poll_at"):
                gap_hours = (time.time() - state["last_poll_at"]) / 3600
                if gap_hours > 20:
                    print("warning: last poll was %.0f hours ago. Updates older "
                          "than 24 hours are gone, there is no history backfill."
                          % gap_hours)
            chat_filter = addr(args.to) if getattr(args, "to", None) else None
            if args.command == "poll":
                poll_once(client, state, offset=getattr(args, "offset", None),
                          as_json=args.json, chat_filter=chat_filter)
                return 0
            print("watching every %ss, Ctrl-C to stop" % args.interval)
            try:
                while True:
                    poll_once(client, state, as_json=args.json, chat_filter=chat_filter)
                    time.sleep(max(5.0, args.interval))
            except KeyboardInterrupt:
                print()
                return 0

        if args.command == "send":
            chat_type, chat_id = addr(args.to)
            if args.file == "-":
                text = sys.stdin.read()
            elif args.file:
                text = Path(args.file).read_text(encoding="utf-8")
            else:
                text = " ".join(args.text)
            if not text.strip():
                raise PotatoError("empty text, nothing sent")
            params = {"chat_type": chat_type, "chat_id": chat_id, "text": text}
            if args.markdown:
                params["markdown"] = True
            if args.reply_to is not None:
                params["reply_to_message_id"] = args.reply_to
            return finish(client.call("sendTextMessage", params), args, sent_line)

        if args.command in MEDIA_METHODS:
            kind = args.command
            chat_type, chat_id = addr(args.to)
            validate_media(kind, args.path, args.caption)
            params = {"chat_type": chat_type, "chat_id": chat_id}
            if args.caption:
                params["caption"] = args.caption
            if args.reply_to is not None:
                params["reply_to_message_id"] = args.reply_to
            for extra in ("title", "performer", "duration", "width", "height"):
                value = getattr(args, extra, None)
                if value is not None:
                    params[extra] = value
            if args.file_id:
                params[kind] = args.file_id
                result = client.call(MEDIA_METHODS[kind], params)
            elif args.path:
                result = client.call(MEDIA_METHODS[kind], params, files={kind: args.path})
            else:
                raise PotatoError("give a file path or --file-id")
            return finish(result, args, sent_line)

        if args.command == "forward":
            from_type, from_id = addr(args.from_addr)
            chat_type, chat_id = addr(args.to)
            result = client.call("forwardMessage", {
                "chat_type": chat_type, "chat_id": chat_id,
                "from_chat_type": from_type, "from_chat_id": from_id,
                "message_id": args.message,
            })
            return finish(result, args, sent_line)

        if args.command == "edit":
            chat_type, chat_id = addr(args.to)
            params = {"chat_type": chat_type, "chat_id": chat_id,
                      "message_id": args.message, "text": " ".join(args.text)}
            if args.markdown:
                params["markdown"] = True
            return finish(client.call("editMessageText", params), args, "edited")

        if args.command == "edit-caption":
            chat_type, chat_id = addr(args.to)
            result = client.call("editMessageCaption", {
                "chat_type": chat_type, "chat_id": chat_id,
                "message_id": args.message, "caption": " ".join(args.caption),
            })
            return finish(result, args, "edited")

        if args.command == "delete":
            chat_type, chat_id = addr(args.to)
            result = client.call("deleteMessage", {
                "chat_type": chat_type, "chat_id": chat_id, "message_id": args.message,
            })
            return finish(result, args, "deleted")

        if args.command == "pin":
            chat_type, chat_id = addr(args.to)
            params = {"chat_type": chat_type, "chat_id": chat_id,
                      "message_id": args.message}
            if args.quiet:
                params["disable_notification"] = True
            return finish(client.call("pinChatMessage", params), args, "pinned")

        if args.command == "unpin":
            chat_type, chat_id = addr(args.to)
            result = client.call("unpinChatMessage",
                                 {"chat_type": chat_type, "chat_id": chat_id})
            return finish(result, args, "unpinned")

        if args.command in ("kick", "kick-soft"):
            chat_type, chat_id = addr(args.to)
            method = "kickChatMember" if args.command == "kick" else "kickNotBan"
            result = client.call(method, {
                "chat_type": chat_type, "chat_id": chat_id, "user_id": args.user,
            })
            return finish(result, args, "kicked")

        if args.command == "title":
            chat_type, chat_id = addr(args.to)
            title = " ".join(args.title)
            if not 1 <= len(title) <= 255:
                raise PotatoError("title must be 1 to 255 chars")
            result = client.call("setChatTitle", {
                "chat_type": chat_type, "chat_id": chat_id, "title": title,
            })
            return finish(result, args, "title set")

        if args.command == "description":
            chat_type, chat_id = addr(args.to)
            result = client.call("setChatDescription", {
                "chat_type": chat_type, "chat_id": chat_id,
                "description": " ".join(args.description),
            })
            return finish(result, args, "description set")

        if args.command == "leave":
            chat_type, chat_id = addr(args.to)
            result = client.call("leaveChat",
                                 {"chat_type": chat_type, "chat_id": chat_id})
            return finish(result, args, "left")

        if args.command == "webhook":
            if args.action == "status":
                print("unknown. The docs have no getWebhookInfo. "
                      "If poll returns nothing, a webhook may be set.")
                return 0
            if args.action == "set":
                if not args.url or not args.url.startswith("https://"):
                    raise PotatoError("webhook URL must start with https://")
                print("warning: poll and watch stop working while a webhook is set.")
                return finish(client.call("setWebhook", {"url": args.url}), args,
                              "webhook set")
            return finish(client.call("delWebhook", http_method="GET"), args,
                          "webhook deleted, polling works again")

        if args.command == "raw":
            params = {}
            if args.data:
                try:
                    params = json.loads(args.data)
                except ValueError:
                    raise PotatoError("--data must be a JSON object")
                if not isinstance(params, dict):
                    raise PotatoError("--data must be a JSON object")
            http = "GET" if args.get or args.method in READ_METHODS else "POST"
            result = client.call(args.method, params, http_method=http)
            return finish(result, args)

        parser.print_help()
        return 2
    except PotatoError as exc:
        token, _ = get_token(load_config()) if CONFIG_FILE.exists() else ("", "")
        print("error: %s" % redact(exc, token), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
