"""Portal client tests: feeds, session renewal, refusals and format changes."""

import json
import ssl
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from custom_components.mymedicalguardian.api import (
    UA,
    AuthError,
    DeviceStatus,
    FetchError,
    PortalClient,
    _finite_float,
    _parse_alerts,
    _parse_location,
    _parse_status,
    _parse_steps,
    _parse_utc,
)

from .fixtures import (
    ACCOUNT,
    ACTIVITY,
    EMAIL,
    LOCATION,
    PASSWORD,
    SIGN_IN,
    STATUS,
    STEPS,
    FakePortal,
    account,
    activity,
    card,
    emergency,
    fix,
    locations,
    signed_in,
    status,
)


def _client(portal: FakePortal, password: str = PASSWORD) -> PortalClient:
    return PortalClient(EMAIL, password, verify=True, transport=portal.transport)


def _names(payload) -> list[tuple[str, str]]:
    return [(a.type, a.portal_type) for a in _parse_alerts(payload)]


# --- a whole poll ---


async def test_poll_reads_every_feed():
    async with _client(FakePortal()) as client:
        snap = await client.fetch_snapshot()

    assert snap.status == DeviceStatus("MGMini-Pearl VZ", 95, "Good")
    assert snap.steps_today == 1875
    assert snap.charging is False
    assert snap.latest_alert.type == "Off Cradle"
    loc = snap.latest_location
    assert (loc.latitude, loc.longitude) == (39.7817, -89.6501)
    assert loc.address == "123 Main St, Springfield, IL 62701, USA"
    assert loc.event == "Heartbeat Check In"
    assert loc.observed_at == datetime(2026, 5, 12, 14, 21, 56, 817000, tzinfo=UTC)
    assert loc.observed_raw == "May 12, 2026 10:21 AM EDT"
    assert snap.extra_recipients == 0
    assert snap.feed_errors == ()


async def test_wire_contract():
    portal = FakePortal()
    async with _client(portal) as client:
        await client.fetch_snapshot()

    assert portal.paths == [SIGN_IN, ACTIVITY, STATUS, LOCATION, STEPS]
    sign_in, feed, *_, location, _ = portal.requests
    assert sign_in.method == "POST"
    assert json.loads(sign_in.content) == {"email": EMAIL, "password": PASSWORD}
    assert {str(r.url.copy_with(path="/", query=None)) for r in portal.requests} == {
        "https://app.medicalguardian.com/"
    }
    assert {r.headers["user-agent"] for r in portal.requests} == {UA}
    assert {r.headers["accept"] for r in portal.requests} == {"application/json"}
    assert dict(feed.url.params) == {"limit": "50", "timezone": "UTC"}
    assert {r.method for r in portal.requests[1:]} == {"GET"}
    # Ids can hold characters that mean something in a path, so they are escaped.
    assert feed.url.raw_path.startswith(b"/api/uap/accounts/1000%2F001/activity?")
    assert b"/%2801%2900000000000000%2821%29TE%2FST/" in location.url.raw_path


def test_http_client_settings():
    # The caller's TLS context must reach httpx, and redirects must stay off.
    context, transport = ssl.create_default_context(), FakePortal().transport
    with patch("custom_components.mymedicalguardian.api.httpx.AsyncClient") as made:
        PortalClient(EMAIL, PASSWORD, verify=context, transport=transport)
    assert made.call_args.kwargs == {
        "base_url": "https://app.medicalguardian.com",
        "headers": {"User-Agent": UA, "Accept": "application/json"},
        "follow_redirects": False,
        "timeout": 30.0,
        "verify": context,
        "transport": transport,
    }


def test_user_agent_version_matches_manifest():
    root = Path(__file__).parent.parent / "custom_components/mymedicalguardian"
    version = json.loads((root / "manifest.json").read_text())["version"]
    assert f"ha-mymedicalguardian/{version}" == UA


# --- session ---


async def test_session_is_reused_between_polls():
    portal = FakePortal()
    async with _client(portal) as client:
        await client.fetch_snapshot()
        await client.fetch_snapshot()
    assert portal.paths.count(SIGN_IN) == 1


async def test_ended_session_signs_in_again_within_the_poll():
    portal = FakePortal()
    async with _client(portal) as client:
        await client.fetch_snapshot()
        portal.end_session()
        snap = await client.fetch_snapshot()
    assert portal.paths.count(SIGN_IN) == 2
    assert snap.latest_alert.type == "Off Cradle"
    assert snap.feed_errors == ()
    feeds = [r for r in portal.requests if r.url.path == ACTIVITY]
    assert len({str(r.url) for r in feeds}) == 1  # the retry asks the same question


