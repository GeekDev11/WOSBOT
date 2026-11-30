"""Player history: persist distinct provider observations, never treat missing as zero."""
import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from .chief_stalker import basic_fields
from .bot_level_mapping import format_furnace_level

DB_PATH = Path("db/whiteoutstats.sqlite")


def initialize(path=DB_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS wos_player_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chief_id INTEGER NOT NULL,
                state_id INTEGER,
                nickname TEXT,
                power INTEGER,
                kills INTEGER,
                furnace_level INTEGER,
                vip_level INTEGER,
                source_cached_at REAL NOT NULL,
                observed_at TEXT NOT NULL,
                UNIQUE(chief_id, source_cached_at)
            );
            CREATE INDEX IF NOT EXISTS idx_wos_player_history
            ON wos_player_history(chief_id, source_cached_at DESC);
        """)
        db.commit()


def store_player(chief_id, payload, path=DB_PATH):
    """Only store valid, timestamped source snapshots; return True if newly saved."""
    if not isinstance(payload, dict):
        return False
    raw_time = payload.get("cached_at")
    if isinstance(raw_time, bool) or not isinstance(raw_time, (float, int)) or raw_time <= 0:
        return False
    data = basic_fields(payload)
    if not data or not any(isinstance(data.get(k), int) and not isinstance(data.get(k), bool)
                           for k in ("power", "kills", "furnace")):
        return False
    initialize(path)
    with closing(sqlite3.connect(path, timeout=30)) as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO wos_player_history "
            "(chief_id, state_id, nickname, power, kills, furnace_level, vip_level, source_cached_at, observed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (int(chief_id), data["state"], data["name"], data["power"],
             data["kills"], data["furnace"], data["vip"], float(raw_time),
             datetime.now(timezone.utc).isoformat()),
        )
        db.commit()
        return cursor.rowcount > 0


def load_history(chief_id, limit=30, path=DB_PATH):
    initialize(path)
    with closing(sqlite3.connect(path, timeout=30)) as db:
        return db.execute(
            "SELECT source_cached_at, power, kills, furnace_level, state_id "
            "FROM wos_player_history WHERE chief_id=? "
            "ORDER BY source_cached_at DESC LIMIT ?",
            (int(chief_id), max(1, min(90, int(limit)))),
        ).fetchall()


def delta_text(rows):
    """Calculate only comparable numbers between distinct source snapshots."""
    if len(rows) < 2:
        return "Need at least two distinct API snapshots before growth can be calculated."
    recent, old = rows[0], rows[-1]
    lines = []
    for label, col in (("Power", 1), ("Kills", 2), ("Furnace", 3)):
        a, b = recent[col], old[col]
        if isinstance(a, int) and isinstance(b, int):
            diff = a - b
            sign = "+" if diff >= 0 else ""
            lines.append(f"**{label}:** {sign}{diff:,} ({b:,} → {a:,})")
    return "\n".join(lines) or "No comparable statistics in these snapshots."


def history_report_rows(rows):
    """Use the same newest/oldest comparison as the existing text result."""
    if not rows:
        return []
    recent, old = rows[0], rows[-1]
    def fmt(value, label):
        if type(value) is not int:
            return "Not reported"
        return format_furnace_level(value) if label == "Furnace" else f"{value:,}"
    result = []
    for label, col in (("Power", 1), ("Kills", 2), ("Furnace", 3)):
        a, b = recent[col], old[col]
        change = f"{a-b:+,}" if len(rows) >= 2 and type(a) is int and type(b) is int and a != b else (
            "0" if len(rows) >= 2 and type(a) is int and type(b) is int else "—")
        if label == "Furnace":
            change = "Unchanged" if change == "0" else ("Upgraded" if a > b else "Decreased") if change != "—" else "—"
        result.append((label, fmt(b, label) if len(rows) >= 2 else "—", fmt(a, label), change))
    return result


def history_report_png(chief_id, rows, nickname=None):
    from .watercolor_cards import report_table_png
    def date(row):
        try:
            return datetime.fromtimestamp(row[0], timezone.utc).strftime("%d %b %Y %H:%M")
        except (ValueError, TypeError, OverflowError, OSError):
            return "Unknown date"
    footer = "No saved observations"
    if len(rows) >= 2:
        footer = f"{date(rows[-1])} → {date(rows[0])} UTC"
    elif rows:
        footer = f"{date(rows[0])} UTC · Need two snapshots for growth"
    subtitle = f"{nickname} · {chief_id}" if nickname else f"Chief {chief_id}"
    return report_table_png("Player History", f"{subtitle} · {len(rows)} observations",
        (("Statistic", 65, 200, "lm"), ("Earlier", 425, 180, "rm"),
         ("Latest", 680, 200, "rm"), ("Change", 950, 230, "rm")),
        history_report_rows(rows), footer + " · Recorded snapshots, not login times")


def latest_history_name(chief_id, path=DB_PATH):
    if not Path(path).exists():
        return None
    with closing(sqlite3.connect(path, timeout=5)) as db:
        row = db.execute("SELECT nickname FROM wos_player_history WHERE chief_id=? AND nickname IS NOT NULL ORDER BY source_cached_at DESC LIMIT 1", (int(chief_id),)).fetchone()
    return row[0] if row else None


async def history_report_file(chief_id, rows, embed):
    import io
    try:
        nickname = await asyncio.to_thread(latest_history_name, chief_id) if rows else None
        png = await asyncio.to_thread(history_report_png, chief_id, rows, nickname)
    except Exception:
        return None
    embed.set_image(url="attachment://player-history.png")
    return discord.File(io.BytesIO(png), filename="player-history.png")


class WosPlayerHistory(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="woshistory", description="Compare previously saved player snapshots")
    @app_commands.describe(chief_id="In-game Chief ID", observations="Most recent observations to compare")
    async def woshistory(self, interaction: discord.Interaction, chief_id: str, observations: int = 30):
        return await self.show_woshistory(interaction, chief_id, observations)

    async def show_woshistory(self, interaction: discord.Interaction, chief_id: str, observations: int = 30):
        from .command_center import intelligence_result_view
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not chief_id.isascii() or not chief_id.isdecimal() or not 1 <= len(chief_id) <= 16:
            await interaction.followup.send("Enter a valid numeric Chief ID.", ephemeral=True, view=intelligence_result_view(interaction))
            return
        if not 2 <= observations <= 90:
            await interaction.followup.send("Observations must be between 2 and 90.", ephemeral=True, view=intelligence_result_view(interaction))
            return
        rows = await asyncio.to_thread(load_history, int(chief_id), observations)
        embed = discord.Embed(title=f"Player history · {chief_id}", description=delta_text(rows))
        embed.add_field(name="Saved observations", value=str(len(rows)))
        embed.set_footer(text="Historical changes reflect source snapshots, not actual login times")
        file = await history_report_file(chief_id, rows, embed)
        if file:
            from .watercolor_cards import image_only
            embed = image_only(embed, "player-history.png")
        await interaction.followup.send(embed=embed, ephemeral=True, view=intelligence_result_view(interaction),
                                        **({"file": file} if file else {}))


async def setup(bot):
    await bot.add_cog(WosPlayerHistory(bot))
