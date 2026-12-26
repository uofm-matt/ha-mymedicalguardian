# Refutations

Claims that cost a measurement to kill. Read this before proposing a finding; add to it
after refuting one. A refutation leaves no trace in the diff, so this file is the only
place it exists.

Written by `refute.py`; the format is parsed, so keep the `- key: value` shape.

**This file is tracked, deliberately.** A refutation only pays off in a session that
did not make the measurement — that is its entire function — so one kept out of version
control helps exactly the clone that already knows. If `.claude/` is ignored here,
un-ignore this path rather than moving the record; a per-repo answer means a session
relaying a refutation cannot know whether the other side can see it.

What follows from that: **name the measurement, not the infrastructure.** No DSNs,
hostnames, or tokens in a claim or a `measured:` line. `refute.py` scrubs
credential-shaped values on the way in and says when it did, but the check is a backstop
and not a licence — a hostname is not credential-shaped and will go through.

## Home Assistant 2026.12 dropped httpx and voluptuous, so the integration fails to import there without manifest requirements

- scope: `custom_components/mymedicalguardian/api.py`, `custom_components/mymedicalguardian/config_flow.py`, `custom_components/mymedicalguardian/coordinator.py`
- verdict: REFUTED
- measured: 2026-12-23
- commit: 1a3a6a4e387e5fcebb820fa8aaf57a36c2209f56
- oracle: Bare venv with only homeassistant==2026.12.3: api, coordinator, config_flow and event import, and fetch_snapshot returns the Fall from a mock transport. homeassistant/__init__.py aliases httpx to httpx2 and voluptuous to probatio for custom integrations.
- cost: three environments, about ten minutes
- unmeasured: The full test suite on 2026.12 (the test package has no matching release), and how long the aliases stay.

## Reauth and reconfigure break on Home Assistant 2026.12 because the entry has an update listener

- scope: `custom_components/mymedicalguardian/__init__.py`, `custom_components/mymedicalguardian/config_flow.py`
- verdict: NARROWED
- measured: 2026-12-23
- commit: 1a3a6a4e387e5fcebb820fa8aaf57a36c2209f56
- oracle: Read async_update_reload_and_abort in the homeassistant 2026.12.3 wheel: for a custom integration it only logs (custom_integration_behavior=LOG) and still schedules the reload. On 2026.10.4 reauth completes, with 3 logins.
- cost: one wheel download
- unmeasured: Not executed on 2026.12, no test package release. The double reload on reauth is real.