async def test_feed_that_refuses_a_fresh_session_is_not_a_bad_password():
    portal = FakePortal()
    portal.replies[ACTIVITY] = httpx.Response(401, json={"kind": "auth"})
    async with _client(portal) as client:
        with pytest.raises(FetchError, match="activity feed returned status 401"):
            await client.fetch_snapshot()
    assert portal.paths.count(SIGN_IN) == 2  # tried once more, then gave up


async def test_dropped_connection_names_the_feed():
    portal = FakePortal()
    portal.replies[ACTIVITY] = httpx.ReadTimeout("slow")
    async with _client(portal) as client:
        with pytest.raises(FetchError, match=r"^activity feed failed: ReadTimeout$"):
            await client.fetch_snapshot()


async def test_connection_dropped_after_renewal_names_the_feed():
    portal = FakePortal()
    refusals = iter([httpx.Response(401), httpx.ReadTimeout("slow")])

    class Refuses(dict):
        def get(self, path, default=None):
            return next(refusals) if path == ACTIVITY else super().get(path, default)

    portal.replies = Refuses(portal.replies)
    async with _client(portal) as client:
        with pytest.raises(FetchError, match=r"^activity feed failed: ReadTimeout$"):
            await client.fetch_snapshot()


async def test_poll_after_a_failed_one_starts_from_a_new_sign_in():
    portal = FakePortal()
    good = portal.replies[ACTIVITY]
    async with _client(portal) as client:
        portal.replies[ACTIVITY] = httpx.Response(200, text="<html>signed out</html>")
        with pytest.raises(FetchError, match="activity feed returned non-JSON"):
            await client.fetch_snapshot()
        portal.replies[ACTIVITY] = good
        await client.fetch_snapshot()
    assert portal.paths.count(SIGN_IN) == 2


async def test_password_changed_during_a_session_is_an_auth_error():
    portal = FakePortal()
    async with _client(portal) as client:
        await client.fetch_snapshot()
        portal.end_session()
        portal.sign_in = httpx.Response(401, json={"error": "invalid_credentials"})
        with pytest.raises(AuthError):
            await client.fetch_snapshot()


# --- sign-in refusals: only what the user must fix is an AuthError ---


async def test_wrong_password_is_an_auth_error():
    async with _client(FakePortal(), password="wrong") as client:
        with pytest.raises(AuthError, match=r"^login rejected — check email/password$"):
            await client.fetch_snapshot()


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(401, json={"error": "invalid_credentials"}),
        httpx.Response(400, json={"error": "email_login_required"}),
    ],
    ids=["invalid-credentials", "email-login-required"],
)
async def test_refusals_the_portal_blames_on_the_login(reply):
    portal = FakePortal()
    portal.sign_in = reply
    async with _client(portal) as client:
        with pytest.raises(AuthError):
            await client.fetch_snapshot()


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (httpx.Response(401, json={"error": "account_locked"}), r"401 \(account_lock"),
        # A proxy or maintenance page can answer 401 too. Only the portal's own
        # verdict on the login may stop polling.
        (httpx.Response(401, text="<html>"), r"sign-in returned status 401 \(None\)"),
        (httpx.Response(401, json=["list"]), r"sign-in returned status 401 \(None\)"),
        (httpx.Response(503, json={"error": {"code": "x"}}), "sign-in returned status"),
        (httpx.Response(403, text="blocked"), r"sign-in returned status 403 \(None\)"),
        (httpx.Response(429, json={}), "sign-in returned status 429"),
        (httpx.Response(503, text="maintenance"), "sign-in returned status 503"),
        (httpx.Response(200, text="<html></html>"), "sign-in returned non-JSON"),
        (["not an object"], "^sign-in reply is not an object$"),
        ({"success": True}, "^sign-in reply lists no accounts$"),
        ({"accessibleAccounts": [{"accountNumber": None}, 5]}, "lists no accounts"),
        (
            {"requiresEmailVerification": True, "email": EMAIL},
            "verify this account's email; sign in once at https://app.medicalguardian",
        ),
        (httpx.ConnectTimeout("slow"), "sign-in failed: ConnectTimeout"),
        (OSError("no route"), "sign-in failed: OSError"),
    ],
)
async def test_portal_trouble_at_sign_in_is_retried(reply, message):
    portal = FakePortal()
    portal.sign_in = reply
    async with _client(portal) as client:
        with pytest.raises(FetchError, match=message):
            await client.fetch_snapshot()


