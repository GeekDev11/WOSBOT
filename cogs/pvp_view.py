"""Private PvP mode inside the existing /check Player Inspector."""
import asyncio
import logging

import discord

from .chief_stalker import (
    CheckRefreshView, _profile_avatar, arena_heroes, chief_equipment,
    freshness, send_report_pages,
)
from .player_inspector_reports import fetch_icons, objects
from .pimp_my_bot import menu_timeout
from . import pvp_reports as reports

log = logging.getLogger("bot")


def valid_chief_id(raw):
    raw = str(raw).strip()
    return (raw.isascii() and raw.isdecimal() and 1 <= len(raw) <= 16
            and int(raw) > 0)


async def start_comparison(parent, first_id, interaction, raw, picker=None):
    if interaction.user.id != parent.requester_id:
        return await interaction.response.send_message("This comparison belongs to another member.", ephemeral=True)
    if parent.is_finished() or first_id != parent.chief_id or (picker is not None and picker.is_finished()):
        return await interaction.response.send_message("This profile has changed. Open Compare Player again.", ephemeral=True)
    if not valid_chief_id(raw):
        return await interaction.response.send_message("Enter a valid Chief ID.", ephemeral=True)
    opponent_id = int(raw)
    if opponent_id == int(first_id):
        return await interaction.response.send_message("Choose a different player.", ephemeral=True)
    if getattr(parent, "_pvp_busy", False):
        return await interaction.response.send_message("A comparison is already being prepared.", ephemeral=True)
    parent._pvp_busy = True
    try:
        await interaction.response.defer()
        view = PvpView(parent.cog, first_id, opponent_id, parent.requester_id, origin=interaction)
        if await view.load(interaction):
            parent.stop()
            if picker is not None:
                picker.stop()
    finally:
        parent._pvp_busy = False


class OpponentModal(discord.ui.Modal, title="Compare Player"):
    opponent = discord.ui.TextInput(label="Opponent Chief ID", placeholder="Enter Chief ID", max_length=16)

    def __init__(self, parent, picker=None):
        super().__init__()
        self.parent = parent
        self.first_id = parent.chief_id
        self.picker = picker

    async def on_submit(self, interaction):
        await start_comparison(self.parent, self.first_id, interaction,
                               self.opponent.value, self.picker)


class OpponentSearchModal(discord.ui.Modal, title="Search Saved Players"):
    query = discord.ui.TextInput(label="Player name or Chief ID", placeholder="Enter name or ID", max_length=100)

    def __init__(self, picker):
        super().__init__()
        self.picker = picker

    async def on_submit(self, interaction):
        if await self.picker.interaction_check(interaction):
            await interaction.response.defer()
            await self.picker.show(interaction, str(self.query.value).strip())


class OpponentSelect(discord.ui.Select):
    def __init__(self, picker, options):
        super().__init__(placeholder="Select saved opponent", options=options, row=0)
        self.picker = picker

    async def callback(self, interaction):
        await start_comparison(self.picker.parent, self.picker.first_id,
                               interaction, self.values[0], self.picker)


class OpponentPicker(discord.ui.View):
    """Keep the current report in place while searching the same roster as /check."""
    def __init__(self, parent):
        super().__init__(timeout=min(120, parent.timeout or 120))
        self.parent = parent
        self.first_id = parent.chief_id
        self.origin = None
        self._searching = False

    async def interaction_check(self, interaction):
        if interaction.user.id != self.parent.requester_id:
            await interaction.response.send_message("This comparison belongs to another member.", ephemeral=True)
            return False
        if self.is_finished() or self.parent.is_finished() or self.first_id != self.parent.chief_id:
            await interaction.response.send_message("This profile has changed. Open Compare Player again.", ephemeral=True)
            return False
        if self._searching or getattr(self.parent, "_pvp_busy", False):
            await interaction.response.send_message("Please wait for the current request.", ephemeral=True)
            return False
        return True

    async def show(self, interaction, query=""):
        self._searching = True
        try:
            choices = await self.parent.cog.autocomplete_chief_id(interaction, query)
        except Exception:
            log.exception("Saved opponent search unavailable")
            choices = []
        finally:
            self._searching = False
        if self.is_finished() or self.parent.is_finished() or self.first_id != self.parent.chief_id:
            return await interaction.followup.send("This profile has changed. Open Compare Player again.", ephemeral=True)
        options, seen = [], {int(self.first_id)}
        for choice in choices:
            raw = str(choice.value)
            if not valid_chief_id(raw) or int(raw) in seen:
                continue
            seen.add(int(raw))
            name = str(choice.name)
            suffix = f" ({raw})"
            if len(name) > 100:
                name = name.removesuffix(suffix)[:100-len(suffix)] + suffix
            options.append(discord.SelectOption(label=name, value=raw))
            if len(options) == 25:
                break
        for item in list(self.children):
            if isinstance(item, OpponentSelect):
                self.remove_item(item)
        if options:
            self.add_item(OpponentSelect(self, options))
        await interaction.edit_original_response(view=self)
        self.origin = interaction
        if query and not options:
            await interaction.followup.send("No saved players found. Search again or enter a Chief ID.", ephemeral=True)

    @discord.ui.button(label="Search Players", style=discord.ButtonStyle.primary, row=1)
    async def search(self, interaction, button):
        await interaction.response.send_modal(OpponentSearchModal(self))

    @discord.ui.button(label="Enter Chief ID", style=discord.ButtonStyle.secondary, row=1)
    async def manual(self, interaction, button):
        await interaction.response.send_modal(OpponentModal(self.parent, self))

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction, button):
        await interaction.response.edit_message(view=self.parent)
        self.parent.origin = interaction
        self.stop()

    async def on_timeout(self):
        if self.origin is not None and not self.parent.is_finished() and not getattr(self.parent, "_pvp_busy", False):
            try:
                await self.origin.edit_original_response(view=self.parent)
                self.parent.origin = self.origin
            except discord.HTTPException:
                pass


