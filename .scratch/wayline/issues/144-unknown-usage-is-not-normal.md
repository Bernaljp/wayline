# 144 - Unknown usage is not normal

**What to build:** A run that cannot read its usage windows slows down instead of launching at full rate, and no five-hour window takes more launches than a set number.

`pacing.action_for` returns `normal` when neither window has a reading (`wayline/pacing.py:160`, its last line), and its two callers never reach that line blind: the tick returns early (`read_usage`, `wayline/tick.py:1002`) and the conductor leaves the action as it was, which starts as `normal` (`_pace`, `wayline/conductor.py:4853`; "a run is never slowed or stopped on a guess"). On the owner's machine 4,577 of 5,722 ticks had no reading. They are one unbroken streak from 2026-09-28T10:30Z, the first tick on the setup token in `~/.wayline/env`: every blind tick ran on that token and none of the 1,143 ticks that read a window did, so under the token `/usage` prints none of the windows. A worker's stream still carries a reading (`rate_limit_event`), so a run is blind when nothing has launched for a while.

- **Blind ticks.** A tick is blind when `/usage` gave no window and the journal holds no reading of the five-hour or all-models window since the last tick. After `pacing.blind_ticks` consecutive blind ticks (a new key of `policy.json`, shipped as 4, one hour) the action is `cheap_only`, in the tick, in `wayline status`, and in a running conductor; the first reading from either surface ends it. A tick is a fresh process, so the count is kept where the next tick reads it, and the change of action is journaled once as `pacing`, not once per tick. The conductor's `_heard_pacing` passes over a `pacing` event whose readings are all null, so it has to take this one's action.
- **A blind run still ends.** `cheap_only` does more than step launches down a rung: it holds every verdict, the decider, a split, a replan, and the run-end gates until the action is `normal` (`_drain_verdicts`, `_may_open_slot`, `_take_step`, `_replan`, all in `wayline/conductor.py`). A blind run with only verdicts left would then launch nothing, so no stream would ever end the blindness. Under a blind `cheap_only`, unlike one a reading set, held sessions are still taken, one at a time, and the first one's stream is the reading.
- **The launch cap.** `policy.json` already holds `per_window_worker_budget`, null, which the schema allows no other value and no code reads ("none until measured", decision 14). It becomes a whole number or null: the `ticket_launched` and `ticket_resumed` events the conductor may journal in any five hours, counted from the journal so a restart does not start the count again. At the cap a launch waits until the oldest leaves the five hours, and the wave and `wayline status` say so. The night the row waited for is measured: the toy's overnight run (ticket 122) reached 47 in its busiest five hours. It ships at 60.

The policy table of decision 14 is checked against the shipped file, so the spec, the schema, `policy.json`, and the test examples change in the same commit. `quiet_hours` stays null.

**Blocked by:** None - can start immediately. It edits `wayline/tick.py` and `wayline/conductor.py`, as 142, 145, and 146 do, so its pull request is stacked with theirs.

**Status:** ready-for-agent

**GitHub:** [#372](https://github.com/Bernaljp/wayline/issues/372) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 5 (pacing), 7 (the tick contract), 14 (the policy table), 16 (`cheap_only` steps a launch one rung down); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] With `/usage` giving no window, the tick's action is `normal` for the first three ticks and `cheap_only` from the fourth, journaled once; a reading from `/usage` or from a worker's stream returns it to what the reading says.
- [ ] A running conductor takes the blind `cheap_only`, and a replayed journal gives the same action.
- [ ] A blind run whose only work left is two queued verdicts takes them and ends; covered with the fake launcher.
- [ ] At `per_window_worker_budget` launches in five hours the next launch waits, a restarted conductor counts the same, and null sets no cap.
- [ ] The spec's policy table and pacing step, the schema, and `policy.json` agree.
- [ ] `python -m unittest` passes.