async def test_moved_portal_names_the_new_host_and_is_not_followed():
    # What happened on 2026-12-15: every address began redirecting elsewhere.
    portal = FakePortal()
    portal.sign_in = httpx.Response(302, headers={"location": "https://new.example/x"})
    async with _client(portal) as client:
        with pytest.raises(FetchError, match=r"sign-in redirected to new\.example"):
            await client.fetch_snapshot()
    assert portal.paths == [SIGN_IN]


# --- which account ---


async def test_selected_account_is_tracked_and_others_are_counted():
    portal = FakePortal()
    portal.sign_in = signed_in(account("2000002", "other"), account())
    async with _client(portal) as client:
        snap = await client.fetch_snapshot()
    assert ACTIVITY in portal.paths
    assert snap.extra_recipients == 1


async def test_first_account_is_tracked_when_none_is_selected():
    portal = FakePortal()
    portal.sign_in = signed_in(
        account(), account("2000002"), selectedAccountNumber=None
    )
    async with _client(portal) as client:
        await client.fetch_snapshot()
    assert f"/api/uap/accounts/{ACCOUNT}/activity" in portal.paths


async def test_account_without_a_device_has_no_location():
    portal = FakePortal()
    portal.sign_in = signed_in(account(device=None))
    async with _client(portal) as client:
        snap = await client.fetch_snapshot()
    assert snap.latest_location is None
    assert snap.feed_errors == ()


# --- one feed failing ---


@pytest.mark.parametrize(
    ("path", "feed"),
    [(STATUS, "device status"), (LOCATION, "location history"), (STEPS, "steps")],
)
async def test_side_feed_failure_costs_only_its_own_entities(path, feed):
    portal = FakePortal()
    portal.replies[ACTIVITY] = activity(emergency("fall_detected"))
    portal.replies[path] = httpx.Response(500, json={"kind": "server"})
    async with _client(portal) as client:
        snap = await client.fetch_snapshot()
    assert snap.latest_alert.type == "Fall"
    assert snap.feed_errors == (f"{feed} returned status 500",)
    assert (snap.status == DeviceStatus()) is (path == STATUS)
    assert (snap.latest_location is None) is (path == LOCATION)
    assert (snap.steps_today is None) is (path == STEPS)


async def test_messages_do_not_carry_account_or_device_ids():
    portal = FakePortal()
    portal.replies[ACTIVITY] = httpx.Response(500, json={})
    async with _client(portal) as client:
        with pytest.raises(FetchError) as err:
            await client.fetch_snapshot()
    assert str(err.value) == "activity feed returned status 500"


# --- alerts ---


def test_known_types_and_order():
    assert _names(
        activity(
            card("on_charging", "2026-05-12T03:00:00Z"),
            card("off_charging", "2026-05-12T12:00:00Z"),
            card("low_battery", "2026-05-12T02:00:00Z"),
            emergency("fall_detected", "2026-05-12T14:00:00Z", "a"),
            emergency("button_pressed", "2026-05-12T15:00:00Z", "b"),
            emergency("emergency_button_pressed", "2026-05-12T16:00:00Z", "c"),
        )
    ) == [
        ("SOS", "emergency_button_pressed"),
        ("SOS", "button_pressed"),
        ("Fall", "fall_detected"),
        ("Off Cradle", "off_charging"),
        ("On Cradle", "on_charging"),
        ("Other", "low_battery"),
    ]