async def open_opponent_picker(parent, interaction):
    if getattr(parent, "_pvp_busy", False):
        return await interaction.response.send_message("Please wait for the current request.", ephemeral=True)
    parent._pvp_busy = True
    try:
        await interaction.response.defer()
        picker = OpponentPicker(parent)
        await picker.show(interaction)
    finally:
        parent._pvp_busy = False


class PvpView(discord.ui.View):
    def __init__(self, cog, first_id, opponent_id, requester_id, origin=None):
        super().__init__(timeout=menu_timeout())
        self.cog = cog
        self.chief_id = first_id
        self.opponent_id = opponent_id
        self.requester_id = requester_id
        self.origin = origin
        self.snapshots = None
        self.icons = None
        self._pvp_busy = False
        self.section = "overview"

    async def interaction_check(self, interaction):
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("This comparison belongs to another member.", ephemeral=True)
            return False
        if self._pvp_busy:
            await interaction.response.send_message("A comparison is already being prepared.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.origin is not None:
            try:
                await self.origin.edit_original_response(view=None)
            except discord.HTTPException:
                pass

    def set_gear_visible(self, visible):
        if visible and self.gear not in self.children:
            self.add_item(self.gear)
        elif not visible and self.gear in self.children:
            self.remove_item(self.gear)

    async def load(self, interaction):
        # Shared quota, connection and API client; no separate records or endpoint.
        # Only replace the current snapshots once both lookups and rendering succeed.
        old = self.snapshots, self.icons, self.section, self.gear in self.children
        try:
            snapshots = []
            for fid in (self.chief_id, self.opponent_id):
                payload, error = await self.cog.get_player(fid, include=reports.INCLUDES)
                if error or not isinstance(payload, dict) or not isinstance(payload.get("player"), dict):
                    await interaction.followup.send(f"Chief {fid}: {error or 'No player data reported.'}", ephemeral=True)
                    return False
                snapshots.append(payload)
            # Profile ranks alone do not include the full power breakdown.
            # Keep successful profile data usable if the stats request is pending or fails.
            for index, fid in enumerate((self.chief_id, self.opponent_id)):
                try:
                    stats, error = await self.cog.get_player_stats(fid)
                    if not error and isinstance(stats, dict) and stats.get("ok") is not False:
                        snapshots[index] = {**snapshots[index], "power_stats_response": stats}
                except Exception:
                    log.exception("Power stats unavailable for PvP Chief %s", fid)
            self.snapshots = tuple(snapshots)
            self.icons = None
            self.set_gear_visible(any(chief_equipment(p)[0] for p in snapshots))
            await self.render(interaction, "overview")
            return True
        except Exception:
            self.snapshots, self.icons, self.section, visible = old
            self.set_gear_visible(visible)
            log.exception("PvP comparison could not be loaded")
            await interaction.followup.send("Could not load the comparison. Please try again.", ephemeral=True)
            return False

    async def render(self, interaction, section):
        a, b = self.snapshots
        ids = self.chief_id, self.opponent_id
        def power_age(payload):
            stats = payload.get("power_stats_response")
            if not isinstance(stats, dict) or not isinstance(stats.get("stats"), dict):
                return "Power stats not available"
            return "Power stats · " + freshness(stats)
        identities = tuple(reports.identity(p, fid, freshness(p),
                                            power_age(p) if section == "overview" else None)
                           for p, fid in zip((a, b), ids))
        if section in ("overview", "labyrinth"):
            rows = reports.comparison_rows(a, b, reports.METRICS if section == "overview" else reports.LABYRINTH)
            title = "PvP Comparison" if section == "overview" else "Labyrinth"
            pages = [await asyncio.to_thread(reports.stats_png, title, rows, identities,
                                             (reports.state(a), reports.state(b)))]
        elif section == "troops":
            pages = await asyncio.to_thread(reports.text_pngs, "Troops", reports.troop_rows(a, b), identities)
        elif section == "gear":
            left, left_reason = chief_equipment(a)
            right, right_reason = chief_equipment(b)
            rows = reports.equipment_rows(left, right, left_reason, right_reason)
            pages = await asyncio.to_thread(reports.text_pngs, "Chief Gear & Charms", rows, identities)
        elif section == "arena":
            left, right = arena_heroes(a), arena_heroes(b)
            if self.icons is None:
                # Each player uses the existing bounded icon fetcher. No unbounded
                # combined list that could silently truncate the opponent's icons.
                fetched = {}
                for heroes in (left, right):
                    images = []
                    for hero in heroes[:5]:
                        images.append(hero)
                        images.extend(objects(hero.get("gear")))
                        if isinstance(hero.get("exclusive_gear"), dict):
                            images.append(hero["exclusive_gear"])
                    fetched.update(await fetch_icons(images, _profile_avatar))
                self.icons = fetched
            pages = [await asyncio.to_thread(reports.arena_comparison_png, left, right, identities, self.icons)]
        else:
            raise ValueError("Unknown PvP section")
        await send_report_pages(interaction, pages, f"pvp-{section}", inspector=self)
        self.section = section
        self.origin = interaction

    async def select(self, interaction, section):
        if self._pvp_busy:
            return await interaction.response.send_message("A comparison is already being prepared.", ephemeral=True)
        self._pvp_busy = True
        try:
            await interaction.response.defer()
            await self.render(interaction, section)
        except Exception:
            log.exception("PvP section could not render")
            await interaction.followup.send("Could not render this comparison. Please try again.", ephemeral=True)
        finally:
            self._pvp_busy = False

    @discord.ui.button(label="Overview", style=discord.ButtonStyle.primary, row=0)
    async def overview(self, interaction, button):
        await self.select(interaction, "overview")

    @discord.ui.button(label="Arena Comparison", style=discord.ButtonStyle.secondary, row=0)
    async def arena(self, interaction, button):
        await self.select(interaction, "arena")

    @discord.ui.button(label="Chief Gear & Charms", style=discord.ButtonStyle.secondary, row=0)
    async def gear(self, interaction, button):
        await self.select(interaction, "gear")

    @discord.ui.button(label="Troops", style=discord.ButtonStyle.secondary, row=0)
    async def troops(self, interaction, button):
        await self.select(interaction, "troops")

    @discord.ui.button(label="Labyrinth", style=discord.ButtonStyle.secondary, row=0)
    async def labyrinth(self, interaction, button):
        await self.select(interaction, "labyrinth")

    @discord.ui.button(label="Share / Post", style=discord.ButtonStyle.primary, row=1)
    async def share(self, interaction, button):
        await CheckRefreshView.deliver_current(self, interaction, False)

    @discord.ui.button(label="Export Image", style=discord.ButtonStyle.secondary, row=1)
    async def export(self, interaction, button):
        await CheckRefreshView.deliver_current(self, interaction, True)

    @discord.ui.button(label="Change Opponent", style=discord.ButtonStyle.primary, row=2)
    async def change(self, interaction, button):
        await open_opponent_picker(self, interaction)

    @discord.ui.button(label="Refresh Both", style=discord.ButtonStyle.secondary, row=2)
    async def refresh(self, interaction, button):
        if self._pvp_busy:
            return await interaction.response.send_message("A comparison is already being prepared.", ephemeral=True)
        self._pvp_busy = True
        try:
            await interaction.response.defer()
            await self.load(interaction)
        finally:
            self._pvp_busy = False

    @discord.ui.button(label="Back to Player Profile", style=discord.ButtonStyle.secondary, row=3)
    async def back(self, interaction, button):
        self._pvp_busy = True
        try:
            view = CheckRefreshView(self.cog, self.chief_id, self.requester_id, origin=interaction)
            if await view.load_profile(interaction, self.chief_id):
                self.stop()
        finally:
            self._pvp_busy = False

    @discord.ui.button(label="Main Menu", style=discord.ButtonStyle.secondary, row=3)
    async def home(self, interaction, button):
        center = self.cog.bot.get_cog("MainMenu")
        if center is None:
            return await interaction.response.send_message("Main Menu is unavailable.", ephemeral=True)
        await center.show_main_menu(interaction, clear_attachments=True)
        self.stop()
