from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cogs.chief_stalker import CheckRefreshView
from cogs.pvp_view import PvpView, OpponentModal
from cogs.pvp_reports import INCLUDES


@pytest.mark.asyncio
async def test_compare_button_opens_opponent_modal():
    view = CheckRefreshView(object(), 123, 7)
    interaction = SimpleNamespace(response=SimpleNamespace(send_modal=AsyncMock()))
    await view.compare.callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert isinstance(modal, OpponentModal)
    assert modal.first_id == 123


@pytest.mark.asyncio
async def test_load_reuses_api_and_overview_and_hides_private_gear():
    a = {"player": {"nick_name": "A"}, "chief_gear": {"hidden": True}}
    b = {"player": {"nick_name": "B"}, "chief_gear": {"hidden": True}}
    stats_a = {"stats": {"hero_power": {"value": 100, "rank": 5}}}
    stats_b = {"stats": {"hero_power": {"value": 200, "rank": 2}}}
    cog = SimpleNamespace(get_player=AsyncMock(side_effect=[(a, None), (b, None)]),
                          get_player_stats=AsyncMock(side_effect=[(stats_a, None), (stats_b, None)]))
    view = PvpView(cog, 123, 456, 7)
    view.render = AsyncMock()
    interaction = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))
    assert await view.load(interaction)
    assert view.snapshots == ({**a, "power_stats_response": stats_a}, {**b, "power_stats_response": stats_b})
    assert [call.args[0] for call in cog.get_player_stats.await_args_list] == [123, 456]
    assert view.gear not in view.children
    view.render.assert_awaited_once_with(interaction, "overview")
    assert [call.args[0] for call in cog.get_player.await_args_list] == [123, 456]
    assert all(call.kwargs["include"] == INCLUDES for call in cog.get_player.await_args_list)


@pytest.mark.asyncio
async def test_refresh_failure_preserves_existing_comparison():
    a = {"player": {"nick_name": "A"}}
    b = {"player": {"nick_name": "B"}}
    cog = SimpleNamespace(get_player=AsyncMock(side_effect=[(a, None), (None, "Quota reached")]))
    view = PvpView(cog, 123, 456, 7)
    view.snapshots = (a, b)
    view.render = AsyncMock()
    interaction = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))
    assert not await view.load(interaction)
    assert view.snapshots == (a, b)
    view.render.assert_not_awaited()
    interaction.followup.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_comparison_owner_only():
    view = PvpView(object(), 123, 456, 7)
    interaction = SimpleNamespace(user=SimpleNamespace(id=8), response=SimpleNamespace(send_message=AsyncMock()))
    assert not await view.interaction_check(interaction)
    interaction.response.send_message.assert_awaited_once()


def test_pvp_view_uses_configured_menu_timeout(monkeypatch):
    monkeypatch.setattr("cogs.pvp_view.menu_timeout", lambda: 720)
    view = PvpView(object(), 123, 456, 7)
    assert view.timeout == 720


@pytest.mark.asyncio
async def test_pending_power_stats_preserves_profile_and_other_player_stats():
    a = {"player": {"nick_name": "A"}}
    b = {"player": {"nick_name": "B"}}
    stats_b = {"stats": {"expert_power": {"value": 500, "rank": 11}}}
    cog = SimpleNamespace(get_player=AsyncMock(side_effect=[(a, None), (b, None)]),
                          get_player_stats=AsyncMock(side_effect=[(None, "Pending"), (stats_b, None)]))
    view = PvpView(cog, 123, 456, 7)
    view.render = AsyncMock()
    interaction = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))
    assert await view.load(interaction)
    assert view.snapshots == (a, {**b, "power_stats_response": stats_b})
    view.render.assert_awaited_once_with(interaction, "overview")
