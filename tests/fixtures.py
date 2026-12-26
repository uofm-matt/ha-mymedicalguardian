"""A fake portal: synthetic replies in the shapes the live one returns."""

import json
from typing import Any

import httpx

EMAIL, PASSWORD = "user@example.com", "correct horse"
ACCOUNT, DEVICE = "1000/001", "(01)00000000000000(21)TE/ST"

SIGN_IN = "/api/auth/signin"
ACTIVITY = f"/api/uap/accounts/{ACCOUNT}/activity"
STATUS = f"/api/uap/accounts/{ACCOUNT}/device-status-cards"
STEPS = f"/api/uap/accounts/{ACCOUNT}/track/steps/today"
LOCATION = f"/api/uap/device/{DEVICE}/location-history"


def account(number: str = ACCOUNT, device: str | None = DEVICE) -> dict[str, Any]:
    return {"accountNumber": number, "deviceUdi": device}


def signed_in(*accounts: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "success": True,
        "accessibleAccounts": list(accounts) or [account()],
        "selectedAccountNumber": ACCOUNT,
        **extra,
    }


def card(
    kind: str,
    at: str = "2026-05-12T14:44:05.0000000Z",
    *,
    group: str = "device_update",
    emergency: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "group": group,
        "type": kind,
        "display_at": at,
        "created_at": at,
        "emergencyId": emergency,
        **extra,
    }


def emergency(kind: str, at: str = "2026-05-12T14:44:05Z", eid: str | None = "e1"):
    return card(kind, at, group="emergency_event", emergency=eid)


def activity(*cards: Any) -> dict[str, Any]:
    return {"status": True, "items": [{"title": "Today", "items": list(cards)}]}


def fix(at: str = "2026-05-12 14:21:56.817", **extra: Any) -> dict[str, Any]:
    return {
        "timeUtc": at,
        "address": "123 Main St, Springfield, IL 62701, USA",
        "latitude": "39.7817",
        "longitude": "-89.6501",
        "sourceSignalDisplayName": "Heartbeat Check In",
        "timeUserTz": "May 12, 2026 10:21 AM EDT",
        **extra,
    }


def locations(*fixes: Any, current: Any = None) -> dict[str, Any]:
    return {
        "supported": True,
        "currentLocation": current,
        "locationHistory": list(fixes),
    }


def status(**card_fields: Any) -> dict[str, Any]:
    return {
        "primary": {
            "title": "MGMini-Pearl VZ",
            "battery": {"value": "95%", "batteryValue": 95},
            "signal": {"value": "Good"},
            **card_fields,
        }
    }


class FakePortal:
    """Serves the feeds to a signed-in client, and 401 to anyone else."""

    def __init__(self) -> None:
        self.replies: dict[str, Any] = {
            ACTIVITY: activity(card("off_charging")),
            STATUS: status(),
            STEPS: {"stepCount": 1875},
            LOCATION: locations(fix()),
        }
        self.sign_in: Any = signed_in()
        self.requests: list[httpx.Request] = []
        self.session = 0

    @property
    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]

    def end_session(self) -> None:
        self.session += 1

    def _reply(self, reply: Any, **kwargs: Any) -> httpx.Response:
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply, **kwargs)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == SIGN_IN:
            sent = json.loads(request.content)
            if sent != {"email": EMAIL, "password": PASSWORD}:
                return httpx.Response(401, json={"error": "invalid_credentials"})
            return self._reply(
                self.sign_in,
                headers={"set-cookie": f"uap_session=s{self.session}; Path=/"},
            )
        if request.headers.get("cookie") != f"uap_session=s{self.session}":
            return httpx.Response(401, json={"kind": "auth"})
        return self._reply(self.replies.get(path, httpx.Response(404, json={})))

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)
