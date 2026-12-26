"""Coordinator tests — login wiring, failure tracking and the repair issue."""

import logging
from datetime import timedelta
from functools import partial
from unittest.mock import AsyncMock, patch

import httpx
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_NAME, CONF_PASSWORD
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.dt import utcnow
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mymedicalguardian.api import (
    AuthError,
    FetchError,
    PortalClient,
    Snapshot,
)
from custom_components.mymedicalguardian.const import DOMAIN
from custom_components.mymedicalguardian.coordinator import (
    ISSUE_PORTAL_UNREACHABLE,
    PORTAL_UNREACHABLE_AFTER,
    MGCoordinator,
    async_cleanup_entry,
)

from .fixtures import ACTIVITY, EMAIL, PASSWORD, FakePortal

FETCH = "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot"
ENTRY_DATA = {
    CONF_NAME: "Mom",
    CONF_EMAIL: "test@example.com",
    CONF_PASSWORD: "secret",
}


async def _make_coordinator(hass) -> MGCoordinator:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="test@example.com", data=ENTRY_DATA
    )
    entry.add_to_hass(hass)
    return MGCoordinator(hass, entry)


class TestRepairIssueLifecycle:
    async def test_first_failure_does_not_create_issue(self, hass):
        coord = await _make_coordinator(hass)
        with patch(
            "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
            AsyncMock(side_effect=FetchError("transient")),
        ):
            await coord.async_refresh()

        registry = ir.async_get(hass)
        assert registry.async_get_issue(DOMAIN, coord._issue_id) is None
        assert coord._first_failure_at is not None

    async def test_persistent_failure_creates_issue(self, hass):
        coord = await _make_coordinator(hass)
        long_ago = utcnow() - PORTAL_UNREACHABLE_AFTER - timedelta(minutes=1)
        coord._first_failure_at = long_ago
        with patch(
            "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
            AsyncMock(side_effect=FetchError("still down")),
        ):
            await coord.async_refresh()

        registry = ir.async_get(hass)
        issue = registry.async_get_issue(DOMAIN, coord._issue_id)
        assert issue is not None
        assert issue.translation_placeholders["reason"] == "still down"

    async def test_success_clears_issue_and_resets_counter(self, hass):
        coord = await _make_coordinator(hass)
        # Pre-seed an issue + failure timestamp
        ir.async_create_issue(
            hass,
            DOMAIN,
            coord._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PORTAL_UNREACHABLE,
        )
        coord._first_failure_at = utcnow() - timedelta(hours=48)

        with patch(
            "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
            AsyncMock(return_value=Snapshot()),
        ):
            await coord.async_refresh()

        assert coord._first_failure_at is None
        registry = ir.async_get(hass)
        assert registry.async_get_issue(DOMAIN, coord._issue_id) is None

    async def test_first_failure_persists_across_coordinator_recreation(self, hass):
        # ConfigEntryNotReady retries recreate the coordinator; the first-failure
        # time must survive so the repair issue can eventually fire.
        entry = MockConfigEntry(
            domain=DOMAIN, unique_id="test@example.com", data=ENTRY_DATA
        )
        entry.add_to_hass(hass)
        coord1 = MGCoordinator(hass, entry)
        with patch(
            "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
            AsyncMock(side_effect=FetchError("down")),
        ):
            await coord1.async_refresh()
        first = coord1._first_failure_at
        assert first is not None

        # A fresh coordinator for the same entry sees the persisted timestamp.
        coord2 = MGCoordinator(hass, entry)
        assert coord2._first_failure_at == first

    async def test_auth_error_also_clears_portal_issue(self, hass):
        """AuthError proves the portal IS reachable, so any pending
        portal-unreachable issue should clear."""
        coord = await _make_coordinator(hass)
        ir.async_create_issue(
            hass,
            DOMAIN,
            coord._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PORTAL_UNREACHABLE,
        )
        coord._first_failure_at = utcnow() - timedelta(hours=48)

        with patch(
            "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
            AsyncMock(side_effect=AuthError("password changed")),
        ):
            await coord.async_refresh()

        # Coordinator's last_update_success is False (AuthError flowed through)
        # but the portal-unreachable issue is gone.
        assert coord._first_failure_at is None
        registry = ir.async_get(hass)
        assert registry.async_get_issue(DOMAIN, coord._issue_id) is None

    async def test_two_entries_keep_independent_repair_issues(self, hass):
        # Two accounts (two config entries) must not collide on one repair issue:
        # one entry's recovery must not delete the other's still-valid issue.
        e1 = MockConfigEntry(
            domain=DOMAIN,
            unique_id="a@example.com",
            data={**ENTRY_DATA, CONF_EMAIL: "a@example.com"},
        )
        e2 = MockConfigEntry(
            domain=DOMAIN,
            unique_id="b@example.com",
            data={**ENTRY_DATA, CONF_EMAIL: "b@example.com"},
        )
        e1.add_to_hass(hass)
        e2.add_to_hass(hass)
        c1, c2 = MGCoordinator(hass, e1), MGCoordinator(hass, e2)
        c1._first_failure_at = utcnow() - timedelta(hours=48)
        c2._first_failure_at = utcnow() - timedelta(hours=48)
        with patch(
            "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
            AsyncMock(side_effect=FetchError("down")),
        ):
            await c1.async_refresh()
            await c2.async_refresh()

        reg = ir.async_get(hass)
        assert c1._issue_id != c2._issue_id
        assert reg.async_get_issue(DOMAIN, c1._issue_id) is not None
        assert reg.async_get_issue(DOMAIN, c2._issue_id) is not None

        # c1's portal recovers; c2's issue must survive.
        with patch(
            "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
            AsyncMock(return_value=Snapshot()),
        ):
            await c1.async_refresh()
        assert reg.async_get_issue(DOMAIN, c1._issue_id) is None
        assert reg.async_get_issue(DOMAIN, c2._issue_id) is not None

    async def test_cleanup_entry_clears_timestamp_and_repair_issue(self, hass):
        entry = MockConfigEntry(
            domain=DOMAIN, unique_id="test@example.com", data=ENTRY_DATA
        )
        entry.add_to_hass(hass)
        coord = MGCoordinator(hass, entry)
        coord._first_failure_at = utcnow()
        ir.async_create_issue(
            hass,
            DOMAIN,
            coord._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PORTAL_UNREACHABLE,
        )
        assert coord._first_failure_at is not None

        async_cleanup_entry(hass, entry.entry_id)

        assert coord._first_failure_at is None
        # The orphaned repair issue is gone too.
        assert ir.async_get(hass).async_get_issue(DOMAIN, coord._issue_id) is None


