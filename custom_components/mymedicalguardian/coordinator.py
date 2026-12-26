"""DataUpdateCoordinator for MyMedicalGuardian."""

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.dt import utcnow
from homeassistant.util.ssl import client_context

from .api import AuthError, FetchError, PortalClient, Snapshot
from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MIN, DOMAIN

_LOGGER = logging.getLogger(__name__)

ISSUE_PORTAL_UNREACHABLE = "portal_unreachable"
# Fall / SOS alerts are off for as long as polls fail, so say so within the hour.
PORTAL_UNREACHABLE_AFTER = timedelta(hours=1)
ISSUE_URL = "https://github.com/uofm-matt/ha-mymedicalguardian/issues"
# Keyed by entry_id in hass.data so the first-failure timestamp survives the
# coordinator being recreated on every ConfigEntryNotReady setup retry —
# otherwise the repair issue could never fire when the portal is down at initial
# setup.
_FAILURE_STORE = f"{DOMAIN}_first_failures"


class MGCoordinator(DataUpdateCoordinator[Snapshot]):
    """Polls the caregiver portal and exposes the latest snapshot.

    Owns its portal client rather than borrowing HA's shared httpx client, because
    the session lives in cookies. Closed in ``async_shutdown``.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MIN)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        # Pass HA's cached SSL context so constructing the client never builds an
        # SSLContext on the event loop (a blocking disk read in newer httpx).
        self._client = PortalClient(
            entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD], verify=client_context()
        )
        self._entry_id = entry.entry_id
        # Per-entry issue id so two accounts (two config entries) don't collide
        # on a single domain-wide repair issue.
        self._issue_id = f"{ISSUE_PORTAL_UNREACHABLE}_{entry.entry_id}"
        self._warned_multi_account = False
        self._feed_errors: tuple[str, ...] = ()

    @property
    def _first_failure_at(self) -> datetime | None:
        store: dict[str, datetime] = self.hass.data.get(_FAILURE_STORE, {})
        return store.get(self._entry_id)

    @_first_failure_at.setter
    def _first_failure_at(self, value: datetime | None) -> None:
        store: dict[str, datetime] = self.hass.data.setdefault(_FAILURE_STORE, {})
        if value is None:
            store.pop(self._entry_id, None)
        else:
            store[self._entry_id] = value

    async def _async_update_data(self) -> Snapshot:
        try:
            snap = await self._client.fetch_snapshot()
        except AuthError as err:
            # Auth failure proves the portal is reachable, so any pending
            # portal-unreachable repair issue is no longer relevant.
            self._clear_portal_unreachable()
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
            ) from err
        except FetchError as err:
            reason = str(err)
            self._record_failure(reason)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="fetch_failed",
                translation_placeholders={"reason": reason},
            ) from err
        self._clear_portal_unreachable()
        if snap.feed_errors != self._feed_errors:
            # On change only, so a feed that stays down is not logged every poll.
            self._feed_errors = snap.feed_errors
            if snap.feed_errors:
                _LOGGER.warning(
                    "Some portal data is missing: %s. Fall / SOS detection is not "
                    "affected",
                    "; ".join(snap.feed_errors),
                )
        if snap.extra_recipients and not self._warned_multi_account:
            # Once per coordinator lifetime, not every poll.
            self._warned_multi_account = True
            _LOGGER.warning(
                "MyGuardian login has %d additional care recipient(s) beyond the "
                "default; only the default is currently tracked. Open an issue if "
                "multi-account support matters.",
                snap.extra_recipients,
            )
        return snap

    def _record_failure(self, reason: str) -> None:
        now = utcnow()
        if self._first_failure_at is None:
            self._first_failure_at = now
            return
        if now - self._first_failure_at < PORTAL_UNREACHABLE_AFTER:
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_PORTAL_UNREACHABLE,
            translation_placeholders={"reason": reason, "issue_url": ISSUE_URL},
        )

    def _clear_portal_unreachable(self) -> None:
        self._first_failure_at = None
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)

    async def async_shutdown(self) -> None:
        await self._client.aclose()
        await super().async_shutdown()


def async_cleanup_entry(hass: HomeAssistant, entry_id: str) -> None:
    """On entry removal, drop the persisted first-failure timestamp and delete any
    lingering per-entry portal-unreachable repair issue. Done here rather than in
    async_shutdown, which also runs on every setup-retry where both must survive."""
    hass.data.get(_FAILURE_STORE, {}).pop(entry_id, None)
    ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_PORTAL_UNREACHABLE}_{entry_id}")
