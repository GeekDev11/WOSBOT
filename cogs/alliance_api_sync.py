"""Player Sync: keeps member names, levels, kingdoms, power and pictures current from a player-data API."""
import asyncio
import csv
import io
import json
import re
import logging
import sqlite3
import threading
import time
import uuid
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp
import discord
from discord.ext import commands, tasks

from .alliance_member_edit import apply_member_edit, enqueue_catchups, new_member_name, parse_power
from .bot_level_mapping import format_furnace_level, parse_furnace_level, parse_state
from .gift_redemption import apply_removals, auto_remove_on, maybe_remove_transferred_member, rate_limit_delay
from . import gift_state_resolver
from .gift_state_resolver import _put_setting, _settings, left_alliance_state
from .permission_handler import PermissionManager
from .pimp_my_bot import count_text, theme, menu_timeout
from .process_queue import PLAYER_SYNC, PreemptedException
from .wos_observations import save_observation
from . import player_sync_history

logger = logging.getLogger('alliance')


# --- Profile: which API to call and where each player field sits in its JSON ----------

FIELDS = {
    "name": "nickname",
    "level": "furnace_lv",
    "kingdom": "kid",
    "power": "power",
    "avatar": "avatar_url",
}
PER_MINUTE_MAX = 600
PER_DAY_MAX = 1_000_000
PLAYER_ID_PLACEHOLDERS = ("{id}", "{fid}")
LIMIT_LABELS = {"per_minute": "Requests per minute", "per_day": "Requests per day"}
NOT_A_PROFILE = "That doesn't look like a Player Sync setup file. Paste the whole file, from the first { to the last }."

DEFAULT_PROFILE = {
    "base_url": "",
    "player_path": "",
    "auth_header": "Authorization",
    "per_minute": 30,
    "per_day": 1000,
    "fields": {name: "" for name in FIELDS},
}


def normalise(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    profile = {key: raw.get(key, default) for key, default in DEFAULT_PROFILE.items() if key != "fields"}
    fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
    profile["fields"] = {name: fields.get(name) or "" for name in FIELDS}
    return profile


def problems(profile: dict) -> list[str]:
    found = []
    base_url = profile.get("base_url")
    if not isinstance(base_url, str) or (base_url and not base_url.startswith(("http://", "https://"))):
        found.append("The base URL must start with http:// or https://.")
    player_path = profile.get("player_path")
    if not isinstance(player_path, str) or (player_path and not any(p in player_path for p in PLAYER_ID_PLACEHOLDERS)):
        found.append("Put {id} in the player path where the player ID goes.")
    for key, maximum in (("per_minute", PER_MINUTE_MAX), ("per_day", PER_DAY_MAX)):
        value = profile.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
            found.append(f"{LIMIT_LABELS[key]} must be a whole number from 1 to {maximum}.")
    header = profile.get("auth_header")
    if not isinstance(header, str) or not header.strip() or any(c in header for c in ": \t\r\n"):
        found.append("The header name needs to be a single word, without spaces or colons.")
    fields = profile.get("fields")
    if not isinstance(fields, dict) or any(not isinstance(fields.get(name, ""), str) for name in FIELDS):
        found.append("Each field path must be text, like player.nick_name.")
    return found


def missing_for_sync(profile: dict) -> list[str]:
    missing = []
    if not profile["base_url"]:
        missing.append("base URL")
    if not profile["player_path"]:
        missing.append("player path")
    if not any(profile["fields"].values()):
        missing.append("at least one field")
    return missing


def extract(payload, path: str):
    if not path:
        return None
    node = payload
    for part in path.split("."):
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
        if node is None:
            return None
    return node


def _whole(value) -> str:
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def convert(field: str, value):
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    if field == "name":
        return str(value).strip() or None
    if field == "level":
        return parse_furnace_level(_whole(value))
    if field == "kingdom":
        return parse_state(_whole(value))
    if field == "power":
        return parse_power(_whole(value))
    url = str(value).strip()
    return url if url.startswith(("http://", "https://")) else None


def read_player(payload, profile: dict) -> dict:
    values = {}
    for name, column in FIELDS.items():
        value = convert(name, extract(payload, profile["fields"][name]))
        if value is not None:
            values[column] = value
    return values


def export_profile(profile: dict) -> str:
    return json.dumps(normalise(profile), indent=2)


def import_profile(text: str):
    try:
        raw = json.loads(text)
    except ValueError:
        return None, NOT_A_PROFILE
    if not isinstance(raw, dict):
        return None, NOT_A_PROFILE
    profile = normalise(raw)
    found = problems(profile)
    if found:
        return None, " ".join(found)
    return profile, None


# Some APIs hold a request up to 90 seconds while they refresh stale player data.
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=100)


@dataclass
class FetchResult:
    status: int
    payload: object = None
    retry_after: float | None = None


def ensure_whiteoutstats_base(profile: dict) -> dict:
    """Request the same base membership fields as /check in the existing call.

    Do not change custom providers or overwrite the saved API configuration.
    """
    base = urlsplit(str(profile.get("base_url") or ""))
    if base.hostname != "api.whiteoutstats.com":
        return profile
    parsed = urlsplit(str(profile["player_path"]))
    query = parse_qsl(parsed.query, keep_blank_values=True)
    includes = []
    others = []
    for key, value in query:
        if key.lower() == "include":
            includes.extend(part.strip() for part in value.split(",") if part.strip())
        else:
            others.append((key, value))
    sections = ["base", *(section for section in includes if section != "base")]
    others.append(("include", ",".join(dict.fromkeys(sections))))
    updated = dict(profile)
    updated["player_path"] = urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path, urlencode(others), parsed.fragment))
    return updated


def player_url(profile: dict, fid) -> str:
    # One request per chief, with base included for reliable alliance tracking.
    profile = ensure_whiteoutstats_base(profile)
    path = profile["player_path"].lstrip("/")
    for placeholder in PLAYER_ID_PLACEHOLDERS:
        path = path.replace(placeholder, str(int(fid)))
    return f"{profile['base_url'].rstrip('/')}/{path}"


async def fetch_player(session: aiohttp.ClientSession, profile: dict, key: str, fid) -> FetchResult:
    return await _fetch_player_url(session, profile, key, player_url(profile, fid))


async def fetch_player_stats(session: aiohttp.ClientSession, profile: dict, key: str, fid) -> FetchResult:
    """Power breakdown endpoint; never send credentials to a different provider."""
    if urlsplit(str(profile.get("base_url") or "")).hostname != "api.whiteoutstats.com":
        return FetchResult(404)
    url = f"https://api.whiteoutstats.com/v1/players/{int(fid)}/stats?wait=20"
    return await _fetch_player_url(session, profile, key, url)


async def _fetch_player_url(session: aiohttp.ClientSession, profile: dict, key: str, url: str) -> FetchResult:
    headers = {"Accept": "application/json"}
    if key:
        headers[profile["auth_header"]] = key
    try:
        async with session.get(url, headers=headers, timeout=REQUEST_TIMEOUT) as response:
            if response.status == 429:
                return FetchResult(429, retry_after=rate_limit_delay(response))
            if response.status != 200:
                return FetchResult(response.status)
            try:
                return FetchResult(200, await response.json(content_type=None))
            except ValueError:
                return FetchResult(200)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return FetchResult(0)


# --- Storage: settings, the daily request count and when members last synced ----------

USERS_DB = 'db/users.sqlite'
SETTINGS_DB = 'db/settings.sqlite'
INTERVAL_DEFAULT_HOURS = 24
INTERVAL_MIN_HOURS = 1
INTERVAL_MAX_HOURS = 720
KEEP_MINUTES_DEFAULT = 5
KEEP_MINUTES_MIN = 1
KEEP_MINUTES_MAX = 1440


