"""Whiteout Stats SvS dashboard (Frosty entitlement required)."""
import asyncio
import io
import time

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from . import alliance_api_sync as sync
from .pimp_my_bot import menu_timeout
from . import state_comparison_cards as cards

API_BASE = "https://api.whiteoutstats.com"


def parse_matchup(payload):
    if not isinstance(payload, dict) or payload.get("ok") is False:
        raise ValueError("SvS matchup not available")
    state = payload.get("state")
    opponent = payload.get("opponent")
    if not isinstance(state, dict):
        raise ValueError("SvS state missing")
    return {
        "season": payload.get("season"),
        "stage": payload.get("stage"),
        "bye": payload.get("bye") is True,
        "state": state.get("kid"),
        "opponent": opponent.get("kid") if isinstance(opponent, dict) else None,
    }


def parse_scores(payload):
    if not isinstance(payload, dict) or payload.get("ok") is False:
        raise ValueError("SvS score data unavailable")
    days = payload.get("days")
    if not isinstance(days, list):
        raise ValueError("SvS day score list missing")
    return {
        "season": payload.get("season"),
        "state": payload.get("state"),
        "opponent": payload.get("opponent"),
        "score": payload.get("score"),
        "opponent_score": payload.get("opponent_score"),
        "days": [day for day in days if isinstance(day, dict)][:5],
    }


def show_score(value):
    return f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else "Not reported"


class SvsShareView(discord.ui.View):
    def __init__(self, user_id, cog, state_id, embed, info=None, png=None):
        super().__init__(timeout=menu_timeout())
        self.user_id, self.cog, self.state_id = user_id, cog, state_id
        self.embed, self.info, self.png = embed, info, png
        self.lock = asyncio.Lock()
        self.share.disabled = self.export.disabled = png is None

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("Open your own scoreboard.", ephemeral=True)
        return False

    async def deliver(self, interaction, private):
        if self.png is None:
            await interaction.response.send_message("No scoreboard available.", ephemeral=True)
            return
        await cards.deliver(interaction, self.embed, self.png, private=private)

    @discord.ui.button(label="Refresh", style=discord.ButtonStyle.secondary, row=0)
    async def refresh(self, interaction, button):
        if self.lock.locked():
            await interaction.response.send_message("Refresh already running.", ephemeral=True)
            return
        async with self.lock:
            await interaction.response.defer()
            embed, info, png = await self.cog.dashboard(self.state_id)
            self.embed, self.info, self.png = embed, info, png
            self.share.disabled = self.export.disabled = png is None
            await interaction.edit_original_response(embed=embed, view=self, attachments=score_files(png))

    @discord.ui.button(label="Share", style=discord.ButtonStyle.primary, row=0)
    async def share(self, interaction, button):
        await self.deliver(interaction, False)

    @discord.ui.button(label="Export Image", style=discord.ButtonStyle.secondary, row=0)
    async def export(self, interaction, button):
        await self.deliver(interaction, True)

    @discord.ui.button(label="Back to Intelligence", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction, button):
        from .command_center import open_section
        center = interaction.client.get_cog("MainMenu")
        if center is None:
            await interaction.response.send_message("Open /settings to return.", ephemeral=True)
            return
        await interaction.response.edit_message(attachments=[], view=None)
        await open_section(center, interaction, "intel")

    @discord.ui.button(label="Main Menu", style=discord.ButtonStyle.secondary, row=1)
    async def home(self, interaction, button):
        center = interaction.client.get_cog("MainMenu")
        if center is None:
            await interaction.response.send_message("Open /settings to return.", ephemeral=True)
            return
        await interaction.response.edit_message(attachments=[], view=None)
        await center.show_main_menu(interaction)


def score_files(png):
    return [discord.File(io.BytesIO(png), filename="state-intelligence.png")] if png else []


