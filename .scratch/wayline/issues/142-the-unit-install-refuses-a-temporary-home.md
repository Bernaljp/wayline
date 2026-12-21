# 142 - The unit install refuses a temporary home

**What to build:** `wayline init` run under a temporary `WAYLINE_HOME` leaves the owner's user units alone, and a tick that fails says so within one tick instead of never.

`tick.unit_directory` (`wayline/tick.py:156`) resolves `~/.config/systemd/user` from the real home unless `XDG_CONFIG_HOME` is set, while every state path goes through `project.home` (`wayline/project.py:158`), which honours `WAYLINE_HOME`. So a live test run in a temporary home overwrote the owner's units on 2026-12-08 at 11:45 local, pointing the tick, its log, and the dashboard at directories that were deleted 75 minutes later (`docs/verification/m4.md`, line 415, records the same accident in September). Nobody was told: the user journal holds 3,371 failed ticks between 2026-11-15 13:45 and 2026-12-21 15:47, when the units were written back, 3,196 of them `status=200/CHDIR` (the harness directory was gone) and 175 `status=209/STDOUT` (the log's directory was gone).

- **The refusal.** `install_units` (`wayline/tick.py:235`) raises `UnitError` before it writes a file or calls the manager when `WAYLINE_HOME` is set and `XDG_CONFIG_HOME` is not. The message names both variables and the two ways on: `WAYLINE_UNITS=none` for a test run, or `XDG_CONFIG_HOME` set as well for an owner who moved the harness home for good (`docs/guide/getting-started.md` tells them `WAYLINE_HOME` moves it). `wayline init` still lays the project out and says the units were not installed.
- **The notifier unit.** `wayline-tick.service` gets `OnFailure=` naming a fourth unit, which tells the owner through the notifier's channels (`notify-send`, then `hermes send` when the project named an interpreter). That unit stands on its own: it has no `WorkingDirectory=` in the harness and appends to no log under the harness home, and its command line is fixed at install, because a missing harness directory and a missing log directory are the two failures on record. `tick_command` also exits 1 when one step failed (`wayline/tick.py:1484`), and the timer fires every 15 minutes, so the notice is sent once and not again until a tick succeeds. `UNITS`, `uninstall_units`, and `systemctl reset-failed` cover the fourth unit.
- **The timeout.** `TimeoutStartSec=20min` replaces `RuntimeMaxSec=20min` in `TICK_SERVICE_TEXT` (`wayline/tick.py:110`): systemd ignores `RuntimeMaxSec=` for `Type=oneshot` and logs that it does, and the installed unit's start timeout reads `infinity`, so a hung tick runs forever. The jobs' own `RuntimeMaxSec` (`wayline/resources.py:697`) is on units that are not oneshot and stays.

`tests/test_units.py` compares the unit texts with the spec's block in Implementation Decision 7, so both change in the same commit.

**Seen while cutting, not part of this ticket.** The overwrite of 2026-11-15 ran under the real home, from a checkout that was deleted afterwards (`~/.wayline/active` was written in the same second and still names that run's project), so this refusal would not have stopped it; the notifier unit would have reported it. `uninstall_units` resolves the same directory, so `wayline init --uninstall-units` under a temporary home removes the owner's units.

**Blocked by:** None - can start immediately. It blocks 145, which edits `wayline/tick.py` too.

**Status:** ready-for-agent

**GitHub:** [#370](https://github.com/Bernaljp/wayline/issues/370) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decision 7 (the units, the tick contract, the notifier); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] `install_units` with `WAYLINE_HOME` set and `XDG_CONFIG_HOME` unset raises before any file is written and before the manager is called; with both set, or neither, it installs as now; covered over the fake systemd.
- [ ] `wayline init` under a temporary `WAYLINE_HOME` lays out the project, says why the units were not installed, and leaves the unit directory byte for byte as it was.
- [ ] The tick unit carries `OnFailure=` and `TimeoutStartSec=20min` and no `RuntimeMaxSec`; the notifier unit's text names no path under the harness checkout or the harness home; the spec's unit block says the same.
- [ ] Two failed ticks in a row send one notice, and a failure after a tick that succeeded sends another.
- [ ] `uninstall_units` removes the fourth unit.
- [ ] `python -m unittest` passes.
