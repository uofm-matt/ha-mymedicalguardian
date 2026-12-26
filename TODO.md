# TODO

Backlog for ha-mymedicalguardian, ranked by cost of delay. Dates are targets, not deadlines.
Grades 2026-12-23 (audit, before the 1.1.0 rebuild): architecture B+, code B-, tests C, process D (net D: 1.0.3 could not log in).

## Now: target 2026-12-27

- [ ] **Try the 1.1.1 sign-in prompt against the live portal.** Tests cover replacing a saved username with an email on a fake portal that answers like the real one. Nobody has used the new form on the real one.
- [ ] **See a real event arrive on a home install.** 1.1.0 runs on one, and all 9 entities read the live portal. No event has fired there yet; the first charger event will show it.

## Next: after the release, target 2027-01-06

- [ ] **Watch the live portal from outside GitHub Actions.** 0 CI jobs contact it, and a scheduled workflow would lapse the same way Validate did. An unauthenticated check of host, status and sign-in shape would have caught this on day one, with no credentials involved.
- [ ] **Confirm an SOS button press.** The label is mapped from the portal's own code (`button_pressed`, `emergency_button_pressed` in `api.py`), never seen. A test press arranged with the monitoring center would settle it. Until then an unknown emergency type fires as SOS.
- [ ] **Confirm MGMobile2 and MGClassic on the new portal.** Only MGMini was checked. MGClassic has no GPS, so check that its location reply reads as "no location" and not as an error (`_parse_location` in `api.py`).

## Later: unscheduled

- [ ] **Test on current Home Assistant.** The `HA latest` job has failed at install on every run and does not block, so CI has never tested newer than 2025.1. By hand, 247 of 247 pass on 2026.10.4 with `habluetooth` at the version Home Assistant pins. Install the 3.14 job without `requirements_test.txt`, constrained by `homeassistant/package_constraints.txt`, then make it blocking. The test package has no release for 2026.12 yet; `httpx` and `voluptuous` work there only through aliases Home Assistant installs.
- [ ] **Decide the fate of the unmerged plan.** Branch `architect/2026-10-10-firing-and-transport` (local only, 12 proposed steps) still describes the code accurately. Steps 6 to 9, moving the firing decision out of the entity so it can be mutation-tested, are worth doing after the rebuild. Step 4 belongs in it.

## Closed

