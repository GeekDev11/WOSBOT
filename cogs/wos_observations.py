"""Full player observations and field-level change history for scheduled Player Sync.

Only persist sections actually returned by the configured API. Missing fields are
unknown, not a deletion or zero. Retain snapshots even when no change occurred.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone

DB_PATH = "db/wos_player_observations.sqlite"
EXCLUDED_CHANGE_KEYS = {"age_seconds", "cached_at", "fetched_at", "updated_at", "timestamp"}


def _normalise(payload):
    if not isinstance(payload, dict):
        return {}
    return {section: value for section, value in payload.items() if value is not None}


def _flatten(value, prefix=""):
    if isinstance(value, dict):
        output = {}
        for key, item in value.items():
            output.update(_flatten(item, f"{prefix}.{key}" if prefix else str(key)))
        return output
    if isinstance(value, list):
        output = {}
        for i, item in enumerate(value):
            output.update(_flatten(item, f"{prefix}[{i}]"))
        return output
    return {prefix: value}


def _merge(previous, current):
    """Preserve omitted API fields from previously observed player data."""
    if not isinstance(previous, dict) or not isinstance(current, dict):
        return current
    merged = dict(previous)
    for key, value in current.items():
        merged[key] = _merge(merged[key], value) if key in merged else value
    return merged


def _volatile(path):
    leaf = path.rsplit(".", 1)[-1].lower()
    return leaf in EXCLUDED_CHANGE_KEYS or leaf.endswith(("_checked_at", "_cached_at", "_fetched_at", "_updated_at"))


def _identity(row, path):
    if not isinstance(row, dict):
        return None
    leaf = path.rsplit(".", 1)[-1]
    if leaf == "heroes":
        keys = ("id", "hero_id", "name")
    elif leaf in ("troops", "expedition_troops"):
        keys = ("kind", "type")
    elif leaf in ("gear", "items") and ("heroes" in path or "chief_gear" in path):
        keys = ("slot", "position", "gear_type", "type", "name")
    elif leaf == "chief_gear":
        keys = ("slot", "position", "type", "name")
    elif leaf in ("skill_levels", "skills"):
        keys = ("skill_id", "id", "slot", "name")
    elif leaf in ("gems", "charms"):
        keys = ("slot", "position", "index")
    elif "ranks" in path:
        keys = ("chief_id", "uid", "aid", "alliance_id", "board", "category")
    else:
        return None
    for key in keys:
        val = row.get(key)
        if isinstance(val, (str, int)) and not isinstance(val, bool) and str(val).strip():
            v = str(val).strip().casefold()
            if leaf in ("troops", "expedition_troops"):
                v = {"inf": "infantry", "lan": "lancer", "mm": "marksman"}.get(v, v)
            return v
    return None


def _indexed(rows, path):
    result = {}
    for index, row in enumerate(rows):
        identity = _identity(row, path)
        if identity is None or identity in result:
            return None
        result[identity] = (index, row)
    return result


def _changes(previous, current, path=""):
    """Match structured rows by verified identity, never array position."""
    if previous is None or current is None or _volatile(path):
        return
    if isinstance(previous, dict) and isinstance(current, dict):
        if current.get("hidden") is True or previous.get("hidden") is True:
            return
        for key in current.keys() & previous.keys():
            yield from _changes(previous[key], current[key], f"{path}.{key}" if path else key)
    elif isinstance(previous, list) and isinstance(current, list):
        old, new = _indexed(previous, path), _indexed(current, path)
        if old is None or new is None:
            return
        if path == "heroes" and old and new and list(old) != list(new):
            yield ("arena_lineup", ", ".join(str(row.get("name") or key) for key, (_, row) in old.items()),
                   ", ".join(str(row.get("name") or key) for key, (_, row) in new.items()))
        for key, (index, row) in new.items():
            if key in old:
                yield from _changes(old[key][1], row, f"{path}[{index}]")
    elif not isinstance(previous, (dict, list)) and not isinstance(current, (dict, list)):
        if previous != current:
            yield path, previous, current


def save_observation(chief_id, payload, *, source="whiteoutstats", observed_at=None, path=DB_PATH, changes_out=None):
    """Append every valid observation; record changes for values seen in both snapshots."""
    sections = _normalise(payload)
    if not sections:
        return 0
    observed_at = observed_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with sqlite3.connect(path, timeout=30) as db:
        db.execute("PRAGMA busy_timeout = 30000")
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chief_id INTEGER NOT NULL,
            observed_at TEXT NOT NULL,
            source TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )""")
        db.execute("""CREATE INDEX IF NOT EXISTS observation_player_idx
            ON observations(chief_id, id DESC)""")
        db.execute("""CREATE TABLE IF NOT EXISTS observation_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chief_id INTEGER NOT NULL,
            observation_id INTEGER NOT NULL,
            observed_at TEXT NOT NULL,
            path TEXT NOT NULL,
            old_json TEXT NOT NULL,
            new_json TEXT NOT NULL
        )""")
        db.execute("""CREATE INDEX IF NOT EXISTS observation_changes_player_idx
            ON observation_changes(chief_id, observed_at DESC)""")
        old = db.execute("SELECT payload_json FROM observations WHERE chief_id=? ORDER BY id DESC LIMIT 1",
                         (int(chief_id),)).fetchone()
        previous = json.loads(old[0]) if old else {}
        # A response may omit an optional API section; keep its last known state.
        merged = _merge(previous, sections)
        cursor = db.execute(
            "INSERT INTO observations(chief_id, observed_at, source, payload_json) VALUES (?, ?, ?, ?)",
            (int(chief_id), observed_at, source, json.dumps(merged, ensure_ascii=False, sort_keys=True)))
        new_id = cursor.lastrowid
        changes = [
            (int(chief_id), new_id, observed_at, field,
             json.dumps(before, ensure_ascii=False),
             json.dumps(after, ensure_ascii=False))
            for field, before, after in _changes(previous, sections)
        ]
        db.executemany(
            "INSERT INTO observation_changes(chief_id, observation_id, observed_at, path, old_json, new_json) "
            "VALUES (?, ?, ?, ?, ?, ?)", changes)
    if changes_out is not None:
        changes_out.extend((row[3], json.loads(row[4]), json.loads(row[5])) for row in changes)
    return len(changes)


def fetch_changes(chief_id, *, limit=100, path=DB_PATH):
    if not os.path.isfile(path):
        return []
    with sqlite3.connect(path) as db:
        return db.execute(
            "SELECT observed_at, path, old_json, new_json FROM observation_changes "
            "WHERE chief_id=? ORDER BY id DESC LIMIT ?", (int(chief_id), int(limit))).fetchall()
