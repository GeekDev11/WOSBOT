from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cogs.chief_stalker import CheckRefreshView
from cogs.pvp_view import PvpView, OpponentModal, OpponentPicker, OpponentSelect, OpponentSearchModal, start_comparison
from cogs.pvp_reports import INCLUDES


def picker_interaction(user_id=7):
    return SimpleNamespace(user=SimpleNamespace(id=user_id),
        response=SimpleNamespace(defer=AsyncMock(), send_modal=AsyncMock(),
                                 send_message=AsyncMock(), edit_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())


@pytest.mark.asyncio
async def test_compare_button_opens_saved_player_picker():
    lookup = AsyncMock(return_value=[
        SimpleNamespace(name="Self (123)", value="123"),
        SimpleNamespace(name="Sahin (456)", value="456"),
        SimpleNamespace(name="Duplicate (456)", value="456"),
        SimpleNamespace(name="Invalid", value="bad"),
    ])
    view = CheckRefreshView(SimpleNamespace(autocomplete_chief_id=lookup), 123, 7)
    interaction = picker_interaction()
    await view.compare.callback(interaction)
    lookup.assert_awaited_once_with(interaction, "")
    picker = interaction.edit_original_response.await_args.kwargs["view"]
    assert isinstance(picker, OpponentPicker)
    assert picker.first_id == 123
    select = next(item for item in picker.children if isinstance(item, OpponentSelect))
    assert [(o.label, o.value) for o in select.options] == [("Sahin (456)", "456")]
    await picker.manual.callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert isinstance(modal, OpponentModal)
    assert modal.first_id == 123
    assert modal.picker is picker
    await picker.search.callback(interaction)
    assert isinstance(interaction.response.send_modal.await_args.args[0], OpponentSearchModal)
    await picker.back.callback(interaction)
    interaction.response.edit_message.assert_awaited_once_with(view=view)
    assert picker.is_finished()
    assert not view.is_finished()


@pytest.mark.asyncio
async def test_opponent_search_uses_same_autocomplete_and_preserves_manual_entry():
    lookup = AsyncMock(return_value=[SimpleNamespace(name="Snowryja (456)", value="456")])
    parent = PvpView(SimpleNamespace(autocomplete_chief_id=lookup), 123, 789, 7)
    picker = OpponentPicker(parent)
    interaction = picker_interaction()
    await picker.show(interaction, "snow")
    lookup.assert_awaited_once_with(interaction, "snow")
    assert any(isinstance(item, OpponentSelect) for item in picker.children)
    lookup.return_value = []
    await picker.show(interaction, "no match")
    assert not any(isinstance(item, OpponentSelect) for item in picker.children)
    assert picker.manual in picker.children
    interaction.followup.send.assert_awaited_once()
    assert not await picker.interaction_check(picker_interaction(8))


@pytest.mark.asyncio
async def test_saved_opponent_selection_uses_same_comparison_flow(monkeypatch):
    parent = CheckRefreshView(object(), 123, 7)
    picker = OpponentPicker(parent)
    interaction = picker_interaction()
    load = AsyncMock(return_value=True)
    monkeypatch.setattr(PvpView, "load", load)
    await start_comparison(parent, 123, interaction, "456", picker)
    load.assert_awaited_once_with(interaction)
    assert parent.is_finished()
    assert picker.is_finished()


@pytest.mark.asyncio
async def test_stale_picker_and_same_player_cannot_start_comparison(monkeypatch):
    parent = CheckRefreshView(object(), 123, 7)
    picker = OpponentPicker(parent)
    interaction = picker_interaction()
    load = AsyncMock()
    monkeypatch.setattr(PvpView, "load", load)
    await start_comparison(parent, 123, interaction, "123", picker)
    interaction.response.send_message.assert_awaited_once()
    picker.stop()
    await start_comparison(parent, 123, interaction, "456", picker)
    load.assert_not_awaited()
    assert not parent.is_finished()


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
    assert OpponentPicker(view).timeout == 720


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