<!-- fixed in 1.1.1, 2026-12-26: `pytest -k found_during_startup` -->
- [ ] **High: the README Fall/SOS automation misses an emergency found during startup.** Home Assistant does not run state triggers while it starts, so a Fall read on the first poll after a restart fires the event and no notification (reproduced on 2026.10.4). Add a `homeassistant: start` trigger with a 15 minute freshness window, and a test beside `pytest -k readme_automation`.
<!-- enabled 2026-12-26 with the 1.1.0 push -->
- [ ] **Medium: turn CI back on.** GitHub disabled the Validate workflow on 2026-12-10 after 60 days without a commit (`disabled_inactivity`). `gh workflow enable validate.yaml`, then confirm a push runs it.
<!-- fixed in 1.1.0, 2026-12-26: new client in `api.py`; real Home Assistant 2026.12.3 loads all 9 entities from the live portal and fires a real Fall -->
- [ ] **Critical: the portal this integration scrapes is gone, and nothing tells users.** `www.mymedicalguardian.com` answers 302 to `https://app.medicalguardian.com/` on every path `api.py` uses, including the login POST, since about 2026-12-15. Every poll fails with `no CSRF field on login page` (`api.py:376`) and all nine entities are unavailable, so no Fall or SOS can fire. Put a notice at the top of the README and in the release notes. Check: `curl -sI https://www.mymedicalguardian.com/account-lists`.
<!-- fixed in 1.1.0, 2026-12-26: raised after 1 h at ERROR with the new host named; `pytest -k repair_is_raised_after_one_hour`. The clock stays in memory, which a daily restart no longer defeats -->
- [ ] **High: raise the repair on the first redirect to another host.** `coordinator.py:22` waits 24 h, at WARNING, with no push. A login GET that lands on another host is not transient, so raise at ERROR at once. Also store the first-failure time somewhere a restart keeps: `coordinator.py:28` holds it in memory, and 7 restarts 23 h apart raised 0 issues.
<!-- fixed in 1.1.0, 2026-12-26: `pytest -k readme_automation` -->
- [ ] **High: the README Fall/SOS automation repeats old emergencies.** One Fall followed by three failed polls sent 4 notifications, and a reload sent a second one (both stacks). Do not fix it with `not_from: unavailable`, which misses a Fall found on the first good poll after an outage (0 sent). Add a condition on the entity's state, which is the fire time: `{{ (now() - as_datetime(trigger.to_state.state, default=now() - timedelta(days=1))).total_seconds() < 60 }}`. With it: 1 of 1 for failed polls, recovery and reload, and 2 of 2 for two emergencies in one poll. The release notes must tell people who copied the example.
<!-- fixed in 1.1.0, 2026-12-26: `pytest -k readme_stale_data_alarm`; the zone example got `not_to` -->
- [ ] **High: the README "Stale-data alarm" cannot fire in a portal outage.** It waits for `binary_sensor.*_online` to go `off`; failed polls make it `unavailable`. 8 h of failed polls sent 0 notifications, and 1 with `to: ["off", "unavailable"]` (both stacks). The `for:` timer does not survive a restart, so say so or use a time-pattern trigger. The zone-crossing example has the same `unavailable` problem.
<!-- fixed in 1.1.0, 2026-12-26: `pytest -k diagnostics_work_while_setup` -->
- [ ] **Medium: diagnostics crash during an outage.** After a restart with the portal down the entry is in setup retry, `entry.runtime_data` is unset, and `diagnostics.py:32` raises AttributeError. The repair text asks users to attach that file. Return the entry state and last error instead.
<!-- fixed in 1.1.0, 2026-12-26: password sign-in works unattended with no email verification, a rejected login is 401 `invalid_credentials`, `fall_detected` is the Fall label; SOS still unseen -->
- [ ] **Capture the new API first, target 2026-12-28.** The public bundle shows JSON sign-in at `POST /api/auth/signin` with email and password, and calls named `device/{id}/location-history`, `device/{id}/device-history`, `accounts/{id}/activity`, `accounts/{id}/device-status-cards` and `accounts/{id}/track/steps`. It also handles `email_login_required`, `account_locked` and a post-login email verification. Not yet known: whether verification blocks an unattended login, how Fall and SOS are labelled, and how long a session lasts. Needs one signed-in capture, scrubbed before it becomes a fixture.
<!-- fixed in 1.1.0, 2026-12-26: `Snapshot` kept, entity ids and event names unchanged -->
- [ ] **Replace `api.py` behind the same `Snapshot`.** Entities read only `Snapshot`, so entity ids, unique ids and event types can stay. Must change: `api.py`, client and cookie handling (`coordinator.py:53,78,89`, `config_flow.py:41,48`) and `entity.py:25`. Build the client and the transient-or-credential decision once, inside `api.py` (step 4 of the unmerged plan below).
<!-- fixed in 1.1.0, 2026-12-26: timestamps matched on 5 of 5 events present in both portals; the old label list is not read; `pytest -k retired_portal` -->
- [ ] **Keep alert keys stable across the switch.** Fired alerts are keyed on the exact raw label and timestamp (`event.py:182`). `Fall` becoming `FALL`, or a 60 ms shift, fires an old alert again. Normalize both, or fence the switch with a fresh floor.
<!-- fixed in 1.1.0, 2026-12-26: `pytest -k unreadable_feed` -->
- [ ] **High, carry into the new client: missing alert data must be an error, not an empty list.** Today a renamed `html_device_status`, `{"error": true}`, `{"data": null}` or a list body all return a healthy snapshot with 0 alerts and clear a pending repair (`api.py:273-283, 310`). `tests/test_api_parsers.py:160-167` asserts it, and README:196 says the opposite.
<!-- fixed in 1.1.0, 2026-12-26: the seven named faults plus 23 more are all noticed; mutation gate 567 of 576 killed, 9 equivalent -->
- [ ] **Write these tests before the rewrite.** 17 of 30 hand mutants outside `api.py` survived the 247 tests (line coverage 97%), among them: email and password swapped (`coordinator.py:80`), `httpx.HTTPError` not caught (`coordinator.py:89`), reauth checking the old password (`config_flow.py:95`), 24 h changed to 47 h (`coordinator.py:22`), the 3 h lookback cut to 70 min (`event.py:49`), charging inverted (`binary_sensor.py:75`), longitude returned as latitude (`device_tracker.py:48`). The code is right today; nothing would notice if it stopped being right. The sample was hand-picked, so 17 of 30 is a list of gaps, not a score.
<!-- fixed in 1.1.0, 2026-12-26: exact portal types are mapped, and an emergency with an unknown opening type still fires -->
- [ ] **Critical-label matching misses likely spellings.** `FALL_DETECTED`, `FallDetected`, `SOS_PRESSED` and `Fall Unresolved` are not critical (`api.py:40-42, 68-70`). Real Fall and SOS labels have never been seen, so settle this with the capture.
<!-- fixed in 1.1.0, 2026-12-26: `quality_scale.yaml` and README corrected -->
- [ ] **False statements in the docs.** `quality_scale.yaml`: `:22` (httpx in the manifest), `:72` (128 tests), `:124` (24 h survives a restart). README: `:99` (Reconfigure can change the email; it aborts), `:196` (missing alert block counts as a failure).
<!-- fixed in 1.1.0, 2026-12-26: the parser it covered is gone; the new portal sends ISO timestamps -->
- [ ] **The locale test never runs in CI.** `tests/test_api_parsers.py:98` skips when no non-English locale is installed, which is always the case on the runner (246 passed, 1 skipped). Generate one in the job.
