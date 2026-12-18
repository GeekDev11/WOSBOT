"""Read-only Whiteout Stats profile and shield commands.

Reuses the configured Player Sync connection, quota and HTTP client.
No Discord bot token or API key belongs in this module.
"""
import asyncio
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import discord
from discord import app_commands
from discord.ext import commands

from . import alliance_api_sync as sync
from .bot_level_mapping import format_furnace_level


def format_shield(endtime, now=None):
    """Return a safe, human-readable description of the recorded shield expiry."""
    if isinstance(endtime, bool) or endtime is None:
        return "Not reported"
    try:
        timestamp = int(endtime)
        if timestamp <= 0:
            return "Not reported"
        datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return "Invalid API value"
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    label = "Last reported expiry" if timestamp <= now else "Reported expiry"
    return f"{label}: <t:{timestamp}:F> (<t:{timestamp}:R>)"


def with_include(profile, sections):
    """Use include sections without mutating the saved Player Sync profile."""
    updated = dict(profile)
    parsed = urlsplit(profile["player_path"])
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != "include"]
    query.append(("include", ",".join(sections)))
    updated["player_path"] = urlunsplit(("", "", parsed.path, urlencode(query), ""))
    return updated


def freshness(payload):
    age = payload.get("age_seconds") if isinstance(payload, dict) else None
    if isinstance(age, (int, float)) and not isinstance(age, bool) and age >= 0:
        minutes = round(age / 60)
        hours, remainder = divmod(minutes, 60)
        return f"Recorded {hours}h {remainder}m ago" if hours else f"Recorded {minutes}m ago"
    return "API snapshot age unknown"


def basic_fields(payload):
    """Extract known data without interpreting absent fields as zero."""
    player = payload.get("player") if isinstance(payload, dict) else None
    if not isinstance(player, dict):
        return {}
    return {
        "name": player.get("nick_name"),
        "state": player.get("kid"),
        "furnace": player.get("furnace_level"),
        "power": player.get("power"),
        "x": player.get("x"),
        "y": player.get("y"),
        "shield": player.get("shield_endtime"),
        "kills": player.get("kills"),
        "vip": player.get("vip"),
        "alliance": player.get("alliance"),
    }


def arena_heroes(payload):
    """Arena defence only; absent data is not a complete inventory."""
    heroes = payload.get("heroes") if isinstance(payload, dict) else None
    if isinstance(heroes, dict):
        heroes = heroes.get("items") or heroes.get("heroes")
    return [hero for hero in heroes if isinstance(hero, dict)] if isinstance(heroes, list) else []


def chief_equipment(payload):
    """Return equipment or a clear hidden/unavailable state."""
    gear = payload.get("chief_gear") if isinstance(payload, dict) else None
    if not isinstance(gear, dict):
        return None, "Chief gear not reported"
    if gear.get("hidden") is True:
        return [], "Chief equipment hidden"
    items = gear.get("items")
    if not isinstance(items, list):
        return [], "Chief gear items not reported"
    return [item for item in items if isinstance(item, dict)], None


def short(value, fallback="—", limit=100):
    return str(value)[:limit] if value is not None else fallback


def describe_error(status):
    return {
        0: "The API connection timed out or failed.",
        401: "Data provider rejected the configured API key.",
        403: "This API key cannot access the requested data.",
        404: "Player not found.",
        429: "The API rate limit was reached.",
    }.get(status, f"Data provider returned HTTP {status}.")



