"""Client for Medical Guardian's caregiver portal, app.medicalguardian.com.

Signs in with email and password, keeps the session cookie, and reads four JSON
feeds into one Snapshot: the activity feed (Fall, SOS and cradle events), the
device status card (battery, signal, model), the location history, and today's
steps. The API is private and undocumented; the shapes below were read from a live
account on 2026-12-23.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from ssl import SSLContext
from typing import Any, Self
from urllib.parse import quote

import httpx

BASE = "https://app.medicalguardian.com"
UA = "ha-mymedicalguardian/1.1.1"

# Emergency event names that must never be masked by a newer routine event.
CRITICAL_ALERTS = frozenset({"Fall", "SOS"})
OTHER_ALERT = "Other"

# Portal card type -> event name. The fall and charging types were read from a live
# account. The button types are the ones the portal's own code names; no real button
# press has been seen, which is why _name_cards also catches unnamed emergencies.
_EVENT_NAMES = {
    "fall_detected": "Fall",
    "button_pressed": "SOS",
    "emergency_button_pressed": "SOS",
    "on_charging": "On Cradle",
    "off_charging": "Off Cradle",
}
_CRITICAL_TYPES = [k for k, name in _EVENT_NAMES.items() if name in CRITICAL_ALERTS]
# Follow-up cards that end or call off an emergency rather than open one.
_CALLED_OFF_RE = re.compile(
    r"cancel|clear|declin|dismiss|resolv|closed|session_end|end_of_update|false|test",
    re.IGNORECASE,
)

# Sign-in errors only the user can fix. Any other refusal (a locked account, a rate
# limit, a proxy's bare 401) is retried, so it cannot switch monitoring off until
# someone re-enters a password that was right all along.
_CREDENTIAL_ERRORS = ("invalid_credentials", "email_login_required")


class AuthError(Exception):
    """Login was rejected."""


class FetchError(Exception):
    """Could not reach the portal, or could not read what it returned."""


@dataclass(slots=True, frozen=True)
class Location:
    event: str | None  # what prompted the fix, e.g. "Heartbeat Check In"
    address: str | None
    latitude: float
    longitude: float
    observed_at: datetime
    observed_raw: str | None


@dataclass(slots=True, frozen=True)
class Alert:
    """One event from the activity feed."""

    type: str  # "Fall" / "SOS" / "On Cradle" / "Off Cradle" / "Other"
    observed_at: datetime
    portal_type: str  # the portal's own name, e.g. "fall_detected"


@dataclass(slots=True, frozen=True)
class DeviceStatus:
    model: str | None = None  # "MGMini-Pearl VZ"
    battery_percent: int | None = None
    signal_label: str | None = None  # "Good" / "Fair" / "Poor" / "None"


@dataclass(slots=True, frozen=True)
class Snapshot:
    alerts: tuple[Alert, ...] = ()  # newest first
    status: DeviceStatus = DeviceStatus()
    latest_location: Location | None = None
    steps_today: int | None = None
    extra_recipients: int = 0  # care recipients beyond the tracked default
    feed_errors: tuple[str, ...] = ()  # why a feed other than alerts is missing

    @property
    def latest_alert(self) -> Alert | None:
        return self.alerts[0] if self.alerts else None

    @property
    def charging(self) -> bool | None:
        """Whether the last cradle event put the device on charge, or None when the
        feed holds no cradle event."""
        cradle = (a.type for a in self.alerts if a.type in {"On Cradle", "Off Cradle"})
        last = next(cradle, None)
        return None if last is None else last == "On Cradle"


@dataclass(slots=True, frozen=True)
class _Account:
    number: str
    device: str | None
    others: int


def _parse_utc(raw: object) -> datetime | None:
    """Parse a portal timestamp, which is UTC with or without an offset."""
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _finite_float(val: Any) -> float | None:
    """Coerce a portal value to a finite float, or None. bool is an int subclass and
    json accepts bare NaN/Infinity, so both are refused here."""
    if isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (ValueError, TypeError):
        return None
    return f if math.isfinite(f) else None


def _text(val: object) -> str | None:
    return (val.strip() or None) if isinstance(val, str) else None


def _card_time(card: dict[str, Any]) -> datetime | None:
    return _parse_utc(card.get("display_at")) or _parse_utc(card.get("created_at"))


def _emergency_id(card: dict[str, Any]) -> str | None:
    return str(raw) if (raw := card.get("emergencyId")) else None


def _is_emergency(card: dict[str, Any]) -> bool:
    return (
        card.get("group") == "emergency_event"
        or _emergency_id(card) is not None
        or card.get("type") in _CRITICAL_TYPES
    )


def _name_cards(cards: list[tuple[datetime, dict[str, Any]]]) -> list[Alert]:
    """Name each card, oldest first.

    An emergency whose opening card has a type this module does not know must still
    alert, so the oldest card of any emergency that no known Fall or SOS card opened
    is named one. The later cards of an opened emergency ("monitoring center
    contacted") are follow-ups, not new emergencies.
    """
    opened = {
        _emergency_id(card) for _, card in cards if card["type"] in _CRITICAL_TYPES
    } - {None}
    alerts = []
    for when, card in sorted(cards, key=lambda c: c[0]):
        kind, emergency = card["type"], _emergency_id(card)
        name = _EVENT_NAMES.get(kind, OTHER_ALERT)
        if (
            name == OTHER_ALERT
            and _is_emergency(card)
            and emergency not in opened
            and not _CALLED_OFF_RE.search(kind)
        ):
            name = "Fall" if "fall" in kind.lower() else "SOS"
            if emergency:
                opened.add(emergency)
        alerts.append(Alert(name, when, kind))
    return alerts


def _parse_alerts(payload: Any) -> tuple[Alert, ...]:
    """Read the activity feed. Anything other than a readable feed raises: an empty
    alert list from a changed format would switch Fall / SOS detection off behind a
    poll that looks healthy."""
    if not isinstance(payload, dict) or payload.get("status") is not True:
        raise FetchError("activity feed reported an error")
    days = payload.get("items")
    if not isinstance(days, list) or not all(
        isinstance(day, dict) and isinstance(day.get("items"), list) for day in days
    ):
        raise FetchError("activity feed has no event list (format changed?)")
    cards = [card for day in days for card in day["items"]]
    readable = [
        (when, card)
        for card in cards
        if isinstance(card, dict)
        and isinstance(card.get("type"), str)
        and (when := _card_time(card))
    ]
    if len(readable) < len(cards):
        # One odd routine card is left out rather than stopping detection for as long
        # as it stays in the feed. An emergency that cannot be read is never left out.
        kept = [card for _, card in readable]
        odd = [c for c in cards if isinstance(c, dict) and c not in kept]
        if not kept or any(_is_emergency(c) for c in odd):
            raise FetchError("activity feed events are unreadable (format changed?)")
    # The feed also carries step goals, insights and the like, which are not events
    # from the device.
    events = [
        (when, card)
        for when, card in readable
        if card.get("group") == "device_update"
        or _is_emergency(card)
        or card["type"] in _EVENT_NAMES
    ]
    return tuple(reversed(_name_cards(events)))


def _parse_location(payload: Any) -> Location | None:
    """Newest fix, or None for a device that has none (or cannot report one)."""
    if not isinstance(payload, dict):
        raise FetchError("location history is not an object")
    if payload.get("supported") is False:
        return None
    if not isinstance(history := payload.get("locationHistory"), list):
        raise FetchError("location history has no fixes list (format changed?)")
    rows = [r for r in (payload.get("currentLocation"), *history) if r is not None]
    fixes = [fix for row in rows if (fix := _parse_fix(row))]
    if rows and not fixes:
        raise FetchError("location history is unreadable (format changed?)")
    return max(fixes, key=lambda fix: fix.observed_at, default=None)


def _parse_fix(row: Any) -> Location | None:
    if not isinstance(row, dict):
        return None
    latitude = _finite_float(row.get("latitude"))
    longitude = _finite_float(row.get("longitude"))
    observed_at = _parse_utc(row.get("timeUtc"))
    if latitude is None or longitude is None or observed_at is None:
        return None
    return Location(
        event=_text(row.get("sourceSignalDisplayName")),
        address=_text(row.get("address")),
        latitude=latitude,
        longitude=longitude,
        observed_at=observed_at,
        observed_raw=_text(row.get("timeUserTz")),
    )


def _parse_status(payload: Any) -> DeviceStatus:
    card = payload.get("primary") if isinstance(payload, dict) else None
    if not isinstance(card, dict):
        raise FetchError("device status has no primary device (format changed?)")
    battery = b if isinstance(b := card.get("battery"), dict) else {}
    signal = s if isinstance(s := card.get("signal"), dict) else {}
    percent = _finite_float(battery.get("batteryValue"))
    return DeviceStatus(
        model=_text(card.get("title")),
        battery_percent=(
            int(percent) if percent is not None and 0 <= percent <= 100 else None
        ),
        signal_label=_text(signal.get("value")),
    )


def _parse_steps(payload: Any) -> int | None:
    """Today's count. The portal answers "no reading yet today" with no body."""
    if payload is None:
        return None
    if not isinstance(payload, dict) or "stepCount" not in payload:
        raise FetchError("steps have no count (format changed?)")
    steps = _finite_float(payload["stepCount"])
    return None if steps is None else int(steps)


def _read_account(body: Any) -> _Account:
    """Pick the account to track from a successful sign-in reply."""
    if not isinstance(body, dict):
        raise FetchError("sign-in reply is not an object")
    if body.get("requiresEmailVerification") is True:
        raise FetchError(
            "the portal wants to verify this account's email; "
            f"sign in once at {BASE} in a browser"
        )
    accounts = body.get("accessibleAccounts")
    accounts = [
        a
        for a in (accounts if isinstance(accounts, list) else [])
        if isinstance(a, dict) and _text(a.get("accountNumber"))
    ]
    if not accounts:
        raise FetchError("sign-in reply lists no accounts")
    selected = body.get("selectedAccountNumber")
    account = next((a for a in accounts if a["accountNumber"] == selected), accounts[0])
    return _Account(
        number=account["accountNumber"],
        device=_text(account.get("deviceUdi")),
        others=len(accounts) - 1,
    )


class PortalClient:
    """One signed-in portal session, reused across polls until the portal ends it."""

    def __init__(
        self,
        email: str,
        password: str,
        *,
        verify: SSLContext | bool,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._email = email
        self._password = password
        self._account: _Account | None = None
        # Redirects are not followed: a moved portal must fail with the new host
        # named, not hand credentials or a stray page to the parsers.
        self._http = httpx.AsyncClient(
            base_url=BASE,
            headers={"User-Agent": UA, "Accept": "application/json"},
            follow_redirects=False,
            timeout=30.0,
            verify=verify,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def fetch_snapshot(self) -> Snapshot:
        """Read all feeds. Raises AuthError when the login is rejected, FetchError
        when the activity feed cannot be read. The other feeds only cost their own
        entities, so a broken step counter cannot stop Fall detection."""
        try:
            account = self._account or await self._sign_in()
            # shortcut: the newest 50 events, about a month at the rate seen live;
            # page back with nextBefore if a device ever posts faster than that.
            alerts = _parse_alerts(
                await self._get(
                    "activity feed",
                    "accounts/{account}/activity",
                    limit="50",
                    timezone="UTC",
                )
            )
        except FetchError:
            # Start the next poll from a clean sign-in, in case the session is what
            # broke without the portal saying so.
            self._account = None
            raise
        errors: list[str] = []

        async def read[T](
            feed: str, path: str, parse: Callable[[Any], T], default: T
        ) -> T:
            try:
                return parse(await self._get(feed, path))
            except FetchError as err:
                errors.append(str(err))
                return default

        return Snapshot(
            alerts=alerts,
            status=await read(
                "device status",
                "accounts/{account}/device-status-cards",
                _parse_status,
                DeviceStatus(),
            ),
            latest_location=(
                await read(
                    "location history",
                    "device/{device}/location-history",
                    _parse_location,
                    None,
                )
                if account.device
                else None
            ),
            steps_today=await read(
                "steps", "accounts/{account}/track/steps/today", _parse_steps, None
            ),
            extra_recipients=account.others,
            feed_errors=tuple(errors),
        )

    async def _sign_in(self) -> _Account:
        self._account = None
        self._http.cookies.clear()
        reply = await self._request(
            "sign-in",
            "POST",
            "/api/auth/signin",
            json={"email": self._email, "password": self._password},
        )
        if not reply.is_success:
            try:
                body = reply.json()
            except ValueError:
                body = None
            code = body.get("error") if isinstance(body, dict) else None
            if code in _CREDENTIAL_ERRORS:
                raise AuthError("login rejected — check email/password")
            raise FetchError(f"sign-in returned status {reply.status_code} ({code})")
        self._account = _read_account(self._json("sign-in", reply))
        return self._account

    async def _get(self, feed: str, path: str, **params: str) -> Any:
        """GET one feed for the signed-in account, signing in again if the session
        has ended. None means the portal has nothing for it."""
        account = self._account or await self._sign_in()
        reply = await self._get_once(account, feed, path, params)
        if reply.status_code == 401:
            account = await self._sign_in()
            reply = await self._get_once(account, feed, path, params)
        if reply.status_code in {204, 404}:
            return None
        if reply.status_code != 200:
            raise FetchError(f"{feed} returned status {reply.status_code}")
        return self._json(feed, reply)

    async def _get_once(
        self, account: _Account, feed: str, path: str, params: dict[str, str]
    ) -> httpx.Response:
        url = "/api/uap/" + path.format(
            account=quote(account.number, safe=""),
            device=quote(account.device or "", safe=""),
        )
        return await self._request(feed, "GET", url, params=params)

    async def _request(
        self, what: str, method: str, url: str, **kwargs: Any
    ) -> httpx.Response:
        # `what` rather than the URL goes in every message: the URLs carry the
        # account number and device id, and messages reach logs and repairs.
        try:
            reply = await self._http.request(method, url, **kwargs)
        except (httpx.HTTPError, OSError) as err:
            raise FetchError(f"{what} failed: {type(err).__name__}") from err
        if reply.next_request is not None:
            raise FetchError(f"{what} redirected to {reply.next_request.url.host}")
        return reply

    @staticmethod
    def _json(what: str, reply: httpx.Response) -> Any:
        try:
            return reply.json()
        except ValueError as err:
            raise FetchError(f"{what} returned non-JSON") from err