def _json_dict(value) -> dict:
    try:
        value = json.loads(value or "")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _datetime(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _int_or(default):
    def parse(value) -> int:
        try:
            return int(value or default)
        except ValueError:
            return default
    return parse


def _int_within(low, high, unit):
    def check(value: int) -> int:
        if not low <= value <= high:
            raise ValueError(f"must be {low}-{high} {unit}")
        return value
    return check


def _flag(on: bool) -> str:
    return '1' if on else '0'


# name: (settings key, read the stored text, value to store)
SETTINGS = {
    "profile": ('api_sync_profile', lambda value: normalise(_json_dict(value)),
                lambda profile: json.dumps(normalise(profile))),
    "key": ('api_sync_key', lambda value: value or "", str.strip),
    "enabled": ('api_sync_enabled', lambda value: value == '1', _flag),
    "interval": ('api_sync_interval_hours', _int_or(INTERVAL_DEFAULT_HOURS),
                 _int_within(INTERVAL_MIN_HOURS, INTERVAL_MAX_HOURS, "hours")),
    "last_run": ('api_sync_last_run', _json_dict, json.dumps),
    "last_queued": ('api_sync_last_queued', _datetime, datetime.isoformat),
    "last_daily_date": ('api_sync_last_daily_date', lambda value: value or "", str),
    "budget": ('api_sync_budget', _json_dict, json.dumps),
    "autodelete": ('api_sync_autodelete', lambda value: value == '1', _flag),
    "keep_minutes": ('api_sync_keep_minutes', _int_or(KEEP_MINUTES_DEFAULT),
                     _int_within(KEEP_MINUTES_MIN, KEEP_MINUTES_MAX, "minutes")),
}


def load_settings(*names) -> dict:
    stored = _settings(*(SETTINGS[name][0] for name in names))
    return {name: SETTINGS[name][1](stored.get(SETTINGS[name][0])) for name in names}


def load_setting(name):
    return load_settings(name)[name]


def save_setting(name, value) -> None:
    key, _, to_text = SETTINGS[name]
    _put_setting(key, to_text(value))


def load_connection():
    """Read the configured connection; API tier is verified independently."""
    settings = load_settings("profile", "key")
    return settings["profile"], settings["key"]



def mask_key(key: str) -> str:
    if not key:
        return "not set"
    return f"••••{key[-4:]}" if len(key) > 8 else "set"


def syncs_names() -> bool:
    """True when Auto Sync is on and keeps names up to date."""
    settings = load_settings("enabled", "profile")
    profile = settings["profile"]
    return settings["enabled"] and not missing_for_sync(profile) and bool(profile["fields"]["name"])


def used_today(budget: dict, today: str) -> int:
    return int(budget.get('used', 0)) if budget.get('date') == today else 0


_BUDGET_LOCK = threading.Lock()


def take_request(today: str, per_day=None) -> bool:
    """Counts one request on one settings connection; False, uncounted, once `per_day` are used today."""
    key = SETTINGS["budget"][0]
    with _BUDGET_LOCK, closing(sqlite3.connect(SETTINGS_DB, timeout=30.0)) as conn:
        row = conn.execute("SELECT setting_value FROM bot_global_settings WHERE setting_key = ?", (key,)).fetchone()
        used = used_today(_json_dict(row[0] if row else None), today)
        if per_day is not None and used >= per_day:
            return False
        conn.execute("INSERT OR REPLACE INTO bot_global_settings (setting_key, setting_value) VALUES (?, ?)",
                     (key, json.dumps({'date': today, 'used': used + 1})))
        conn.commit()
        return True


def budget_spent() -> bool:
    """True when the API is set up and today's request limit is used up; a failed read counts as not."""
    try:
        settings = load_settings("profile", "budget")
        profile = settings["profile"]
        return api_available(profile) and used_today(settings["budget"], utc_today()) >= profile["per_day"]
    except Exception as e:
        logger.warning(f"Player Sync: could not read the API request count: {e}")
        return False


def members_to_sync(alliance_id=None, before=None) -> list:
    where, params = "alliance IS NOT NULL AND alliance != ''", ()
    if alliance_id is not None:
        where, params = "alliance = ?", (str(alliance_id),)
    if before is not None:
        where, params = f"{where} AND (api_synced_at IS NULL OR api_synced_at < ?)", params + (before,)
    with closing(sqlite3.connect(USERS_DB, timeout=30.0)) as conn:
        return conn.execute(
            f"SELECT fid, alliance FROM users WHERE {where} "
            f"ORDER BY api_synced_at IS NOT NULL, api_synced_at, fid", params).fetchall()


@contextmanager
def _users(conn=None):
    """`conn`, or a users.sqlite connection of its own that commits and closes."""
    if conn is not None:
        yield conn
        return
    with closing(sqlite3.connect(USERS_DB, timeout=30.0)) as own:
        yield own
        own.commit()


def mark_synced(fid, when: str, conn=None) -> None:
    with _users(conn) as users:
        users.execute("UPDATE users SET api_synced_at = ? WHERE fid = ?", (when, fid))


_SNAPSHOT = ("nickname", "furnace_lv", "kid", "power", "avatar_url")


def member_snapshot(fid, conn=None):
    with _users(conn) as users:
        row = users.execute(f"SELECT {', '.join(_SNAPSHOT)} FROM users WHERE fid = ?", (fid,)).fetchone()
    return dict(zip(_SNAPSHOT, row)) if row else None


def save_avatar(fid, url: str, conn=None) -> None:
    with _users(conn) as users:
        users.execute("UPDATE users SET avatar_url = ? WHERE fid = ?", (url, fid))


ALLIANCE_DB = 'db/alliance.sqlite'


def sync_channels() -> dict:
    with closing(sqlite3.connect(ALLIANCE_DB, timeout=30.0)) as conn:
        rows = conn.execute("SELECT alliance_id, channel_id FROM alliancesettings "
                            "WHERE channel_id IS NOT NULL AND channel_id != 0").fetchall()
    return {str(alliance_id): int(channel_id) for alliance_id, channel_id in rows}


def set_sync_channel(alliance_id, channel_id: int) -> None:
    with closing(sqlite3.connect(ALLIANCE_DB, timeout=30.0)) as conn:
        conn.execute("INSERT INTO alliancesettings (alliance_id, channel_id) VALUES (?, ?) "
                     "ON CONFLICT(alliance_id) DO UPDATE SET channel_id = excluded.channel_id",
                     (int(alliance_id), int(channel_id)))
        conn.commit()


def clear_sync_channel(alliance_id) -> None:
    with closing(sqlite3.connect(ALLIANCE_DB, timeout=30.0)) as conn:
        conn.execute("UPDATE alliancesettings SET channel_id = NULL WHERE alliance_id = ?", (int(alliance_id),))
        conn.commit()


# --- One run: fetch each member, write what changed, collect change lines -------------

STOPPED = "Stopped by an admin."
SERVER_ATTEMPTS = 3
RATE_LIMIT_RETRIES = 5
RATE_LIMIT_MAX_WAIT = 300.0
KEY_REJECTED = "The API didn't accept your key. Check it under API Key."
KEY_ERRORS = {
    401: KEY_REJECTED,
    403: KEY_REJECTED,
    402: "Your API plan doesn't cover this request. Check your account with the provider.",
}
NOT_JSON = "The API answered, but not with player data. Check the base URL and player path."
BUDGET_USED = "Today's request limit was reached. The next sync picks up where this one left off."
RATE_LIMITED = "The API asked the bot to wait too long. The next sync picks up where this one left off."
NAME_LENGTH = 40
_CHANGE_LABELS = {"name": ("Name", "nickname"), "level": ("Furnace", "furnace_lv"),
                  "state": ("State", "kid"), "power": ("Power", "power")}


@dataclass
class Transfer:
    alliance: str
    fid: int
    name: str
    kid: int
    removed: bool = False
    pending: bool = False   # new state not written yet: Auto-remove decides first


@dataclass
class RunResult:
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    checked: int = 0
    requests: int = 0
    changes: dict = field(default_factory=dict)
    kingdom_changed: list = field(default_factory=list)
    transfers: list = field(default_factory=list)
    no_data: dict = field(default_factory=dict)
    troop_summaries: dict = field(default_factory=dict)
    report_rows: dict = field(default_factory=dict)
    error: str | None = None
    stopped: str | None = None
    preempted: bool = False


def utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _LookupGate:
    """Spaces API requests by the profile's per-minute limit, across syncs and every lookup."""
    def __init__(self, sleep=asyncio.sleep, clock=time.monotonic):
        self.sleep, self.clock = sleep, clock
        self.last = None
        self._lock, self._loop = None, None

    async def wait(self, per_minute):
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._lock, self._loop = asyncio.Lock(), loop
        async with self._lock:
            if self.last is not None:
                wait = 60.0 / per_minute - (self.clock() - self.last)
                if wait > 0:
                    await self.sleep(wait)
            self.last = self.clock()


_LOOKUP_GATE = _LookupGate()


# Checking the provider's usage endpoint is free and avoids guessing subscription
# tiers from defaults. Only legacy WOSBOT limit pairs are updated automatically.
_VERIFIED_USAGE_AT = None
_VERIFIED_USAGE_LOCK = None
_VERIFIED_USAGE_LOOP = None
_VERIFIED_USAGE_INTERVAL = 300
_LEGACY_LIMIT_PAIRS = frozenset({(30, 1000), (60, 5000)})


async def _refresh_official_limits(profile):
    global _VERIFIED_USAGE_AT, _VERIFIED_USAGE_LOCK, _VERIFIED_USAGE_LOOP
    from urllib.parse import urlsplit
    try:
        if urlsplit(str(profile.get("base_url", ""))).hostname != "api.whiteoutstats.com":
            return
        if (profile.get("per_minute"), profile.get("per_day")) not in _LEGACY_LIMIT_PAIRS:
            return
        loop = asyncio.get_running_loop()
        if _VERIFIED_USAGE_LOOP is not loop:
            _VERIFIED_USAGE_LOCK, _VERIFIED_USAGE_LOOP = asyncio.Lock(), loop
        async with _VERIFIED_USAGE_LOCK:
            if (_VERIFIED_USAGE_AT is not None and
                    time.monotonic() - _VERIFIED_USAGE_AT < _VERIFIED_USAGE_INTERVAL):
                return
            _VERIFIED_USAGE_AT = time.monotonic()
            key = await asyncio.to_thread(load_setting, "key")
            if not key:
                return
            header_name = profile.get("auth_header", "X-Api-Key")
            headers = {header_name: ("Bearer " + key if header_name.lower() == "authorization" else key)}
            async with aiohttp.ClientSession() as session:
                async with session.get("https://api.whiteoutstats.com/v1/usage",
                                       headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as response:
                    if response.status != 200:
                        return
                    payload = await response.json(content_type=None)
            if not isinstance(payload, dict) or payload.get("frosty") is not True:
                return
            minute = (payload.get("minute") or {}).get("limit")
            daily = (payload.get("daily") or {}).get("limit")
            if type(minute) is not int or type(daily) is not int:
                return
            if not (1 <= minute <= PER_MINUTE_MAX and 1 <= daily <= PER_DAY_MAX):
                return
            current = await asyncio.to_thread(load_setting, "profile")
            if (current.get("per_minute"), current.get("per_day")) not in _LEGACY_LIMIT_PAIRS:
                return
            updated = dict(current, per_minute=minute, per_day=daily)
            await asyncio.to_thread(save_setting, "profile", updated)
            profile.update({"per_minute": minute, "per_day": daily})
            logger.info("Player Sync: verified Frosty API limits from provider usage endpoint")
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError,
            OSError, sqlite3.Error, KeyError):
        logger.warning("Player Sync: could not verify API entitlement; retaining configured limits")





async def _take_slot(profile, today=utc_today) -> bool:
    """Use the provider-verified Frosty allowance without overriding custom limits."""
    await _refresh_official_limits(profile)
    if not await asyncio.to_thread(take_request, today(), profile["per_day"]):
        return False
    await _LOOKUP_GATE.wait(profile["per_minute"])
    return True


def _should_stop(queue, result) -> bool:
    if queue and queue.stop_requested():
        result.stopped = STOPPED
    elif queue and queue.should_preempt():
        result.preempted = True
    return bool(result.stopped or result.preempted)


async def _fetch(fetch, fid, take_slot, sleep, result, queue):
    """The member's answer after retries, or None when the run has to end."""
    server_failures = rate_limited = 0
    while True:
        if not await take_slot():
            result.stopped = BUDGET_USED
            return None
        result.requests += 1
        answer = await fetch(fid)
        if answer.status == 429 and rate_limited < RATE_LIMIT_RETRIES:
            rate_limited += 1
            wait = 60.0 if answer.retry_after is None else answer.retry_after
            if wait > RATE_LIMIT_MAX_WAIT:
                logger.warning(f"Player Sync: API asked for a {wait:.0f}s wait, run stopped")
                result.stopped = RATE_LIMITED
                return None
            if _should_stop(queue, result):
                return None
            logger.warning(f"Player Sync: rate limited by the API, waiting {wait:.0f}s")
            await sleep(wait)
            continue
        if (answer.status == 0 or answer.status >= 500) and server_failures < SERVER_ATTEMPTS - 1:
            server_failures += 1
            await sleep(2.0 ** server_failures)
            continue
        return answer


def _show(column, value):
    if value is None:
        return "-"
    if column == "furnace_lv":
        return format_furnace_level(value)
    if column == "power":
        return f"{value:,}"
    return str(value)[:NAME_LENGTH]


def _change_line(fid, name, title, column, old, new):
    if old is None:
        return f"`{fid}` {name}: {title} set to {_show(column, new)}"
    return f"`{fid}` {name}: {title} {_show(column, old)} → {_show(column, new)}"


def _transfer_to(alliance, before, values):
    kid = values.get("kid")
    if kid is None or kid == before["kid"] or not left_alliance_state(alliance, kid):
        return None
    return kid


def _write_member(conn, fid, alliance, before, values, result):
    avatar = values.pop("avatar_url", None)
    avatar_changed = bool(avatar and avatar != before["avatar_url"])
    if avatar_changed:
        save_avatar(fid, avatar, conn)
    transfer_kid = _transfer_to(alliance, before, values)
    pending = transfer_kid is not None and auto_remove_on(alliance)
    changed = apply_member_edit(fid, nickname=values.get("nickname"), furnace_lv=values.get("furnace_lv"),
                                kid=None if pending else values.get("kid"), power=values.get("power"), conn=conn)
    name = str(before["nickname"] or fid)[:NAME_LENGTH]
    if transfer_kid is not None:
        result.transfers.append(Transfer(str(alliance), fid, name, transfer_kid, pending=pending))
    if "state" in changed:
        result.kingdom_changed.append(fid)
        if transfer_kid is not None:
            changed.remove("state")
    audit = []
    for label in changed:
        title, column = _CHANGE_LABELS[label]
        result.changes.setdefault(alliance, []).append(
            _change_line(fid, name, title, column, before[column], values[column]))
        audit.append((title, before[column], values[column]))
    if avatar_changed:
        audit.append(("Avatar picture", before["avatar_url"], avatar))
    # Transfer observations must also be recorded when state changes are held
    # for admin review, without changing home roster ownership.
    if transfer_kid is not None and pending:
        audit.append(("State transfer observed (pending)", before["kid"], transfer_kid))
    if audit:
        player_sync_history.append(
            conn, run_id=result.run_id, alliance_id=alliance, fid=fid,
            player_name=name, changes=audit,
            guild_id=player_sync_history.guild_of(alliance))
        result.report_rows.setdefault(str(alliance), []).extend(
            (fid, name, title, old, new) for title, old, new in audit)


def _apply(fid, alliance, values, result):
    with closing(sqlite3.connect(USERS_DB, timeout=30.0)) as conn:
        before = member_snapshot(fid, conn)
        if before is not None:
            _write_member(conn, fid, alliance, before, values, result)
        mark_synced(fid, utc_now(), conn)
        conn.commit()


def record_no_data(fid, alliance, result):
    """Track unavailable API profiles in Sync Log without changing member data."""
    try:
        before = member_snapshot(fid)
        name = str((before and before["nickname"]) or fid)[:NAME_LENGTH]
    except sqlite3.Error:
        name = str(fid)
    result.no_data.setdefault(str(alliance), []).append((int(fid), name))


async def _sync_member(fetch, profile, fid, alliance, take_slot, sleep, result, queue, troop_fetch=None) -> bool:
    """False when the run has to end."""
    answer = await _fetch(fetch, fid, take_slot, sleep, result, queue)
    if answer is None:
        return False
    if answer.status in KEY_ERRORS:
        result.error = KEY_ERRORS[answer.status]
        logger.error(f"Player Sync: API answered HTTP {answer.status}, run stopped")
        return False
    if answer.status == 200 and answer.payload is None:
        result.error = NOT_JSON
        logger.error("Player Sync: API answered without JSON, run stopped")
        return False
    if answer.status == 0 or answer.status >= 429:
        logger.warning(f"Player Sync: no usable answer for {fid} (HTTP {answer.status}), skipped")
        return True
    if answer.status == 200:
        await asyncio.to_thread(_apply, fid, alliance, read_player(answer.payload, profile), result)
        # Reuse this successful API response for opt-in membership monitoring.
        # This never changes users.alliance or removes anyone from the home roster.
        try:
            from . import membership_service
            await asyncio.to_thread(membership_service.observe, fid, int(alliance), answer.payload)
        except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
            logger.warning("Membership observation could not be stored for %s: %s", fid, exc)
        try:
            observed = []
            await asyncio.to_thread(save_observation, fid, answer.payload, changes_out=observed)
            player = answer.payload.get("player", {})
            name = str(player.get("nick_name") or fid)[:NAME_LENGTH] if isinstance(player, dict) else str(fid)
            rows = result.report_rows.setdefault(str(alliance), [])
            rows.extend((fid, name, report_path(path, answer.payload), old, new) for path, old, new in observed
                        if report_category(path) != "Other" and path not in {
                            "player.power", "player.nick_name", "player.furnace_level",
                            "player.kid", "player.avatar_url"})
        except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
            logger.error("Player Sync: cannot save full observation %s: %s", fid, exc)
        if troop_fetch is not None:
            try:
                await troop_fetch(fid, alliance)
            except Exception as exc:
                logger.warning("Player Sync: optional troop retrieval failed for %s: %s", fid, exc)
    else:
        logger.info(f"Player Sync: API has no data for {fid} (HTTP {answer.status})")
        # A completed Player Sync can contain HTTP 404/other no-data profiles.
        # Record this without interpreting it as a member leaving the alliance.
        try:
            from . import membership_service
            home = await asyncio.to_thread(membership_service.home_info, int(alliance))
            if home and await asyncio.to_thread(membership_service.is_enabled, home[0]):
                await asyncio.to_thread(membership_service.record_attempt,
                                        fid, int(alliance), "http_" + str(answer.status))
        except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
            logger.warning("Membership no-data diagnostic failed for %s: %s", fid, exc)
        await asyncio.to_thread(mark_synced, fid, utc_now())
        await asyncio.to_thread(record_no_data, fid, alliance, result)
    result.checked += 1
    return True


async def run_sync(fetch, profile, *, alliance_id=None, queue=None, started_at=None, reporter=None,
                   sleep=asyncio.sleep, today=utc_today, troop_fetch=None) -> RunResult:
    result = RunResult()
    missing = missing_for_sync(profile)
    if missing:
        result.error = f"Player Sync still needs the {', '.join(missing)} before it can run."
        return result
    members = await asyncio.to_thread(members_to_sync, alliance_id, started_at)
    if reporter:
        await reporter.start(Counter(str(alliance) for _, alliance in members))
    for fid, alliance in members:
        if _should_stop(queue, result):
            break
        try:
            if not await _sync_member(fetch, profile, fid, alliance, lambda: _take_slot(profile, today),
                                      sleep, result, queue, troop_fetch=troop_fetch):
                break
        except Exception as e:
            logger.warning(f"Player Sync: {fid} failed, skipped: {e}")
        if reporter:
            await reporter.advance(str(alliance))
    return result


def _write_state(fid, kid) -> bool:
    return "state" in apply_member_edit(fid, kid=kid)


async def remove_transfers(cog, result: RunResult) -> set:
    """Hands transfers to gift redemption's Auto-remove Transfers path; returns the IDs removed.
    A held-back removal keeps the old state, flagged; a pending transfer that isn't a candidate
    after all gets its new state now."""
    candidates = []
    for transfer in result.transfers:
        # Tracking-enabled servers route state changes to the review queue.
        # Never invoke the legacy auto-delete handler for those members.
        from . import membership_service
        home = await asyncio.to_thread(membership_service.home_info, int(transfer.alliance))
        if home and await asyncio.to_thread(membership_service.is_enabled, home[0]):
            if transfer.pending and await asyncio.to_thread(_write_state, transfer.fid, transfer.kid):
                result.kingdom_changed.append(transfer.fid)
            continue
        if not await maybe_remove_transferred_member(cog, transfer.fid, candidates) and transfer.pending:
            if await asyncio.to_thread(_write_state, transfer.fid, transfer.kid):
                result.kingdom_changed.append(transfer.fid)
    if not candidates:
        return set()
    removed = {fid for _, fid, _ in await apply_removals(cog, candidates)}
    for transfer in result.transfers:
        transfer.removed = transfer.fid in removed
    return removed


# --- One-off lookups for other cogs: one player, counted against the daily budget -----

def api_available(profile=None) -> bool:
    return not missing_for_sync(profile if profile is not None else load_setting("profile"))


async def api_available_async() -> bool:
    """Whether the API is set up; a failed check counts as not."""
    try:
        return await asyncio.to_thread(api_available)
    except Exception as e:
        logger.warning(f"Player Sync: could not check whether the API is set up: {e}")
        return False


NOT_SET_UP = "not_set_up"
BUDGET_SPENT = "budget_spent"
FAILED = "failed"


@dataclass(frozen=True)
class Lookup:
    """`values` when the API knew the player, else `reason`: None for unknown (404), or why it wasn't asked or failed."""
    values: dict | None = None
    reason: str | None = None

    @property
    def failed(self) -> bool:
        return self.reason == FAILED

    @property
    def kid(self):
        return (self.values or {}).get("kid")


async def lookup_player(session, fid) -> Lookup:
    try:
        profile, key = await asyncio.to_thread(load_connection)
        if not api_available(profile):
            return Lookup(reason=NOT_SET_UP)
        if not await _take_slot(profile):
            return Lookup(reason=BUDGET_SPENT)
        answer = await fetch_player(session, profile, key, fid)
        if answer.status == 200 and answer.payload is not None:
            return Lookup(read_player(answer.payload, profile))
        if answer.status == 404:
            return Lookup()
        logger.warning(f"Player Sync: lookup of {fid} gave no usable answer (HTTP {answer.status})")
    except Exception as e:
        logger.warning(f"Player Sync: lookup of {fid} failed: {e}")
    return Lookup(reason=FAILED)


async def lookup_via_bot(bot, fid) -> Lookup:
    """One player's lookup, NOT_SET_UP when Player Sync isn't loaded. Never raises."""
    cog = bot.get_cog("AllianceApiSync")
    return await cog.lookup(fid) if cog is not None else Lookup(reason=NOT_SET_UP)


class LookupBatch:
    """Lookups for a batch of adds: after the first failure the rest skip the API and `note` is logged."""
    def __init__(self, note):
        self.note, self.failed = note, False

    def record(self, lookup: Lookup):
        if lookup.failed and not self.failed:
            self.failed = True
            logger.warning(self.note)


@dataclass
class NewMember:
    nickname: str
    furnace_lv: int
    kid: int | None
    power: int | None = None
    avatar_url: str | None = None
    from_api: bool = False
    verified: bool = False


async def probe_state(bot, fid, alliance_id):
    """(kid, verified) from one probe in the alliance's state; (None, False) without Gift Codes."""
    gift_cog = bot.get_cog("GiftOperations")
    if gift_cog is None:
        return None, False
    return await gift_state_resolver.verify_add_state(gift_cog, fid, alliance_id)


async def look_up_new_member(bot, fid, alliance_id, name=None, level=None, *, probe=True, batch=None) -> NewMember:
    """A new member's name, level and state from the API, else the typed values (a typed name wins);
    without an API state, `probe` asks the game once whether they're in the alliance's state."""
    skip_api = batch is not None and batch.failed
    lookup = Lookup(reason=FAILED) if skip_api else await lookup_via_bot(bot, fid)
    if batch is not None:
        batch.record(lookup)
    api = lookup.values or {}
    member = NewMember(new_member_name((name or "").strip() or api.get("nickname"), fid),
                       api.get("furnace_lv") or level or 0, api.get("kid"),
                       api.get("power"), api.get("avatar_url"), lookup.values is not None)
    if member.kid is None and probe:
        member.kid, member.verified = await probe_state(bot, fid, alliance_id)
    return member


def _store_api_values(member: NewMember, fid):
    with closing(sqlite3.connect(USERS_DB, timeout=30.0)) as conn:
        if member.avatar_url:
            save_avatar(fid, member.avatar_url, conn)
        apply_member_edit(fid, power=member.power, conn=conn)
        mark_synced(fid, utc_now(), conn)
        conn.commit()


async def store_new_member(member: NewMember, fid, *, bot=None, alliance_id=None) -> None:
    """Store initial profile, then best-effort import troop tiers immediately after add."""
    if member.from_api:
        try:
            await asyncio.to_thread(_store_api_values, member, fid)
        except Exception as e:
            logger.warning("Player Sync: could not store API values for new member %s: %s", fid, e)
    if bot is not None and alliance_id is not None:
        sync_cog = bot.get_cog("AllianceApiSync")
        if sync_cog is not None:
            from .troop_quality_auto import sync_tiers
            await sync_tiers(sync_cog.session(), fid, alliance_id)



def summary(result: RunResult, scope: str) -> dict:
    return {"finished_at": utc_now(), "scope": scope, "checked": result.checked,
            "changes": sum(len(lines) for lines in result.changes.values()) + len(result.transfers),
            "requests": result.requests, "error": result.error, "stopped": result.stopped}


# --- Sync Log: one message per alliance, progress while the run goes, then the results --

CHANGE_LINES_PER_POST = 20
PROGRESS_EDIT_SECONDS = 15.0
NO_CHANGES = "Everyone checked is already up to date."


def _sync_log_embed(name, description, color) -> discord.Embed:
    return discord.Embed(title=f"{theme.retryIcon} Player Sync: {name}", description=description, color=color)


def progress_embed(name, done, total) -> discord.Embed:
    return _sync_log_embed(name, f"Syncing {name}…\n`{done}` of {count_text(total, 'member')} checked so far.",
                           theme.emColor1)


def transfer_note(transfer: Transfer) -> str:
    note = f"`{transfer.fid}` {transfer.name} moved to State {transfer.kid}"
    return f"{note} and was removed from the alliance" if transfer.removed else note


def alliance_lines(result: RunResult, alliance) -> list:
    notes = [transfer_note(t) for t in result.transfers if t.alliance == alliance]
    return notes + result.changes.get(alliance, [])


def change_lines(lines) -> list:
    shown = lines[:CHANGE_LINES_PER_POST]
    if len(lines) > len(shown):
        shown = shown + [f"and {len(lines) - len(shown)} more"]
    return shown


def paused_embed(name, done, total, lines) -> discord.Embed:
    text = [f"Paused after `{done}` of {count_text(total, 'member')} so the bot can finish other work first. "
            f"The sync continues on its own and posts a new message."]
    if lines:
        text += [""] + change_lines(lines)
    return _sync_log_embed(name, "\n".join(text), theme.emColor1)


def report_path(path, payload):
    """Resolve names from the same response, never from a later API lookup."""
    def named(match):
        section, index = match.group(1), int(match.group(2))
        records = payload.get(section)
        if not isinstance(records, list) or index >= len(records) or not isinstance(records[index], dict):
            return match.group(0)
        row = records[index]
        label = row.get("name") or row.get("kind") or row.get("type") or row.get("slot")
        if not isinstance(label, str) or not label.strip():
            return match.group(0)
        label = re.sub(r"[\[\]\r\n]", "", label)[:60]
        return f"{section}[{index}:{label}]"
    path = re.sub(r"^(heroes|troops|chief_gear)\[(\d+)\]", named, path)
    match = re.match(r"^heroes\[(\d+)(?::[^\]]+)?\]\.gear\[(\d+)\]", path)
    if match:
        heroes = payload.get("heroes")
        if isinstance(heroes, list) and int(match[1]) < len(heroes):
            hero = heroes[int(match[1])]
            gear = hero.get("gear") if isinstance(hero, dict) else None
            if isinstance(gear, list) and int(match[2]) < len(gear):
                piece = gear[int(match[2])]
                label = (piece.get("name") or piece.get("slot")) if isinstance(piece, dict) else None
                if isinstance(label, str) and label.strip():
                    label = re.sub(r"[\[\]\r\n]", "", label)[:60]
                    path = path[:match.end()-1] + ":" + label + path[match.end()-1:]
    return path


def report_category(path):
    key = path.lower()
    leaf = key.rsplit(".", 1)[-1]
    if leaf.endswith(("_checked_at", "_cached_at", "_fetched_at", "_updated_at")) or leaf in {"cached_at", "timestamp", "age_seconds"}:
        return "Other"
    if key == "api data unavailable":
        return "Diagnostics"
    if key == "power" or key == "player.power":
        return "Power"
    if leaf in {"kills", "kill", "kill_count", "total_kills", "kill_num"} and (key.startswith("player.") or "." not in key):
        return "Kills"
    if key == "arena_lineup":
        return "Arena lineup"
    gameplay = {"level", "stars", "star", "star_label", "power", "tier", "quality",
                "enhancement_level", "gear_level", "mastery_level", "mastery",
                "plus", "exclusive_gear_level", "strength_level", "score", "fc_level"}
    if key.startswith("heroes"):
        return "Heroes" if leaf in gameplay else "Other"
    if key.startswith("chief_gear"):
        return "Chief gear" if leaf in gameplay else "Other"
    if key.startswith(("troops", "expedition_troops", "player.troops", "player.expedition_troops")):
        return "Troops" if leaf in {"tier", "level", "fc_level", "stars", "star"} else "Other"
    if key.startswith("ranks"):
        return "Rankings"
    if key.startswith("state") or (key.startswith("player.") and ("alliance" in leaf or leaf == "kid")):
        return "Membership"
    if key in {"name", "furnace", "avatar picture"} or (key.startswith("player.") and ("vip" in leaf or "furnace" in leaf)):
        return "Profile"
    return "Other"


def _report_value(value):
    if value is None:
        return "Unknown"
    return str(value)


def _numeric_delta(old, new):
    if type(old) is int and type(new) is int:
        return new - old
    return None


def clean_report_rows(rows):
    """Filter metadata and collapse identical gear-level aliases only."""
    # Legacy reports may contain position-based false comparisons. Drop all
    # changes from a hero slot whose identity changed in that stored report.
    replaced = {(fid, re.match(r"^heroes\[\d+", path).group(0))
                for fid, _, path, _, _ in rows
                if re.match(r"^heroes\[\d+", path) and
                path.rsplit(".", 1)[0].endswith("]") and
                re.fullmatch(r"heroes\[\d+(?::[^\]]+)?\]\.(id|hero_id|name)", path)}
    filtered = [row for row in rows if report_category(row[2]) != "Other" and
                not any(row[0] == fid and row[2].startswith(prefix) and
                        row[2][len(prefix):len(prefix)+1] in ("]", ":")
                        for fid, prefix in replaced)]
    enhancements = {(fid, path.rsplit(".", 1)[0], str(old), str(new))
                    for fid, _, path, old, new in filtered if path.endswith(".enhancement_level")}
    return [row for row in filtered if not (
        row[2].endswith(".gear_level") and
        (row[0], row[2].rsplit(".", 1)[0], str(row[3]), str(row[4])) in enhancements)]


def report_totals(rows, category):
    values = [_numeric_delta(old, new) for _, _, path, old, new in rows if report_category(path) == category]
    values = [v for v in values if v is not None]
    if not values:
        return None
    return sum(v for v in values if v > 0), sum(v for v in values if v < 0)


def report_summary(rows):
    rows = clean_report_rows(rows)
    text = [f"**Members updated:** {len({row[0] for row in rows})}"]
    for category in ("Power", "Kills"):
        totals = report_totals(rows, category)
        if totals is not None:
            gain, loss = totals
            text.append(f"**{category}:** Net {gain + loss:+,}")
    for category in ("Profile", "Heroes", "Arena lineup", "Chief gear", "Troops", "Membership", "Rankings"):
        count = len({row[0] for row in rows if report_category(row[2]) == category})
        if count:
            text.append(f"{category}: {count_text(count, 'member')}")
    return text


def report_label(path):
    category = report_category(path)
    leaf = path.rsplit(".", 1)[-1]
    labels = {"enhancement_level": "Enhancement", "gear_level": "Equipment level",
              "exclusive_gear_level": "Exclusive weapon", "mastery_level": "Mastery forging",
              "furnace_level": "Furnace", "vip_level": "VIP level", "nick_name": "Name"}
    label = labels.get(leaf, leaf.replace("_", " ").capitalize())
    parts = re.findall(r"\[(\d+)(?::([^\]]+))?\]", path)
    if category in ("Heroes", "Chief gear", "Troops") and parts:
        names = []
        for i, (index, name) in enumerate(parts):
            fallback = ("Hero slot" if category == "Heroes" else "Troop slot" if category == "Troops" else "Equipment slot") if i == 0 else "Equipment slot"
            names.append(name or f"{fallback} {int(index)+1}")
        if category == "Troops":
            names = [{"inf": "Infantry", "lan": "Lancer", "mm": "Marksman"}.get(n.lower(), n.title()) for n in names]
        return " · ".join(names + [label])
    return label


def report_display_value(path, value):
    if value is None:
        return "Unknown"
    if path.lower() in {"furnace", "player.furnace_level"}:
        return format_furnace_level(value)
    if report_category(path) == "Troops" and path.endswith(".tier") and type(value) is int:
        return f"T{value}"
    return f"{value:,}" if type(value) is int else str(value)


def report_csv(rows):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(("player_id", "player_name", "category", "field", "old_value", "new_value"))
    def safe(value):
        text = _report_value(value)
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
    for fid, name, path, old, new in clean_report_rows(rows):
        writer.writerow((fid, safe(name), report_category(path), safe(report_label(path)), safe(report_display_value(path, old)), safe(report_display_value(path, new))))
    return output.getvalue().encode("utf-8-sig")


def results_embed(name, done, total, lines, result: RunResult, alliance=None) -> discord.Embed:
    rows = clean_report_rows(result.report_rows.get(str(alliance), []))
    reason = result.error or result.stopped
    embed = _sync_log_embed(name, f"Checked `{done}` of {count_text(total, 'member')}.",
                            theme.emColor2 if result.error else theme.emColor3)
    transfers = [t for t in result.transfers if t.alliance == alliance]
    if transfers:
        embed.add_field(name="State transfers", value="\n".join(transfer_note(t) for t in transfers[:5])[:1024], inline=False)
    totals = report_totals(rows, "Power")
    if totals is not None:
        gain, loss = totals
        embed.add_field(name="Power growth", value=f"**{gain + loss:+,}**\nGained +{gain:,} · Lost {loss:,}", inline=False)
        embed.add_field(name="Members updated", value=str(len({r[0] for r in rows})), inline=True)
        losses = [(name, new-old, old) for _, name, path, old, new in rows
                  if report_category(path) == "Power" and _numeric_delta(old, new) is not None and new < old]
        if losses:
            player, delta, old = min(losses, key=lambda x: x[1])
            warning = " · Verify snapshot" if old > 0 and -delta >= old * .3 else ""
            embed.add_field(name="Largest power loss",
                            value=f"{discord.utils.escape_markdown(player)} {delta:,}{warning}", inline=False)
    elif rows:
        embed.add_field(name="Members updated", value=str(len({r[0] for r in rows})), inline=True)
    kills = report_totals(rows, "Kills")
    if kills is not None:
        embed.add_field(name="Kill growth", value=f"{sum(kills):+,}", inline=True)
    progression = []
    for category in ("Profile", "Heroes", "Arena lineup", "Chief gear", "Troops", "Membership", "Rankings"):
        count = len({r[0] for r in rows if report_category(r[2]) == category})
        if count:
            progression.append(f"**{category}:** {count_text(count, 'member')}")
    if progression:
        embed.add_field(name="Progression", value="\n".join(progression), inline=False)
    if not rows and not transfers and done and not reason:
        embed.description += "\n\nMain player profile data: no changes."
    missing = result.no_data.get(str(alliance), [])
    if missing:
        embed.add_field(name="No API data", value=count_text(len(missing), "member"), inline=True)
    troop = result.troop_summaries.get(str(alliance))
    if troop:
        embed.add_field(name="Troop data coverage", value=f"{troop['complete']}/{troop['total']} complete · {troop['partial']} partial · {troop['unknown']} unknown\n{troop['pending']} refreshes pending (may overlap)", inline=False)
    if reason:
        embed.description += f"\n{theme.warnIcon} {reason}"
    return embed


# Store the exact report shown in Discord, not a moving window of player history.
def _report_store(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS sync_detail_reports (
        message_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL,
        alliance_id INTEGER NOT NULL, guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL, name TEXT NOT NULL,
        created_at TEXT NOT NULL, rows_json TEXT NOT NULL
    )""")


def save_detail_report(message_id, run_id, alliance_id, guild_id, channel_id, name, rows):
    with closing(sqlite3.connect(USERS_DB, timeout=30)) as conn:
        _report_store(conn)
        conn.execute("INSERT OR REPLACE INTO sync_detail_reports VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (message_id, run_id, alliance_id, guild_id, channel_id, name, utc_now(),
                      json.dumps(rows, ensure_ascii=False)))
        conn.commit()


def load_detail_report(message_id):
    with closing(sqlite3.connect(USERS_DB, timeout=30)) as conn:
        _report_store(conn)
        return conn.execute(
            "SELECT alliance_id, guild_id, channel_id, name, rows_json FROM sync_detail_reports WHERE message_id=?",
            (message_id,)).fetchone()


def detail_page(rows, category, page, size=5):
    selected = [row for row in rows if category == "All" or report_category(row[2]) == category]
    groups = {}
    for row in selected:
        groups.setdefault(row[0], []).append(row)
    chunks = []
    # One player per page; split unusually long histories to respect Discord limits.
    for group in groups.values():
        chunks.extend(group[i:i+max(size, 10)] for i in range(0, len(group), max(size, 10)))
    pages = max(1, len(chunks))
    page = max(0, min(page, pages - 1))
    return chunks[page] if chunks else [], page, pages, len(selected)


def _detail_access(interaction, guild_id, channel_id):
    # The same audience already has access to the public summary.
    # Deny use in DMs, other guilds, or channels the member cannot read.
    permissions = interaction.permissions
    return (interaction.guild_id == guild_id and interaction.channel_id == channel_id
            and permissions.view_channel and permissions.read_message_history)


class SyncDetailView(discord.ui.View):
    def __init__(self, user_id, guild_id, channel_id, name, rows):
        super().__init__(timeout=menu_timeout())
        self.user_id, self.guild_id, self.channel_id = user_id, guild_id, channel_id
        self.name, self.rows = name, clean_report_rows(rows)
        rows = self.rows
        self.category, self.page = "All", 0
        self.query = ""
        self.sort_mode = "Player name"
        categories = ["All"] + [cat for cat in (
            "Power", "Kills", "Profile", "Heroes", "Arena lineup", "Chief gear", "Troops", "Membership", "Rankings", "Diagnostics")
            if any(report_category(row[2]) == cat for row in rows)]
        self.categories.options = [discord.SelectOption(label=cat, value=cat) for cat in categories]
        self.categories.row = 0
        self.sort_players.row = 1

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id and _detail_access(interaction, self.guild_id, self.channel_id):
            return True
        await interaction.response.send_message("You cannot access this report.", ephemeral=True)
        return False

    def render(self):
        filtered = [row for row in self.rows if not self.query or
                    self.query.casefold() in str(row[1]).casefold() or self.query == str(row[0])]
        if self.sort_mode == "Player name":
            filtered.sort(key=lambda row: (str(row[1]).casefold(), row[0]))
        else:
            scores = {}
            for fid, _, path, old, new in filtered:
                if report_category(path) in ("Power", "Kills") and _numeric_delta(old, new) is not None:
                    delta = new-old
                    score = abs(delta) if self.sort_mode == "Largest change" else delta if self.sort_mode == "Largest gain" else -delta
                    scores[fid] = max(scores.get(fid, -float("inf")), score)
            filtered.sort(key=lambda row: (-scores.get(row[0], -float("inf")), str(row[1]).casefold(), row[0]))
        rows, self.page, pages, count = detail_page(filtered, self.category, self.page)
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page >= pages - 1
        for option in self.categories.options:
            option.default = option.value == self.category
        for option in self.sort_players.options:
            option.default = option.value == self.sort_mode
        embed = discord.Embed(title=f"Sync details: {self.name}"[:256],
                              description=f"{self.category} · {count} changes · Page {self.page + 1}/{pages}",
                              color=theme.emColor1)
        if self.query:
            embed.description += "\nSearch: " + discord.utils.escape_markdown(self.query)
        grouped = {}
        for fid, name, path, old, new in rows:
            delta = _numeric_delta(old, new)
            before = report_display_value(path, old)
            after = report_display_value(path, new)
            value = (f"**{discord.utils.escape_markdown(report_label(path))[:120]}**\n"
                     f"{discord.utils.escape_markdown(before)[:150]} → {discord.utils.escape_markdown(after)[:150]}")
            if delta is not None and report_category(path) in ("Power", "Kills"):
                value += f" ({delta:+,})"
            grouped.setdefault((fid, name), []).append(value)
        for (_, name), values in grouped.items():
            # Split long player groups without dropping entries.
            chunk = ""
            for value in values:
                if chunk and len(chunk) + len(value) + 2 > 1024:
                    embed.add_field(name=discord.utils.escape_markdown(name)[:256], value=chunk, inline=False)
                    chunk = ""
                chunk += ("\n\n" if chunk else "") + value
            if chunk:
                embed.add_field(name=discord.utils.escape_markdown(name)[:256], value=chunk, inline=False)
        if not rows:
            embed.description += "\nNo recorded changes."
        return embed

    @discord.ui.select(placeholder="Choose a category", options=[discord.SelectOption(label="All")])
    async def categories(self, interaction, select):
        self.category, self.page = select.values[0], 0
        await interaction.response.edit_message(embed=self.render(), view=self)

    @discord.ui.select(placeholder="Sort players", options=[
        discord.SelectOption(label="Player name"), discord.SelectOption(label="Largest change"),
        discord.SelectOption(label="Largest gain"), discord.SelectOption(label="Largest loss")])
    async def sort_players(self, interaction, select):
        self.sort_mode, self.page = select.values[0], 0
        await interaction.response.edit_message(embed=self.render(), view=self)

    @discord.ui.button(label="Search", style=discord.ButtonStyle.secondary, row=2)
    async def search_player(self, interaction, button):
        await interaction.response.send_modal(SyncSearchModal(self))

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, row=2)
    async def previous(self, interaction, button):
        self.page -= 1
        await interaction.response.edit_message(embed=self.render(), view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary, row=2)
    async def next(self, interaction, button):
        self.page += 1
        await interaction.response.edit_message(embed=self.render(), view=self)

    @discord.ui.button(label="Export CSV", style=discord.ButtonStyle.secondary, row=3)
    async def export(self, interaction, button):
        await interaction.response.send_message(
            file=discord.File(io.BytesIO(report_csv(self.rows)), filename="player-sync-changes.csv"),
            ephemeral=True)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.secondary, row=3)
    async def close(self, interaction, button):
        await interaction.response.edit_message(content="Report closed.", embed=None, view=None)
        self.stop()


class SyncSearchModal(discord.ui.Modal, title="Find player"):
    query = discord.ui.TextInput(label="Player name or ID (blank for all)", required=False, max_length=100)

    def __init__(self, detail):
        super().__init__(timeout=menu_timeout())
        self.detail = detail

    async def on_submit(self, interaction):
        if not await self.detail.interaction_check(interaction):
            return
        self.detail.query, self.detail.page = str(self.query.value).strip(), 0
        await interaction.response.edit_message(embed=self.detail.render(), view=self.detail)


class SyncDetailButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="View Details", style=discord.ButtonStyle.primary,
                       custom_id="wosbot:sync:details:v1")
    async def details(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            report = await asyncio.to_thread(load_detail_report, interaction.message.id)
            if not report:
                await interaction.followup.send("This report is unavailable.", ephemeral=True)
                return
            alliance_id, guild_id, channel_id, name, rows_json = report
            if not _detail_access(interaction, guild_id, channel_id):
                await interaction.followup.send("You cannot access this report.", ephemeral=True)
                return
            # Prevent reports from following an alliance into another server.
            from . import membership_service
            home = await asyncio.to_thread(membership_service.home_info, alliance_id)
            if not home or home[0] != guild_id:
                await interaction.followup.send("This alliance report is no longer available here.", ephemeral=True)
                return
            view = SyncDetailView(interaction.user.id, guild_id, channel_id, name, json.loads(rows_json))
            await interaction.followup.send(embed=view.render(), view=view, ephemeral=True)
        except Exception:
            logger.exception("Player Sync: could not open detail report")
            await interaction.followup.send("Could not open this report.", ephemeral=True)


def removal_note(keep_minutes) -> str:
    return f"This message removes itself after {count_text(keep_minutes, 'minute')}."


@dataclass
class _Post:
    message: object
    name: str
    total: int
    edited_at: float
    done: int = 0


class SyncLogReporter:
    """Keeps one message per alliance with a Sync Log channel up to date during a run."""

    def __init__(self, get_channel, channels: dict, names: dict, keep_minutes=None, clock=time.monotonic):
        self.get_channel, self.channels, self.names = get_channel, channels, names
        self.keep_minutes, self.clock = keep_minutes, clock
        self.posts = {}

    async def start(self, totals: dict):
        for alliance, total in totals.items():
            channel_id = self.channels.get(alliance)
            if channel_id:
                await self._post(alliance, channel_id, total)

    async def _post(self, alliance, channel_id, total):
        name = self.names.get(int(alliance), f"Alliance {alliance}")
        try:
            channel = self.get_channel(channel_id)
            if channel is None:
                logger.warning(f"Player Sync: Sync Log channel {channel_id} for {name} wasn't found, "
                               f"no message posted")
                return
            message = await channel.send(embed=progress_embed(name, 0, total))
        except Exception as e:
            logger.warning(f"Player Sync: couldn't post in the Sync Log channel for {name}: {e}")
            return
        self.posts[alliance] = _Post(message, name, total, self.clock())

    async def advance(self, alliance):
        post = self.posts.get(alliance)
        if post is None:
            return
        post.done += 1
        if self.clock() - post.edited_at >= PROGRESS_EDIT_SECONDS:
            post.edited_at = self.clock()
            await self._edit(alliance, progress_embed(post.name, post.done, post.total))

    async def finish(self, result: RunResult):
        for alliance, post in list(self.posts.items()):
            lines = alliance_lines(result, alliance)
            if result.preempted:
                embed = paused_embed(post.name, post.done, post.total, lines)
            else:
                embed = results_embed(post.name, post.done, post.total, lines, result, alliance=alliance)
            if self.keep_minutes:
                embed.set_footer(text=removal_note(self.keep_minutes))
            rows = clean_report_rows(result.report_rows.get(str(alliance), []))
            rows += [(fid, name, "API data unavailable", None, "No data") for fid, name in result.no_data.get(str(alliance), [])]
            if await self._edit(alliance, embed, rows=rows, run_id=result.run_id) and self.keep_minutes:
                await self._delete_later(post)

    async def _delete_later(self, post):
        try:
            await post.message.delete(delay=self.keep_minutes * 60)
        except Exception as e:
            logger.warning(f"Player Sync: couldn't schedule removal of the Sync Log message for {post.name}: {e}")

    async def _edit(self, alliance, embed, rows=None, run_id=None) -> bool:
        post = self.posts[alliance]
        try:
            if rows:
                kwargs = {}
                channel = getattr(post.message, "channel", None)
                guild = getattr(channel, "guild", None)
                if guild is not None and run_id:
                    try:
                        await asyncio.to_thread(save_detail_report, post.message.id, run_id,
                                                int(alliance), guild.id, channel.id, post.name, rows)
                        kwargs["view"] = SyncDetailButton()
                    except Exception:
                        logger.exception("Player Sync: could not persist detail report")
                        embed.add_field(name="Details", value="Detailed report unavailable.", inline=False)
                await post.message.edit(embed=embed, **kwargs)
            else:
                await post.message.edit(embed=embed)
            return True
        except Exception as e:
            logger.warning(f"Player Sync: couldn't update the Sync Log message for {post.name}: {e}")
            del self.posts[alliance]
            return False


# --- Cog: schedule and queue handler ---------------------------------------------------

def is_due(now, last_queued, interval_hours) -> bool:
    return last_queued is None or now - last_queued >= timedelta(hours=interval_hours)


def _started_at(process, queue) -> str:
    details = process.get('details') or {}
    if details.get('started_at'):
        return details['started_at']
    started_at = utc_now()
    if queue:
        queue.update_details(process['id'], {**details, 'started_at': started_at})
    return started_at


class AllianceApiSync(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.logger = logger
        self._session = None

    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def lookup(self, fid) -> Lookup:
        return await lookup_player(self.session(), fid)

    async def show_player_sync(self, interaction: discord.Interaction):
        from . import alliance_api_menu
        await alliance_api_menu.open_player_sync(self, interaction)

    async def cog_load(self):
        self.bot.add_view(SyncDetailButton())
        if self.bot.is_ready():
            self._start()

    @commands.Cog.listener()
    async def on_ready(self):
        self._start()

    def _start(self):
        if not self.schedule_loop.is_running():
            self.schedule_loop.start()
        if not self.troop_pending_loop.is_running():
            self.troop_pending_loop.start()
        queue = self.bot.get_cog('ProcessQueue')
        if queue:
            self.register_queue_handlers(queue)
        else:
            logger.error("Player Sync: ProcessQueue cog not found, syncs can't run")

    async def cog_unload(self):
        self.schedule_loop.cancel()
        self.troop_pending_loop.cancel()
        if self._session and not self._session.closed:
            await self._session.close()

    def register_queue_handlers(self, queue):
        queue.register_handler('api_sync', self.handle_api_sync)

    def sync_job(self):
        queue = self.bot.get_cog('ProcessQueue')
        if not queue:
            return None
        jobs = queue.get_queued_processes_by_action('api_sync', statuses=('queued', 'active'))
        return jobs[0] if jobs else None

    def queue_sync(self, alliance_id=None) -> str:
        queue = self.bot.get_cog('ProcessQueue')
        if not queue:
            logger.warning("Player Sync: ProcessQueue cog not found, sync not queued")
            return 'unavailable'
        if self.sync_job():
            return 'busy'
        queue.enqueue('api_sync', PLAYER_SYNC, alliance_id=alliance_id, details={'alliance_id': alliance_id})
        save_setting("last_queued", datetime.now(timezone.utc))
        return 'queued'

    @tasks.loop(minutes=1)
    async def troop_pending_loop(self):
        """Collect completed website troop refreshes without user-triggered Player Sync."""
        try:
            from .troop_quality_auto import process_pending
            saved = await process_pending(self.session(), limit=3)
            if saved:
                logger.info("Troop Quality: background check saved %s tier changes", saved)
        except Exception:
            logger.exception("Troop Quality: pending retry worker failed")

    @troop_pending_loop.before_loop
    async def before_troop_pending_loop(self):
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=1)
    async def schedule_loop(self):
        try:
            state = await asyncio.to_thread(load_settings, "enabled", "profile", "last_daily_date")
            if not state["enabled"] or missing_for_sync(state["profile"]):
                return
            now = datetime.now(timezone.utc)
            if state["last_daily_date"] != now.date().isoformat():
                if self.queue_sync() == "queued":
                    await asyncio.to_thread(save_setting, "last_daily_date", now.date().isoformat())
        except Exception as e:
            logger.warning(f"Player Sync: schedule check failed: {e}")

    async def handle_api_sync(self, process):
        alliance_id = (process.get('details') or {}).get('alliance_id')
        queue = self.bot.get_cog('ProcessQueue')
        started_at = _started_at(process, queue)
        profile, key = await asyncio.to_thread(load_connection)
        names = dict(await asyncio.to_thread(PermissionManager.list_alliances))
        reporter = await asyncio.to_thread(self._sync_log_reporter, names)
        session = self.session()
        from .chief_stalker import with_include
        # Troop data is now an official player section. Reuse the same
        # authenticated response instead of posting to the website's /refresh.
        rich_profile = with_include(profile, ('base', 'heroes', 'chief_gear', 'troops'))
        fallback_profile = with_include(profile, ('base', 'heroes', 'chief_gear'))
        extended_payloads = {}

        async def fetch_extended(fid):
            answer = await fetch_player(session, rich_profile, key, fid)
            if answer.status in (400, 403, 422):
                # The optional troop section may not be rolled out to every key.
                # Keep normal Player Sync operational without website scraping.
                if not await _take_slot(profile):
                    return FetchResult(429)
                logger.info('Player Sync: official troop include unavailable for %s (HTTP %s); '
                            'retrying established player sections', fid, answer.status)
                answer = await fetch_player(session, fallback_profile, key, fid)
                if answer.status in (400, 403, 422):
                    if not await _take_slot(profile):
                        return FetchResult(429)
                    answer = await fetch_player(session, profile, key, fid)
            if answer.status == 200 and isinstance(answer.payload, dict):
                extended_payloads[int(fid)] = answer.payload
            return answer

        from .troop_quality_auto import sync_tiers, official_tiers
        async def fetch_troops(fid, member_alliance):
            payload = extended_payloads.pop(int(fid), {})
            await sync_tiers(session, fid, member_alliance,
                             detected=official_tiers(payload), stale=payload)

        result = await run_sync(fetch_extended, profile,
                                alliance_id=alliance_id, queue=queue,
                                started_at=started_at, reporter=reporter,
                                troop_fetch=fetch_troops)
        scope = names.get(alliance_id, f"Alliance {alliance_id}") if alliance_id else "All alliances"
        await asyncio.to_thread(save_setting, "last_run", summary(result, scope))
        removed = await self._remove_transfers(result)
        catchups = [fid for fid in result.kingdom_changed if fid not in removed]
        if catchups:
            enqueue_catchups(self.bot, catchups)
        try:
            from .troop_quality_auto import troop_progress
            result.troop_summaries = await asyncio.to_thread(troop_progress, alliance_id)
            for group, stats in result.troop_summaries.items():
                logger.info(
                    "Troop Quality: alliance %s coverage: complete=%s partial=%s unknown=%s pending=%s",
                    group, stats["complete"], stats["partial"], stats["unknown"], stats["pending"],
                )
        except Exception:
            logger.exception("Troop Quality: couldn't summarize tier coverage")
        try:
            await reporter.finish(result)
        except Exception as e:
            logger.warning(f"Player Sync: couldn't finish the Sync Log messages: {e}")
        logger.info(f"Player Sync: {scope}, {result.checked} checked, {result.requests} requests, "
                    f"stopped={result.stopped}, error={result.error}")
        if result.preempted:
            raise PreemptedException()

    async def _remove_transfers(self, result) -> set:
        try:
            return await remove_transfers(self, result)
        except Exception as e:
            logger.error(f"Player Sync: couldn't auto-remove transferred members: {e}")
            return set()

    def _sync_log_reporter(self, names) -> SyncLogReporter:
        settings = load_settings("autodelete", "keep_minutes")
        keep = settings["keep_minutes"] if settings["autodelete"] else None
        return SyncLogReporter(self._channel, sync_channels(), names, keep)

    def _channel(self, channel_id):
        return self.bot.get_channel(channel_id)


async def setup(bot):
    await bot.add_cog(AllianceApiSync(bot))
