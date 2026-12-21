# 146 - A crashed run is recorded and does not loop

**What to build:** A run that dies of an unexpected exception says so in the journal, and a run that keeps dying stops being relaunched and asks the owner.

`run_command` catches `ConductorError`, `ValueError`, and `OSError` around the run (`wayline/conductor.py:7833`, in the function at 7775). Any other exception ends the process with a traceback in the user journal and nothing in the project's: its last run has a `run_started` and no end, so nothing says why it stopped. The tick then finds no conductor, work left, and the window open, and relaunches (`relaunch_decision`, `wayline/tick.py:1343`), every 15 minutes, for as long as the same wave raises.

- **The record.** Any exception the run does not handle journals `run_ended` with `reason: crashed` and the traceback in the payload, once the heartbeat is released, and the process exits nonzero as now. The three classes caught today are recorded the same way when they end a run that had journaled `run_started`. A journal that cannot be written leaves the traceback on stderr. The reason joins `PAYLOAD_ENUMS` and the payload keys of `run_ended` (`wayline/ledger.py:318` and `:399`) and the spec's event table, which the tests compare.
- **What a crash is not.** It is no end the run reached: `crashed` stays out of `tick.FINAL_ENDS`, and whatever reads `run_ended` as an end (replay's escalation state, `run_end.rounds`, a run that still owes its gates, the evolver's retrospective, the end notice) treats it as the killed conductor it treats today.
- **The count.** `relaunch_decision` counts the deaths in a row with no progressing wave between them. A death is a `run_started` whose run neither journaled another `run_ended` reason nor returned on its own: a crash, a kill, or a conductor the tick ended (ticket 145). A run that `--max-waves` stopped journals no end either and is not a death. A `wave` event with `progressed: true` sets the count back to zero.
- **The ask.** After three, the tick opens one decision ticket, for the owner only, with the last traceback and the count, and relaunches nothing. The check stands before every other reason to relaunch, an open paper order and owed run-end gates included. The owner's answer relaunches the run, by the rule that is there (`answered_since`), and starts the count again. Under `autonomous` the notifier holds a decision ticket's notice unless it is the login's, so this one goes out under every autonomy, as `relaunch_refused` does (`STUCK`, `wayline/notify.py`).

**Blocked by:** 145 - One git wrapper with a timeout (both edit `wayline/conductor.py` and `wayline/tick.py`).

**Status:** ready-for-agent

**GitHub:** [#374](https://github.com/Bernaljp/wayline/issues/374) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 2 (the journal's event vocabulary), 5 (the run and its ends), 7 (the tick contract, the notifier), 17 (the stopping rule, the run-end gates); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] A wave that raises a `KeyError` leaves `run_ended` with `reason: crashed` and the traceback, a released heartbeat, and a nonzero exit.
- [ ] Replaying a journal with a crash gives the same tickets, escalation steps, and owed gates as the same journal with the conductor killed there.
- [ ] Two deaths with no progressing wave are relaunched; the third opens one decision ticket and relaunches nothing, at that tick and the next ones; covered over journals of crashes, of kills, and of both.
- [ ] A progressing wave between deaths, and a run `--max-waves` stopped, do not add up to three.
- [ ] The owner's answer relaunches the run and the count starts from zero.
- [ ] The decision ticket's notice is sent under `autonomous`.
- [ ] `python -m unittest` passes.