def activity_timestamp(value):
    """Accept plausible Unix seconds, but do not invent a login time."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        timestamp = int(value)
        if timestamp <= 0:
            return None
        datetime.fromtimestamp(timestamp, tz=timezone.utc)
        return timestamp
    except (ValueError, OverflowError, OSError):
        return None


def check_embed(payload, chief_id):
    """Show the API's reported activity, never claim verified game presence."""
    data = basic_fields(payload)
    if not data:
        return None
    player = payload["player"]
    online = player.get("online")
    status = ("🟢 Reported online" if online is True else
              "⚪ Reported offline" if online is False else
              "Not reported")
    last_login = player.get("last_login")
    timestamp = activity_timestamp(player.get("last_active_at"))
    embed = discord.Embed(
        title=short(data["name"], f"Chief {chief_id}", 256),
        description=f"Chief ID: `{chief_id}`",
        color=discord.Color.green() if online is True else discord.Color.blurple(),
    )
    embed.add_field(name="Activity status", value=status, inline=True)
    embed.add_field(
        name="Reported last active",
        value=(f"<t:{timestamp}:R>" if timestamp is not None
               else short(last_login, "Not reported", 200)),
        inline=True,
    )
    if timestamp is not None:
        embed.add_field(
            name="Recorded activity time (UTC)",
            value=datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            inline=False,
        )
    for label, key in (("State", "state"), ("Power", "power"), ("Kills", "kills"), ("VIP", "vip")):
        value = data[key]
        formatted = f"{value:,}" if type(value) is int and key == "power" or type(value) is int and key == "kills" else short(value, "Not reported", 80)
        embed.add_field(name=label, value=formatted, inline=True)
    furnace = data["furnace"]
    embed.add_field(
        name="Furnace",
        value=format_furnace_level(furnace) if type(furnace) is int else "Not reported",
        inline=True,
    )
    alliance = data["alliance"]
    if isinstance(alliance, dict):
        abbr, name = alliance.get("abbr"), alliance.get("name")
    else:
        abbr, name = player.get("alliance_abbr"), player.get("alliance_name")
    if abbr or name:
        embed.add_field(
            name="Alliance",
            value=f"[{short(abbr, '?', 30)}] {short(name, '', 150)}"[:1024],
            inline=False,
        )
    coords = (f"X: {data['x']} · Y: {data['y']}"
              if data["x"] is not None and data["y"] is not None else "Not reported")
    embed.add_field(name="Last reported coordinates", value=coords, inline=False)
    embed.add_field(name="Shield", value=format_shield(data["shield"]), inline=False)
    avatar = player.get("avatar_url")
    if isinstance(avatar, str) and avatar.startswith(("https://", "http://")):
        embed.set_thumbnail(url=avatar)
    embed.set_footer(
        text=f"{freshness(payload)} · Activity may be stale or inaccurate"
    )
    return embed


def profile_report_png(payload, chief_id, avatar_bytes=None):
    """Use exactly the reported profile fields and the bundled report artwork."""
    import re
    from .watercolor_cards import report_table_png
    embed = check_embed(payload, chief_id)
    if embed is None:
        raise ValueError("Player not reported")
    def plain(value):
        def timestamp(match):
            try:
                return datetime.fromtimestamp(int(match.group(1)), timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            except (ValueError, OverflowError, OSError):
                return "Not reported"
        return re.sub(r"<t:(\d+):[A-Za-z]>", timestamp, value).replace("🟢 ", "").replace("⚪ ", "")
    rows = [("Chief ID", str(chief_id))]
    rows.extend((field.name, plain(field.value)) for field in embed.fields
                if field.name != "Recorded activity time (UTC)")
    # Shield has two representations of the same timestamp; retain one in the image.
    rows = [(label, value.split(" (")[0] if label == "Shield" else value) for label, value in rows]
    png = report_table_png("Player Profile", embed.title,
        (("Statistic", 65, 355, "lm"), ("Reported value", 950, 515, "rm")),
        rows, f"{freshness(payload)} · Reported activity may be stale")
    if avatar_bytes:
        from .watercolor_cards import insert_profile_portrait
        return insert_profile_portrait(png, avatar_bytes)
    return png


async def _profile_avatar(payload):
    """Fetch only public HTTPS image URLs, without credentials or redirects."""
    import aiohttp
    import ipaddress
    import socket
    from aiohttp.abc import AbstractResolver

    url = payload.get("player", {}).get("avatar_url")
    if not isinstance(url, str):
        return None
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None

    class PublicResolver(AbstractResolver):
        async def resolve(self, host, port=0, family=socket.AF_INET):
            records = await asyncio.get_running_loop().getaddrinfo(host, port, family=family,
                type=socket.SOCK_STREAM)
            if not records or any(not ipaddress.ip_address(record[4][0]).is_global for record in records):
                raise OSError("Non-public avatar host")
            return [{"hostname": host, "host": record[4][0], "port": port,
                     "family": record[0], "proto": record[2], "flags": socket.AI_NUMERICHOST}
                    for record in records]

        async def close(self):
            pass

    try:
        # Literal addresses bypass aiohttp's resolver and need separate validation.
        if parsed.port not in (None, 443):
            return None
        try:
            if not ipaddress.ip_address(parsed.hostname).is_global:
                return None
        except ValueError:
            pass
        async with aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=PublicResolver(), use_dns_cache=False),
                timeout=aiohttp.ClientTimeout(total=4), trust_env=False) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200 or not response.content_type.startswith("image/"):
                    return None
                data = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > 2 * 1024 * 1024:
                        return None
                return bytes(data)
    except (aiohttp.ClientError, OSError, ValueError, asyncio.TimeoutError):
        return None