def test_follow_ups_of_a_fall_are_not_new_emergencies():
    # Both sequences are from real events.
    assert _names(
        activity(
            emergency("event_activated", "2026-05-12T14:04:00Z", "a"),
            emergency("fall_detected", "2026-05-12T14:00:00Z", "a"),
            emergency("assistance_declined_nonhuman", "2026-05-11T14:01:00Z", "b"),
            emergency("fall_detected", "2026-05-11T14:00:00Z", "b"),
        )
    ) == [
        ("Other", "event_activated"),
        ("Fall", "fall_detected"),
        ("Other", "assistance_declined_nonhuman"),
        ("Fall", "fall_detected"),
    ]


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("event_activated", "SOS"),
        ("pendant_alarm", "SOS"),
        ("fall_detected_v2", "Fall"),
        ("FALL", "Fall"),
    ],
)
def test_emergency_with_an_unknown_opening_card_still_alerts(kind, name):
    # Only the oldest card is the emergency; the later one is its follow-up. An
    # unrelated older Fall must not make this one look handled.
    assert _names(
        activity(
            emergency("assistance_sent", "2026-05-12T14:05:00Z", "a"),
            emergency(kind, "2026-05-12T14:00:00Z", "a"),
            emergency("fall_detected", "2026-05-01T14:00:00Z", "older"),
        )
    ) == [("Other", "assistance_sent"), (name, kind), ("Fall", "fall_detected")]


def test_emergencies_without_an_id_are_each_their_own():
    assert _names(
        activity(
            emergency("mystery", "2026-05-12T14:00:00Z", None),
            emergency("mystery", "2026-05-11T14:00:00Z", None),
            emergency("fall_detected", "2026-05-10T14:00:00Z", None),
        )
    ) == [("SOS", "mystery"), ("SOS", "mystery"), ("Fall", "fall_detected")]


@pytest.mark.parametrize("eid", [7, {"id": 7}])
def test_emergency_id_of_another_type_still_groups_its_cards(eid):
    assert _names(
        activity(
            emergency("event_activated", "2026-05-12T14:04:00Z", eid),
            emergency("fall_detected", "2026-05-12T14:00:00Z", eid),
        )
    ) == [("Other", "event_activated"), ("Fall", "fall_detected")]


def test_emergency_id_alone_marks_an_emergency():
    assert _names(activity(card("mystery", group="brand_new", emergency="z"))) == [
        ("SOS", "mystery")
    ]


@pytest.mark.parametrize(
    "kind",
    [
        "assistance_declined_human",
        "emergency_cancelled",
        "alarm_cleared",
        "alert_dismissed",
        "event_resolved",
        "event_closed",
        "session_end",
        "end_of_update",
        "false_alarm",
        "TEST_CALL",
    ],
)
def test_cards_that_end_an_emergency_do_not_open_one(kind):
    assert _names(activity(emergency(kind))) == [("Other", kind)]


def test_cards_that_are_not_device_events_are_left_out():
    assert _names(
        activity(
            card("step_goal_halfway", group="health_stat"),
            card("fall_risk_assessment", group="insights"),
            card("fall_detected", group="renamed_group"),
        )
    ) == [("Fall", "fall_detected")]


def test_empty_feed_is_a_quiet_device():
    assert _parse_alerts({"status": True, "items": []}) == ()
    assert _parse_alerts(activity()) == ()


_NO_LIST = "has no event list (format changed?)"
_UNREADABLE = "events are unreadable (format changed?)"


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (None, "reported an error"),
        ([], "reported an error"),
        ({}, "reported an error"),
        ({"status": False, "items": []}, "reported an error"),
        ({"items": []}, "reported an error"),
        ({"status": True}, _NO_LIST),
        ({"status": True, "items": None}, _NO_LIST),
        ({"status": True, "items": {"a": 1}}, _NO_LIST),
        ({"status": True, "items": [card("fall_detected")]}, _NO_LIST),
        ({"status": True, "items": ["day"]}, _NO_LIST),
        ({"status": True, "items": [{"cards": []}]}, _NO_LIST),
        (activity({"group": "device_update", "kind": "off_charging"}), _UNREADABLE),
        (
            activity({**card("off_charging"), "display_at": None, "created_at": "?"}),
            _UNREADABLE,
        ),
        (
            activity(
                card("off_charging"), {**emergency("fall_detected"), "type": None}
            ),
            _UNREADABLE,
        ),
        (activity("fall_detected", None, 5), _UNREADABLE),
        (
            activity(card("off_charging"), {**card("fall_detected", "?")}),
            _UNREADABLE,
        ),
    ],
)
def test_unreadable_feed_is_an_error_not_an_empty_list(payload, reason):
    with pytest.raises(FetchError) as err:
        _parse_alerts(payload)
    assert str(err.value) == f"activity feed {reason}"


def test_one_unreadable_routine_card_does_not_stop_detection():
    odd = {"group": "promo", "type": 5}
    assert _names(activity(odd, None, emergency("fall_detected"))) == [
        ("Fall", "fall_detected")
    ]


