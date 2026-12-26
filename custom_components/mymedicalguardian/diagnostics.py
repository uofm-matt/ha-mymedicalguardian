"""Diagnostics dump for MyMedicalGuardian Tracker.

Triggered from Settings → Devices & Services → MyMedicalGuardian Tracker
→ ⋮ → Download diagnostics. Useful when filing bug reports.
"""

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_NAME, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from . import MGConfigEntry

# "title" and CONF_NAME both hold the monitored person's name — PII for a
# medical-alert device, redacted alongside credentials and precise location.
TO_REDACT = {
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_NAME,
    "title",
    "address",
    "latitude",
    "longitude",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: MGConfigEntry,
) -> dict[str, Any]:
    # runtime_data is unset while setup is being retried, which is when the portal
    # is down and this file is most wanted.
    coordinator = getattr(entry, "runtime_data", None)
    snap = coordinator.data if coordinator else None
    snapshot: dict[str, Any] = {}
    if snap is not None:
        snapshot = {
            "device_model": snap.status.model,
            "battery_percent": snap.status.battery_percent,
            "signal_label": snap.status.signal_label,
            "charging": snap.charging,
            "steps_today": snap.steps_today,
            "feed_errors": list(snap.feed_errors),
            "alerts_count": len(snap.alerts),
            "latest_alert": asdict(snap.latest_alert) if snap.latest_alert else None,
            "latest_location": (
                asdict(snap.latest_location) if snap.latest_location else None
            ),
        }

    return async_redact_data(
        {
            "entry": {
                "title": entry.title,
                "version": entry.version,
                "state": entry.state.value,
                "reason": entry.reason,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "last_error": (
                str(coordinator.last_exception)
                if coordinator and coordinator.last_exception
                else None
            ),
            "snapshot": snapshot,
        },
        TO_REDACT,
    )