async def profile_report_file(payload, chief_id, embed):
    import io
    try:
        avatar = await _profile_avatar(payload)
        png = await asyncio.to_thread(profile_report_png, payload, chief_id, avatar)
    except Exception:
        return None
    embed.set_image(url="attachment://player-profile.png")
    return discord.File(io.BytesIO(png), filename="player-profile.png")


def report_subtitle(payload, chief_id):
    return short(basic_fields(payload).get("name"), f"Chief {chief_id}", 120)


async def send_report_pages(interaction, pages, prefix, inspector=None):
    import io
    if inspector is not None:
        files, embeds = [], []
        for index, png in enumerate(pages, 1):
            filename = f"{prefix}-{index}.png"
            embed = discord.Embed()
            embed.set_image(url=f"attachment://{filename}")
            embeds.append(embed)
            files.append(discord.File(io.BytesIO(png), filename=filename))
        if not files or len(files) > 10:
            raise ValueError("Invalid number of inspector report pages")
        await interaction.edit_original_response(content=None, embeds=embeds, attachments=files, view=inspector)
        return
    for index, png in enumerate(pages, 1):
        filename = f"{prefix}-{index}.png"
        embed = discord.Embed()
        embed.set_image(url=f"attachment://{filename}")
        await interaction.followup.send(embed=embed, file=discord.File(io.BytesIO(png), filename=filename), ephemeral=True)


class InspectorSearchModal(discord.ui.Modal, title="Search Another Player"):
    chief_id = discord.ui.TextInput(label="Chief ID", placeholder="Enter Chief ID", max_length=16)

    def __init__(self, parent):
        super().__init__()
        self.parent = parent

    async def on_submit(self, interaction):
        if interaction.user.id != self.parent.requester_id:
            return await interaction.response.send_message("This search belongs to another member.", ephemeral=True)
        fid = str(self.chief_id.value).strip()
        if not fid.isascii() or not fid.isdecimal() or int(fid) <= 0:
            return await interaction.response.send_message("Enter a valid Chief ID.", ephemeral=True)
        await self.parent.load_profile(interaction, int(fid))