def test_event_time_is_when_it_happened_not_when_it_was_posted():
    late = {**card("off_charging"), "created_at": "2026-06-20T00:00:00Z"}
    undated = {**card("on_charging"), "display_at": None}
    alerts = _parse_alerts(activity(late, undated))
    at = datetime(2026, 5, 12, 14, 44, 5, tzinfo=UTC)
    assert [a.observed_at for a in alerts] == [at, at]


async def test_charging_follows_the_newest_cradle_event():
    portal = FakePortal()
    portal.replies[ACTIVITY] = activity(
        card("low_battery", "2026-05-12T16:00:00Z"),
        card("on_charging", "2026-05-12T15:00:00Z"),
        card("off_charging", "2026-05-12T14:00:00Z"),
    )
    async with _client(portal) as client:
        assert (await client.fetch_snapshot()).charging is True
        portal.replies[ACTIVITY] = activity(card("low_battery"))
        assert (await client.fetch_snapshot()).charging is None


# --- the other feeds ---


def test_newest_fix_wins_wherever_it_is():
    new, old = fix("2026-05-12 14:00:00"), fix("2026-05-12 13:00:00")
    at = datetime(2026, 5, 12, 14, 0, tzinfo=UTC)
    assert _parse_location(locations(old, new)).observed_at == at
    assert _parse_location(locations(old, current=new)).observed_at == at


def test_bad_fix_is_skipped_and_missing_text_is_none():
    bad = [fix(latitude="?"), fix(longitude=None), fix(timeUtc="?"), "row"]
    good = fix("2026-05-12 01:00:00", address=" ", sourceSignalDisplayName=None)
    loc = _parse_location(locations(*bad, good))
    assert loc.observed_at.hour == 1
    assert (loc.address, loc.event) == (None, None)


def test_device_with_no_fixes_has_no_location():
    assert _parse_location(locations()) is None
    assert _parse_location({"supported": False, "locationHistory": None}) is None


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (None, "is not an object"),
        ([], "is not an object"),
        ({}, "has no fixes list (format changed?)"),
        ({"locationHistory": None}, "has no fixes list (format changed?)"),
        (locations(fix(timeUtc=None)), "is unreadable (format changed?)"),
    ],
)
def test_unreadable_location_history_is_an_error(payload, reason):
    with pytest.raises(FetchError) as err:
        _parse_location(payload)
    assert str(err.value) == f"location history {reason}"


@pytest.mark.parametrize(
    ("value", "percent"),
    [(0, 0), (100, 100), ("60.5", 60), (-1, None), (101, None), (None, None)],
)
def test_battery_bounds(value, percent):
    parsed = _parse_status(status(battery={"batteryValue": value}))
    assert parsed.battery_percent == percent


def test_status_without_battery_or_signal():
    assert _parse_status(status(battery=None, signal=None)) == DeviceStatus(
        "MGMini-Pearl VZ"
    )


@pytest.mark.parametrize("payload", [None, [], {}, {"primary": None}])
def test_status_without_a_device_is_an_error(payload):
    with pytest.raises(FetchError, match=r"^device status has no primary .*\?\)$"):
        _parse_status(payload)


async def test_no_steps_yet_today_is_not_a_failure():
    portal = FakePortal()
    async with _client(portal) as client:
        for nothing in (httpx.Response(404, json={}), httpx.Response(204)):
            portal.replies[STEPS] = nothing
            snap = await client.fetch_snapshot()
            assert (snap.steps_today, snap.feed_errors) == (None, ())


def test_steps():
    assert _parse_steps({"stepCount": 0}) == 0
    assert _parse_steps({"stepCount": None}) is None
    for payload in ({}, []):
        with pytest.raises(FetchError, match=r"^steps have no count .*\?\)$"):
            _parse_steps(payload)


def test_timestamps():
    at = datetime(2026, 5, 12, 14, 44, 5, tzinfo=UTC)
    assert _parse_utc("2026-05-12T14:44:05.0000000Z") == at
    assert _parse_utc("2026-05-12 14:44:05") == at
    assert _parse_utc("2026-05-12T10:44:05-04:00") == at
    assert _parse_utc("yesterday") is None
    assert _parse_utc(5) is None


def test_finite_float_refuses_what_only_looks_like_a_number():
    assert _finite_float("1.5") == 1.5
    for bad in (True, float("nan"), float("inf"), "x", None, []):
        assert _finite_float(bad) is None
