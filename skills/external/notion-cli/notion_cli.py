#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "requests==2.34.2",
#     "click==8.4.2",
#     "pycryptodome==3.23.0",
#     "pyyaml==6.0.3",
# ]
#
# [tool.uv]
# exclude-newer = "2026-10-27T00:00:00Z"
# ///
"""Token-efficient Notion CLI on the session-token (v3) API.

Authenticates like the Notion web client itself — with the user's `token_v2`
browser cookie — so it sees exactly what the user sees and needs no workspace
integration (mirrors the slack-user-cli model). Reads render pages/queries as
*compact* text so only the information an agent actually needs enters its
context; writes go through `submitTransaction` with schema-aware coercion.

Data model notes (differs from the public API):
- records live in tables (block, collection, discussion, comment, notion_user)
  fetched via syncRecordValues / loadPageChunk; values may be double-nested
  (`{"value": {"value": {...}}}`) and are normalized on access;
- rich text is segment-encoded: `[["text", [["b"]]], ["‣", [["u", uuid]]]]`;
- database rows are blocks whose `properties` are keyed by schema property id.

Output conventions:
- default: compact human/agent-readable text (stable, line-oriented)
- --json:  flattened JSON (properties reduced to plain values)
- --raw:   untouched API JSON (debugging only — token-expensive)
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import sqlite3
import sys
import time
import uuid as uuidlib
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

import click
import requests

log = logging.getLogger("notion-cli")

API_BASE = "https://www.notion.so/api/v3"
CONFIG_PATH = Path.home() / ".config" / "notion-cli" / "config.json"

VAULT_DOCUMENT = "notion-cli config.json"
# How to get a session back, phrased for a terminal and for Claude Desktop,
# where `connect` is a tool. The keychain prompt is named because denying it
# looks exactly like being signed out.
CONNECT_HELP = (
    "Sign in at https://www.notion.so in Google Chrome (or Arc, Brave, Edge, Dia), then run "
    "`notion connect` (the `connect` tool in Claude). If macOS asks to let `security` use "
    'the "Chrome Safe Storage" keychain item, type your Mac password and click Always Allow.'
)
AGENTS_DIR = Path.home() / "Downloads" / "Notion" / "agents"
LEGACY_TOKEN_PATH = Path.home() / ".config" / "notion-reader" / "config.json"
ID_NAMES_PATH = Path.home() / ".config" / "notion-cli" / "cache" / "id_names.json"
BODY_CACHE_PATH = Path.home() / ".config" / "notion-cli" / "cache" / "bodies.sqlite3"
# Backstop only: correctness rests on the last_edited_time check below, this
# just stops a body whose invalidation signal was somehow missed living forever.
BODY_CACHE_MAX_AGE_S = 30 * 86400
# A page's last_edited_time is bumped when a descendant block changes, but the
# bump can land up to ~20s BEFORE the descendant's own final timestamp — so a
# body rendered mid-edit could be stored under a page stamp that never moves
# again. Refuse to cache a page edited more recently than this.
BODY_CACHE_SETTLE_S = 120

# Client-side pacing for the endpoints Notion rate-limits hard. Measured on a
# live workspace by bursting loadPageChunk until it 429'd, at two different
# rates: 43 calls succeeded before the 429 at t=16.0s, and 59 before the 429 at
# t=66.6s. Those two points fit a token bucket of capacity ~38 refilling at
# ~0.32 calls/s (19/min), which also predicts the third probe (75 calls at
# 0.54/s, no 429 — the model puts its wall at call ~92).
#
# Sized just under the measured values so a run settles to a rate Notion
# tolerates instead of walking into a 60s Retry-After penalty. The bucket is
# per-process, so a one-off read never waits: only a run longer than the burst
# capacity ever pays, and then only what the quota costs anyway.
THROTTLED_PATHS = {"loadPageChunk"}
RATE_BUCKET_CAPACITY = 34.0
RATE_BUCKET_REFILL_PER_S = 0.31


# --------------------------------------------------------------------------
# config / http
# --------------------------------------------------------------------------


def load_config() -> dict:
    config = vault_config()
    if config:
        return config
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {}


def env_value(name: str) -> str | None:
    """$name, or None when empty or an unfilled `${user_config.…}` extension setting."""
    value = (os.environ.get(name) or "").strip()
    return None if not value or value.startswith("${") else value


def auth_broker(operation: str, config: dict | None = None) -> dict:
    """Use the shared vault broker without exposing credentials in arguments."""
    import shutil
    import subprocess

    helper = shutil.which("claudine-secret") or str(Path.home() / ".local/bin/claudine-secret")
    args = [helper, "auth", operation, "notion"]
    if operation == "status":
        args.append("--json")
    try:
        result = subprocess.run(
            args, input=json.dumps(config) if config is not None else None,
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode not in (0, 3) or not result.stdout.strip():
            return {}
        payload = json.loads(result.stdout)
        if operation == "load" and result.returncode != 0:
            return {}
        return payload if isinstance(payload, dict) else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


def vault_config() -> dict:
    """Prefer pending credentials and 1Password through the shared broker."""
    # A login made while the broker was absent must not revert to stale vault data.
    if CONFIG_PATH.with_suffix(".pending").exists() and CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return auth_broker("load")


def save_config(cfg: dict) -> None:
    """Keep a protected working copy and sync successful login credentials."""
    import os
    import tempfile

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    marker = CONFIG_PATH.with_suffix(".pending")
    marker.touch(mode=0o600)
    # Atomic replacement prevents truncated credentials after a crash.
    descriptor, temporary = tempfile.mkstemp(prefix=".auth-", dir=CONFIG_PATH.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(json.dumps(cfg, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, CONFIG_PATH)
    finally:
        Path(temporary).unlink(missing_ok=True)
    metadata = auth_broker("save", cfg)
    if metadata.get("source") == "vault" and not metadata.get("pending"):
        marker.unlink(missing_ok=True)
    else:
        logging.getLogger(__name__).warning("Login saved locally; 1Password synchronization is pending.")


# --------------------------------------------------------------------------
# id → name/title cache
#
# Notion ids are immutable and never reused, so — mirroring slack-user-cli's
# permanent id_names.json store — this is a no-TTL cache: once an id has been
# resolved to a name/title (by any command, as a side effect), it's reused
# forever with no further API call. Kept separate from CONFIG_PATH (which
# holds the auth token) since this file is safe to share/inspect/delete.
# --------------------------------------------------------------------------


def load_id_cache() -> dict[str, dict[str, str]]:
    if not ID_NAMES_PATH.is_file():
        return {"users": {}, "pages": {}}
    try:
        data = json.loads(ID_NAMES_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return {"users": {}, "pages": {}}
    data.setdefault("users", {})
    data.setdefault("pages", {})
    return data


def save_id_cache(data: dict[str, dict[str, str]]) -> None:
    ID_NAMES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = ID_NAMES_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(ID_NAMES_PATH)


def merge_id_cache(cache: dict[str, dict[str, str]], kind: str, mapping: dict[str, str]) -> bool:
    """Merge newly-learned id→name/title pairs into `cache` in place.
    Returns True if anything new was added (so callers only write to disk
    when there's actually something to persist)."""
    changed = False
    bucket = cache[kind]
    for rid, name in mapping.items():
        if name and bucket.get(rid) != name:
            bucket[rid] = name
            changed = True
    return changed


def cache_names(kind: str, mapping: dict[str, str]) -> None:
    """Load-merge-save in one call, for callers that just learned some
    id→name/title pairs as a side effect of an unrelated fetch."""
    if not mapping:
        return
    cache = load_id_cache()
    if merge_id_cache(cache, kind, mapping):
        save_id_cache(cache)


# --------------------------------------------------------------------------
# rendered-body cache
#
# `loadPageChunk` is the CLI's most rate-limited endpoint (Notion answers a
# burst with 429 + Retry-After ~60s), and it's the per-page cost that makes
# `query --with-body` over hundreds of rows unusable. Rendered bodies are
# therefore memoized in sqlite, keyed by the render parameters that change the
# output and validated against the page's `last_edited_time`.
#
# The validator is free: every caller already holds the page record (`page` and
# `pages` fetch it via syncRecordValues, `query` gets it in the query's own
# recordMap), so a hit costs zero extra requests. It is also sound rather than
# a TTL guess — Notion bumps a page's last_edited_time when any descendant
# block changes, so an edit anywhere in the body moves the key.
#
# sqlite rather than a JSON blob because bodies are large and written one row
# at a time: rewriting a whole JSON file per page would be quadratic over a
# 400-row query.
# --------------------------------------------------------------------------

_body_db: sqlite3.Connection | None = None


def body_cache_db() -> sqlite3.Connection | None:
    """Lazily-opened cache connection, or None when the cache is unavailable.

    A broken or unwritable cache must never fail a read, so every failure
    degrades to "no cache" instead of raising.
    """
    global _body_db
    if os.environ.get("NOTION_CLI_NO_CACHE"):
        return None
    if _body_db is not None:
        return _body_db
    try:
        BODY_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(BODY_CACHE_PATH, timeout=5)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS bodies (
                   page_id          TEXT NOT NULL,
                   depth            INTEGER NOT NULL,
                   writeable        INTEGER NOT NULL,
                   last_edited_time INTEGER NOT NULL,
                   cached_at        INTEGER NOT NULL,
                   body             TEXT NOT NULL,
                   PRIMARY KEY (page_id, depth, writeable))"""
        )
        conn.commit()
    except (sqlite3.Error, OSError) as exc:
        log.debug("body cache unavailable: %s", exc)
        return None
    _body_db = conn
    return conn


def cached_body(page_id: str, depth: int, writeable: bool, last_edited_time: int | None) -> str | None:
    """A previously rendered body, iff it was rendered from this exact revision."""
    conn = body_cache_db()
    if conn is None or not last_edited_time:
        return None
    try:
        row = conn.execute(
            "SELECT body, cached_at FROM bodies WHERE page_id=? AND depth=? AND writeable=? AND last_edited_time=?",
            (page_id, depth, int(writeable), int(last_edited_time)),
        ).fetchone()
    except sqlite3.Error as exc:
        log.debug("body cache read failed: %s", exc)
        return None
    if row is None or time.time() - row[1] > BODY_CACHE_MAX_AGE_S:
        return None
    return row[0]


def store_body(page_id: str, depth: int, writeable: bool, last_edited_time: int | None, body: str) -> None:
    conn = body_cache_db()
    if conn is None or not last_edited_time:
        return
    # An actively-edited page has no stable revision to key on — see
    # BODY_CACHE_SETTLE_S.
    if time.time() - last_edited_time / 1000 < BODY_CACHE_SETTLE_S:
        return
    try:
        conn.execute(
            "INSERT OR REPLACE INTO bodies VALUES (?,?,?,?,?,?)",
            (page_id, depth, int(writeable), int(last_edited_time), int(time.time()), body),
        )
        conn.commit()
    except sqlite3.Error as exc:
        log.debug("body cache write failed: %s", exc)


def invalidate_block_ancestry(api: "Api", block_id: str, record: dict | None = None) -> None:
    """Invalidate the cached bodies of every page containing `block_id`.

    A write aimed at a nested block leaves the containing page's cached body
    keyed on a revision Notion will bump only server-side, and that bump can
    lag the write by seconds — long enough for an immediate re-read to serve
    the pre-write text. Walking `parent_id` up to the page closes that window.
    Cheap: the hops go through syncRecordValues, not the rate-limited
    loadPageChunk, and only ever on a write.
    """
    if body_cache_db() is None:
        return
    chain, cur, rec = [block_id], block_id, record
    for _ in range(16):  # depth guard; real pages nest far shallower
        if rec is None:
            rec = api.records("block", [cur]).get(cur)
        if not rec or rec.get("parent_table") != "block":
            break
        cur, rec = rec["parent_id"], None
        chain.append(cur)
    invalidate_bodies(chain)


def invalidate_bodies(page_ids: list[str]) -> None:
    """Drop cached bodies for these ids, whatever revision they were stored at."""
    conn = body_cache_db()
    if conn is None or not page_ids:
        return
    try:
        conn.executemany("DELETE FROM bodies WHERE page_id=?", [(p,) for p in page_ids])
        conn.commit()
    except sqlite3.Error as exc:
        log.debug("body cache invalidation failed: %s", exc)


def unique_names(id_to_name: dict[str, str]) -> dict[str, str]:
    """Lowercased display name → id, only when that name is unique."""
    counts: dict[str, int] = {}
    for name in id_to_name.values():
        key = (name or "").strip().lower()
        if key:
            counts[key] = counts.get(key, 0) + 1
    out: dict[str, str] = {}
    for rid, name in id_to_name.items():
        key = (name or "").strip().lower()
        if key and counts.get(key) == 1:
            out[key] = rid
    return out


def rewrite_named_mentions(text: str, users: dict[str, str]) -> str:
    """Turn `@Ada` / `@Ada Lovelace` into `@user(uuid)` when the name is unique.

    Longest name wins. Leaves emails and explicit `@user(` / `@page(` alone.
    `users` is lowercase display name → uuid.
    """
    if not text or not users:
        return text
    names = sorted(users, key=len, reverse=True)
    pat = re.compile(
        r"(?<![\w.])@(?!(?:user|page)\()(" + "|".join(re.escape(n) for n in names) + r")\b",
        re.IGNORECASE,
    )

    def repl(m: re.Match) -> str:
        uid = users.get(m.group(1).lower())
        return f"@user({uid})" if uid else m.group(0)

    return pat.sub(repl, text)


HARD_DELETE_KEYS = frozenset({"permanentlyDelete", "permanently_deleted_time"})
HARD_DELETE_PATHS = frozenset({"deleteblocks"})


def _contains_hard_delete(obj: object) -> bool:
    if isinstance(obj, dict):
        if HARD_DELETE_KEYS.intersection(obj):
            return True
        return any(_contains_hard_delete(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_contains_hard_delete(v) for v in obj)
    return False


def refuse_hard_delete(path: str, body: dict | None = None) -> None:
    """Regular delete only: trash (`alive=false`). Never permanently delete."""
    leaf = path.strip("/").split("/")[-1].lower()
    if leaf in HARD_DELETE_PATHS or (body is not None and _contains_hard_delete(body)):
        raise click.ClickException(
            "hard delete is forbidden — use `delete` / `delete-block` (trash, recoverable)"
        )


class TokenBucket:
    """Paces calls to a rate-limited endpoint. Full at construction, so short
    runs are unaffected and only a long one is slowed to the sustainable rate."""

    def __init__(self, capacity: float, refill_per_s: float):
        self.capacity = capacity
        self.refill_per_s = refill_per_s
        self.tokens = capacity
        self.updated = time.monotonic()

    def take(self) -> float:
        """Consume one token, sleeping if none is available. Returns the wait."""
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.refill_per_s)
        self.updated = now
        if self.tokens >= 1:
            self.tokens -= 1
            return 0.0
        wait = (1 - self.tokens) / self.refill_per_s
        time.sleep(wait)
        self.updated = time.monotonic()
        self.tokens = 0.0
        return wait

    def drain(self) -> None:
        """Give up the burst allowance — called after a 429, since the server
        has just told us its own bucket is empty."""
        self.tokens = 0.0
        self.updated = time.monotonic()


class Api:
    """v3 transport: token_v2 cookie + active-user header, retry on 429/5xx.

    The active-user header is REQUIRED when the session knows several Notion
    accounts — without it the API returns empty, permission-filtered results
    (HTTP 200 with no records), which reads like missing content but isn't.
    """

    def __init__(self, cfg: dict, refresh: Any = None):
        token = env_value("NOTION_TOKEN_V2") or cfg.get("token_v2")
        if not token:
            raise click.ClickException("Not connected to Notion. " + CONNECT_HELP)
        self.space_id = cfg.get("space_id")
        self.space_name = cfg.get("space_name")
        self.user_id = cfg.get("user_id")
        # Called once on a 401: returns a fresh token_v2 or None.
        self.refresh = refresh
        self.s = requests.Session()
        self.s.headers.update({"Cookie": f"token_v2={token}", "Content-Type": "application/json"})
        if self.user_id:
            self.s.headers["x-notion-active-user-header"] = self.user_id
        self.bucket = TokenBucket(RATE_BUCKET_CAPACITY, RATE_BUCKET_REFILL_PER_S)

    def post(self, path: str, body: dict, *, retries: int = 5) -> dict:
        refuse_hard_delete(path, body)
        delay = 8
        for attempt in range(retries):
            if path in THROTTLED_PATHS:
                paced = self.bucket.take()
                if paced:
                    log.debug("pacing %s by %.1fs", path, paced)
            resp = self.s.post(f"{API_BASE}/{path}", json=body, timeout=60)
            if resp.status_code == 429 or resp.status_code >= 500:
                raw = resp.headers.get("Retry-After")
                try:
                    hinted = float(raw) if raw is not None else 0.0
                except ValueError:
                    hinted = 0.0
                # Trust a positive Retry-After — Notion's is accurate (measured
                # 53s and 60s against a real penalty) and over-sleeping a short
                # hint wastes a minute. Only a missing or 0 hint (0 is a lie)
                # falls back to the escalating 8/16/32/60 floor.
                wait = hinted if hinted > 0 else delay
                log.warning("%s -> %s, retrying in %.1fs", path, resp.status_code, wait)
                # The server's own bucket is empty, so give up ours too and
                # resume at the sustainable rate rather than bursting into
                # another penalty.
                self.bucket.drain()
                time.sleep(wait)
                delay = min(delay * 2, 60)
                continue
            if resp.status_code == 401:
                fresh = self.refresh() if self.refresh else None
                self.refresh = None
                if fresh:
                    self.s.headers["Cookie"] = f"token_v2={fresh}"
                    continue
                raise click.ClickException("Notion session expired. " + CONNECT_HELP)
            if not resp.ok:
                raise click.ClickException(http_error_message(resp.status_code, path, resp.text))
            return resp.json()
        raise click.ClickException(f"still failing after {retries} retries: {path}")

    # ---- records ----------------------------------------------------------

    def records(self, table: str, ids: list[str]) -> dict[str, dict]:
        """Fetch records by id; returns {id: normalized_value}."""
        out: dict[str, dict] = {}
        for i in range(0, len(ids), 50):
            chunk = ids[i : i + 50]
            d = self.post(
                "syncRecordValues",
                {"requests": [{"pointer": {"table": table, "id": rid, "spaceId": self.space_id}, "version": -1} for rid in chunk]},
            )
            for rid, wrap in d.get("recordMap", {}).get(table, {}).items():
                v = unwrap(wrap)
                if v:
                    out[rid] = v
        return out

    def load_page(self, page_id: str) -> dict[str, dict[str, dict]]:
        """loadPageChunk until exhausted; returns merged {table: {id: value}}."""
        tables: dict[str, dict[str, dict]] = {}
        cursor: dict = {"stack": []}
        chunk = 0
        while True:
            d = self.post(
                "loadPageChunk",
                {"pageId": page_id, "limit": 100, "cursor": cursor, "chunkNumber": chunk, "verticalColumns": False},
            )
            for table, recs in d.get("recordMap", {}).items():
                if not isinstance(recs, dict):  # e.g. __version__ is an int
                    continue
                dst = tables.setdefault(table, {})
                for rid, wrap in recs.items():
                    v = unwrap(wrap)
                    if v:
                        dst[rid] = v
            cursor = d.get("cursor") or {"stack": []}
            chunk += 1
            if not cursor.get("stack"):
                return tables

    def block(self, bid: str) -> dict:
        recs = self.records("block", [bid])
        if bid not in recs:
            raise click.ClickException(f"block {bid} not found or not accessible")
        return recs[bid]

    # ---- integrations -----------------------------------------------------

    def integration_bot_ids(self, name: str) -> list[str]:
        """The user's bots for one integration ("Slack", "Linear") in this space.
        `unfurlUrl` rejects a request that also names other integrations' bots."""
        if not hasattr(self, "_integration_bots"):
            d = self.post("getUserSpaceExternalBots", {"spaceId": self.space_id})
            self._integration_bots: dict[str, list[str]] = {}
            for w in d.get("recordMap", {}).get("bot", {}).values():
                b = unwrap(w)
                if b.get("name"):
                    self._integration_bots.setdefault(b["name"], []).append(b["id"])
        return self._integration_bots.get(name, [])

    def unfurl(self, url: str, integration: str) -> dict | None:
        """Notion's own unfurl of `url` through the user's `integration`:
        `{"root": {...}, "relations": [...]}`, or None when it cannot."""
        try:
            bots = self.integration_bot_ids(integration)
            if not bots:
                log.warning("no %s integration connected; %s stays a link chip", integration, url)
                return None
            d = self.post("unfurlUrl", {"url": url, "botIds": bots, "spaceId": self.space_id})
        except click.ClickException as exc:
            log.warning("unfurl failed for %s: %s", url, exc)
            return None
        root = d.get("root") or {}
        return d if root.get("external_object_id") and root.get("attributes") else None

    # ---- writes -----------------------------------------------------------

    def transact(self, ops: list[dict]) -> None:
        # the classic submitTransaction endpoint is gone; the current client
        # writes through saveTransactionsFanout (same transaction shape)
        invalidate_bodies([o["pointer"]["id"] for o in ops if o.get("pointer", {}).get("id")])
        self.post(
            "saveTransactionsFanout",
            {
                "requestId": str(uuidlib.uuid4()),
                "transactions": [
                    {"id": str(uuidlib.uuid4()), "spaceId": self.space_id, "debug": {"userAction": "notion-cli"}, "operations": ops}
                ],
            },
        )


def http_error_message(status: int, path: str, text: str) -> str:
    """One-line error for a failed API call, leading with Notion's `debugMessage`.

    The raw body opens with a large rollbackRecordMap, so the only field that
    names the cause sits past any fixed-length prefix."""
    try:
        debug = json.loads(text).get("debugMessage")
    except (ValueError, AttributeError):
        debug = None
    if debug:
        return f"{status} on {path}: {debug}"
    return f"{status} on {path}: {text[:300]}"


def unwrap(wrap: Any) -> dict:
    """Normalize a recordMap entry — `{"value": {...}}` or the double-nested
    `{"value": {"value": {...}, "role": …}}` — down to the record dict."""
    v = wrap.get("value", {}) if isinstance(wrap, dict) else {}
    if isinstance(v, dict) and isinstance(v.get("value"), dict) and "id" in v["value"]:
        v = v["value"]
    return v if isinstance(v, dict) and "id" in v else {}


def op(table: str, rid: str, path: list, command: str, args: Any, space_id: str) -> dict:
    return {"pointer": {"table": table, "id": rid, "spaceId": space_id}, "path": path, "command": command, "args": args}


def prop_op(rid: str, values: dict, space_id: str) -> dict:
    """Merge row property values through `updateBlockPropertyValue`.

    Notion rejects a raw `set` on `properties.<id>` of a CRDT row ("must use
    high-level property operations"); this is the op its own client sends."""
    return op("block", rid, ["properties"], "updateBlockPropertyValue", {"primitiveOp": {"command": "update", "args": values}}, space_id)


def segments_op(block: dict, key: str, segs: list, space_id: str) -> dict:
    """Write one text property of a block.

    Table rows are CRDT records that reject a raw `set` on `properties.<id>`,
    so their cells go through `prop_op`; other blocks take a plain `set`."""
    if block.get("type") == "table_row":
        return prop_op(block["id"], {key: segs}, space_id)
    return op("block", block["id"], ["properties", key], "set", segs, space_id)


def now_ms() -> int:
    return int(time.time() * 1000)


# --------------------------------------------------------------------------
# id / url helpers
# --------------------------------------------------------------------------

_HEX32 = re.compile(r"([0-9a-f]{32})")


def parse_id(ref: str) -> str:
    ref = ref.strip()
    if ref.startswith("collection://"):
        ref = ref[len("collection://"):]
    compact = ref.replace("-", "").lower()
    if re.fullmatch(r"[0-9a-f]{32}", compact):
        return dash(compact)
    path = ref.split("?")[0].replace("-", "").lower()
    # page slugs ending in hex-only letters ("…-Update-<id>") merge with the
    # id into one long hex run — the id is always the LAST 32 chars of the
    # last long-enough run, so slice from the end rather than regex-window
    runs = [r for r in re.findall(r"[0-9a-f]+", path) if len(r) >= 32]
    if not runs:
        raise click.ClickException(f"could not extract a Notion id from {ref!r}")
    return dash(runs[-1][-32:])


def dash(h: str) -> str:
    h = h.replace("-", "")
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def page_url(pid: str) -> str:
    return f"https://www.notion.so/{pid.replace('-', '')}"


# --------------------------------------------------------------------------
# segments (v3 rich text) -> compact inline markdown
# --------------------------------------------------------------------------


def seg_to_md(segments: list | None, names: dict[str, str] | None = None, *, writeable: bool = False) -> str:
    """Render v3 segments. `names` optionally maps user/page ids to labels.

    `writeable=True` emits `@user(uuid)` / `@page(uuid)` so the body can be
    written back without guessing display names.
    """
    if not segments:
        return ""
    names = names or {}
    out = []
    for seg in segments:
        text = seg[0] if seg else ""
        marks = seg[1] if len(seg) > 1 else []
        if text == "‣":  # inline mention pill
            rendered = ""
            for m in marks:
                kind = m[0]
                if kind == "u":
                    rendered = f"@user({m[1]})" if writeable else f"@{names.get(m[1], m[1])}"
                elif kind == "p":
                    rendered = f"@page({m[1]})" if writeable else f"[{names.get(m[1], 'page')}]({page_url(m[1])})"
                elif kind == "d":
                    d = m[1]
                    rendered = d.get("start_date", "") + (f"..{d['end_date']}" if d.get("end_date") else "")
                elif kind == "lm":  # link mention chip
                    v = m[1] if len(m) > 1 and isinstance(m[1], dict) else {}
                    href, title = v.get("href", ""), (v.get("title") or "").strip()
                    if not href:
                        continue
                    if writeable:
                        rendered = f"@[{title}]({href})" if title else f"@[]({href})"
                    else:
                        rendered = f"[{title}]({href})" if title else f"<{href}>"
                elif kind == "eoi" and len(m) > 1 and names.get("uri:" + str(m[1])):
                    # native integration mention; writes back through `@[label](url)`,
                    # which re-unfurls a Slack link into the same native pill
                    href = names["uri:" + m[1]]
                    title = names.get(m[1], "").replace("[", "(").replace("]", ")")
                    title = title if len(title) <= 80 else title[:79] + "…"
                    rendered = f"@[{title}]({href})" if writeable else (f"[{title}]({href})" if title else f"<{href}>")
                elif len(m) > 1:  # unknown pill kinds: salvage a url/text
                    v = m[1]
                    if isinstance(v, str):
                        rendered = f"<{v}>" if v.startswith("http") else v
                    elif isinstance(v, dict):
                        href = v.get("href") or v.get("url")
                        rendered = f"<{href}>" if href else rendered
            out.append(rendered)
            continue
        if text == "⁍":  # inline equation
            expr = next((m[1] for m in marks if m[0] == "e"), "")
            out.append(f"${expr}$")
            continue
        href = None
        for m in marks:
            k = m[0]
            if k == "b":
                text = f"**{text}**"
            elif k == "i":
                text = f"*{text}*"
            elif k == "s":
                text = f"~~{text}~~"
            elif k == "c":
                text = f"`{text}`"
            elif k == "a":
                href = m[1]
        if href:
            text = f"[{text}]({href})"
        out.append(text)
    return "".join(out)


def seg_plain(segments: list | None) -> str:
    if not segments:
        return ""
    return "".join(s[0] for s in segments if s and s[0] not in ("‣", "⁍"))


# --------------------------------------------------------------------------
# link mentions
# --------------------------------------------------------------------------

# A `lm` mention is Notion's inline link chip: icon + grey provider + label,
# self-contained (no integration, no external_object_instance record), which is
# why it can be authored here at all. Notion stores the payload verbatim and
# never enriches it, so every field the chip shows has to be supplied.
#
# `icon_url` is rendered as a plain <img>: a URL that answers with HTML instead
# of an image (an SPA's catch-all `/favicon.ico`, e.g. app.morpho.org) draws a
# broken-image glyph. Hence a table of icons verified to serve a real image
# rather than a generic `https://<host>/favicon.ico` guess — an unknown host
# gets no icon and falls back to Notion's own chain glyph, which looks clean.
_LINK_PROVIDERS: tuple[tuple[str, str, str, str], ...] = (
    # (host suffix, path fragment, provider label, icon url)
    ("linear.app", "", "Linear", "https://linear.app/favicon.ico"),
    ("docs.google.com", "/document/", "Google Docs",
     "https://ssl.gstatic.com/docs/doclist/images/mediatype/icon_1_document_x16.png"),
    ("docs.google.com", "/spreadsheets/", "Google Sheets",
     "https://ssl.gstatic.com/docs/doclist/images/mediatype/icon_1_spreadsheet_x16.png"),
    ("docs.google.com", "/presentation/", "Google Slides",
     "https://ssl.gstatic.com/docs/doclist/images/mediatype/icon_1_presentation_x16.png"),
    ("docs.google.com", "", "Google Docs", "https://drive.google.com/favicon.ico"),
    ("drive.google.com", "", "Google Drive", "https://drive.google.com/favicon.ico"),
    ("slack.com", "", "Slack", "https://a.slack-edge.com/80588/img/icons/favicon-32.png"),
    ("github.com", "", "GitHub", "https://github.githubassets.com/favicons/favicon.png"),
    ("notion.so", "", "Notion", "https://www.notion.so/front-static/favicon.ico"),
    ("notion.com", "", "Notion", "https://www.notion.so/front-static/favicon.ico"),
    ("figma.com", "", "Figma", "https://static.figma.com/app/icon/1/favicon.png"),
    ("dune.com", "", "Dune", "https://dune.com/assets/apple-touch-icon.png"),
    ("etherscan.io", "", "Etherscan", "https://etherscan.io/favicon.ico"),
    ("defillama.com", "", "DefiLlama", "https://defillama.com/favicon.ico"),
)


def link_provider(url: str) -> tuple[str, str]:
    """(provider label, icon url) for a URL. Unknown host → label from its
    registrable domain and no icon."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "", ""
    host, path = parts.netloc.lower().split(":")[0], parts.path
    for suffix, fragment, provider, icon in _LINK_PROVIDERS:
        if (host == suffix or host.endswith("." + suffix)) and fragment in path:
            return provider, icon
    labels = [p for p in host.split(".") if p not in ("www", "app")]
    return (labels[-2].capitalize() if len(labels) >= 2 else host), ""


def link_mention_segment(url: str, label: str | None = None, provider: str | None = None) -> list:
    """Build a `lm` segment. An empty label renders as a bare chip, so fall back
    to the URL's own last path element to keep the chip readable."""
    auto_provider, icon = link_provider(url)
    title = (label or "").strip() or urlsplit(url).path.rstrip("/").split("/")[-1] or url
    payload = {"href": url, "title": title, "link_provider": (provider or auto_provider) or None}
    if icon:
        payload["icon_url"] = icon
    return ["‣", [["lm", {k: v for k, v in payload.items() if v}]]]


# --------------------------------------------------------------------------
# native integration mentions (Slack, Linear, GitHub)
# --------------------------------------------------------------------------

# A Slack, Linear or GitHub link pasted "as mention" in Notion is not an `lm` chip but
# an `eoi` pill pointing at an `external_object_instance` block that holds the
# unfurled object (a Slack message's author/text/channel, a Linear issue's
# key/title/status, a GitHub file/PR/issue/repo), with one child instance per
# related user, channel or repo. The
# web client builds it from `unfurlUrl`'s response; the same is done here so a
# link written through the CLI renders like a pasted one.
_NATIVE_MENTION_URLS: tuple[tuple[re.Pattern, str], ...] = (
    # (url pattern, integration bot name)
    (re.compile(r"^https?://[a-z0-9-]+\.slack\.com/archives/[A-Za-z0-9]+(?:/p\d+)?(?:[/?#]|$)", re.I), "Slack"),
    (re.compile(r"^https?://linear\.app/[A-Za-z0-9_-]+/(?:issue|project|document)/[^\s]+", re.I), "Linear"),
    (re.compile(r"^https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:[/?#]\S*)?$", re.I), "GitHub"),
)


def native_mention_integration(url: str) -> str | None:
    """The integration that renders `url` as a native mention, if any."""
    return next((name for pattern, name in _NATIVE_MENTION_URLS if pattern.match(url or "")), None)


def eoi_records(unfurl: dict, url: str, parent_id: str, space_id: str) -> tuple[str, list[dict]]:
    """Create-ops for an unfurled object under the block that mentions it.
    Returns (instance id, ops)."""
    root, now = unfurl["root"], now_ms()

    def record(rid: str, pid: str, fmt: dict) -> dict:
        return {"id": rid, "type": "external_object_instance", "format": fmt, "parent_id": pid, "parent_table": "block",
                "alive": True, "space_id": space_id, "version": 1, "created_time": now, "last_edited_time": now}

    rels = [r for r in unfurl.get("relations") or [] if r.get("uri") and not r.get("external_schema")]
    child_ids = {r["uri"]: str(uuidlib.uuid4()) for r in rels}
    eid = str(uuidlib.uuid4())
    ops = [op("block", eid, [], "set", record(eid, parent_id, {
        "uri": root["uri"], "original_url": url, "domain": urlsplit(url).netloc, "bot_id": root.get("bot_id"),
        "stale": False, "attributes": root["attributes"], "external_object_id": root["external_object_id"],
        "related_external_object_uris_to_instance_ids": child_ids,
    }), space_id)]
    for r in rels:
        cid = child_ids[r["uri"]]
        ops.append(op("block", cid, [], "set", record(cid, eid, {
            "uri": r["uri"], "bot_id": r.get("bot_id"), "stale": False,
            "attributes": r.get("attributes") or [], "external_object_id": r.get("external_object_id"),
        }), space_id))
    return eid, ops


def native_mentions(api: "Api", segments: list | None, parent_id: str) -> tuple[list | None, list[dict]]:
    """Upgrade `lm` chips pointing at Slack/Linear/GitHub objects to native mentions
    owned by `parent_id`. A link Notion cannot unfurl keeps its chip."""
    if not segments:
        return segments, []
    out, ops = [], []
    for seg in segments:
        marks = seg[1] if len(seg) > 1 else []
        lm = next((m[1] for m in marks if m and m[0] == "lm" and len(m) > 1 and isinstance(m[1], dict)), None)
        href = (lm or {}).get("href", "")
        integration = native_mention_integration(href) if seg and seg[0] == "‣" else None
        unfurl = api.unfurl(href, integration) if integration else None
        if not unfurl:
            out.append(seg)
            continue
        eid, eops = eoi_records(unfurl, href, parent_id, api.space_id)
        out.append(["‣", [["eoi", eid]]])
        ops += eops
    return out, ops


# --------------------------------------------------------------------------
# inline markdown -> segments
# --------------------------------------------------------------------------

_INLINE = re.compile(
    r"(@user\((?P<user>[0-9a-f-]{32,36})\))"
    r"|(@page\((?P<page>[^)]+)\))"
    r"|(@\[(?P<lm_label>[^\]]*)\]\((?P<lm_url>[^)\s]+)(?:\s+\"(?P<lm_provider>[^\"]*)\")?\))"
    r"|(\*\*(?P<bold>.+?)\*\*)"
    r"|(`(?P<code>[^`]+)`)"
    r"|(\[(?P<label>[^\]]+)\]\((?P<url>[^)]+)\))"
)


def md_to_segments(text: str, users: dict[str, str] | None = None) -> list:
    if users is None:
        users = unique_names(load_id_cache().get("users", {}))
    if users:
        text = rewrite_named_mentions(text, users)
    segs: list = []
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            segs.append([text[pos:m.start()]])
        if m.group("user"):
            segs.append(["‣", [["u", dash(m.group("user"))]]])
        elif m.group("page"):
            segs.append(["‣", [["p", parse_id(m.group("page"))]]])
        elif m.group("bold") is not None:
            segs.append([m.group("bold"), [["b"]]])
        elif m.group("code") is not None:
            segs.append([m.group("code"), [["c"]]])
        elif m.group("lm_url"):
            segs.append(link_mention_segment(m.group("lm_url"), m.group("lm_label"), m.group("lm_provider")))
        else:
            integration = native_mention_integration(m.group("url"))
            if integration:
                # a plain hyperlink loses the native pill (Slack message, Linear issue, GitHub file)
                raise click.ClickException(
                    f"{integration} link written as a plain hyperlink: {m.group(0)}\n"
                    f"Write it as @[{m.group('label')}]({m.group('url')}) so it becomes a native {integration} mention "
                    "(render pages with `page --write` before writing them back)."
                )
            segs.append([m.group("label"), [["a", m.group("url")]]])
        pos = m.end()
    if pos < len(text):
        segs.append([text[pos:]])
    return segs


def replace_in_segments(segs: list, old: str, new: str) -> list:
    """Replace `old` inside text segments, parsing `new` as inline markdown.

    The matched segment is split around `old` and the parsed replacement is
    spliced in, so `@page(id)` / `@user(id)` / `[l](url)` become real mentions
    and links instead of literal text. The segment's own formatting (bold,
    italic, ...) is inherited by every spliced segment.
    """
    out: list = []
    for seg in segs:
        if not seg or seg[0] in ("‣", "⁍") or old not in seg[0]:
            out.append(seg)
            continue
        fmt = seg[1] if len(seg) > 1 else []
        parts = seg[0].split(old)
        for i, part in enumerate(parts):
            if part:
                out.append([part, fmt] if fmt else [part])
            if i < len(parts) - 1:
                for ns in md_to_segments(new):
                    ns_fmt = ns[1] if len(ns) > 1 else []
                    merged = ns_fmt + [f for f in fmt if f not in ns_fmt]
                    out.append([ns[0], merged] if merged else [ns[0]])
    # Coalesce adjacent plain-text runs sharing a format so a text-only
    # replacement leaves the segment list as Notion itself would store it.
    merged_out: list = []
    for seg in out:
        prev = merged_out[-1] if merged_out else None
        if prev and prev[0] not in ("‣", "⁍") and seg[0] not in ("‣", "⁍") and prev[1:] == seg[1:]:
            prev[0] += seg[0]
        else:
            merged_out.append(list(seg))
    return merged_out


# --------------------------------------------------------------------------
# blocks -> compact markdown
# --------------------------------------------------------------------------

_HEADINGS = {"header": "#", "sub_header": "##", "sub_sub_header": "###"}
_COLOR_TO_MD = re.compile(r"_background$")


def render_page_body(
    api: Api,
    page_id: str,
    max_depth: int,
    *,
    writeable: bool = False,
    last_edited_time: int | None = None,
    use_cache: bool = True,
) -> str:
    """Render a page's body as compact markdown.

    Passing the page's `last_edited_time` (callers hold it already) enables the
    rendered-body cache, turning a repeat read into zero API calls.
    """
    if use_cache:
        hit = cached_body(page_id, max_depth, writeable, last_edited_time)
        if hit is not None:
            log.debug("body cache hit %s", page_id)
            return hit
    tables = api.load_page(page_id)
    blocks = tables.get("block", {})
    names = _name_map(tables)
    cache_names("users", {uid: u.get("name") or "" for uid, u in tables.get("notion_user", {}).items()})
    # Only cache blocks that are actual pages — _name_map itself covers every
    # block (mentions can target any block id), but a paragraph/heading/bullet
    # block's title text is not a page title and would pollute the cache.
    cache_names("pages", {
        bid: seg_plain(b.get("properties", {}).get("title"))
        for bid, b in blocks.items()
        if b.get("type") in ("page", "collection_view_page")
    })
    # user mentions reference users the page chunk doesn't carry — resolve them
    uids = {m[1] for b in blocks.values() for segs in (b.get("properties") or {}).values()
            if isinstance(segs, list) for seg in segs
            if seg and seg[0] == "‣" for m in seg[1] if m[0] == "u"} - set(names)
    if uids:
        resolved = {uid: (u.get("name") or uid) for uid, u in api.records("notion_user", list(uids)).items()}
        names.update(resolved)
        cache_names("users", resolved)
    root = blocks.get(page_id, {})
    lines = _render_children(api, root.get("content", []), blocks, names, 0, max_depth, writeable=writeable)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
    if use_cache:
        # Key on the revision the render actually saw, not the caller's stamp —
        # they differ when the page changed between the two fetches.
        stamp = root.get("last_edited_time") or last_edited_time
        store_body(page_id, max_depth, writeable, stamp, body)
    return body


def _name_map(tables: dict) -> dict[str, str]:
    """id → display label, for rendering mentions from a page's recordMap."""
    names: dict[str, str] = {}
    for uid, u in tables.get("notion_user", {}).items():
        names[uid] = u.get("name") or (u.get("given_name", "") + " " + u.get("family_name", "")).strip() or uid
    for bid, b in tables.get("block", {}).items():
        if b.get("type") == "external_object_instance":
            names.update(eoi_names(b))
            continue
        t = seg_plain(b.get("properties", {}).get("title"))
        if t:
            names[bid] = t
    return names


def eoi_names(b: dict) -> dict[str, str]:
    """`{id: label, "uri:"+id: uri}` for an external_object_instance record,
    the label being its unfurled title (a Slack message's text)."""
    fmt = b.get("format") or {}
    title = next((a.get("values") for a in fmt.get("attributes") or [] if a.get("id") == "title"), None) or []
    label = seg_plain(title) if title and isinstance(title[0], list) else " ".join(str(v) for v in title)
    out = {"uri:" + b["id"]: fmt.get("original_url") or fmt.get("uri") or ""}
    if label.strip():
        out[b["id"]] = " ".join(label.split())
    return out


def _render_children(api: Api, ids: list[str], blocks: dict, names: dict, depth: int, max_depth: int, *, writeable: bool = False) -> list[str]:
    lines: list[str] = []
    missing = [i for i in ids if i not in blocks]
    if missing:
        blocks.update(api.records("block", missing))
    for cid in ids:
        b = blocks.get(cid)
        if not b or not b.get("alive", True):
            continue
        lines += _render_block(api, b, blocks, names, depth, max_depth, writeable=writeable)
    return lines


def _render_block(api: Api, b: dict, blocks: dict, names: dict, depth: int, max_depth: int, *, writeable: bool = False) -> list[str]:
    t = b.get("type")
    ind = "  " * depth
    props = b.get("properties", {})
    fmt = b.get("format", {})
    title = seg_to_md(props.get("title"), names, writeable=writeable)
    lines: list[str] = []
    recurse = True

    if t == "text":
        lines.append(f"{ind}{title}" if title else "")
    elif t in _HEADINGS:
        lines.append(f"{ind}{_HEADINGS[t]} {title}")
    elif t == "bulleted_list":
        lines.append(f"{ind}- {title}")
    elif t == "numbered_list":
        lines.append(f"{ind}1. {title}")
    elif t == "to_do":
        box = "x" if seg_plain(props.get("checked")) == "Yes" else " "
        lines.append(f"{ind}- [{box}] {title}")
    elif t == "toggle":
        lines.append(f"{ind}▸ {title}")
    elif t == "callout":
        icon = fmt.get("page_icon", "")
        color = _V3_TO_MD_COLOR.get(fmt.get("block_color", ""))
        lines.append(f"{ind}> [!{icon}{':' + color if color else ''}] {title}")
    elif t == "quote":
        lines.append(f"{ind}> {title}")
    elif t == "code":
        lang = seg_plain(props.get("language")) or ""
        code = seg_plain(props.get("title"))
        lines += [f"{ind}```{lang.lower()}", *(f"{ind}{ln}" for ln in code.splitlines()), f"{ind}```"]
    elif t == "divider":
        lines.append(f"{ind}---")
    elif t in ("image", "file", "pdf", "video", "audio"):
        # signed S3 sources are expiring noise — render the name/caption only,
        # keep genuinely external urls
        src = fmt.get("display_source") or seg_plain(props.get("source"))
        caption = seg_to_md(props.get("caption"), names, writeable=writeable)
        if src and src.startswith("http") and "secure.notion-static" not in src and "amazonaws" not in src and "/attachment:" not in src:
            lines.append(f"{ind}![{t}: {caption or src}]({src})")
        else:
            lines.append(f"{ind}![{t}: {caption or seg_plain(props.get('title')) or 'attached'}]")
    elif t == "bookmark":
        lines.append(f"{ind}<{seg_plain(props.get('link'))}>")
    elif t == "equation":
        lines.append(f"{ind}$$ {seg_plain(props.get('title'))} $$")
    elif t == "page":
        lines.append(f"{ind}§ [{seg_plain(props.get('title')) or 'page'}]({page_url(b['id'])})")
        recurse = False
    elif t in ("collection_view_page", "collection_view"):
        cname = names.get(b.get("collection_id", ""), "")
        lines.append(f"{ind}§db [{cname or 'database'}]({page_url(b['id'])})")
        recurse = False
    elif t == "table":
        lines += _render_table(api, b, blocks, names, ind, writeable=writeable)
        recurse = False
    elif t == "alias":
        target = (fmt.get("alias_pointer") or {}).get("id", "")
        lines.append(f"{ind}[alias]({page_url(target)})")
        recurse = False
    elif t in ("column_list", "column", "transclusion_container", "transclusion_reference", "table_of_contents", "breadcrumb"):
        pass
    else:
        if title:
            lines.append(f"{ind}{title}")

    if recurse and b.get("content"):
        if depth + 1 > max_depth:
            lines.append(f"{ind}  […children truncated at depth {max_depth}]")
        else:
            child_depth = depth if t in ("column_list", "column", "transclusion_container", "transclusion_reference") else depth + 1
            lines += _render_children(api, b["content"], blocks, names, child_depth, max_depth, writeable=writeable)
    return lines


def _render_table(api: Api, b: dict, blocks: dict, names: dict, ind: str, *, writeable: bool = False) -> list[str]:
    order = b.get("format", {}).get("table_block_column_order", [])
    header = b.get("format", {}).get("table_block_column_header", False)
    ids = b.get("content", [])
    missing = [i for i in ids if i not in blocks]
    if missing:
        blocks.update(api.records("block", missing))
    out = []
    for i, rid in enumerate(ids):
        row = blocks.get(rid, {})
        cells = [seg_to_md(row.get("properties", {}).get(col), names, writeable=writeable) for col in order]
        out.append(f"{ind}| " + " | ".join(cells) + " |")
        if i == 0 and header:
            out.append(f"{ind}|" + "---|" * len(cells))
    return out


_TABLE_SEP_CELL = re.compile(r"^:?-{3,}:?$")


def split_gfm_row(line: str) -> list[str]:
    """Split a GFM table line into stripped cells (leading/trailing pipes optional)."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_gfm_table(lines: list[str]) -> dict | None:
    """Parse GFM table lines into {header, rows, n_cols}. None if empty/not a table."""
    body = [ln for ln in lines if ln.strip()]
    if not body or not all(ln.strip().startswith("|") for ln in body):
        return None
    parsed = [split_gfm_row(ln) for ln in body]
    if not parsed or not any(parsed[0]):
        return None
    header = False
    if len(parsed) >= 2 and parsed[1] and all(_TABLE_SEP_CELL.fullmatch(c) for c in parsed[1]):
        header = True
        parsed = [parsed[0], *parsed[2:]]
    n = max(len(r) for r in parsed)
    rows = [r + [""] * (n - len(r)) for r in parsed]
    return {"header": header, "rows": rows, "n_cols": n}


def _new_col_ids(n: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    while len(out) < n:
        cid = uuidlib.uuid4().hex[:4]
        if cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out


def _table_spec(rows: list[list[str]], header: bool) -> dict:
    n = max((len(r) for r in rows), default=0)
    cols = _new_col_ids(n)
    children = []
    for row in rows:
        padded = row + [""] * (n - len(row))
        children.append({"type": "table_row", "properties": {c: md_to_segments(cell) for c, cell in zip(cols, padded)}})
    return {
        "type": "table",
        "properties": {},
        "format": {"table_block_column_order": cols, "table_block_column_header": header},
        "children": children,
    }


def _norm_cell(s: str) -> str:
    return re.sub(r"[*_`]", "", s or "").strip().lower()


def _row_cells(row: dict, order: list[str], names: dict | None = None) -> list[str]:
    props = row.get("properties") or {}
    return [seg_to_md(props.get(col), names) for col in order]


def _alive_content(block: dict, blocks: dict) -> list[str]:
    return [cid for cid in block.get("content") or [] if blocks.get(cid, {}).get("alive", True)]


def _ensure_table_rows(api: Api, table: dict, blocks: dict) -> None:
    missing = [i for i in table.get("content") or [] if i not in blocks]
    if missing:
        blocks.update(api.records("block", missing))


def _cells_to_props(order: list[str], cells: list[str]) -> dict:
    padded = list(cells) + [""] * max(0, len(order) - len(cells))
    return {col: md_to_segments(cell) for col, cell in zip(order, padded)}


def _is_totals_row(cells: list[str]) -> bool:
    return _norm_cell(cells[0] if cells else "") == "running total"


def _new_row_record(api: Api, table_id: str, props: dict) -> tuple[str, dict]:
    rid = str(uuidlib.uuid4())
    record = {
        "id": rid,
        "type": "table_row",
        "properties": props,
        "parent_id": table_id,
        "parent_table": "block",
        "alive": True,
        "space_id": api.space_id,
        "version": 1,
        "created_time": now_ms(),
        "last_edited_time": now_ms(),
    }
    return rid, record


def _table_column_order(table: dict) -> list[str]:
    order = list((table.get("format") or {}).get("table_block_column_order") or [])
    if not order:
        raise click.ClickException("table has no columns")
    return order


def _reject_wider_rows(rows: list[list[str]], n_cols: int, what: str) -> None:
    if rows and max(len(r) for r in rows) > n_cols:
        raise click.ClickException(f"{what} has {max(len(r) for r in rows)} columns, table has {n_cols}")


def table_replace_row_ops(api: Api, table: dict, blocks: dict, new_rows: list[list[str]]) -> list[dict]:
    """Rewrite a table's rows in order to match new_rows (including header row)."""
    _ensure_table_rows(api, table, blocks)
    order = _table_column_order(table)
    _reject_wider_rows(new_rows, len(order), "replacement")
    existing = _alive_content(table, blocks)
    ops: list[dict] = []
    tid = table["id"]
    last_id = None
    for i, cells in enumerate(new_rows):
        props = _cells_to_props(order, cells)
        if i < len(existing):
            rid = existing[i]
            # Table rows reject a raw `set` on `properties` (CRDT records).
            ops.append(prop_op(rid, props, api.space_id))
            ops.append(op("block", rid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
            last_id = rid
        else:
            rid, record = _new_row_record(api, tid, props)
            ops.append(op("block", rid, [], "set", record, api.space_id))
            args: dict[str, str] = {"id": rid}
            if last_id:
                args["after"] = last_id
            ops.append(op("block", tid, ["content"], "listAfter", args, api.space_id))
            last_id = rid
    for rid in existing[len(new_rows):]:
        ops.append(op("block", rid, [], "update", {"alive": False}, api.space_id))
        ops.append(op("block", tid, ["content"], "listRemove", {"id": rid}, api.space_id))
    ops.append(op("block", tid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    return ops


def table_insert_row_ops(api: Api, table: dict, blocks: dict, new_rows: list[list[str]]) -> list[dict]:
    """Append rows, inserting before a trailing 'Running total' row when present."""
    _ensure_table_rows(api, table, blocks)
    order = _table_column_order(table)
    _reject_wider_rows(new_rows, len(order), "incoming table")
    existing = _alive_content(table, blocks)
    after_id = existing[-1] if existing else None
    before_id = None
    if existing:
        last_cells = _row_cells(blocks.get(existing[-1], {}), order)
        if _is_totals_row(last_cells):
            if len(existing) >= 2:
                after_id = existing[-2]
            else:
                after_id = None
                before_id = existing[0]
    ops: list[dict] = []
    tid = table["id"]
    for cells in new_rows:
        props = _cells_to_props(order, cells)
        rid, record = _new_row_record(api, tid, props)
        ops.append(op("block", rid, [], "set", record, api.space_id))
        if before_id:
            ops.append(op("block", tid, ["content"], "listBefore", {"id": rid, "before": before_id}, api.space_id))
            before_id = None
            after_id = rid
        else:
            args: dict[str, str] = {"id": rid}
            if after_id:
                args["after"] = after_id
            ops.append(op("block", tid, ["content"], "listAfter", args, api.space_id))
            after_id = rid
    ops.append(op("block", tid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    return ops


def property_text_matches(
    blks: dict,
    old: str,
    names: dict[str, str] | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str]]]:
    """Find (block_id, property_key) whose segments contain `old`.

    `hits` stay inside one text segment. `whole` is a rendered mention that
    equals `old` (`@Ada`). `spanning` is only visible after concatenating
    adjacent segments.
    """
    names = names or {}
    hits: list[tuple[str, str]] = []
    whole: list[tuple[str, str]] = []
    spanning: list[tuple[str, str]] = []
    for bid, b in blks.items():
        if not b.get("alive", True):
            continue
        props = b.get("properties") or {}
        if not isinstance(props, dict):
            continue
        for key, segs in props.items():
            if not isinstance(segs, list) or not segs:
                continue
            in_seg = any(
                isinstance(seg, list) and seg and isinstance(seg[0], str) and old in seg[0]
                for seg in segs
                if seg and seg[0] not in ("‣", "⁍")
            )
            if in_seg:
                hits.append((bid, key))
                continue
            rendered = seg_to_md(segs, names)
            if rendered == old:
                whole.append((bid, key))
            elif old in seg_plain(segs):
                spanning.append((bid, key))
    return hits, whole, spanning


_HEADING_LEVEL = {"header": 1, "sub_header": 2, "sub_sub_header": 3}


def find_section(ids: list[str], blocks: dict, heading: str, parent: str = "page") -> tuple[str | None, str | None, list[str]]:
    """Locate a heading and the sibling ids that belong to its section."""
    want = heading.strip().lower()
    exact: list[tuple[str, str, list[str]]] = []
    fuzzy: list[tuple[str, str, list[str]]] = []

    def walk(content: list[str], par: str) -> None:
        for bid in content:
            b = blocks.get(bid) or {}
            if not b.get("alive", True):
                continue
            if b.get("type") in _HEADING_LEVEL:
                title = seg_plain(b.get("properties", {}).get("title")).strip()
                rec = (bid, par, content)
                if title.lower() == want:
                    exact.append(rec)
                elif want in title.lower():
                    fuzzy.append(rec)
            kids = [c for c in (b.get("content") or []) if (blocks.get(c) or {}).get("alive", True)]
            if kids:
                walk(kids, bid)

    walk(ids, parent)
    hit = (exact or fuzzy)
    if not hit:
        return None, None, []
    hid, par, siblings = hit[0]
    level = _HEADING_LEVEL[blocks[hid]["type"]]
    after = False
    kids: list[str] = []
    for sid in siblings:
        if sid == hid:
            after = True
            continue
        if not after:
            continue
        sb = blocks.get(sid) or {}
        if not sb.get("alive", True):
            continue
        if sb.get("type") in _HEADING_LEVEL and _HEADING_LEVEL[sb["type"]] <= level:
            break
        kids.append(sid)
    return hid, par, kids


def apply_table_md_replace(rendered: str, old: str, new: str, replace_all: bool = False) -> dict:
    """Replace `old` inside a rendered GFM table and re-parse."""
    n = rendered.count(old)
    if n == 0:
        raise click.ClickException("no match")
    if n > 1 and not replace_all:
        raise click.ClickException(f"{n} matches — pass --all or narrow the string")
    updated = rendered.replace(old, new) if replace_all else rendered.replace(old, new, 1)
    parsed = parse_gfm_table(updated.splitlines())
    if not parsed:
        raise click.ClickException("replacement is not a valid table")
    return parsed


# --------------------------------------------------------------------------
# markdown -> v3 blocks
# --------------------------------------------------------------------------

_MD_COLOR = {  # public-API-style color names -> v3 block colors (v3 calls green "teal")
    "blue_bg": "blue_background", "green_bg": "teal_background", "yellow_bg": "yellow_background",
    "orange_bg": "orange_background", "red_bg": "red_background", "purple_bg": "purple_background",
    "pink_bg": "pink_background", "gray_bg": "gray_background", "brown_bg": "brown_background",
}
_V3_TO_MD_COLOR = {v: k for k, v in _MD_COLOR.items()}


def callout_color(color: str | None) -> str:
    """v3 background colour for a callout; white callouts are refused."""
    if color in _MD_COLOR:
        return _MD_COLOR[color]
    if color in _V3_TO_MD_COLOR:
        return color
    if color == "green_background":  # public-API name; v3 does not paint it
        return "teal_background"
    raise click.ClickException(
        f"callout needs a background colour, got {color or 'none'}: write `> [!<emoji>:<color>_bg] …` "
        f"with one of {', '.join(_MD_COLOR)}"
    )


_CALLOUT = re.compile(r"^> \[!(?P<icon>[^\]:]*)(?::(?P<color>[a-z_]+))?\] ?(?P<text>.*)$")


def md_to_v3_blocks(md: str) -> list[dict]:
    """Parse a pragmatic markdown subset into v3 block specs:
    {"type", "properties", "format", "children": [...]}."""
    lines = md.splitlines()
    blocks: list[dict] = []
    stack: list[tuple[int, list[dict]]] = [(-1, blocks)]
    i = 0

    def target(indent: int) -> list[dict]:
        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        return stack[-1][1]

    while i < len(lines):
        raw = lines[i]
        stripped = raw.lstrip(" ")
        indent = len(raw) - len(stripped)
        if not stripped:
            i += 1
            continue

        if stripped.startswith("```"):
            lang = stripped[3:].strip() or "Plain Text"
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].lstrip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            target(indent).append({"type": "code", "properties": {"title": [["\n".join(code_lines)]], "language": [[lang]]}})
            continue

        blk: dict | None = None
        m = _CALLOUT.match(stripped)
        if m:
            # callout_version 2 is what makes Notion paint block_color; without
            # it the callout renders white whatever the colour says. A v2 callout
            # displays only its child blocks and ignores its title, so the text
            # goes into a first child paragraph, as Notion's own editor stores it.
            text = md_to_segments(m.group("text")) if m.group("text").strip() else []
            blk = {"type": "callout", "properties": {"title": []},
                   "format": {"block_color": callout_color(m.group("color")), "callout_version": 2},
                   "children": [{"type": "text", "properties": {"title": text}}] if text else []}
            if m.group("icon"):
                blk["format"]["page_icon"] = m.group("icon")
        elif stripped.startswith("### "):
            blk = {"type": "sub_sub_header", "properties": {"title": md_to_segments(stripped[4:])}}
        elif stripped.startswith("## "):
            blk = {"type": "sub_header", "properties": {"title": md_to_segments(stripped[3:])}}
        elif stripped.startswith("# "):
            blk = {"type": "header", "properties": {"title": md_to_segments(stripped[2:])}}
        elif stripped.startswith(("- [ ] ", "- [x] ")):
            blk = {"type": "to_do", "properties": {"title": md_to_segments(stripped[6:]), "checked": [["Yes" if stripped[3] == "x" else "No"]]}}
        elif stripped.startswith(("- ", "* ")):
            blk = {"type": "bulleted_list", "properties": {"title": md_to_segments(stripped[2:])}}
        elif re.match(r"^\d+\. ", stripped):
            blk = {"type": "numbered_list", "properties": {"title": md_to_segments(stripped.split(". ", 1)[1])}}
        elif stripped.startswith("> "):
            blk = {"type": "quote", "properties": {"title": md_to_segments(stripped[2:])}}
        elif re.fullmatch(r"-{3,}", stripped):
            blk = {"type": "divider", "properties": {}}
        elif stripped.startswith("|") and "|" in stripped[1:]:
            tlines = [stripped]
            i += 1
            while i < len(lines):
                nxt = lines[i].lstrip(" ")
                if nxt.startswith("|") and "|" in nxt[1:]:
                    tlines.append(nxt)
                    i += 1
                else:
                    break
            parsed = parse_gfm_table(tlines)
            if parsed:
                target(indent).append(_table_spec(parsed["rows"], parsed["header"]))
                continue
            blk = {"type": "text", "properties": {"title": md_to_segments(stripped)}}
            target(indent).append(blk)
            continue
        else:
            blk = {"type": "text", "properties": {"title": md_to_segments(stripped)}}

        target(indent).append(blk)
        if blk["type"] in ("bulleted_list", "numbered_list", "to_do", "toggle", "callout", "quote"):
            blk.setdefault("children", [])
            stack.append((indent, blk["children"]))
        i += 1

    def prune(bs: list[dict]) -> None:
        for b in bs:
            if "children" in b:
                if b["children"]:
                    prune(b["children"])
                else:
                    del b["children"]

    prune(blocks)
    return blocks


def blocks_to_ops(api: Api, specs: list[dict], parent_id: str, parent_table: str = "block") -> tuple[list[dict], list[str]]:
    """Create-ops for block specs under a parent; returns (ops, top_level_ids)."""
    ops: list[dict] = []
    top: list[str] = []

    def emit(spec: dict, pid: str, ptable: str) -> str:
        bid = str(uuidlib.uuid4())
        props, mention_ops = {}, []
        for key, segs in spec.get("properties", {}).items():
            props[key], extra = native_mentions(api, segs, bid)
            mention_ops += extra
        record: dict[str, Any] = {
            "id": bid,
            "type": spec["type"],
            "properties": props,
            "parent_id": pid,
            "parent_table": ptable,
            "alive": True,
            "space_id": api.space_id,
            "version": 1,
            "created_time": now_ms(),
            "last_edited_time": now_ms(),
        }
        if spec.get("format"):
            record["format"] = spec["format"]
        children = spec.get("children", [])
        if children:
            record["content"] = []
        ops.append(op("block", bid, [], "set", record, api.space_id))
        ops.extend(mention_ops)
        for ch in children:
            cid = emit(ch, bid, "block")
            ops.append(op("block", bid, ["content"], "listAfter", {"id": cid}, api.space_id))
        return bid

    for spec in specs:
        bid = emit(spec, parent_id, parent_table)
        ops.append(op(parent_table if parent_table == "block" else "block", parent_id, ["content"], "listAfter", {"id": bid}, api.space_id))
        top.append(bid)
    return ops, top


# --------------------------------------------------------------------------
# collections: schema, flatten, coercion
# --------------------------------------------------------------------------


def inline_databases(blocks: dict[str, dict], root_id: str) -> list[dict]:
    """Database blocks in a page's body, in document order. Child pages and
    the databases themselves are not descended into, matching `page`'s `§db`."""
    found: list[dict] = []

    def walk(bid: str) -> None:
        for cid in blocks.get(bid, {}).get("content") or []:
            child = blocks.get(cid)
            if not child or not child.get("alive", True):
                continue
            if child.get("type") in ("collection_view", "collection_view_page"):
                if child.get("collection_id"):
                    found.append(child)
            elif child.get("type") != "page":
                walk(cid)

    walk(root_id)
    return found


def no_collection_message(ref: str, dbs: list[dict], colls: dict[str, dict]) -> str:
    """Error for a ref that is not a database, naming the page's databases."""
    if not dbs:
        return f"{ref} is a page with no database in its body: read it with `notion page {ref}`"
    lines = [f"{ref} is a page holding {len(dbs)} databases; pass one of them:"]
    for b in dbs:
        name = seg_plain(colls.get(b["collection_id"], {}).get("name")) or "database"
        lines.append(f"  §db [{name}]({page_url(b['id'])})")
    return "\n".join(lines)


def resolve_collection(api: Api, ref: str) -> tuple[dict, str | None]:
    """Resolve a ref (collection id / collection-view block id / db url) to
    (collection_record, a_view_id)."""
    rid = parse_id(ref)
    colls = api.records("collection", [rid])
    if rid in colls:
        coll = colls[rid]
        parent = api.records("block", [coll.get("parent_id", "")]).get(coll.get("parent_id", ""), {})
        views = parent.get("view_ids") or []
        return coll, (views[0] if views else None)
    blk = api.block(rid)
    cid = blk.get("collection_id") or (blk.get("format", {}).get("collection_pointer") or {}).get("id")
    if not cid:
        # A hub page (or a database row) is often passed for the database
        # embedded in its body: resolve to it when it is unambiguous.
        tables = api.load_page(rid)
        dbs = inline_databases(tables.get("block", {}), rid)
        if len(dbs) != 1:
            raise click.ClickException(no_collection_message(ref, dbs, tables.get("collection", {})))
        blk = dbs[0]
        cid = blk["collection_id"]
        click.echo(f"{ref} is a page; using its inline database {page_url(blk['id'])}", err=True)
    coll = api.records("collection", [cid])[cid]
    views = blk.get("view_ids") or []
    return coll, (views[0] if views else None)


def block_to_spec(bid: str, blocks: dict, fetch=None) -> dict | None:
    """Deep-copy an existing block subtree into a create-spec
    (type/properties/format/children) that `blocks_to_ops` can rebuild with
    fresh ids. Strips `copied_from_pointer` provenance so the clone is a plain
    authored tree, not a linked copy. `fetch(id)->record` resolves children the
    caller's `blocks` map doesn't already carry."""
    b = blocks.get(bid)
    if b is None and fetch is not None:
        b = fetch(bid)
        if b:
            blocks[bid] = b
    if not b or not b.get("alive", True):
        return None
    spec: dict = {"type": b["type"], "properties": b.get("properties", {})}
    fmt = {k: v for k, v in (b.get("format") or {}).items() if k != "copied_from_pointer"}
    if fmt:
        spec["format"] = fmt
    kids = [block_to_spec(cid, blocks, fetch) for cid in b.get("content", [])]
    kids = [k for k in kids if k]
    if kids:
        spec["children"] = kids
    return spec


def list_templates(api: Api, coll: dict) -> list[tuple[str, str]]:
    """(template_page_id, title) for every template on the collection."""
    ids = coll.get("template_pages") or []
    recs = api.records("block", ids)
    return [(tid, seg_plain(recs.get(tid, {}).get("properties", {}).get("title")) or tid) for tid in ids]


def resolve_template(api: Api, coll: dict, ref: str) -> tuple[str, str]:
    """Resolve a template ref (page id or case-insensitive title substring) to
    (id, title). Raises with the available list when nothing matches."""
    tpls = list_templates(api, coll)
    if not tpls:
        raise click.ClickException("this database has no templates")
    try:
        want = parse_id(ref)
    except click.ClickException:
        want = None
    for tid, title in tpls:
        if want and tid == want:
            return tid, title
    hits = [(tid, title) for tid, title in tpls if ref.lower() in title.lower()]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise click.ClickException(f"ambiguous template {ref!r}: " + ", ".join(t for _, t in hits))
    raise click.ClickException(f"no template matching {ref!r}; available: " + ", ".join(t for _, t in tpls))


def clone_template_ops(api: Api, coll: dict, ref: str, new_id: str) -> tuple[list[dict], str]:
    """Ops that recreate a template's body under new_id, in one transaction."""
    tid, title = resolve_template(api, coll, ref)
    tables = api.load_page(tid)
    tblocks = tables.get("block", {})
    root = tblocks.get(tid) or api.records("block", [tid]).get(tid, {})

    def fetch(x):
        return api.records("block", [x]).get(x)

    specs = [block_to_spec(cid, tblocks, fetch) for cid in root.get("content", [])]
    specs = [s for s in specs if s]
    ops, _ = blocks_to_ops(api, specs, new_id)
    return ops, title


def schema_by_name(coll: dict) -> dict[str, tuple[str, str]]:
    """Trimmed name -> (prop_id, type); includes the implicit title property.

    Names are trimmed because Notion allows invisible leading/trailing spaces
    (`" Batch"`), which would otherwise leak into output keys. When several
    properties trim to the same name, an already-trimmed one keeps it (else the
    first in schema order) and the others are keyed `"<name> [<prop_id>]"`, so
    no column is dropped.
    """
    props = list(coll.get("schema", {}).items())
    # stable sort: already-trimmed names claim the bare key before padded twins
    claim_order = sorted(props, key=lambda kv: kv[1].get("name", kv[0]) != kv[1].get("name", kv[0]).strip())
    keys: dict[str, str] = {}
    for pid, p in claim_order:
        name = p.get("name", pid).strip() or pid
        keys[pid] = name if name not in keys.values() else f"{name} [{pid}]"
    out = {"Title": ("title", "title")}  # a real property named Title overrides it
    for pid, p in props:
        out[keys[pid]] = (pid, p.get("type", "text"))
    return out


def flatten_value(segments: list | None, ptype: str, names: dict[str, str] | None = None) -> Any:
    if not segments:
        return None
    names = names or {}
    if ptype == "checkbox":
        return seg_plain(segments) == "Yes"
    if ptype in ("number", "auto_increment_id"):
        try:
            txt = seg_plain(segments)
            return float(txt) if "." in txt else int(txt)
        except ValueError:
            return seg_plain(segments)
    if ptype == "date":
        for seg in segments:
            if seg[0] == "‣":
                for m in seg[1]:
                    if m[0] == "d":
                        d = m[1]
                        start = d.get("start_date", "") + ((" " + d["start_time"]) if d.get("start_time") else "")
                        return start + (f"..{d['end_date']}" if d.get("end_date") else "")
        return seg_plain(segments)
    if ptype == "person":
        users = [m[1] for seg in segments if seg[0] == "‣" for m in seg[1] if m[0] == "u"]
        return ", ".join(names.get(u, u) for u in users)
    if ptype == "relation":
        pages = [m[1] for seg in segments if seg[0] == "‣" for m in seg[1] if m[0] == "p"]
        return ", ".join(page_url(p) for p in pages)
    if ptype == "file":
        return ", ".join(s[0] for s in segments if s[0] not in (",",))
    return seg_to_md(segments, names)


def flatten_row(row: dict, sch: dict[str, tuple[str, str]], names: dict[str, str] | None = None) -> dict:
    props = row.get("properties", {})
    out: dict[str, Any] = {"id": row["id"], "url": page_url(row["id"])}
    for name, (pid, ptype) in sch.items():
        out[name] = flatten_value(props.get(pid), ptype, names)
    return out


def coerce_segments(value: str, ptype: str) -> list:
    """--prop string -> v3 property segments, by schema type."""
    if value == "":
        return []
    if ptype == "checkbox":
        return [["Yes" if value.lower() in ("1", "true", "yes", "x", "__yes__") else "No"]]
    if ptype == "date":
        start, _, end = value.partition("..")
        d: dict[str, Any] = {"type": "date", "start_date": start}
        if "T" in start or " " in start:
            sd, _, st = start.replace("T", " ").partition(" ")
            d = {"type": "datetime", "start_date": sd, "start_time": st[:5], "time_zone": "Europe/Paris"}
        if end:
            d["end_date"] = end
            d["type"] = "daterange" if d["type"] == "date" else d["type"]
        return [["‣", [["d", d]]]]
    if ptype == "person":
        users = unique_names(load_id_cache().get("users", {}))
        segs = []
        for v in value.split(","):
            v = v.strip().replace("user://", "")
            if v.startswith("@"):
                v = v[1:]
            if not v:
                continue
            compact = v.replace("-", "").lower()
            if re.fullmatch(r"[0-9a-f]{32}", compact):
                segs.append(["‣", [["u", dash(compact)]]])
                continue
            uid = users.get(v.lower())
            if not uid:
                raise click.ClickException(
                    f"unknown person {v!r}; pass a uuid or a unique cached name (run `users` first)"
                )
            segs.append(["‣", [["u", uid]]])
        return segs
    if ptype == "relation":
        segs = []
        for v in value.split(","):
            if v.strip():
                segs.append(["‣", [["p", parse_id(v.strip())]]])
        return segs
    if ptype in ("title", "text"):
        return md_to_segments(value)
    # number/select/status/multi_select/url/email/phone stored as plain text
    return [[value]]


# --------------------------------------------------------------------------
# client-side filter DSL (applied to flattened values)
# --------------------------------------------------------------------------

_FILTER_RE = re.compile(r"^(?P<prop>.+?)\s*(?P<op>!=|>=|<=|=|>|<|~)\s*(?P<val>.*)$")


def make_matcher(expr: str, known: set[str]):
    expr = expr.strip()
    if expr.endswith(" is_empty") or expr.endswith(" is_not_empty"):
        prop, _, tail = expr.rpartition(" ")
        prop = prop.strip()
        if prop not in known:
            raise click.ClickException(f"unknown property {prop!r}; known: {', '.join(sorted(known))}")
        want_empty = tail == "is_empty"
        return lambda row: (row.get(prop) in (None, "", False)) == want_empty
    m = _FILTER_RE.match(expr)
    if not m:
        raise click.ClickException(f"cannot parse filter {expr!r}")
    prop, oper, val = m.group("prop").strip(), m.group("op"), m.group("val").strip()
    if prop not in known:
        raise click.ClickException(f"unknown property {prop!r}; known: {', '.join(sorted(known))}")

    def as_num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    def check(row) -> bool:
        actual = row.get(prop)
        if oper == "~":
            return val.lower() in str(actual or "").lower()
        a_num, v_num = as_num(actual), as_num(val)
        if a_num is not None and v_num is not None:
            a, v = a_num, v_num
        else:
            a, v = str(actual if actual is not None else ""), val
            if isinstance(actual, bool):
                a = "true" if actual else "false"
                v = val.lower()
        return {"=": a == v, "!=": a != v, ">": a > v, ">=": a >= v, "<": a < v, "<=": a <= v}[oper]

    return check


# --------------------------------------------------------------------------
# cli
# --------------------------------------------------------------------------


@click.group(epilog="\b\nExamples:\n  notion search \"vault launch\" --limit 5\n  notion page 1234567890abcdef1234567890abcdef --props-only\n  notion query 00000000000000000000000000001234 --select ID,Title,Status --json")
@click.option("--debug", is_flag=True)
def cli(debug):
    logging.basicConfig(level=logging.DEBUG if debug else logging.WARNING, stream=sys.stderr, format="%(levelname)s %(message)s")


def api_or_die() -> Api:
    """Api for the bound session; with none stored, the signed-in browser's is imported."""
    cfg = load_config()
    if env_value("NOTION_TOKEN_V2"):
        return Api(apply_space_setting(cfg, env_value("NOTION_TOKEN_V2")))
    if not cfg.get("token_v2"):
        cfg = connect_from_browser(env_value("NOTION_SPACE"))["config"]
    return Api(apply_space_setting(cfg, cfg["token_v2"]), refresh=refresh_from_browser)


def list_spaces(token: str) -> list[dict]:
    """Every (account, workspace) pair a token_v2 can act in; raises if Notion rejects it."""
    r = requests.post(f"{API_BASE}/getSpaces", json={}, headers={"Cookie": f"token_v2={token.strip()}"}, timeout=30)
    if not r.ok:
        raise click.ClickException(f"Notion rejected the session ({r.status_code}). " + CONNECT_HELP)
    spaces = []
    for uid, tables in r.json().items():
        if not isinstance(tables, dict):
            continue
        user = unwrap(tables.get("notion_user", {}).get(uid, {}))
        for sid, wrap in tables.get("space", {}).items():
            spaces.append({
                "user_id": uid, "email": user.get("email"), "user_name": user.get("name"),
                "space_id": sid, "space_name": unwrap(wrap).get("name") or sid,
            })
    if not spaces:
        raise click.ClickException("This Notion account has no workspace.")
    return spaces


def match_spaces(spaces: list[dict], space: str | None) -> list[dict]:
    """Workspaces whose id equals, or name contains, `space` (all of them when None)."""
    if not space:
        return spaces
    want = space.strip().lower()
    hits = [s for s in spaces if want in (s["space_id"].lower(), s["space_id"].replace("-", "").lower())]
    hits = hits or [s for s in spaces if want in s["space_name"].lower()]
    if not hits:
        names = ", ".join(sorted({s["space_name"] for s in spaces}))
        raise click.ClickException(f"No Notion workspace matches {space!r}. Workspaces: {names}.")
    return hits


def _quiet_match(spaces: list[dict], space: str) -> list[dict]:
    """match_spaces without the no-match error."""
    try:
        return match_spaces(spaces, space)
    except click.ClickException:
        return []


def choose_space(spaces: list[dict], space: str | None, current: str | None) -> dict:
    """The workspace to bind without asking: the named one, else the bound one, else the first."""
    hits = match_spaces(spaces, space)
    return next((s for s in hits if s["space_id"] == current), hits[0])


def apply_space_setting(cfg: dict, token: str) -> dict:
    """Bind $NOTION_SPACE for this run when it names another workspace than the saved one,
    or any workspace when none is saved (a token given only through the environment)."""
    want = env_value("NOTION_SPACE")
    saved = {"space_id": cfg.get("space_id") or "", "space_name": cfg.get("space_name") or ""}
    if cfg.get("space_id") and (not want or _quiet_match([saved], want)):
        return cfg
    picked = choose_space(list_spaces(token), want, None)
    return {**cfg, **{k: picked[k] for k in ("user_id", "space_id", "space_name")}}


def bind_session(token: str, space: str | None, source: str | None = None) -> dict:
    """Validate a token_v2, bind a workspace without prompting, and save the config."""
    token = token.strip()
    spaces = list_spaces(token)
    existing = load_config()
    picked = choose_space(spaces, space, existing.get("space_id"))
    cfg = {**existing, "token_v2": token, **{k: picked[k] for k in ("user_id", "space_id", "space_name")}}
    save_config(cfg)
    return {
        "connected": True, "browser": source, "user": picked["user_name"], "email": picked["email"],
        "space": picked["space_name"], "space_id": picked["space_id"],
        "other_spaces": [s["space_name"] for s in spaces if s["space_id"] != picked["space_id"]],
        "config": cfg,
    }


def _bind_and_save(token: str, space: str | None) -> None:
    """Terminal binding: asks which workspace when several match."""
    spaces = match_spaces(list_spaces(token), space)
    if len(spaces) > 1:
        for i, s in enumerate(spaces):
            click.echo(f"  [{i}] {s['space_name']} ({s['space_id']})")
        space = spaces[click.prompt("pick a space", type=int)]["space_id"]
    done = bind_session(token, space)
    click.echo(f"ok: bound to space {done['space']!r} ({done['space_id']}) as {done['email'] or done['user']}")


def _store_pat(api_key: str | None) -> None:
    """Validate and persist an official-API personal access token."""
    from agent_iac import PublicApi

    if not api_key:
        api_key = click.prompt("personal access token (ntn_…)", hide_input=True)
    api_key = api_key.strip()
    if not api_key:
        raise click.ClickException("empty token")
    me = PublicApi({}, api_key=api_key).me()
    cfg = load_config()
    cfg["api_key"] = api_key
    save_config(cfg)
    label = me.get("name") or me.get("id") or "ok"
    click.echo(f"ok: stored official API token (as {label})")


@cli.command(epilog="\b\nExamples:\n  notion auth --import\n  notion auth --space \"My Workspace\"\n  notion auth --pat")
@click.option("--token", "token", default=None, help="token_v2 cookie value (v03:…)")
@click.option("--import", "import_", is_flag=True, help=f"reuse the token stored in {LEGACY_TOKEN_PATH}")
@click.option("--space", default=None, help="workspace name to bind (when the account has several)")
@click.option("--pat", is_flag=True, help="store a personal access token for the official Agents API")
@click.option("--api-key", "api_key", default=None, help="PAT value (ntn_…). Implies --pat")
def auth(token, import_, space, pat, api_key):
    """Store a token_v2 you provide (pasted or imported) and bind it.

    Get the cookie from a logged-in browser: devtools → Application → Cookies
    → https://www.notion.so → token_v2. For automatic extraction see `connect`.
    Add `--pat` to store an official API personal access token. Optional:
    `agents` uses the session cookie. A PAT is only needed for credit_limit.
    """
    if pat or api_key:
        _store_pat(api_key)
        if not token and not import_:
            return
    if import_:
        if not LEGACY_TOKEN_PATH.exists():
            raise click.ClickException(f"nothing to import at {LEGACY_TOKEN_PATH}")
        token = json.loads(LEGACY_TOKEN_PATH.read_text())["token_v2"]
    if not token:
        token = click.prompt("token_v2", hide_input=True)
    _bind_and_save(token, space)


# Chromium cookie stores this CLI knows how to open, in preference order:
# (label, cookie sqlite path, keychain service holding the encryption key)
_COOKIE_SOURCES = [
    ("chrome", "~/Library/Application Support/Google/Chrome/Default/Cookies", "Chrome Safe Storage"),
    ("chrome", "~/Library/Application Support/Google/Chrome/Profile 1/Cookies", "Chrome Safe Storage"),
    ("chrome", "~/Library/Application Support/Google/Chrome/Profile 2/Cookies", "Chrome Safe Storage"),
    ("arc", "~/Library/Application Support/Arc/User Data/Default/Cookies", "Arc Safe Storage"),
    ("brave", "~/Library/Application Support/BraveSoftware/Brave-Browser/Default/Cookies", "Brave Safe Storage"),
    ("edge", "~/Library/Application Support/Microsoft Edge/Default/Cookies", "Microsoft Edge Safe Storage"),
    ("dia", "~/Library/Application Support/Dia/User Data/Default/Cookies", "Dia Safe Storage"),
    ("notion", "~/Library/Application Support/Notion/Cookies", "Notion Safe Storage"),
    ("notion", "~/Library/Application Support/Notion/Partitions/notion/Cookies", "Notion Safe Storage"),
]
SOURCE_LABELS = ["auto", "chrome", "arc", "brave", "edge", "dia", "notion"]


def keychain_secret(service: str) -> str | None:
    """The browser's cookie-encryption secret from the macOS keychain, or None if refused.

    `security` pops a GUI prompt when it is not yet allowed; the timeout turns
    an unanswered prompt into an error naming the button to click.
    """
    import subprocess

    try:
        pw = subprocess.run(
            ["security", "find-generic-password", "-ws", service],
            capture_output=True, text=True, timeout=45,
        )
    except subprocess.TimeoutExpired:
        raise click.ClickException(
            f'The macOS prompt for the "{service}" keychain item was not answered. Retry, '
            "type your Mac password and click Always Allow."
        )
    except OSError:
        return None
    return pw.stdout.strip() if pw.returncode == 0 else None


def _decrypt_chromium_cookie(encrypted: bytes, secret: str) -> str | None:
    """Decrypt a macOS-Chromium `v10` cookie value with the app's keychain secret
    (AES-128-CBC, PBKDF2 'saltysalt'/1003 — the scheme every Chromium fork and
    Electron app uses on macOS). Newer Chromium prepends a 32-byte SHA-256 of
    the host key to the plaintext; both layouts are handled."""
    from Crypto.Cipher import AES
    from Crypto.Protocol.KDF import PBKDF2

    if not encrypted.startswith(b"v10"):
        return None
    key = PBKDF2(secret.encode(), b"saltysalt", dkLen=16, count=1003)
    plain = AES.new(key, AES.MODE_CBC, b" " * 16).decrypt(encrypted[3:])
    if not plain or plain[-1] > 16:
        return None
    plain = plain[: -plain[-1]]  # strip PKCS#7 padding
    for candidate in (plain, plain[32:]):
        try:
            txt = candidate.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if txt.startswith("v0"):
            return txt
    return None


# SSO sign-ins land on app.notion.com, older sessions on www.notion.so; the
# freshest cookie goes first so a stale session on the other host can't win.
TOKEN_COOKIE_SQL = (
    "SELECT encrypted_value FROM cookies WHERE name='token_v2' "
    "AND (host_key LIKE '%notion.so' OR host_key LIKE '%notion.com') "
    "ORDER BY last_access_utc DESC"
)


def stored_cookies(db: Path) -> list[bytes]:
    """Encrypted token_v2 values in one Chromium cookie store, freshest first."""
    import shutil
    import tempfile

    # the store is locked while the app runs — always work on a copy
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "Cookies"
        try:
            shutil.copy2(db, tmp)
            for wal in ("-wal", "-shm"):
                side = Path(str(db) + wal)
                if side.exists():
                    shutil.copy2(side, Path(str(tmp) + wal))
            conn = sqlite3.connect(tmp)
            # encrypted_value is binary but some stores give it TEXT affinity —
            # force bytes so sqlite doesn't try (and fail) to decode UTF-8
            conn.text_factory = bytes
            rows = conn.execute(TOKEN_COOKIE_SQL).fetchall()
            conn.close()
        except (OSError, sqlite3.Error) as exc:
            log.debug("cannot read %s: %s", db, exc)
            return []
    return [bytes(enc) for (enc,) in rows]


def iter_tokens(source: str) -> Iterator[tuple[str, str]]:
    """Yield (token_v2, source_label) candidates from local cookie stores.

    The keychain is read only for a store that holds a Notion cookie, and once
    per keychain item, so a beginner sees at most one macOS prompt per browser.
    """
    seen: set[str] = set()
    secrets: dict[str, str | None] = {}
    for label, path, service in _COOKIE_SOURCES:
        if source not in ("auto", label):
            continue
        db = Path(path).expanduser()
        if not db.exists():
            continue
        rows = stored_cookies(db)
        if not rows:
            continue
        if service not in secrets:
            secrets[service] = keychain_secret(service)
        if not secrets[service]:
            continue
        for enc in rows:
            token = _decrypt_chromium_cookie(enc, secrets[service])
            if token and token not in seen:
                seen.add(token)
                yield token, label


def connect_from_browser(space: str | None, source: str = "auto") -> dict:
    """Bind the first browser session Notion accepts; the reply of `connect`."""
    for token, label in iter_tokens(source):
        try:
            return bind_session(token, space, label)
        except click.ClickException as exc:
            if "No Notion workspace matches" in exc.message:
                raise
            log.info("session from %s rejected, trying the next browser", label)
    raise click.ClickException("No signed-in Notion session found in Chrome, Arc, Brave, Edge, Dia or the Notion app. " + CONNECT_HELP)


def refresh_from_browser() -> str | None:
    """A fresh token_v2 from the browser, bound to the same workspace, or None."""
    try:
        return connect_from_browser(load_config().get("space_id"))["config"]["token_v2"]
    except click.ClickException as exc:
        log.info("no fresh Notion session in the browser: %s", exc.message)
        return None


@cli.command(epilog="\b\nExamples:\n  notion connect\n  notion connect --space \"My Workspace\" --json")
@click.option("--space", default=None, help="Workspace name or id to use when the account has several (see `spaces`).")
@click.option("--source", type=click.Choice(SOURCE_LABELS), default="auto", show_default=True,
              help="Browser to read the session from.")
@click.option("--json", "as_json", is_flag=True)
def connect(space, source, as_json):
    """Import the Notion session of the signed-in browser and choose the workspace.

    Sign in at https://www.notion.so in Chrome (or Arc, Brave, Edge, Dia) first. Run
    it again with --space to switch workspace, or after Notion signs you out.
    macOS may ask once to let `security` use "Chrome Safe Storage": click Always Allow.
    """
    done = connect_from_browser(space or env_value("NOTION_SPACE"), source)
    done.pop("config")
    if as_json:
        click.echo(json.dumps(done, ensure_ascii=False))
        return
    others = f" Other workspaces: {', '.join(done['other_spaces'])}." if done["other_spaces"] else ""
    click.echo(f"Connected to {done['space']!r} as {done['email'] or done['user']} (from {done['browser']}).{others}")


@cli.command(epilog="\b\nExamples:\n  notion spaces\n  notion spaces --json")
@click.option("--json", "as_json", is_flag=True)
def spaces(as_json):
    """List the workspaces this session can use; `connect --space NAME` switches."""
    api = api_or_die()
    token = api.s.headers["Cookie"].removeprefix("token_v2=")
    rows = [{**{k: s[k] for k in ("space_name", "space_id", "email")}, "bound": s["space_id"] == api.space_id}
            for s in list_spaces(token)]
    if as_json:
        click.echo(json.dumps(rows, ensure_ascii=False))
        return
    for r in rows:
        click.echo(f"{'*' if r['bound'] else ' '} {r['space_name']}\t{r['space_id']}\t{r['email']}")


@cli.command(epilog="\b\nExamples:\n  notion login\n  notion login --source arc --space \"My Workspace\"")
@click.option("--source", type=click.Choice(SOURCE_LABELS), default="auto", show_default=True)
@click.option("--space", default=None, help="workspace name to bind (when the account has several)")
def login(source, space):
    """Extract token_v2 from a Chromium browser / the Notion app and bind it.

    Decrypts the local cookie stores with the apps' macOS-keychain keys — no
    password typed, no browser automation; requires being logged in to
    notion.so or app.notion.com in one of them. Stale sessions are skipped:
    the first token that VALIDATES against the API wins. Asks which workspace
    when several match; `connect` never asks.
    """
    for token, label in iter_tokens(source):
        try:
            list_spaces(token)
        except click.ClickException:
            log.info("token from %s rejected, trying next store", label)
            continue
        click.echo(f"token_v2 extracted from {label} (valid)")
        _bind_and_save(token, space)
        return
    raise click.ClickException("No signed-in Notion session found in Chrome, Arc, Brave, Edge, Dia or the Notion app. " + CONNECT_HELP)


@cli.command(epilog="\b\nExamples:\n  notion whoami\n  notion whoami --json")
@click.option("--json", "as_json", is_flag=True)
def whoami(as_json):
    """Show the signed-in user and workspace (imports the browser session when none is saved)."""
    api = api_or_die()
    u = api.records("notion_user", [api.user_id]).get(api.user_id, {}) if api.user_id else {}
    cfg = load_config()
    info = {
        "user": u.get("name"), "email": u.get("email"), "user_id": api.user_id,
        "space": api.space_name, "space_id": api.space_id,
        "api_key": bool(env_value("NOTION_API_KEY") or cfg.get("api_key")),
    }
    if as_json:
        click.echo(json.dumps(info, ensure_ascii=False))
        return
    click.echo(
        f"{info['user'] or info['user_id']} <{info['email'] or '?'}> — space {info['space']} ({info['space_id']})"
        f" — api_key: {'set' if info['api_key'] else 'missing (optional; agents use session)'}"
    )


@cli.group("cache", epilog="\b\nExamples:\n  notion cache stats\n  notion cache clear 1234567890abcdef1234567890abcdef")
def cache_cmd():
    """Inspect or clear the rendered-body cache.

    Bodies are keyed by the page revision they were rendered from, so a stale
    entry can't be served — clearing is only ever needed to reclaim disk."""


@cache_cmd.command("stats", epilog="\b\nExamples:\n  notion cache stats")
def cache_stats():
    """Entry count, page count and on-disk size."""
    if os.environ.get("NOTION_CLI_NO_CACHE"):
        click.echo("cache disabled (NOTION_CLI_NO_CACHE is set)")
        return
    conn = body_cache_db()
    if conn is None:
        click.echo("cache unavailable")
        return
    entries, pages_, oldest = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT page_id), MIN(cached_at) FROM bodies"
    ).fetchone()
    size = BODY_CACHE_PATH.stat().st_size if BODY_CACHE_PATH.exists() else 0
    click.echo(f"path: {BODY_CACHE_PATH}")
    click.echo(f"entries: {entries} ({pages_} pages)")
    click.echo(f"size: {size / 1024:.1f} KiB")
    if oldest:
        click.echo(f"oldest entry: {(time.time() - oldest) / 3600:.1f}h old")


@cache_cmd.command("clear", epilog="\b\nExamples:\n  notion cache clear\n  notion cache clear 1234567890abcdef1234567890abcdef 1234567890abcdef1234567890abcd00")
@click.argument("refs", nargs=-1)
def cache_clear(refs):
    """Drop cached bodies — for the given pages, or all of them."""
    conn = body_cache_db()
    if conn is None:
        click.echo("cache unavailable")
        return
    if refs:
        ids = [parse_id(r) for r in refs]
        invalidate_bodies(ids)
        click.echo(f"cleared {len(ids)} page(s)")
        return
    n_ = conn.execute("SELECT COUNT(*) FROM bodies").fetchone()[0]
    conn.execute("DELETE FROM bodies")
    conn.execute("VACUUM")
    conn.commit()
    click.echo(f"cleared {n_} entries")



def lifecycle_flags(blk: dict) -> dict[str, Any]:
    """Trash and archive state of a block record.

    Both still resolve by id; an archived row is dropped from database queries
    while staying alive, so a reader must tell it apart from a vanished one.
    """
    flags: dict[str, Any] = {}
    if not blk.get("alive", True):
        flags["deleted"] = True
    if blk.get("archived_time"):
        flags["archived"] = datetime.datetime.fromtimestamp(blk["archived_time"] / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return flags


@cli.command(epilog="\b\nExamples:\n  notion page https://www.notion.so/1234567890abcdef1234567890abcdef\n  notion page 1234567890abcdef1234567890abcdef --props-only\n  notion page 1234567890abcdef1234567890abcdef --write --no-cache\n  notion page 1234567890abcdef1234567890abcdef --json")
@click.argument("ref")
@click.option("--props-only", is_flag=True, help="skip the body (cheapest read)")
@click.option("--no-props", is_flag=True, help="body only")
@click.option("--depth", default=6, show_default=True)
@click.option("--json", "as_json", is_flag=True)
@click.option("--raw", is_flag=True, help="raw record JSON (expensive; debugging)")
@click.option("--write", "writeable", is_flag=True, help="emit @user(uuid)/@page(uuid) for write-back")
@click.option("--no-cache", is_flag=True, help="re-render the body even if a cached copy matches this revision")
def page(ref, props_only, no_props, depth, as_json, raw, writeable, no_cache):
    """Render a page: flattened properties + body as compact markdown."""
    api = api_or_die()
    pid = parse_id(ref)
    try:
        blk = api.block(pid)
    except click.ClickException as exc:
        if "/agent/" in ref:
            raise click.ClickException(
                f"{pid} is a Custom Agent, not a page. Use `notion agents get {ref}`."
            ) from exc
        raise
    if raw:
        click.echo(json.dumps(blk, indent=2, ensure_ascii=False))
        return
    flat: dict[str, Any] = {"id": pid, "url": page_url(pid), **lifecycle_flags(blk)}
    if blk.get("parent_table") == "collection":
        coll = api.records("collection", [blk["parent_id"]]).get(blk["parent_id"], {})
        sch = schema_by_name(coll)
        user_ids = [m[1] for segs in blk.get("properties", {}).values() if isinstance(segs, list)
                    for seg in segs if seg and seg[0] == "‣" for m in seg[1] if m[0] == "u"]
        names = {uid: (u.get("name") or uid) for uid, u in api.records("notion_user", list(set(user_ids))).items()}
        flat.update({k: v for k, v in flatten_row(blk, sch, names).items() if k not in ("id", "url")})
    else:
        flat["Title"] = seg_plain(blk.get("properties", {}).get("title"))
    title = seg_plain(blk.get("properties", {}).get("title"))
    if title:
        cache_names("pages", {pid: title})
    body = None if props_only else render_page_body(
        api, pid, depth, writeable=writeable,
        last_edited_time=blk.get("last_edited_time"), use_cache=not no_cache,
    )
    if as_json:
        if body is not None:
            flat["body"] = body
        click.echo(json.dumps(flat, ensure_ascii=False, indent=2))
        return
    if not no_props:
        for k, v in flat.items():
            click.echo(f"{k}: {v}")
    if body:
        if not no_props:
            click.echo("---")
        click.echo(body)


@cli.command(epilog="\b\nExamples:\n  notion pages 1234567890abcdef1234567890abcdef 1234567890abcdef1234567890abcd00\n  notion pages 1234567890abcdef1234567890abcdef 1234567890abcdef1234567890abcd00 --json")
@click.argument("ids", nargs=-1, required=True)
@click.option("--depth", default=6, show_default=True)
@click.option("--json", "as_json", is_flag=True)
@click.option("--no-cache", is_flag=True, help="re-render bodies even if cached copies match")
def pages(ids, depth, as_json, no_cache):
    """Fetch multiple pages' bodies in one call — content only, no properties
    (like `page --no-props`, batched). For any already-known set of ids (from
    `search`, `resolve`, or elsewhere) that don't come from a single `query`
    — use `query --with-body` instead when they do, it's one query call
    total rather than a query plus N of these."""
    api = api_or_die()
    out = []
    for ref in ids:
        pid = parse_id(ref)
        blk = api.block(pid)
        title = seg_plain(blk.get("properties", {}).get("title"))
        if title:
            cache_names("pages", {pid: title})
        body = render_page_body(
            api, pid, depth,
            last_edited_time=blk.get("last_edited_time"), use_cache=not no_cache,
        )
        if as_json:
            out.append({"id": pid, "title": title, "body": body})
        else:
            click.echo(f"# [{pid}] {title or '(untitled)'}\n")
            click.echo(body)
            click.echo("\n---\n")
    if as_json:
        click.echo(json.dumps(out, ensure_ascii=False, indent=1))


@cli.command(epilog="\b\nExamples:\n  notion query 00000000000000000000000000001234 --select ID,Title,Status\n  notion query 00000000000000000000000000001234 --filter 'Status=Done' --filter 'ID>195'\n  notion query 00000000000000000000000000001234 --filter 'Title~vault' --sort 'ID:desc' --limit 20\n  notion query 00000000000000000000000000001234 --filter 'Status=In progress' --with-body\n  notion query 00000000000000000000000000001234 --edited-after 2026-07-20 --with-body --json")
@click.argument("ref")
@click.option("--select", "select_", help="comma-separated property names")
@click.option("--filter", "filters", multiple=True, help="'Status=Done', 'ID>195', 'Title~vault', 'Due is_empty' (ANDed)")
@click.option("--sort", "sort_", help="'Prop' or 'Prop:desc'")
@click.option("--limit", type=int, default=None)
@click.option("--names/--no-names", default=True, help="resolve people to display names")
@click.option("--edited-after", help="only rows last-edited at/after this UTC date (client-side; also covers body-content edits — Notion propagates a child block's edit up to its page's own last_edited_time)")
@click.option("--with-body", is_flag=True, help="also fetch and include each matched row's full page body (one call instead of one `page` call per row)")
@click.option("--body-depth", default=6, show_default=True, help="nested-children recursion cap for --with-body")
@click.option("--no-cache", is_flag=True, help="re-render bodies even if cached copies match this revision")
@click.option("--json", "as_json", is_flag=True)
def query(ref, select_, filters, sort_, limit, names, edited_after, with_body, body_depth, no_cache, as_json):
    """Query a database; one compact line per row (filters applied client-side)."""
    api = api_or_die()
    coll, view_id = resolve_collection(api, ref)
    if not view_id:
        raise click.ClickException("no view found on this collection — pass the database block url")
    d = api.post(
        "queryCollection",
        {
            "collection": {"id": coll["id"], "spaceId": api.space_id},
            "collectionView": {"id": view_id, "spaceId": api.space_id},
            "loader": {
                "reducers": {"collection_group_results": {"type": "results", "limit": 9999}},
                "sort": [],
                "searchQuery": "",
                "userTimeZone": "Europe/Paris",
            },
            "source": {"type": "collection", "id": coll["id"], "spaceId": api.space_id},
        },
    )
    ids = d.get("result", {}).get("reducerResults", {}).get("collection_group_results", {}).get("blockIds", [])
    rm = {rid: unwrap(w) for rid, w in d.get("recordMap", {}).get("block", {}).items()}
    sch = schema_by_name(coll)
    name_map: dict[str, str] = {}
    if names:
        uids = {m[1] for r in rm.values() for segs in r.get("properties", {}).values() if isinstance(segs, list)
                for seg in segs if seg and seg[0] == "‣" for m in seg[1] if m[0] == "u"}
        name_map = {uid: (u.get("name") or uid) for uid, u in api.records("notion_user", list(uids)).items()}
        cache_names("users", name_map)
    rows = [flatten_row(rm[i], sch, name_map) for i in ids if i in rm and rm[i].get("alive", True)]
    cache_names("pages", {r["id"]: seg_plain(rm[r["id"]].get("properties", {}).get("title")) for r in rows if r.get("id") in rm})
    # relation cells flatten to bare page urls; when the target is another row
    # of this same query, label it "#<ID> <Title>" so hierarchy is readable
    if not as_json:
        labels = {}
        for r in rows:
            rid_ = r.get("ID")
            labels[r["url"]] = (f"#{rid_} " if rid_ is not None else "") + str(r.get("Title") or "")
        rel_cols = [n for n, (_, t) in sch.items() if t == "relation"]
        for r in rows:
            for col in rel_cols:
                if r.get(col):
                    r[col] = ", ".join(labels.get(u.strip(), u.strip()) for u in str(r[col]).split(","))
    matchers = [make_matcher(f, set(sch) | {"id", "url"}) for f in filters]
    rows = [r for r in rows if all(m(r) for m in matchers)]
    if edited_after:
        cutoff = _epoch_ms(edited_after)
        rows = [r for r in rows if rm.get(r["id"], {}).get("last_edited_time", 0) >= cutoff]
    if sort_:
        key, _, direction = sort_.partition(":")

        def sort_key(r):
            v = r.get(key)
            try:
                num = float(v)
            except (TypeError, ValueError):
                num = None
            # Nones last, numbers before strings, numeric compare when possible
            return (v is None, num is None, num if num is not None else 0.0, str(v or ""))

        rows.sort(key=sort_key, reverse=direction == "desc")
    if limit:
        rows = rows[:limit]
    cols = [c.strip() for c in select_.split(",")] if select_ else None
    bodies = {
        r["id"]: render_page_body(
            api, r["id"], body_depth,
            last_edited_time=rm.get(r["id"], {}).get("last_edited_time"),
            use_cache=not no_cache,
        )
        for r in rows
    } if with_body else {}
    out = []
    for r in rows:
        picked = {"id": r["id"], **{c: r.get(c) for c in cols}} if cols else r
        if as_json:
            if with_body:
                picked["body"] = bodies[r["id"]]
            out.append(picked)
        else:
            click.echo(" | ".join(str(v) for k, v in picked.items() if k not in ("id", "url")) + f"\t{r['url']}")
            if with_body:
                click.echo("---")
                click.echo(bodies[r["id"]])
                click.echo("---\n")
    if as_json:
        click.echo(json.dumps(out, ensure_ascii=False, indent=1))


@cli.command(name="schema", epilog="\b\nExamples:\n  notion schema 00000000000000000000000000001234\n  notion schema collection://00000000-0000-0000-0000-000000001234")
@click.argument("ref")
def schema_cmd(ref):
    """Print a database schema (property name → type) and its ids."""
    api = api_or_die()
    coll, view_id = resolve_collection(api, ref)
    click.echo(f"collection: {coll['id']}  (view: {view_id})")
    for name, (pid, ptype) in sorted(schema_by_name(coll).items()):
        click.echo(f"  {name}: {ptype}")


def _epoch_ms(iso: str) -> int:
    """Parse a YYYY-MM-DD[ HH:MM[:SS]] (UTC) date to epoch ms."""
    import datetime

    s = iso.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(s, fmt).replace(tzinfo=datetime.timezone.utc)
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue
    raise click.ClickException(f"bad date {iso!r} — use YYYY-MM-DD or YYYY-MM-DD HH:MM")


@cli.command(epilog="\b\nExamples:\n  notion search \"vault launch\" --limit 10\n  notion search \"roadmap\" --created-after 2026-08-01 --json")
@click.argument("text")
@click.option("--limit", type=int, default=10, show_default=True)
@click.option("--created-after", help="only pages created at/after this UTC date (client-side)")
@click.option("--edited-after", help="only pages last-edited at/after this UTC date (client-side)")
@click.option("--json", "as_json", is_flag=True)
def search(text, limit, created_after, edited_after, as_json):
    """Workspace search (same index as the app's quick-find).

    --created-after / --edited-after filter client-side on each hit's
    timestamp (the private search API ignores server-side time filters), so
    the fetch is widened automatically when a date bound is set.
    """
    api = api_or_die()
    cut_c = _epoch_ms(created_after) if created_after else None
    cut_e = _epoch_ms(edited_after) if edited_after else None
    fetch = max(limit, 100) if (cut_c or cut_e) else limit
    d = api.post(
        "search",
        {
            "type": "BlocksInSpace",
            "query": text,
            "spaceId": api.space_id,
            "limit": fetch,
            "filters": {
                "isDeletedOnly": False, "excludeTemplates": True, "navigableBlockContentOnly": True,
                "requireEditPermissions": False, "includePublicPagesWithoutExplicitAccess": False,
                "ancestors": [], "createdBy": [], "editedBy": [], "lastEditedTime": {}, "createdTime": {},
            },
            "sort": {"field": "relevance"},
            "source": "quick_find_input_change",
        },
    )
    import datetime

    rm = {rid: unwrap(w) for rid, w in d.get("recordMap", {}).get("block", {}).items()}
    out = []
    kept = 0
    for r in d.get("results", []):
        if kept >= limit:
            break
        rid = r.get("id")
        blk = rm.get(rid, {})
        ct, et = blk.get("created_time", 0), blk.get("last_edited_time", 0)
        if cut_c and ct < cut_c:
            continue
        if cut_e and et < cut_e:
            continue
        kept += 1
        title = seg_plain(blk.get("properties", {}).get("title")) or "?"
        if as_json:
            out.append({"id": rid, "url": page_url(rid), "title": title,
                        "created": datetime.datetime.fromtimestamp(ct / 1000, datetime.timezone.utc).isoformat() if ct else None,
                        "edited": datetime.datetime.fromtimestamp(et / 1000, datetime.timezone.utc).isoformat() if et else None})
        else:
            click.echo(f"{title}\t{page_url(rid)}")
    if as_json:
        click.echo(json.dumps(out, ensure_ascii=False, indent=1))


@cli.command(epilog="\b\nExamples:\n  notion comments 1234567890abcdef1234567890abcdef\n  notion comments 1234567890abcdef1234567890abcdef --open-only")
@click.argument("page_ref")
@click.option("--resolved/--open-only", default=True, help="include resolved discussions (default: yes)")
def comments(page_ref, resolved):
    """List discussions incl. RESOLVED ones (the public API can't see those)."""
    api = api_or_die()
    pid = parse_id(page_ref)
    tables = api.load_page(pid)
    blks = tables.get("block", {})

    def on_this_page(bid: str) -> bool:
        # loadPageChunk also returns ancestor pages' discussions — keep only
        # those anchored on this page or on blocks inside it
        seen = set()
        while bid and bid not in seen:
            if bid == pid:
                return True
            seen.add(bid)
            b = blks.get(bid)
            if not b or b.get("type") == "page" and b["id"] != pid:
                return False
            bid = b.get("parent_id", "")
        return False

    discussions = {did: d for did, d in tables.get("discussion", {}).items() if on_this_page(d.get("parent_id", ""))}
    if not discussions:
        click.echo("no discussions")
        return
    comment_ids = [c for d in discussions.values() for c in d.get("comments", [])]
    comment_recs = tables.get("comment", {})
    missing = [c for c in comment_ids if c not in comment_recs]
    if missing:
        comment_recs.update(api.records("comment", missing))
    uids = {c.get("created_by_id") for c in comment_recs.values() if c.get("created_by_id")}
    # also resolve users @-mentioned inside comment bodies, not just authors
    uids |= {m[1] for c in comment_recs.values() for seg in (c.get("text") or [])
             if seg and seg[0] == "‣" for m in seg[1] if m[0] == "u"}
    names = {uid: (u.get("name") or uid) for uid, u in api.records("notion_user", list(uids)).items()}
    for did, disc in discussions.items():
        if disc.get("resolved") and not resolved:
            continue
        state = "resolved" if disc.get("resolved") else "OPEN"
        click.echo(f"discussion {did} [{state}] on block {disc.get('parent_id')}")
        for cid in disc.get("comments", []):
            c = comment_recs.get(cid, {})
            ts = time.strftime("%Y-%m-%d %H:%M", time.gmtime((c.get("created_time") or 0) / 1000))
            click.echo(f"  [{ts}] {names.get(c.get('created_by_id'), c.get('created_by_id', '?'))}: {seg_to_md(c.get('text'), names)}")


@cli.command(epilog="\b\nExamples:\n  notion users\n  notion users ada")
@click.argument("query_", metavar="[QUERY]", required=False)
def users(query_):
    """List workspace members (from the space permission list)."""
    api = api_or_die()
    spaces = api.records("space", [api.space_id])
    perms = spaces.get(api.space_id, {}).get("permissions", [])
    uids = [p.get("user_id") for p in perms if p.get("user_id")]
    fetched = api.records("notion_user", uids)
    cache_names("users", {uid: u.get("name", "") for uid, u in fetched.items()})
    for uid, u in fetched.items():
        label = f"{u.get('name', '?')}\t{u.get('email', '')}\t{uid}"
        if not query_ or query_.lower() in label.lower():
            click.echo(label)


@cli.command(epilog="\b\nExamples:\n  notion resolve 1234567890abcdef1234567890abcdef 12345678-90ab-cdef-1234-567890abcdef\n  notion resolve 1234567890abcdef1234567890abcdef --json")
@click.argument("ids", nargs=-1, required=True)
@click.option("--json", "as_json", is_flag=True)
def resolve(ids, as_json):
    """Resolve one or more ids to a display name/title — user or page —
    using the local id_names cache first. Only ids not already cached (by
    any prior command — `page`, `query`, `users`, or a previous `resolve`)
    cost an API call, one batched `notion_user` lookup plus one batched
    `block` lookup for whatever's left, never a full listing. The right way
    to name an id instead of guessing it from context."""
    cache = load_id_cache()
    parsed = [parse_id(rid) for rid in ids]
    out: dict[str, str] = {}
    missing = []
    for pid in parsed:
        if pid in cache["users"]:
            out[pid] = cache["users"][pid]
        elif pid in cache["pages"]:
            out[pid] = cache["pages"][pid]
        else:
            missing.append(pid)
    if missing:
        api = api_or_die()
        found_users = api.records("notion_user", missing)
        user_names = {uid: (u.get("name") or uid) for uid, u in found_users.items()}
        out.update(user_names)
        merge_id_cache(cache, "users", user_names)
        still_missing = [pid for pid in missing if pid not in found_users]
        if still_missing:
            found_blocks = api.records("block", still_missing)
            page_titles = {bid: (seg_plain(b.get("properties", {}).get("title")) or bid) for bid, b in found_blocks.items()}
            out.update(page_titles)
            merge_id_cache(cache, "pages", page_titles)
            for bid in still_missing:
                out.setdefault(bid, bid)  # unresolved — keep the raw id, don't guess
        save_id_cache(cache)
    if as_json:
        click.echo(json.dumps(out, ensure_ascii=False))
        return
    for pid in parsed:
        click.echo(f"{pid}\t{out.get(pid, pid)}")


@cli.command(epilog="\b\nExamples:\n  notion blocks 1234567890abcdef1234567890abcdef\n  notion blocks 12345678-90ab-cdef-1234-567890abcdef --depth 2")
@click.argument("ref")
@click.option("--depth", default=1, show_default=True)
def blocks(ref, depth):
    """List child blocks with ids (targeting aid for edit/delete-block)."""
    api = api_or_die()
    pid = parse_id(ref)
    tables = api.load_page(pid)
    blks = tables.get("block", {})
    names = _name_map(tables)

    def walk(bid: str, d: int):
        b = blks.get(bid) or api.records("block", [bid]).get(bid, {})
        for cid in b.get("content", []):
            c = blks.get(cid) or api.records("block", [cid]).get(cid)
            if not c or not c.get("alive", True):
                continue
            txt = seg_to_md(c.get("properties", {}).get("title"), names)[:90]
            click.echo(f"{'  ' * (depth - d)}{cid}  {c['type']}  {txt}")
            if c.get("content") and d > 1:
                walk(cid, d - 1)

    walk(pid, depth)


# ---- writes ---------------------------------------------------------------


def _read_md(md_file: str | None, text: str | None) -> str:
    if md_file:
        return sys.stdin.read() if md_file == "-" else Path(md_file).read_text()
    if text is not None:
        return text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise click.ClickException("no content: pass TEXT, --md FILE, or pipe stdin")


def move_to_top_ops(parent_id: str, new_ids: list[str], first_id: str | None, space_id: str) -> list[dict]:
    """Ops that move freshly appended top-level blocks above `first_id`, in order.
    `blocks_to_ops` always appends at the end of the parent."""
    if not first_id:
        return []
    ops: list[dict] = []
    for bid in new_ids:
        ops.append(op("block", parent_id, ["content"], "listRemove", {"id": bid}, space_id))
        ops.append(op("block", parent_id, ["content"], "listBefore", {"id": bid, "before": first_id}, space_id))
    return ops


@cli.command(epilog="\b\nExamples:\n  notion append 1234567890abcdef1234567890abcdef \"one liner\"\n  notion append 1234567890abcdef1234567890abcdef -- \"- a bullet line\"\n  notion append 1234567890abcdef1234567890abcdef --md notes.md\n  notion append 1234567890abcdef1234567890abcdef --top --md top.md\n  cat notes.md | notion append 1234567890abcdef1234567890abcdef --md -")
@click.argument("page_ref")
@click.argument("text", required=False)
@click.option("--md", "md_file", help="markdown file to append ('-' = stdin)")
@click.option("--top", is_flag=True, help="insert above the page's first block instead of at the end")
def append(page_ref, text, md_file, top):
    """Append markdown content to a page (or prepend it with --top)."""
    api = api_or_die()
    pid = parse_id(page_ref)
    specs = md_to_v3_blocks(_read_md(md_file, text))
    if top:
        content = api.block(pid).get("content") or []
        ops, new_ids = blocks_to_ops(api, specs, pid)
        ops += move_to_top_ops(pid, new_ids, content[0] if content else None, api.space_id)
        ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
        api.transact(ops)
        click.echo(f"prepended {len(new_ids)} block(s) to {page_url(pid)}")
        return
    if len(specs) == 1 and specs[0].get("type") == "table":
        page = api.load_page(pid)
        blks = page.get("block", {})
        existing = [b for b in blks.values() if b.get("type") == "table" and b.get("alive", True)]
        if len(existing) == 1:
            table = existing[0]
            order = (table.get("format") or {}).get("table_block_column_order") or []
            in_order = (specs[0].get("format") or {}).get("table_block_column_order") or []
            if order and len(order) == len(in_order):
                rows = [
                    [seg_to_md(ch.get("properties", {}).get(c)) for c in in_order]
                    for ch in specs[0].get("children") or []
                ]
                if specs[0].get("format", {}).get("table_block_column_header") and rows:
                    _ensure_table_rows(api, table, blks)
                    content = _alive_content(table, blks)
                    if content:
                        existing_header = _row_cells(blks.get(content[0], {}), order)
                        if [_norm_cell(c) for c in rows[0]] == [_norm_cell(c) for c in existing_header]:
                            rows = rows[1:]
                if rows:
                    ops = table_insert_row_ops(api, table, blks, rows)
                    ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
                    api.transact(ops)
                    click.echo(f"appended {len(rows)} table row(s) to {page_url(pid)}")
                    return
    ops, top = blocks_to_ops(api, specs, pid)
    ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    api.transact(ops)
    click.echo(f"appended {len(top)} block(s) to {page_url(pid)}")


# v3 filter operators per property type, each checked against known row counts:
# the server never rejects an unknown operator, it just returns no rows.
_VIEW_OPERATORS: dict[str, dict[str, str]] = {
    **{t: {"=": "enum_is", "!=": "enum_is_not"} for t in ("select", "status")},
    **{
        t: {"=": "string_is", "!=": "string_is_not", "~": "string_contains"}
        for t in ("title", "text", "url", "email", "phone_number")
    },
    "number": {
        "=": "number_equals",
        "!=": "number_does_not_equal",
        ">": "number_greater_than",
        ">=": "number_greater_than_or_equal_to",
        "<": "number_less_than",
        "<=": "number_less_than_or_equal_to",
    },
    "relation": {"=": "relation_contains", "!=": "relation_does_not_contain"},
}


def view_property(sch: dict[str, tuple[str, str]], name: str) -> tuple[str, str]:
    """(prop_id, type) of `name`, matched on trimmed names: property names can carry stray spaces."""
    want = name.strip()
    hits = [v for k, v in sch.items() if k.strip() == want]
    if not hits:
        raise click.ClickException(f"unknown property {want!r}; known: {', '.join(sorted(k.strip() for k in sch))}")
    return hits[0]


def view_filter(expr: str, coll: dict) -> dict:
    """One `query2` filter clause from the `query --filter` DSL, evaluated by Notion."""
    sch = schema_by_name(coll)
    expr = expr.strip()
    if expr.endswith(" is_empty") or expr.endswith(" is_not_empty"):
        prop, _, oper = expr.rpartition(" ")
        val = None
    else:
        m = _FILTER_RE.match(expr)
        if not m:
            raise click.ClickException(f"cannot parse filter {expr!r}; e.g. --filter 'Status=Done'")
        prop, oper, val = m.group("prop"), m.group("op"), m.group("val").strip()
    prop = prop.strip()
    pid, ptype = view_property(sch, prop)
    if val is None:
        return {"property": pid, "filter": {"operator": oper}}
    ops_for = _VIEW_OPERATORS.get(ptype)
    if not ops_for or oper not in ops_for:
        allowed = ", ".join(sorted(ops_for)) if ops_for else "only is_empty / is_not_empty"
        raise click.ClickException(f"{prop!r} is a {ptype} property: {allowed}")
    value: Any = val
    if ptype == "number":
        try:
            num = float(val)
        except ValueError:
            raise click.ClickException(f"{prop!r} is a number property, got {val!r}") from None
        # a string value is silently matched against nothing
        value = int(num) if num.is_integer() else num
    elif ptype == "relation":
        # dashed page id only: a bare string drops the filter, an undashed id matches nothing
        value = parse_id(val)
    elif ptype in ("select", "status"):
        options = [o.get("value") for o in coll["schema"][pid].get("options") or []]
        if val not in options:
            raise click.ClickException(f"{val!r} is not an option of {prop!r}; options: {', '.join(map(str, options))}")
    return {"property": pid, "filter": {"operator": ops_for[oper], "value": {"type": "exact", "value": value}}}


def view_sort(expr: str, coll: dict) -> dict:
    """One `query2` sort clause from 'Prop' or 'Prop:desc'."""
    prop, _, direction = expr.strip().partition(":")
    pid, _ = view_property(schema_by_name(coll), prop)
    if direction not in ("", "asc", "desc"):
        raise click.ClickException(f"sort direction must be asc or desc, got {direction!r}")
    return {"property": pid, "direction": "descending" if direction == "desc" else "ascending"}


def linked_view_ops(
    page_id: str,
    coll: dict,
    name: str,
    filters: list[dict],
    sorts: list[dict],
    shown: list[str] | None,
    space_id: str,
    *,
    after: str | None = None,
    before: str | None = None,
) -> tuple[list[dict], str]:
    """Ops creating an inline linked table view of `coll` on `page_id`; returns (ops, block_id).

    The view lands after `after`, before `before`, or at the end of the page.
    `shown` lists visible property ids in order; the rest stay hidden."""
    block_id, view_id = str(uuidlib.uuid4()), str(uuidlib.uuid4())
    pointer = {"id": coll["id"], "table": "collection", "spaceId": space_id}
    order = shown if shown is not None else ["title", *[p for p in coll.get("schema", {}) if p != "title"]]
    hidden = [p for p in coll.get("schema", {}) if p not in order]
    view = {
        "id": view_id,
        "version": 1,
        "type": "table",
        "name": name,
        "format": {
            "table_properties": [{"property": p, "visible": True} for p in order]
            + [{"property": p, "visible": False} for p in hidden],
            "collection_pointer": pointer,
        },
        "query2": {"filter": {"operator": "and", "filters": filters}, "sort": sorts},
        "parent_id": block_id,
        "parent_table": "block",
        "alive": True,
        "space_id": space_id,
    }
    block = {
        "id": block_id,
        "version": 1,
        "type": "collection_view",
        "view_ids": [view_id],
        "collection_id": coll["id"],
        "format": {"collection_pointer": pointer},
        "parent_id": page_id,
        "parent_table": "block",
        "alive": True,
        "space_id": space_id,
        "created_time": now_ms(),
        "last_edited_time": now_ms(),
    }
    if after:
        place = op("block", page_id, ["content"], "listAfter", {"id": block_id, "after": after}, space_id)
    elif before:
        place = op("block", page_id, ["content"], "listBefore", {"id": block_id, "before": before}, space_id)
    else:
        place = op("block", page_id, ["content"], "listAfter", {"id": block_id}, space_id)
    return [
        op("collection_view", view_id, [], "set", view, space_id),
        op("block", block_id, [], "set", block, space_id),
        place,
        op("block", page_id, [], "update", {"last_edited_time": now_ms()}, space_id),
    ], block_id


@cli.command(epilog="\b\nExamples:\n  notion view 1234567890abcdef1234567890abcdef --db 00000000000000000000000000001234 --name 'Open items' --filter 'Status=Triage' --sort 'Priority' --show 'Title,Status,Priority'\n  notion view 1234567890abcdef1234567890abcdef --db collection://00000000-0000-0000-0000-000000001234 --name Pipeline --filter 'Vault infra=1234567890abcdef1234567890abcdef' --section 'Vaults in the pipeline'\n  notion view 1234567890abcdef1234567890abcdef --db 00000000000000000000000000001234 --filter 'Budget>=50000' --top --json")
@click.argument("page_ref")
@click.option("--db", "db_ref", required=True, help="database url, data-source id or collection://… to show")
@click.option("--name", help="view name (default: the database name)")
@click.option("--filter", "filters", multiple=True, help="'Status=Done', 'Budget>=50000', 'Title~vault', 'Project=<page id or url>', 'Due is_empty' (ANDed, evaluated by Notion)")
@click.option("--sort", "sorts", multiple=True, help="'Prop' or 'Prop:desc'; repeat for tie-breakers")
@click.option("--show", help="comma-separated properties to display, in order; the rest are hidden")
@click.option("--section", help="place the view at the end of the section under this heading")
@click.option("--top", is_flag=True, help="place the view above the page's first block")
@click.option("--json", "as_json", is_flag=True)
def view(page_ref, db_ref, name, filters, sorts, show, section, top, as_json):
    """Add an inline linked table view of a database to a page (filtered, sorted)."""
    if section and top:
        raise click.UsageError("pass --section or --top, not both")
    api = api_or_die()
    pid = parse_id(page_ref)
    coll, _ = resolve_collection(api, db_ref)
    sch = schema_by_name(coll)
    shown = None
    if show:
        shown = [view_property(sch, n)[0] for n in show.split(",") if n.strip()]
    parent, after, before = pid, None, None
    if section:
        blks = api.load_page(pid).get("block", {})
        hid, par, kids = find_section(list(blks.get(pid, {}).get("content") or []), blks, section)
        if not hid:
            preview = "\n".join(render_page_body(api, pid, 3).splitlines()[:40])
            raise click.ClickException(f"no heading matching {section!r}\n---\n{preview}")
        parent = pid if par == "page" else par
        after = kids[-1] if kids else hid
    elif top:
        content = api.block(pid).get("content") or []
        before = content[0] if content else None
    view_name = name or seg_plain(coll.get("name")) or "Table"
    ops, block_id = linked_view_ops(
        parent,
        coll,
        view_name,
        [view_filter(f, coll) for f in filters],
        [view_sort(s, coll) for s in sorts],
        shown,
        api.space_id,
        after=after,
        before=before,
    )
    if parent != pid:
        ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    api.transact(ops)
    if as_json:
        click.echo(json.dumps({"page": page_url(pid), "block_id": block_id, "name": view_name, "collection_id": coll["id"]}))
    else:
        click.echo(f"added view {view_name!r} of {seg_plain(coll.get('name')) or coll['id']} to {page_url(pid)}\t{block_id}")


def _parse_prop_args(props: tuple[str, ...]) -> dict[str, str]:
    out = {}
    for p in props:
        if "=" not in p:
            raise click.ClickException(f"--prop needs Name=Value, got {p!r}")
        k, _, v = p.partition("=")
        out[k.strip()] = v
    return out


@cli.command(epilog="\b\nExamples:\n  notion create --parent 00000000000000000000000000001234 --prop 'Title=RFQ swap beta' --prop 'Status=Triage' --md body.md\n  notion create --parent 00000000000000000000000000001234 --prop 'Title=New item' --template 'AI new item'\n  notion create --parent 00000000000000000000000000001234 --jsonl rows.jsonl\n  notion create --parent 1234567890abcdef1234567890abcdef --prop 'Title=Notes' --body 'First line'")
@click.option("--parent", "parent_ref", required=True, help="database (collection) or page to create under")
@click.option("--prop", "props", multiple=True, help="Name=Value (schema-aware; repeatable; empty clears)")
@click.option("--template", "template", help="clone this database template's body (id or title substring)")
@click.option("--md", "md_file", help="markdown body file ('-' = stdin; appended after --template)")
@click.option("--body", help="markdown body inline (appended after --template)")
@click.option("--icon", help="emoji icon")
@click.option("--jsonl", "jsonl_file", help="create many rows from a JSONL file ('-' = stdin)")
def create(parent_ref, props, template, md_file, body, icon, jsonl_file):
    """Create a row in a database (schema-coerced props) or a child page.

    --template clones a database template's body synchronously into the same
    create transaction (no async placeholder race, unlike the API's template
    instantiation); --md/--body then appends beneath the cloned body.
    --jsonl creates many rows; each line is a JSON object of properties plus
    optional md/body/icon keys.
    """
    api = api_or_die()
    if jsonl_file:
        _create_jsonl(api, parent_ref, jsonl_file)
        return
    kv = _parse_prop_args(props)
    new_id = str(uuidlib.uuid4())
    record: dict[str, Any] = {
        "id": new_id, "type": "page", "alive": True, "space_id": api.space_id,
        "version": 1, "created_time": now_ms(), "last_edited_time": now_ms(), "properties": {},
    }
    ops: list[dict] = []
    coll = None
    try:
        coll, _ = resolve_collection(api, parent_ref)
        sch = schema_by_name(coll)
        record["parent_id"], record["parent_table"] = coll["id"], "collection"
        for name, val in kv.items():
            if name not in sch:
                raise click.ClickException(f"unknown property {name!r}; known: {', '.join(sorted(sch))}")
            pid_, ptype = sch[name]
            record["properties"][pid_] = coerce_segments(val, ptype)
    except click.ClickException as e:
        if "unknown property" in str(e):
            raise
        if template:
            raise click.ClickException("--template only applies when creating in a database")
        log.info("parent is not a database (%s); creating a child page", e)
        ppid = parse_id(parent_ref)
        record["parent_id"], record["parent_table"] = ppid, "block"
        record["properties"]["title"] = md_to_segments(kv.get("Title") or kv.get("title") or "Untitled")
        ops.append(op("block", ppid, ["content"], "listAfter", {"id": new_id}, api.space_id))
    if icon:
        record["format"] = {"page_icon": icon}
    ops.insert(0, op("block", new_id, [], "set", record, api.space_id))
    tpl_title = None
    if template:
        tpl_ops, tpl_title = clone_template_ops(api, coll, template, new_id)
        ops += tpl_ops
    md = _read_md(md_file, body) if (md_file or body) else None
    if md:
        child_ops, _ = blocks_to_ops(api, md_to_v3_blocks(md), new_id)
        ops += child_ops
    api.transact(ops)
    click.echo(f"created {page_url(new_id)}" + (f" (from template {tpl_title!r})" if tpl_title else ""))


def _create_one(api: Api, parent_ref: str, kv: dict[str, str], *, template: str | None = None, md: str | None = None, icon: str | None = None) -> str:
    new_id = str(uuidlib.uuid4())
    record: dict[str, Any] = {
        "id": new_id, "type": "page", "alive": True, "space_id": api.space_id,
        "version": 1, "created_time": now_ms(), "last_edited_time": now_ms(), "properties": {},
    }
    ops: list[dict] = []
    coll = None
    try:
        coll, _ = resolve_collection(api, parent_ref)
        sch = schema_by_name(coll)
        record["parent_id"], record["parent_table"] = coll["id"], "collection"
        for name, val in kv.items():
            if name not in sch:
                raise click.ClickException(f"unknown property {name!r}; known: {', '.join(sorted(sch))}")
            pid_, ptype = sch[name]
            record["properties"][pid_] = coerce_segments(val, ptype)
    except click.ClickException as e:
        if "unknown property" in str(e):
            raise
        if template:
            raise click.ClickException("--template only applies when creating in a database")
        ppid = parse_id(parent_ref)
        record["parent_id"], record["parent_table"] = ppid, "block"
        record["properties"]["title"] = md_to_segments(kv.get("Title") or kv.get("title") or "Untitled")
        ops.append(op("block", ppid, ["content"], "listAfter", {"id": new_id}, api.space_id))
    if icon:
        record["format"] = {"page_icon": icon}
    ops.insert(0, op("block", new_id, [], "set", record, api.space_id))
    if template:
        tpl_ops, _ = clone_template_ops(api, coll, template, new_id)
        ops += tpl_ops
    if md:
        child_ops, _ = blocks_to_ops(api, md_to_v3_blocks(md), new_id)
        ops += child_ops
    api.transact(ops)
    return new_id


def _create_jsonl(api: Api, parent_ref: str, jsonl_file: str) -> None:
    raw = sys.stdin.read() if jsonl_file == "-" else Path(jsonl_file).read_text()
    n = 0
    for i, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise click.ClickException(f"jsonl line {i}: {e}") from e
        if not isinstance(row, dict):
            raise click.ClickException(f"jsonl line {i}: expected object")
        md = row.pop("md", None) or row.pop("body", None)
        if md and isinstance(md, str) and md.endswith(".md") and Path(md).exists():
            md = Path(md).read_text()
        icon = row.pop("icon", None)
        template = row.pop("template", None)
        kv = {str(k): "" if v is None else str(v) for k, v in row.items()}
        new_id = _create_one(api, parent_ref, kv, template=template, md=md, icon=icon)
        click.echo(f"created {page_url(new_id)}")
        n += 1
    if not n:
        raise click.ClickException("jsonl contained no rows")


@cli.command(name="templates", epilog="\b\nExamples:\n  notion templates 00000000000000000000000000001234")
@click.argument("ref")
def templates_cmd(ref):
    """List a database's templates (id + title) for use with `create --template`."""
    api = api_or_die()
    coll, _ = resolve_collection(api, ref)
    tpls = list_templates(api, coll)
    if not tpls:
        click.echo("no templates on this database")
        return
    for tid, title in tpls:
        click.echo(f"{title}\t{page_url(tid)}")


@cli.command(epilog="\b\nExamples:\n  notion update 1234567890abcdef1234567890abcdef --prop 'Status=Done' --prop 'Due='\n  notion update 1234567890abcdef1234567890abcdef --prop 'Due=2026-07-01..2026-07-31'\n  notion update 1234567890abcdef1234567890abcdef --archive")
@click.argument("page_ref")
@click.option("--prop", "props", multiple=True, help="Name=Value (schema-aware; empty clears)")
@click.option("--archive/--restore", default=None)
@click.option("--icon", help="emoji icon")
def update(page_ref, props, archive, icon):
    """Update row properties / archive state."""
    api = api_or_die()
    pid = parse_id(page_ref)
    blk = api.block(pid)
    ops: list[dict] = []
    if props:
        if blk.get("parent_table") == "collection":
            coll = api.records("collection", [blk["parent_id"]])[blk["parent_id"]]
            sch = schema_by_name(coll)
        else:
            sch = {"Title": ("title", "title")}
        values = {}
        for name, val in _parse_prop_args(props).items():
            if name not in sch:
                raise click.ClickException(f"unknown property {name!r}; known: {', '.join(sorted(sch))}")
            prop_id, ptype = sch[name]
            values[prop_id] = coerce_segments(val, ptype)
        ops.append(prop_op(pid, values, api.space_id))
    if archive is not None:
        ops.append(op("block", pid, [], "update", {"alive": not archive}, api.space_id))
    if icon:
        ops.append(op("block", pid, ["format", "page_icon"], "set", icon, api.space_id))
    if not ops:
        raise click.ClickException("nothing to update")
    ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    api.transact(ops)
    click.echo(f"updated {page_url(pid)}")


def _replace_section(api: Api, pid: str, heading: str, md: str) -> None:
    tables = api.load_page(pid)
    blks = tables.get("block", {})
    root = blks.get(pid, {})
    hid, parent, kids = find_section(list(root.get("content") or []), blks, heading)
    if not hid:
        preview = "\n".join(render_page_body(api, pid, 3).splitlines()[:40])
        raise click.ClickException(f"no heading matching {heading!r}\n---\n{preview}")
    parent_id = pid if parent == "page" else parent
    keep = {"collection_view", "collection_view_page", "copy_indicator"}
    ops: list[dict] = []
    for cid in kids:
        c = blks.get(cid) or {}
        if c.get("type") in keep:
            continue
        ops.append(op("block", cid, [], "update", {"alive": False}, api.space_id))
        ops.append(op("block", parent_id, ["content"], "listRemove", {"id": cid}, api.space_id))
    child_ops, top = blocks_to_ops(api, md_to_v3_blocks(md), parent_id)
    # blocks_to_ops appends at the end; move new top-level blocks after the heading.
    for bid in reversed(top):
        child_ops.append(op("block", parent_id, ["content"], "listRemove", {"id": bid}, api.space_id))
        child_ops.append(op("block", parent_id, ["content"], "listAfter", {"id": bid, "after": hid}, api.space_id))
    ops += child_ops
    ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    api.transact(ops)
    click.echo(f"replaced section {heading!r} ({len(top)} block(s))")


@cli.command(epilog="\b\nExamples:\n  notion edit 1234567890abcdef1234567890abcdef \"1,296,000\" \"1,335,000\"\n  notion edit 1234567890abcdef1234567890abcdef -- \"- [ ] ship it\" \"- [ ] ship it by Friday\"\n  notion edit 1234567890abcdef1234567890abcdef --section \"What\" --md what.md\n  notion edit 1234567890abcdef1234567890abcdef \"draft\" \"final\" --all")
@click.argument("page_ref")
@click.argument("old", required=False)
@click.argument("new", required=False)
@click.option("--all", "replace_all", is_flag=True, help="replace every match (default: must be unique)")
@click.option("--section", "section", help="replace the body under this heading")
@click.option("--md", "md_file", help="markdown for --section ('-' = stdin)")
@click.option("--body", help="inline markdown for --section")
def edit(page_ref, old, new, replace_all, section, md_file, body):
    """Search-and-replace text inside a page's blocks.

    Replacement happens inside individual text segments so formatting and
    mentions elsewhere in the block are preserved; a match spanning a
    formatting boundary is reported instead of mangled.

    All block properties are searched, not just `title` — so table cells
    match. If `old` is a snippet of the table as `page --write` renders it (GFM),
    the table is rewritten (insert/delete/update rows) to match `new`.
    Mentions match as `page` renders them (`@Ada`). Prefer --section over
    guessing the current paragraph; on no match, edit prints a short preview.
    """
    api = api_or_die()
    pid = parse_id(page_ref)
    if section:
        _replace_section(api, pid, section, _read_md(md_file, body))
        return
    if old is None or new is None:
        raise click.ClickException("edit needs OLD NEW, or --section with --md/--body")
    tables = api.load_page(pid)
    blks = tables.get("block", {})
    names = _name_map(tables)
    hits, whole, spanning = property_text_matches(blks, old, names=names)
    if spanning:
        ids = [bid for bid, _ in spanning]
        raise click.ClickException(f"match spans formatting boundaries in block(s) {', '.join(ids)} — narrow the string (see `blocks`)")
    targets = hits + whole
    if targets:
        if len(targets) > 1 and not replace_all:
            for bid, key in targets:
                click.echo(f"match in {bid} ({blks[bid]['type']}.{key})", err=True)
            raise click.ClickException(f"{len(targets)} matches — pass --all or narrow the string")
        ops = []
        for bid, key in targets:
            segs = blks[bid]["properties"][key]
            if (bid, key) in whole:
                new_segs = md_to_segments(new)
            else:
                new_segs = replace_in_segments(segs, old, new)
            new_segs, mention_ops = native_mentions(api, new_segs, bid)
            ops += mention_ops
            ops.append(segments_op(blks[bid], key, new_segs, api.space_id))
            ops.append(op("block", bid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
        api.transact(ops)
        invalidate_bodies([pid])
        click.echo(f"replaced in {len(targets)} block(s)")
        return

    table_hits: list[tuple[str, dict, str, int]] = []
    for bid, b in blks.items():
        if b.get("type") != "table" or not b.get("alive", True):
            continue
        # Writeable render so mentions/link chips round-trip as `@page(id)`, `@user(id)`,
        # `@[label](url)` through md_to_segments instead of degrading to plain links.
        rendered = "\n".join(_render_table(api, b, blks, names, "", writeable=True))
        n = rendered.count(old)
        if n:
            table_hits.append((bid, b, rendered, n))
    if not table_hits:
        preview = "\n".join(render_page_body(api, pid, 3).splitlines()[:40])
        raise click.ClickException(f"no match\n---\n{preview}")
    total = sum(n for *_, n in table_hits)
    if total > 1 and not replace_all:
        for bid, b, _, n in table_hits:
            click.echo(f"match in table {bid} ({n}x)", err=True)
        raise click.ClickException(f"{total} matches — pass --all or narrow the string")
    ops = []
    n_tables = 0
    for bid, b, rendered, n in table_hits:
        parsed = apply_table_md_replace(rendered, old, new, replace_all=replace_all)
        ops += table_replace_row_ops(api, b, blks, parsed["rows"])
        n_tables += 1
    ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    api.transact(ops)
    click.echo(f"replaced table markdown in {n_tables} table(s)")


def rewrite_page_body(api: Api, pid: str, md: str, *, force: bool = False) -> int:
    """Replace a page's body with markdown. Returns new top-level block count."""
    tables = api.load_page(pid)
    blks = tables.get("block", {})
    root = blks.get(pid, {})
    keep = set() if force else {"collection_view", "collection_view_page", "copy_indicator"}
    ops: list[dict] = []
    for cid in list(root.get("content") or []):
        c = blks.get(cid) or {}
        if c.get("type") in keep:
            continue
        ops.append(op("block", cid, [], "update", {"alive": False}, api.space_id))
        ops.append(op("block", pid, ["content"], "listRemove", {"id": cid}, api.space_id))
    child_ops, top = blocks_to_ops(api, md_to_v3_blocks(md), pid)
    ops += child_ops
    ops.append(op("block", pid, [], "update", {"last_edited_time": now_ms()}, api.space_id))
    api.transact(ops)
    return len(top)


@cli.command(epilog="\b\nExamples:\n  notion rewrite 1234567890abcdef1234567890abcdef --md body.md\n  notion rewrite 1234567890abcdef1234567890abcdef --md -")
@click.argument("page_ref")
@click.option("--md", "md_file", help="markdown file ('-' = stdin)")
@click.option("--body", help="inline markdown")
@click.option("--force", is_flag=True, help="also remove collection embeds")
def rewrite(page_ref, md_file, body, force):
    """Replace a page's body with markdown. Keeps the page and its properties."""
    api = api_or_die()
    pid = parse_id(page_ref)
    n = rewrite_page_body(api, pid, _read_md(md_file, body), force=force)
    click.echo(f"rewrote {page_url(pid)} ({n} block(s))")


def trash_block(api: Api, block_ref: str) -> str:
    """Regular user delete: move to trash. Never permanently deletes."""
    bid = parse_id(block_ref)
    b = api.block(bid)
    ops = [
        op("block", bid, [], "update", {"alive": False}, api.space_id),
        op("block", bid, [], "update", {"last_edited_time": now_ms()}, api.space_id),
    ]
    if b.get("parent_table") == "block":
        ops.append(op("block", b["parent_id"], ["content"], "listRemove", {"id": bid}, api.space_id))
    api.transact(ops)
    invalidate_block_ancestry(api, bid, b)
    return bid


@cli.command(epilog="\b\nExamples:\n  notion delete 1234567890abcdef1234567890abcdef")
@click.argument("page_ref")
def delete(page_ref):
    """Move a page to trash (regular delete). Recoverable. Never hard-deletes."""
    api = api_or_die()
    bid = trash_block(api, page_ref)
    click.echo(f"trashed {page_url(bid)}")


@cli.command(name="delete-block", epilog="\b\nExamples:\n  notion delete-block 12345678-90ab-cdef-1234-567890abcdef")
@click.argument("block_ref")
def delete_block(block_ref):
    """Move a block to trash (alive=false + detach). Recoverable. Never hard-deletes."""
    api = api_or_die()
    trash_block(api, block_ref)
    click.echo("trashed")


def check_ops(bid: str, uncheck: bool, space_id: str) -> list[dict]:
    """Ops that set a to-do's `checked` property; `updateBlockPropertyValue`
    because CRDT to-dos reject a raw `set` on `properties.checked`."""
    return [
        prop_op(bid, {"checked": [["No" if uncheck else "Yes"]]}, space_id),
        op("block", bid, [], "update", {"last_edited_time": now_ms()}, space_id),
    ]


@cli.command(epilog="\b\nExamples:\n  notion check 12345678-90ab-cdef-1234-567890abcdef\n  notion check 12345678-90ab-cdef-1234-567890abcdef --uncheck")
@click.argument("block_ref")
@click.option("--uncheck", is_flag=True, help="clear the checkbox instead of setting it")
def check(block_ref, uncheck):
    """Set or clear a to-do block's checkbox (find the block id via `blocks <page>`).

    Only touches the `checked` property — unlike --section or a table-md
    rewrite, this never recreates the block, so it's the right tool for
    flipping one checkbox without disturbing its siblings' history.
    """
    api = api_or_die()
    bid = parse_id(block_ref)
    b = api.block(bid)
    if b.get("type") != "to_do":
        raise click.ClickException(f"block {bid} is type {b.get('type')!r}, not a to_do")
    api.transact(check_ops(bid, uncheck, api.space_id))
    invalidate_block_ancestry(api, bid, b)
    click.echo(f"{'unchecked' if uncheck else 'checked'} {bid}")


@cli.command(epilog="\b\nExamples:\n  notion comment 1234567890abcdef1234567890abcdef \"done, see @page(1234567890abcdef1234567890abcd00)\"\n  notion comment 1234567890abcdef1234567890abcdef \"answered\" --discussion 12345678-90ab-cdef-1234-567890abcdef")
@click.argument("page_ref")
@click.argument("text")
@click.option("--discussion", "discussion_id", help="reply into an existing discussion id")
def comment(page_ref, text, discussion_id):
    """Add a comment (new page-level discussion, or reply with --discussion)."""
    api = api_or_die()
    pid = parse_id(page_ref)
    cid = str(uuidlib.uuid4())
    ops: list[dict] = []
    if not discussion_id:
        discussion_id = str(uuidlib.uuid4())
        ops.append(
            op("discussion", discussion_id, [], "set",
               {"id": discussion_id, "parent_id": pid, "parent_table": "block", "resolved": False,
                "space_id": api.space_id, "version": 1, "comments": [cid]}, api.space_id)
        )
        ops.append(op("block", pid, ["discussions"], "listAfter", {"id": discussion_id}, api.space_id))
    else:
        ops.append(op("discussion", discussion_id, ["comments"], "listAfter", {"id": cid}, api.space_id))
    ops.insert(0, op("comment", cid, [], "set",
                     {"id": cid, "parent_id": discussion_id, "parent_table": "discussion", "text": md_to_segments(text),
                      "space_id": api.space_id, "alive": True, "version": 1,
                      "created_by_table": "notion_user", "created_by_id": api.user_id,
                      "last_edited_by_table": "notion_user", "last_edited_by_id": api.user_id,
                      "created_time": now_ms(), "last_edited_time": now_ms()},
                     api.space_id))
    api.transact(ops)
    click.echo(f"comment {cid} added (discussion {discussion_id})")


@cli.command(name="resolve-discussion", epilog="\b\nExamples:\n  notion resolve-discussion 12345678-90ab-cdef-1234-567890abcdef\n  notion resolve-discussion 12345678-90ab-cdef-1234-567890abcdef --reopen")
@click.argument("discussion_id")
@click.option("--reopen", is_flag=True, help="mark unresolved instead of resolved")
def resolve_discussion(discussion_id, reopen):
    """Mark a comment discussion resolved, or unresolved with --reopen.

    Takes a discussion id as printed by `comments <page>` (the `discussion
    <id> [OPEN|resolved]` line), not a comment id.
    """
    api = api_or_die()
    did = parse_id(discussion_id)
    ops = [op("discussion", did, ["resolved"], "set", not reopen, api.space_id)]
    api.transact(ops)
    click.echo(f"{'reopened' if reopen else 'resolved'} discussion {did}")


@cli.command("auth-status", epilog="\b\nExamples:\n  notion auth-status\n  notion auth-status --json")
@click.option("--json", "as_json", is_flag=True, help="Return credential metadata without secrets.")
def auth_status(as_json: bool) -> None:
    """Inspect vault synchronization. Example: auth-status --json."""
    metadata = auth_broker("status") or {
        "connector": "notion", "account": "default", "source": "unavailable",
        "configured": False, "pending": False, "last_sync": None,
    }
    metadata["legacy_available"] = CONFIG_PATH.exists()
    if CONFIG_PATH.with_suffix(".pending").exists():
        metadata.update(source="pending", pending=True, configured=CONFIG_PATH.exists())
    click.echo(json.dumps(metadata) if as_json else
               f"{metadata['source']}; pending={metadata['pending']}; local={metadata['legacy_available']}")


@cli.command("auth-sync", epilog="\b\nExamples:\n  notion auth-sync")
def auth_sync() -> None:
    """Retry pending vault sync or import local credentials. Example: auth-sync."""
    # Broker pending data is newer than any compatibility copy.
    config = vault_config()
    if not config and CONFIG_PATH.exists():
        config = json.loads(CONFIG_PATH.read_text())
    if not config:
        raise click.ClickException("No credentials available to synchronize; run `notion login`.")
    metadata = auth_broker("save", config)
    if not metadata:
        raise click.ClickException("Credential broker unavailable; local login is preserved.")
    if metadata.get("source") == "vault" and not metadata.get("pending"):
        CONFIG_PATH.with_suffix(".pending").unlink(missing_ok=True)
    click.echo(json.dumps(metadata))
    if metadata.get("pending"):
        raise click.exceptions.Exit(3)


def public_api_or_none():
    """PAT client when one is stored; agents themselves use the session."""
    from agent_iac import PublicApi
    try:
        return PublicApi(load_config())
    except click.ClickException:
        return None


def _read_instruction_page(api: Api, page_id: str) -> str:
    blk = api.block(page_id)
    return render_page_body(
        api, page_id, 6, writeable=True, last_edited_time=blk.get("last_edited_time"),
    )


def _index_live_agents(agents: list[dict]) -> tuple[dict[str, dict], dict[str, list[str]]]:
    by_id = {a["id"]: a for a in agents if a.get("id")}
    by_name: dict[str, list[str]] = {}
    for a in agents:
        name = a.get("name")
        if name and a.get("id"):
            by_name.setdefault(name, []).append(a["id"])
    return by_id, by_name


@cli.group("agents", epilog="\b\nExamples:\n  notion agents list\n  notion agents get https://app.notion.com/agent/1234567890abcdef1234567890abcdef\n  notion agents plan agents/")
def agents_cmd():
    """List, create, export, and apply Custom Agent settings (session cookie).

    Same `token_v2` as pages: the web client stores agents as `workflow`
    records. Creates agents and writes name, model, connections, triggers,
    status, and the instructions page. credit_limit still needs a PAT.
    """


@agents_cmd.command("list", epilog="\b\nExamples:\n  notion agents list\n  notion agents list --query triage --json")
@click.option("--query", "q", default=None, help="case-insensitive name/description substring")
@click.option("--all-types", is_flag=True, help="include autofill agents, not just custom_agent")
@click.option("--include-deleted", is_flag=True)
@click.option("--json", "as_json", is_flag=True)
def agents_list(q, all_types, include_deleted, as_json):
    """List Custom Agents the session can see. One compact line each."""
    from agent_iac import format_agent_line, list_session_agents

    rows = list_session_agents(api_or_die(), query=q, include_deleted=include_deleted)
    _ = all_types  # session list is custom agents only
    if as_json:
        click.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for row in rows:
        click.echo(format_agent_line(row))


@agents_cmd.command("get", epilog="\b\nExamples:\n  notion agents get https://app.notion.com/agent/1234567890abcdef1234567890abcdef\n  notion agents get 1234567890abcdef1234567890abcdef --json")
@click.argument("ref")
@click.option("--json", "as_json", is_flag=True)
@click.option("--raw", is_flag=True, help="untouched retrieve-agent JSON")
@click.option("--verbose/--no-verbose", default=True, show_default=True)
def agents_get(ref, as_json, raw, verbose):
    """Show one Custom Agent. Accepts an id or https://app.notion.com/agent/… URL."""
    from agent_iac import format_agent_text, get_session_agent, get_workflow_record, parse_agent_id

    api = api_or_die()
    aid = parse_agent_id(ref, parse_id)
    if raw:
        click.echo(json.dumps(get_workflow_record(api, aid), ensure_ascii=False, indent=2))
        return
    agent = get_session_agent(api, aid)
    _ = verbose
    if as_json:
        click.echo(json.dumps(agent, ensure_ascii=False, indent=2))
        return
    instructions = None
    page_id = agent.get("instructions_page_id")
    if page_id:
        try:
            instructions = _read_instruction_page(api, page_id)
        except click.ClickException as exc:
            log.warning("could not read instructions page %s: %s", page_id, exc)
    click.echo(format_agent_text(agent, instructions=instructions))


def _export_agents(dest: Path, refs: tuple[str, ...], query: str | None, all_types: bool) -> None:
    from agent_iac import (
        agent_to_manifest,
        dump_yaml,
        load_agent_state,
        normalize_md,
        get_session_agent,
        list_session_agents,
        parse_agent_id,
        save_agent_state,
        unique_slug,
    )

    dest.mkdir(parents=True, exist_ok=True)
    api = api_or_die()
    _ = all_types
    if refs:
        agents = [get_session_agent(api, parse_agent_id(r, parse_id)) for r in refs]
    else:
        agents = list_session_agents(api, query=query)
    state = load_agent_state(dest)
    id_to_slug = {v.get("id"): k for k, v in state.get("agents", {}).items() if isinstance(v, dict) and v.get("id")}
    used: set[str] = set()
    for agent in agents:
        aid = agent.get("id")
        slug = id_to_slug.get(aid) or unique_slug(agent.get("name") or aid or "agent", used)
        used.add(slug)
        md = None
        md_name = None
        page_id = agent.get("instructions_page_id")
        if page_id:
            try:
                md = _read_instruction_page(api, page_id)
            except click.ClickException as exc:
                log.warning("could not read instructions page %s: %s", page_id, exc)
        if md is not None:
            md_name = f"{slug}.md"
            (dest / md_name).write_text(normalize_md(md), encoding="utf-8")
        dump_yaml(dest / f"{slug}.yaml", agent_to_manifest(agent, slug, md_name))
        state.setdefault("agents", {})[slug] = {
            "id": aid,
            "instructions_page_id": page_id,
            "name": agent.get("name"),
        }
        click.echo(f"exported {slug}\t{aid}")
    save_agent_state(dest, state)
    click.echo(f"saved in {dest.resolve()}")


@agents_cmd.command("export", epilog="\b\nExamples:\n  notion agents export agents/\n  notion agents export agents/ --id https://app.notion.com/agent/1234567890abcdef1234567890abcdef")
@click.argument("dest", type=click.Path(), required=False)
@click.option("--id", "refs", multiple=True, help="restrict to these agent ids/URLs (repeatable)")
@click.option("--query", "q", default=None)
@click.option("--all-types", is_flag=True)
def agents_export(dest, refs, q, all_types):
    """Write live agent settings to DEST (default ~/Downloads/Notion/agents) as yaml + instruction markdown."""
    _export_agents(Path(dest).expanduser() if dest else AGENTS_DIR, refs, q, all_types)


@agents_cmd.command("pull", epilog="\b\nExamples:\n  notion agents pull agents/\n  notion agents pull agents/ --query triage")
@click.argument("dest", type=click.Path(), required=False)
@click.option("--id", "refs", multiple=True)
@click.option("--query", "q", default=None)
@click.option("--all-types", is_flag=True)
def agents_pull(dest, refs, q, all_types):
    """Refresh manifests from live (alias for export)."""
    _export_agents(Path(dest).expanduser() if dest else AGENTS_DIR, refs, q, all_types)


def _plan_from_dir(src: Path):
    from agent_iac import (
        format_diffs,
        iter_manifest_paths,
        get_session_agent,
        list_session_agents,
        load_agent_state,
        load_manifest,
        plan_agent,
        resolve_live_id,
    )

    paths = iter_manifest_paths(src)
    if not paths:
        raise click.ClickException(f"no .yaml/.yml manifests in {src}")
    api = api_or_die()
    listed = list_session_agents(api, include_deleted=True)
    live_by_id, live_by_name = _index_live_agents(listed)
    state = load_agent_state(src if src.is_dir() else src.parent)
    planned = []
    for path in paths:
        spec, desired_md = load_manifest(path)
        aid = resolve_live_id(spec, state, live_by_id, live_by_name)
        live = None
        live_md = None
        if aid:
            live = get_session_agent(api, aid)
            page_id = live.get("instructions_page_id")
            if page_id:
                try:
                    live_md = _read_instruction_page(api, page_id)
                except click.ClickException as exc:
                    log.warning("could not read instructions page %s: %s", page_id, exc)
        diffs = plan_agent(spec, live, desired_md, live_md)
        planned.append((spec.get("slug") or path.stem, aid, spec, desired_md, live, diffs))
        click.echo(format_diffs(spec.get("slug") or path.stem, aid, diffs))
    return planned


@agents_cmd.command("plan", epilog="\b\nExamples:\n  notion agents plan agents/")
@click.argument("src", type=click.Path(exists=True))
def agents_plan(src):
    """Diff desired-state yaml in SRC against live agents. No writes."""
    _plan_from_dir(Path(src))


@agents_cmd.command("apply", epilog="\b\nExamples:\n  notion agents apply agents/")
@click.argument("src", type=click.Path(exists=True))
def agents_apply(src):
    """Create agents and apply settings (name, model, connections, triggers, status, instructions).

    credit_limit still needs a PAT. Soft-delete is not done here.
    """
    from agent_iac import (
        WORKFLOW_DATA_PATH,
        agent_url,
        load_agent_state,
        new_workflow_records,
        save_agent_state,
        workflow_write_value,
    )

    api = api_or_die()
    public = public_api_or_none()
    src_path = Path(src)
    planned = _plan_from_dir(src_path)
    state_dir = src_path if src_path.is_dir() else src_path.parent
    state = load_agent_state(state_dir)
    applied = 0
    skipped = 0
    for slug, aid, spec, desired_md, live, diffs in planned:
        for d in diffs:
            if d.field == "agent" and d.action == "create":
                aid = spec.get("id") or str(uuidlib.uuid4())
                page_id = str(uuidlib.uuid4())
                wf, page = new_workflow_records(
                    workflow_id=aid, page_id=page_id, space_id=api.space_id,
                    user_id=api.user_id, spec=spec, now=now_ms(),
                )
                api.transact([
                    op("workflow", aid, [], "set", wf, api.space_id),
                    op("block", page_id, [], "set", page, api.space_id),
                ])
                live = {**(live or {}), "id": aid, "instructions_page_id": page_id}
                spec["id"] = aid
                state.setdefault("agents", {})[slug] = {
                    "id": aid, "instructions_page_id": page_id, "name": spec.get("name"),
                }
                save_agent_state(state_dir, state)
                click.echo(f"created {slug}\t{agent_url(aid)}")
                applied += 1
                continue
            if d.action == "noop":
                continue
            if d.action in {"unsupported", "skip"}:
                skipped += 1
                continue
            if d.field in WORKFLOW_DATA_PATH:
                if not aid:
                    raise click.ClickException(f"{slug}: no live agent id to update {d.field}")
                api.transact([
                    op("workflow", aid, WORKFLOW_DATA_PATH[d.field], "set",
                       workflow_write_value(d.field, d.after), api.space_id),
                    op("workflow", aid, [], "update", {"last_edited_time": now_ms()}, api.space_id),
                ])
                shown = d.after if d.field in {"name", "status"} else None
                click.echo(f"applied {slug}.{d.field}={shown}" if shown is not None else f"applied {slug}.{d.field}")
                applied += 1
            elif d.field == "credit_limit":
                if public is None:
                    click.echo(f"skipped {slug}.credit_limit — needs `notion auth --pat`")
                    skipped += 1
                    continue
                public.set_credit_limit(aid, d.after)
                click.echo(f"applied {slug}.credit_limit={d.after}")
                applied += 1
            elif d.field == "instructions":
                page_id = (live or {}).get("instructions_page_id")
                if not page_id:
                    raise click.ClickException(f"{slug}: no instructions page to rewrite")
                n = rewrite_page_body(api, page_id, desired_md or "")
                click.echo(f"applied {slug}.instructions → {page_url(page_id)} ({n} block(s))")
                applied += 1
    save_agent_state(state_dir, state)
    click.echo(f"applied {applied} change(s); skipped {skipped} unsupported/hidden")


if __name__ == "__main__":
    cli()
