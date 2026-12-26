"""Config / reauth / reconfigure flow tests."""

from functools import partial
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_EMAIL, CONF_NAME, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mymedicalguardian.api import (
    AuthError,
    FetchError,
    PortalClient,
    Snapshot,
)
from custom_components.mymedicalguardian.const import DOMAIN

from .fixtures import EMAIL, PASSWORD, FakePortal

USER_INPUT = {
    CONF_NAME: "Mom",
    CONF_EMAIL: "test@example.com",
    CONF_PASSWORD: "secret",
}


def _mock_fetch_ok():
    return patch(
        "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
        AsyncMock(return_value=Snapshot()),
    )


def _mock_fetch_auth_error():
    return patch(
        "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
        AsyncMock(side_effect=AuthError("bad creds")),
    )


def _mock_fetch_connect_error():
    return patch(
        "custom_components.mymedicalguardian.api.PortalClient.fetch_snapshot",
        AsyncMock(side_effect=FetchError("server down")),
    )


class TestUserStep:
    async def test_happy_path_creates_entry(self, hass, bypass_setup_fixture):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "user"

        with _mock_fetch_ok():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], USER_INPUT
            )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["title"] == "Mom"
        assert result["data"] == USER_INPUT

    async def test_invalid_auth_shows_error(self, hass, bypass_setup_fixture):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        with _mock_fetch_auth_error():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], USER_INPUT
            )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_auth"}

    async def test_cannot_connect_shows_error(self, hass, bypass_setup_fixture):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        with _mock_fetch_connect_error():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], USER_INPUT
            )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "cannot_connect"}

    async def test_duplicate_email_aborts(self, hass, bypass_setup_fixture):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="test@example.com",
            data=USER_INPUT,
        )
        entry.add_to_hass(hass)

        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        with _mock_fetch_ok():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], USER_INPUT
            )
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "already_configured"


class TestReauthFlow:
    async def test_happy_path_updates_password(self, hass, bypass_setup_fixture):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="test@example.com",
            data=USER_INPUT,
        )
        entry.add_to_hass(hass)

        result = await entry.start_reauth_flow(hass)
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reauth_confirm"

        with _mock_fetch_ok():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "newpass"},
            )
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "reauth_successful"
        assert entry.data[CONF_PASSWORD] == "newpass"

    async def test_reauth_invalid_creds_shows_error(self, hass, bypass_setup_fixture):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="test@example.com",
            data=USER_INPUT,
        )
        entry.add_to_hass(hass)

        result = await entry.start_reauth_flow(hass)
        with _mock_fetch_auth_error():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "wrong"},
            )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_auth"}


async def test_flows_sign_in_with_what_was_typed(hass, bypass_setup_fixture):
    # The fake portal accepts one email and password, so this fails if a flow swaps
    # them or checks the stored password instead of the new one.
    portal = FakePortal()
    typed = {CONF_NAME: "Mom", CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD}
    with patch(
        "custom_components.mymedicalguardian.config_flow.PortalClient",
        partial(PortalClient, transport=portal.transport),
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        created = await hass.config_entries.flow.async_configure(flow["flow_id"], typed)
        assert created["type"] == FlowResultType.CREATE_ENTRY
        await hass.config_entries.async_remove(created["result"].entry_id)

        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="someone",
            data={**typed, CONF_EMAIL: "someone", CONF_PASSWORD: "outdated"},
        )
        entry.add_to_hass(hass)
        flow = await entry.start_reauth_flow(hass)
        done = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD}
        )
    assert done["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == PASSWORD


class TestUsernameFromTheRetiredPortal:
    """The old portal took a username; the new one takes only the email address."""

    def _entry(self, hass, login="someone"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=login.lower(),
            data={**USER_INPUT, CONF_EMAIL: login},
            title="Mom",
        )
        entry.add_to_hass(hass)
        return entry

    @pytest.mark.parametrize("flow", ["reauth", "reconfigure"])
    async def test_can_be_replaced_by_the_email(self, hass, bypass_setup_fixture, flow):
        entry = self._entry(hass)
        result = await getattr(entry, f"start_{flow}_flow")(hass)
        typed = {CONF_EMAIL: "Test@example.com", CONF_PASSWORD: "secret"}
        if flow == "reconfigure":
            typed[CONF_NAME] = "Mom"
        with _mock_fetch_ok():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], typed
            )
        assert result["reason"] == f"{flow}_successful"
        assert entry.data == {**USER_INPUT, CONF_EMAIL: "Test@example.com"}
        assert entry.unique_id == "test@example.com"

    async def test_reauth_form_does_not_offer_the_username(
        self, hass, bypass_setup_fixture
    ):
        for login, offered in (("someone", False), ("test@example.com", True)):
            result = await self._entry(hass, login).start_reauth_flow(hass)
            field = next(k for k in result["data_schema"].schema if k == CONF_EMAIL)
            assert (field.default is not vol.UNDEFINED) is offered

    async def test_username_is_refused_with_the_reason(
        self, hass, bypass_setup_fixture
    ):
        # No sign-in is mocked, so this also proves none is attempted.
        user = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        reauth = await self._entry(hass).start_reauth_flow(hass)
        typed = {CONF_EMAIL: "someone else", CONF_PASSWORD: "secret"}
        for flow, extra in ((user, {CONF_NAME: "Mom"}), (reauth, {})):
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {**typed, **extra}
            )
            assert result["errors"] == {"base": "email_required"}

    async def test_email_already_tracked_by_another_entry_aborts(
        self, hass, bypass_setup_fixture
    ):
        self._entry(hass, "test@example.com")
        result = await self._entry(hass).start_reauth_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "secret"},
        )
        assert result["reason"] == "already_configured"

    async def test_reauth_cannot_switch_one_email_for_another(
        self, hass, bypass_setup_fixture
    ):
        result = await self._entry(hass, "test@example.com").start_reauth_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_EMAIL: "different@example.com", CONF_PASSWORD: "secret"},
        )
        assert result["reason"] == "unique_id_mismatch"


class TestReconfigureFlow:
    async def test_happy_path_updates_title_and_data(self, hass, bypass_setup_fixture):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="test@example.com",
            data=USER_INPUT,
            title="Mom",
        )
        entry.add_to_hass(hass)

        result = await entry.start_reconfigure_flow(hass)
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reconfigure"

        new_input = {
            CONF_NAME: "Mama",
            CONF_EMAIL: "test@example.com",
            CONF_PASSWORD: "newpass",
        }
        with _mock_fetch_ok():
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], new_input
            )
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        assert entry.title == "Mama"
        assert entry.data[CONF_PASSWORD] == "newpass"

    async def test_reconfigure_email_mismatch_aborts(self, hass, bypass_setup_fixture):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="test@example.com",
            data=USER_INPUT,
            title="Mom",
        )
        entry.add_to_hass(hass)

        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Mom",
                CONF_EMAIL: "different@example.com",
                CONF_PASSWORD: "pw",
            },
        )
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "unique_id_mismatch"


class TestOptionsFlow:
    async def test_scan_interval_round_trip(self, hass, bypass_setup_fixture):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="test@example.com",
            data=USER_INPUT,
        )
        entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "init"

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"scan_interval_min": 30}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert entry.options == {"scan_interval_min": 30}