class WosSvs(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._dashboard_cache = {}
        self._dashboard_lock = asyncio.Lock()

    async def fetch(self, state_id, scores=False):
        profile, key = await asyncio.to_thread(sync.load_connection)
        if not key or not sync.api_available(profile):
            return None, "Configure Whiteout Stats under Player Sync first."
        if not await sync._take_slot(profile):
            return None, "Configured API request budget exhausted."
        cog = self.bot.get_cog("AllianceApiSync")
        if cog is None:
            return None, "Player Sync is not loaded."
        endpoint = "svs/scores" if scores else "svs"
        url = f"{API_BASE}/v1/states/{state_id}/{endpoint}"
        try:
            async with cog.session().get(
                url, headers={"Accept": "application/json", profile["auth_header"]: key},
                timeout=sync.REQUEST_TIMEOUT,
            ) as response:
                if response.status == 403:
                    return None, "SvS API access requires an active Frosty subscription."
                if response.status == 404:
                    return None, "No published SvS matchup or scores are available for this state."
                if response.status != 200:
                    return None, f"Whiteout Stats returned HTTP {response.status}."
                payload = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None, "Whiteout Stats did not return usable JSON."
        try:
            return parse_scores(payload) if scores else parse_matchup(payload), None
        except ValueError as exc:
            return None, str(exc)

    @app_commands.command(name="wossvs", description="View an SvS matchup from Whiteout Stats (Frosty)")
    @app_commands.describe(state_id="State number")
    async def wossvs(self, interaction: discord.Interaction, state_id: int):
        return await self.show_wossvs(interaction, state_id)

    async def dashboard(self, state_id):
        async with self._dashboard_lock:
            now = time.monotonic()
            cached = self._dashboard_cache.get(state_id)
            if cached and now-cached[0] < 300:
                return cached[1]
            matchup, error = await self.fetch(state_id)
            embed = discord.Embed(title=f"SvS Intelligence · State {state_id}")
            if error:
                embed.description = error
                return embed, None, None
            opponent = matchup.get("opponent")
            embed.title = f"SvS · {state_id} vs {opponent}" if opponent else f"SvS · State {state_id}"
            embed.description = f"Season {matchup.get('season') or '—'} · {str(matchup.get('stage') or 'Unknown').title()}"
            if matchup.get("bye") or not opponent:
                embed.description += "\nBye" if matchup.get("bye") else "\nOpponent not announced"
                return embed, None, None
            info, error = await self.fetch(state_id, scores=True)
            if error or str(info.get("state")) != str(state_id) or str(info.get("opponent")) != str(opponent):
                embed.description += "\n" + (error or "Scoreboard does not match the current matchup.")
                return embed, None, None
            rows = cards.svs_rows(info)
            x, y = info["score"], info["opponent_score"]
            if cards.number(x) and cards.number(y):
                embed.description += "\n" + (f"State {state_id if x>y else opponent} leads by {abs(x-y):,}" if x!=y else "Scores tied")
            embed.set_footer(text="Whiteout Stats · Cached scores, refresh interval 5 minutes")
            try:
                png = await asyncio.to_thread(cards.card_png, "SvS preparation", state_id, opponent,
                                               rows, f"Season {info.get('season') or '—'} · Whiteout Stats", full_scores=True)
                embed.set_image(url="attachment://state-intelligence.png")
            except Exception:
                png = None
                for label, _, _, x, y in rows:
                    embed.add_field(name=label,value=f"{cards.fmt(x)} vs {cards.fmt(y)}",inline=False)
            result = (embed, info, png)
            self._dashboard_cache = {k:v for k,v in self._dashboard_cache.items() if now-v[0]<300}
            self._dashboard_cache[state_id] = (now,result)
            return result

    async def show_wossvs(self, interaction: discord.Interaction, state_id: int):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if state_id <= 0:
            await interaction.followup.send("Enter a positive state number.", ephemeral=True)
            return
        embed, info, png = await self.dashboard(state_id)
        view = SvsShareView(interaction.user.id, self, state_id, embed, info, png)
        await interaction.followup.send(embed=embed, files=score_files(png), view=view, ephemeral=True)

    @app_commands.command(name="wossvsscores", description="View preparation scores from Whiteout Stats (Frosty)")
    @app_commands.describe(state_id="State number")
    async def wossvsscores(self, interaction: discord.Interaction, state_id: int):
        await self.show_wossvs(interaction, state_id)


async def setup(bot):
    await bot.add_cog(WosSvs(bot))