class CheckRefreshView(discord.ui.View):
    """User-scoped refresh; reuses the existing API client and quota limits."""

    def __init__(self, cog, chief_id, requester_id, origin=None):
        super().__init__(timeout=300)
        self.cog = cog
        self.chief_id = chief_id
        self.requester_id = requester_id
        self.origin = origin

    async def on_timeout(self):
        if self.origin is not None:
            try:
                await self.origin.edit_original_response(view=None)
            except (discord.HTTPException, discord.NotFound):
                pass

    @discord.ui.button(label="Close", style=discord.ButtonStyle.secondary, row=1)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            await interaction.edit_original_response(view=None)
        self.stop()

    async def interaction_check(self, interaction):
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "Only the person who ran /check can refresh this result.",
                ephemeral=True,
            )
            return False
        if getattr(self, "_pvp_busy", False):
            await interaction.response.send_message("A comparison is already being prepared.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Search Another Player", style=discord.ButtonStyle.primary, row=1)
    async def search(self, interaction, button):
        await interaction.response.send_modal(InspectorSearchModal(self))

    @discord.ui.button(label="Compare Player", style=discord.ButtonStyle.primary, row=1)
    async def compare(self, interaction, button):
        from .pvp_view import OpponentModal
        await interaction.response.send_modal(OpponentModal(self))

    @discord.ui.button(label="Share", style=discord.ButtonStyle.primary, row=2)
    async def share(self, interaction, button):
        await self.deliver_current(interaction, False)

    @discord.ui.button(label="Export Image", style=discord.ButtonStyle.secondary, row=2)
    async def export(self, interaction, button):
        await self.deliver_current(interaction, True)

    async def deliver_current(self, interaction, private):
        if getattr(self, "_sharing", False):
            return await interaction.response.send_message("A report is already being prepared.", ephemeral=True)
        message = interaction.message
        if not private:
            perms, app = interaction.permissions, interaction.app_permissions
            if not (perms.send_messages and app.send_messages and app.embed_links and
                    (not message.attachments or app.attach_files)):
                return await interaction.response.send_message("Cannot post here. Use Export Image instead.", ephemeral=True)
        if private and not message.attachments:
            return await interaction.response.send_message("No image available for this report.", ephemeral=True)
        self._sharing = True
        try:
            await interaction.response.defer(ephemeral=private, thinking=True)
            files = [await attachment.to_file() for attachment in message.attachments]
            await interaction.followup.send(embeds=[e.copy() for e in message.embeds], files=files,
                                            ephemeral=private, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            await interaction.followup.send("Could not deliver the report. Please try again.", ephemeral=True)
        finally:
            self._sharing = False

    @discord.ui.button(label="Back to Intelligence", style=discord.ButtonStyle.secondary, row=3)
    async def back(self, interaction, button):
        from .command_center import open_section
        center = self.cog.bot.get_cog("MainMenu")
        if center is None:
            return await interaction.response.send_message("Intelligence menu is unavailable.", ephemeral=True)
        await open_section(center, interaction, "intel", clear_attachments=True)
        self.stop()

    @discord.ui.button(label="Main Menu", style=discord.ButtonStyle.secondary, row=3)
    async def home(self, interaction, button):
        center = self.cog.bot.get_cog("MainMenu")
        if center is None:
            return await interaction.response.send_message("Main Menu is unavailable.", ephemeral=True)
        await center.show_main_menu(interaction, clear_attachments=True)
        self.stop()

    @discord.ui.button(label="Back to Player Profile", style=discord.ButtonStyle.secondary, row=2)
    async def profile(self, interaction, button):
        await self.load_profile(interaction, self.chief_id)

    @discord.ui.button(label="Stored Profile", style=discord.ButtonStyle.secondary, emoji="💾", row=0)
    async def stored(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Read /w's existing record without changing /w or exposing this tab publicly."""
        target = self.cog.bot.get_cog("WCommand")
        if target is None:
            await interaction.response.send_message(
                "Stored profile lookup is unavailable.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            stored = await asyncio.to_thread(target._read_stored, str(self.chief_id))
            if stored is None:
                await interaction.followup.send(
                    "This chief has no stored alliance profile.", ephemeral=True)
                return
            from .alliance_w_command import stored_profile_embed
            embed = stored_profile_embed(str(self.chief_id), *stored)
            await interaction.edit_original_response(content=None, embed=embed, view=self, attachments=[])
        except Exception:
            import logging
            logging.getLogger("bot").exception("Could not load /check stored profile")
            await interaction.followup.send(
                "Stored profile could not be loaded.", ephemeral=True)

    @discord.ui.button(label="Player History", style=discord.ButtonStyle.secondary, emoji="📈", row=0)
    async def history(self, interaction: discord.Interaction, button: discord.ui.Button):
        # /check's detail results are clean, private embeds. The standalone
        # /woshistory command retains its Intelligence navigation buttons.
        from .wos_player_history import load_history, delta_text, history_report_file
        await interaction.response.defer()
        try:
            rows = await asyncio.to_thread(load_history, self.chief_id)
        except Exception:
            import logging
            logging.getLogger("bot").exception("Could not load /check player history")
            await interaction.followup.send("Player history could not be loaded.", ephemeral=True)
            return
        embed = discord.Embed(
            title=f"Player history · {self.chief_id}",
            description=delta_text(rows),
        )
        embed.add_field(name="Saved observations", value=str(len(rows)))
        embed.set_footer(text="Historical changes reflect source snapshots, not actual login times")
        file = await history_report_file(self.chief_id, rows, embed)
        if file:
            from .watercolor_cards import image_only
            embed = image_only(embed, "player-history.png")
        await interaction.edit_original_response(content=None, embed=embed, view=self, attachments=[file] if file else [])

    @discord.ui.button(label="Arena Heroes", style=discord.ButtonStyle.secondary, emoji="⚔️", row=0)
    async def heroes(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.show_heroes(interaction, str(self.chief_id), inspector=self)

    @discord.ui.button(label="Chief Gear", style=discord.ButtonStyle.secondary, emoji="🧰", row=0)
    async def gear(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.show_gear(interaction, str(self.chief_id), inspector=self)

    @discord.ui.button(label="Detailed", style=discord.ButtonStyle.secondary, row=0)
    async def detailed(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        payload, error = await self.cog.get_player(self.chief_id, include=("base", "ranks", "troops"))
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        from .player_inspector_reports import detailed_pngs, detailed_power_note
        try:
            stats, stats_error = await self.cog.get_player_stats(self.chief_id)
            if not stats_error and isinstance(stats, dict) and stats.get("ok") is not False:
                payload = {**payload, "power_stats_response": stats}
        except Exception:
            # A pending or failed optional breakdown must not hide profile ranks.
            import logging
            logging.getLogger("bot").exception("Detailed player power stats unavailable")
        try:
            pages = await asyncio.to_thread(detailed_pngs, payload, report_subtitle(payload, self.chief_id))
            await send_report_pages(interaction, pages, "detailed", inspector=self)
        except Exception:
            from .player_inspector_reports import detailed_rows
            rows = detailed_rows(payload)
            embeds = []
            for start in range(0, max(1, len(rows)), 20):
                embed = discord.Embed(title="Detailed")
                embed.set_footer(text=detailed_power_note(payload))
                for name, value, rank in rows[start:start+20]:
                    embed.add_field(name=name[:256], value=(value + (f" · Rank {rank}" if rank else ""))[:1024] or "—", inline=False)
                embeds.append(embed)
            await interaction.edit_original_response(content=None, embeds=embeds, view=self, attachments=[])

    @discord.ui.button(label="Refresh", style=discord.ButtonStyle.secondary, emoji="🔄", row=1)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.load_profile(interaction, self.chief_id)

    async def load_profile(self, interaction, fid):
        await interaction.response.defer()
        payload, error = await self.cog.get_player(fid)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        embed = check_embed(payload, fid)
        if embed is None:
            await interaction.followup.send("No player object was found in the API response.", ephemeral=True)
            return
        await self.cog.save_observation(fid, payload)
        file = await profile_report_file(payload, fid, embed)
        if file:
            from .watercolor_cards import image_only
            embed = image_only(embed, "player-profile.png")
        self.chief_id = fid
        await interaction.edit_original_response(content=None, embed=embed, view=self,
                                                 attachments=[file] if file else [])
        return True


class ChiefStalker(commands.Cog):
    """Additional read-only API commands; does not alter Player Sync records."""

    def __init__(self, bot):
        self.bot = bot

    async def get_player(self, chief_id, include=("base",)):
        profile, key = await asyncio.to_thread(sync.load_connection)
        if not key or not sync.api_available(profile):
            return None, "Configure Player Sync and its API Key first."
        if not await sync._take_slot(profile):
            return None, "The configured daily API request limit has been reached."
        existing = self.bot.get_cog("AllianceApiSync")
        if existing is None:
            return None, "Player Sync is not loaded."
        # Keep the same configured endpoint and credentials, including query options.
        answer = await sync.fetch_player(existing.session(), with_include(profile, include), key, chief_id)
        if answer.status != 200:
            return None, describe_error(answer.status)
        if not isinstance(answer.payload, dict):
            return None, "The API returned no usable JSON object."
        return answer.payload, None

    async def get_player_stats(self, chief_id):
        """Optional official power stats, using the existing connection and quota."""
        profile, key = await asyncio.to_thread(sync.load_connection)
        if not key or not sync.api_available(profile):
            return None, "Player Sync unavailable"
        if urlsplit(str(profile.get("base_url") or "")).hostname != "api.whiteoutstats.com":
            return None, "Power stats unavailable for this provider"
        existing = self.bot.get_cog("AllianceApiSync")
        if existing is None or not await sync._take_slot(profile):
            return None, "Player Sync or request quota unavailable"
        answer = await sync.fetch_player_stats(existing.session(), profile, key, chief_id)
        if answer.status != 200:
            return None, describe_error(answer.status)
        if not isinstance(answer.payload, dict) or answer.payload.get("ok") is False:
            return None, "Power stats unavailable"
        return answer.payload, None

    async def save_observation(self, chief_id, payload):
        """Store distinct provider snapshots for the unified /check inspector."""
        from .wos_player_history import store_player
        try:
            return await asyncio.to_thread(store_player, chief_id, payload)
        except Exception:
            import logging
            logging.getLogger("bot").exception("Could not save /check player snapshot")
            return False

    @app_commands.command(name="check", description="Check a chief's reported activity and profile")
    @app_commands.describe(chief_id="In-game Chief ID")
    async def check(self, interaction: discord.Interaction, chief_id: str):
        # Keep lookups private, just like Player Inspector.
        await self.show_check(interaction, chief_id, private=True)

    async def show_check(self, interaction: discord.Interaction, chief_id: str,
                         private: bool = True):
        """Shared inspector. Command Center requests remain private."""
        await interaction.response.defer(thinking=True, ephemeral=private)
        if not chief_id.isascii() or not chief_id.isdecimal() or not (1 <= len(chief_id) <= 16):
            await interaction.followup.send("Enter a valid numeric Chief ID.", ephemeral=private)
            return
        numeric_id = int(chief_id)
        payload, error = await self.get_player(numeric_id)
        if error:
            # A failed API request must not hide an already stored /w profile.
            stored_cog = self.bot.get_cog("WCommand") if hasattr(self.bot, "get_cog") else None
            stored = None
            if stored_cog is not None:
                try:
                    stored = await asyncio.to_thread(stored_cog._read_stored, str(numeric_id))
                except Exception:
                    import logging
                    logging.getLogger("bot").exception("Could not read stored /check fallback")
            if stored is not None:
                from .alliance_w_command import stored_profile_embed
                embed = stored_profile_embed(str(numeric_id), *stored)
                embed.add_field(name="API status", value=error[:1024], inline=False)
                await interaction.followup.send(
                    embed=embed, ephemeral=private,
                    view=CheckRefreshView(self, numeric_id, interaction.user.id, origin=interaction),
                )
            else:
                await interaction.followup.send(error, ephemeral=private)
            return
        embed = check_embed(payload, numeric_id)
        if embed is None:
            await interaction.followup.send(
                "No player object was found in the API response.", ephemeral=private)
            return
        await self.save_observation(numeric_id, payload)
        file = await profile_report_file(payload, numeric_id, embed)
        if file:
            from .watercolor_cards import image_only
            embed = image_only(embed, "player-profile.png")
        await interaction.followup.send(
            embed=embed, ephemeral=private,
            **({"file": file} if file else {}),
            view=CheckRefreshView(self, numeric_id, interaction.user.id, origin=interaction),
        )

    @check.autocomplete("chief_id")
    async def autocomplete_chief_id(self, interaction: discord.Interaction, current: str):
        """Reuse /w's original name/ID autocomplete without modifying /w."""
        stored = self.bot.get_cog("WCommand") if hasattr(self.bot, "get_cog") else None
        if stored is None:
            return []
        return await stored.autocomplete_fid(interaction, current)

    @app_commands.command(name="wosshield", description="Display the last reported shield expiration")
    @app_commands.describe(chief_id="In-game Chief ID")
    async def wosshield(self, interaction: discord.Interaction, chief_id: str):
        await interaction.response.defer(thinking=True, ephemeral=True)
        if not chief_id.isascii() or not chief_id.isdecimal() or not (1 <= len(chief_id) <= 16):
            await interaction.followup.send("Enter a valid numeric Chief ID.", ephemeral=True)
            return
        payload, error = await self.get_player(int(chief_id))
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        data = basic_fields(payload)
        if not data:
            await interaction.followup.send("No player object was found in the API response.", ephemeral=True)
            return
        embed = discord.Embed(
            title=f"Shield · {str(data['name'] or chief_id)[:220]}",
            description=format_shield(data["shield"]),
        )
        embed.set_footer(text=f"{freshness(payload)} · The player may have refreshed their shield")
        await interaction.followup.send(embed=embed, ephemeral=True)


    @app_commands.command(name="wosheroes", description="Show a player's reported arena defence heroes")
    @app_commands.describe(chief_id="In-game Chief ID")
    async def wosheroes(self, interaction: discord.Interaction, chief_id: str):
        await self.show_heroes(interaction, chief_id)

    async def show_heroes(self, interaction, chief_id, inspector=None):
        if inspector is None:
            await interaction.response.defer(thinking=True, ephemeral=True)
        else:
            await interaction.response.defer()
        if not chief_id.isascii() or not chief_id.isdecimal() or not (1 <= len(chief_id) <= 16):
            await interaction.followup.send("Enter a valid numeric Chief ID.", ephemeral=True)
            return
        payload, error = await self.get_player(int(chief_id), include=("base", "heroes"))
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        heroes = arena_heroes(payload)
        if not heroes:
            await interaction.followup.send("No arena defence heroes were reported by the API.", ephemeral=True)
            return
        try:
            from .player_inspector_reports import arena_png, fetch_icons, objects
            images = []
            for hero in heroes[:5]:
                images.append(hero)
                images.extend(objects(hero.get("gear")))
                if isinstance(hero.get("exclusive_gear"), dict):
                    images.append(hero["exclusive_gear"])
            fetched = await fetch_icons(images, _profile_avatar)
            png = await asyncio.to_thread(arena_png, heroes[:5], basic_fields(payload).get("name"), fetched)
            if png:
                if inspector is None:
                    await send_report_pages(interaction, [png], "arena-defence")
                else:
                    await send_report_pages(interaction, [png], "arena-defence", inspector=inspector)
                return
        except Exception:
            import logging
            logging.getLogger("bot").exception("Arena report could not render")
        embed = discord.Embed(title=f"Arena Defence · Chief {chief_id}")
        for number, hero in enumerate(heroes[:5], 1):
            name = short(hero.get("name"), "Unnamed hero", 120)
            level = short(hero.get("level"))
            stars = short(hero.get("star_label") or hero.get("stars") or hero.get("star"))
            power = hero.get("power")
            weapon = hero.get("exclusive_gear_level")
            skills = hero.get("skill_levels")
            gear = hero.get("gear")
            skill_text = ", ".join(short(skill.get("level")) for skill in skills if isinstance(skill, dict)) if isinstance(skills, list) else "—"
            equipped = len([piece for piece in gear if isinstance(piece, dict)]) if isinstance(gear, list) else 0
            value = (
                f"Level: {level} · Stars: {stars}\n"
                f"Power: {power:,}" if isinstance(power, int) else f"Level: {level} · Stars: {stars}\nPower: —"
            )
            value += f"\nSkills: {skill_text[:180]} · Exclusive weapon: {short(weapon)}\nGear pieces: {equipped}"
            embed.add_field(name=f"{number}. {name}", value=value[:1024], inline=False)
        embed.set_footer(text=f"{freshness(payload)} · Arena defence lineup only")
        if inspector is None:
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.edit_original_response(content=None, embed=embed, attachments=[], view=inspector)

    @app_commands.command(name="wosgear", description="Show a player's reported chief equipment")
    @app_commands.describe(chief_id="In-game Chief ID")
    async def wosgear(self, interaction: discord.Interaction, chief_id: str):
        await self.show_gear(interaction, chief_id)

    async def show_gear(self, interaction, chief_id, inspector=None):
        if inspector is None:
            await interaction.response.defer(thinking=True, ephemeral=True)
        else:
            await interaction.response.defer()
        if not chief_id.isascii() or not chief_id.isdecimal() or not (1 <= len(chief_id) <= 16):
            await interaction.followup.send("Enter a valid numeric Chief ID.", ephemeral=True)
            return
        payload, error = await self.get_player(int(chief_id), include=("base", "chief_gear"))
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        items, reason = chief_equipment(payload)
        if reason:
            await interaction.followup.send(f"{reason}. {freshness(payload)}.", ephemeral=True)
            return
        try:
            from .player_inspector_reports import chief_pngs
            pages = await asyncio.to_thread(chief_pngs, items, report_subtitle(payload, chief_id))
            if inspector is None:
                await send_report_pages(interaction, pages, "chief-gear")
            else:
                await send_report_pages(interaction, pages, "chief-gear", inspector=inspector)
            return
        except Exception:
            import logging
            logging.getLogger("bot").exception("Chief gear report could not render")
        embed = discord.Embed(title=f"Chief Equipment · {chief_id}")
        for item in items[:20]:
            label = short(item.get("name") or item.get("slot"), "Equipment", 120)
            parts = [f"Tier: {short(item.get('tier'))}", f"Stars: {short(item.get('star'))}",
                     f"Strength: {short(item.get('strength_level'))}", f"Score: {short(item.get('score'))}"]
            gems = item.get("gems")
            if isinstance(gems, list):
                parts.append(f"Gems: {len(gems)}")
            embed.add_field(name=label, value=" · ".join(parts)[:1024], inline=False)
        if not items:
            embed.description = "No chief equipment items reported."
        embed.set_footer(text=f"{freshness(payload)} · Last reported equipment")
        if inspector is None:
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.edit_original_response(content=None, embed=embed, attachments=[], view=inspector)


async def setup(bot):
    await bot.add_cog(ChiefStalker(bot))