def _portal_client(portal: FakePortal):
    return patch(
        "custom_components.mymedicalguardian.coordinator.PortalClient",
        partial(PortalClient, transport=portal.transport),
    )


async def _set_up(hass, portal: FakePortal) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=EMAIL,
        title="Mom",
        data={CONF_NAME: "Mom", CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD},
    )
    entry.add_to_hass(hass)
    with _portal_client(portal):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_entities_show_what_the_portal_sent(hass):
    # Whole path: stored login -> portal -> entities. The fake portal refuses any
    # other email and password, so a swapped pair cannot load.
    entry = await _set_up(hass, FakePortal())

    assert entry.state is ConfigEntryState.LOADED
    tracker = hass.states.get("device_tracker.mom_location").attributes
    assert (tracker["latitude"], tracker["longitude"]) == (39.7817, -89.6501)
    assert tracker["address"] == "123 Main St, Springfield, IL 62701, USA"
    assert hass.states.get("sensor.mom_battery").state == "95"
    assert hass.states.get("sensor.mom_steps_today").state == "1875"
    assert hass.states.get("sensor.mom_event").state == "Heartbeat Check In"
    assert hass.states.get("sensor.mom_last_seen").state == "2026-05-12T14:21:56+00:00"
    signal = hass.states.get("sensor.mom_signal")
    assert (signal.state, signal.attributes["slug"]) == ("Good", "good")
    assert hass.states.get("binary_sensor.mom_charging").state == "off"


async def test_rejected_login_starts_reauth(hass):
    portal = FakePortal()
    portal.sign_in = httpx.Response(401, json={"error": "invalid_credentials"})
    entry = await _set_up(hass, portal)

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert [f["context"]["source"] for f in hass.config_entries.flow.async_progress()]
    assert entry.async_get_active_flows(hass, {"reauth"})


async def test_dropped_connection_fails_the_poll_and_recovers(hass):
    portal = FakePortal()
    good = portal.replies[ACTIVITY]
    entry = await _set_up(hass, portal)
    coordinator = entry.runtime_data

    portal.replies[ACTIVITY] = httpx.ReadTimeout("slow")
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert coordinator._first_failure_at is not None

    portal.replies[ACTIVITY] = good
    await coordinator.async_refresh()
    assert coordinator.last_update_success is True
    assert coordinator._first_failure_at is None


async def test_repair_is_raised_after_one_hour_of_failures(hass, freezer):
    coord = await _make_coordinator(hass)
    registry = ir.async_get(hass)
    with patch(FETCH, AsyncMock(side_effect=FetchError("down"))):
        await coord.async_refresh()
        freezer.tick(timedelta(minutes=59))
        await coord.async_refresh()
        assert registry.async_get_issue(DOMAIN, coord._issue_id) is None
        freezer.tick(timedelta(minutes=1))
        await coord.async_refresh()
    issue = registry.async_get_issue(DOMAIN, coord._issue_id)
    assert issue.severity is ir.IssueSeverity.ERROR


async def test_failing_side_feed_is_logged_once(hass, caplog):
    coord = await _make_coordinator(hass)
    bad, good = Snapshot(feed_errors=("steps returned status 500",)), Snapshot()
    with (
        caplog.at_level(logging.WARNING),
        patch(FETCH, AsyncMock(side_effect=[bad, bad, good, bad])),
    ):
        for _ in range(4):
            await coord.async_refresh()
    logged = [r for r in caplog.messages if "missing: steps returned status 500" in r]
    assert len(logged) == 2  # once when it broke, once when it broke again
