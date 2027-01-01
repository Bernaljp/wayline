"""The conductor (Implementation Decisions 5, Testing Decisions seam 4): the wave, end to end.

`wayline run` is one process over one project. A wave is one pass of its loop: regenerate
`graph.json`, compute the frontier, cut it down to what can be launched now, add a worktree for
each ticket it picks, assemble the prompts, launch the workers through the launcher seam,
validate what comes back, run the machine acceptance in the worktree, rebase onto `main`, run the
acceptance again, fast-forward `main`, run it once more there, write the findings and the status
through the ledger, journal every step, and remove the worktree. The run ends when the frontier
is empty.

What M0 and M1 build here, and what they leave to the tickets that extend them:

- Up to `policy.max_parallel_workers` workers (ticket 07), each session in a thread of its own.
  A wave does not wait for them (ticket 09): it carries the outcomes of the sessions that returned
  since the last wave, one at a time in id order, because the integration protocol is one rebase
  and one fast-forward at a time, then launches what the frontier allows and returns. `run` waits
  between waves, waking when a session returns or another process appends to the journal. The limit
  holds at every moment and not only at the moment a wave picks (ticket 59): an attempt holds its
  worker slot while its session runs, while its result waits to be carried, and while it waits to
  start the session it wants, and a resume waits for a free slot as a launch does (`_busy`).
- Resume is start (ticket 09). `run` takes the heartbeat `research/conductor.json`, whose `flock`
  keeps a second conductor off the project, and rewrites it every wave. The first wave replays
  the journal from byte zero into a `replay.View`, reconciles the ticket files and `.worktrees/`
  with it, re-adopts a worker still running by its pid and stream, resumes a dead one by session
  id or relaunches it, carries a result no conductor carried, and queues again the verdicts a done
  ticket earned. Every later wave folds what the journal gained and applies the `control` events,
  answers, and feedback that other processes appended.
- One resume per gate, for an invalid result or a failed acceptance (BRIEF 9.1), and the rest of the
  escalation chain (ticket 38; by rung, ticket 61). Every failure journals `ticket_failed` with the step
  it goes to in `next`, and each wave takes every failed ticket up its step, in the order
  `policy.escalation.then` gives after the resume: `resume` resumes the failed attempt's session once
  with the failure output (a failed verdict and a failed job included), `split` has the planner replace
  it (`plan.cut_graph`, what `wayline plan --split` runs), `tier_up` opens the ticket again for a new
  attempt one rung up the rung ladder, and `needs_human` hands it to a person with a notification. The
  tier up comes before the split while the next rung is on the failed attempt's own model family, and
  the split comes first when the next rung is on Fable, so the scarce Fable week is spent only after the
  cheaper remedy (decision 16). A split that fails goes on to the tier up. A ticket a split cut is never
  split again, and a pinned ticket skips the tier up; a ticket already on the ladder's top rung has
  nowhere to climb, so its tier up is skipped as spent and it ends `needs_human` with `reason: top_rung`
  once the split has been tried. Under `autonomous` the tier up's place on the top rung takes `redo`
  once when a verdict on the latest attempt failed on a blocker naming a file and a line: a fresh attempt
  on the same rung, never stepped down, handed what the verdict found with the last failure (ticket
  134). The step is read from the journal, so a restart takes the chain up where it stood, and a run
  does not end while a failed ticket still waits on a step. A kind whose attempts
  failed twice at one difficulty level has its default level raised one for the rest of the run
  (`difficulty_raised`), and the rung follows from the level, except for pinned tickets and never
  counting an attempt that fell back to Opus (decision 15); `ticket_launched` carries the difficulty and
  the rung an attempt launched at, and those failures are counted by the difficulty.
- The stall (ticket 38). A settling wave journals `wave`, and when the counter the replayed journal
  keeps reaches `policy.stall.waves` the conductor journals `stall` and has the planner re-cut the open
  tickets but the drawing tickets, which code owns, and the run-end gates' scope-downs, which the run's end
  waits on (`plan.cut_graph` with a replan, what `wayline plan --replan` runs; tickets 136 and 137), or,
  under radius `strict`, ends the run with `stall_strict` and renders `REPORT.md`. `wayline run
  --simulate-failure <id>` fails every acceptance of one ticket, so the owner can watch the whole ladder in
  minutes.
  A verdict that passed is progress, and a settling wave in which a ticket is still in its verdicts or a job
  is running is journaled `waiting` and counts neither way (ticket 129).
- The integration protocol (ticket 08), one ticket at a time under the ledger lock. A rebase
  conflict is aborted and the `integrator` role is launched once in the worktree, on the
  conflicting paths, to finish the rebase itself; the conductor's second rebase is the check, and
  a second conflict fails the ticket with `next: split`. The integrator is model work, so it waits
  while the run holds launches, and the attempt waits in flight with it.
- Pacing and the window pause (ticket 10, `wayline.pacing`). `run` reads `/usage` before its first
  wave, and every wave folds in the `rate_limit_event`s the workers' streams gained, so the action of
  wave step 8 follows the windows while the workers are still running; `pacing` is journaled when the
  reading changes. `stop`, a window pause, the owner's pause, and a stop hold every session that needs
  a model, verdicts and resumes included. `cheap_only` launches every ticket, each one rung down the
  rung ladder (ticket 62, decision 16: `stepped_down`, floor rung 2, never out of Fable from a
  project's own Fable rungs, and an attempt that is itself a tier up exempt), and holds the verdicts,
  which are not on the ladder. What needs no model still happens first in the wave: the workers
  already running finish, and their machine checks and integration run. A hit limit journals `paused`,
  a session the limit stopped mid-work is resumed after the reset instead of failed, one it refused
  before its first turn is relaunched in the same attempt (decision 15), and the first wave past the
  reset journals `unpaused`. No job poller, so an experiment ticket whose jobs outlive its worker
  stays `running` and holds the run open until ticket 19's poller closes it or `wayline stop` ends the
  run.
- The hold on Fable's weekly window (ticket 54, decision 15). A refusal on that window, or a reading
  of it at `pacing.stop_at`, journals `paused` with `model: fable` instead of the whole-run pause.
  While the hold stands, launchable drops every launch on Fable (a ticket whose tier is Fable, a
  session that defines an agent on Fable, and a done ticket's verdicts, whole, when any of them
  runs on Fable) and everything else keeps launching; a Fable session stopped mid-work waits and is
  resumed on Fable after the reset. `/usage` is read again before a wave launches Fable work, and
  `unpaused` with `model: fable` ends the hold at the reset, or earlier when a reading puts Fable
  under `stop_at`. Below `stop_at` and at `cheap_at`, that window steps a Fable launch one rung down
  instead, from a project's top Fable rung to the Fable rung below it and no further (ticket 62; the
  shipped rung ladder has no Fable rung since ticket 70): a launch on a Fable rung is paced by
  Fable's weekly window and the all-models week, every other launch by the five-hour and all-models
  windows, and `pacing` carries both actions.
- The fallback to Opus (ticket 55, decision 15). While the hold stands and the fallback consent is
  `auto`, a launch on Fable runs on Opus at the same effort and budget under Opus's context cap,
  every agent it defines on Fable moves with it, and `ticket_launched` carries `fallback_from`,
  naming the Fable rung it came from (`r7 fable high`, decision 16). A
  Fable session the hold would keep waiting (refused before its first turn, stopped mid-work, or owed
  a gate's resume) starts again as a fresh Opus session in the same attempt and worktree, never as a
  resume of the Fable transcript. Under `wait`, and under `ask` until the ask is built, Fable work
  waits as above; a verdict whose verifier is Fable waits under every consent until verdicts fall back.
- Decision tickets (ticket 35, `wayline.decisions`). Each of a valid result's `decision_requests`
  opens a decision ticket that pauses the tickets waiting on the one that asked, journals
  `decision_opened`, and notifies the owner. Every wave journals an answer written into a decision
  ticket's file and marks an answered decision ticket `done`, which releases what it paused. Under
  autonomy `interactive` and `checkpoints` no session is launched for a decision ticket, and one
  left on the frontier keeps no run going: the owner's answer is what the tick relaunches for.
- A result's `proposals` and `goal_progress` are written into the ticket's `## Result` section so
  the owner sees them; admission is ticket 37. The worker's own `goal_progress` is never what is kept.
- Keep-if-better, per goal (tickets 39 and 87, `wayline.goal`). A ticket whose `goal` names an open goal (an
  objective with a measure in `objectives.json`) is measured by that measure's `eval_command` on each seed
  artifact before its integration: a `done` result in its worktree, a `running` one once its jobs exited 0.
  Fewer seeds than the measure's `min_seeds` (else `policy.goal.min_seeds`) fail the ticket with a request for
  more. A change whose mean does not beat the goal's own best kept value by more than `policy.goal.margin_sd`
  standard deviations (at one seed, by any strict gain) is discarded: `progress` with `kept: false` and
  `discarded` are journaled with the goal, the ticket is `done` and earns no verdict, its findings are filed as
  negative results, and its branch and worktree stay, renamed `ticket/<id>-a<n>` and `.worktrees/<id>-a<n>`. A
  `done` result is then never fast-forwarded; a `running` one, whose branch reached `main` before its jobs, is
  reverted there. A kept change journals `progress` with `kept: true` once it is on `main`.
  A goal still unchecked (ticket 125) is checked first on the first seed artifact a ticket of its objective produced
  (its goal ticket, or a code, experiment, or analysis ticket serving it, which becomes its goal ticket); a command
  that measured nothing there sends the goal back to the owner and holds the ticket `blocked` under that decision
  ticket until the answer reopens it.
- The stopping rule and the budgets (ticket 87, `wayline.stopping`; wave step 6). Code writes each open goal whose
  best kept value reached its target answered; `harness.json`'s `stop_when` is read every wave and ends the run
  `objectives_closed` (or `goal_reached`), and a spent budget ends it `budget_spent`. An empty frontier with an
  objective the rule waits on opens one decision ticket per such objective: the owner answers under `interactive`
  and `checkpoints` (the run ends `frontier_empty` meanwhile), the decider under `autonomous` in one session,
  replanning or answering only; a `replan for it` answer is cut by the planner as a revise.
- The ask of decision 15 (ticket 57). Under the fallback consent `ask`, the first wave whose hold drops a
  launch on Fable opens one human-only decision ticket about the window, keyed by its reset, which
  pauses nothing (`decisions.open_fable_ask`). Its answer, read at the next wave, falls back for the
  window (`fall back`), waits (`wait`, and any answer matching no option, which the owner is told), or
  also sets the consent (`always fall back`, `always wait`). An ask nobody answered is closed as
  superseded at the first wave past its reset or on a change of consent to `auto` or `wait`, and on a
  project that never recorded a consent, under `autonomous`, answered `fall back` at its timeout.
- The model that ran (ticket 63, decision 16). Every launch turns the CLI's legacy model remap off, and
  a returned session is checked against the model it was launched with before anything else is made of it.
  A result whose `modelUsage` names no model of the rung's fails the attempt with `model_mismatch`, and the
  model that ran is on its `ticket_result`. A name the subscription does not serve fails it with
  `model_not_served`, which is never resumed or retried: the rung is held, one human-only decision ticket
  per held rung asks the owner to edit the policy, and launches at every other rung go on. The hold is that
  open ticket, so a replay rebuilds it and the owner's answer lifts it.
- The Type-B gate of decision 11 (ticket 32): a done ticket's verdicts are queued, and the ticket is
  `accepted` when every one of them passed. Verdicts off the wave's path (ticket 129): a ticket's verdict, the
  decider on a decision ticket, a parked proposal, or an empty frontier, and the run-end gates' claim verdicts
  and kill argument each run in a verdict slot, at most `policy.max_parallel_verdicts` (2) at once: the wave
  launches the session (a thread runs the launcher alone), polls it as it polls a worker, reads and journals
  what it returned, and goes on reading results, launching jobs, and launching tickets while it runs. A
  ticket's verdicts run one after another, each reading a fixed tree that `main` moving on cannot change.
  `slot_session` journals each session, so a restart re-adopts it as it re-adopts a worker, and an answer the
  journal already holds is carried, never journaled twice. The paper's builds, the decider on the paper order,
  and the grill's decide-rest still run in the wave: the order composes only once no ticket runs and no slot
  is in use, and the others are verbs, not waves.
- Drawings at rest points (decision 17; ticket 100, `wayline.drawings`). Before a run ends on an empty frontier, and
  before it comes to rest on a decision ticket the owner answers under `checkpoints` (a checkpoint pause), code opens
  one `drawing` ticket per result changed since its last drawing, and the run goes on until they are done. At an end
  of the stopping rule or a budget the run goes on too, launching only its drawings, and ends with that reason once
  none is owed. A drawing runs on the plotter's own tier (`opus medium`, `sonnet medium` while pacing steps Opus work
  down), never on a rung, with the drawing's brief as its paper pack. Its acceptance in the worktree adds the drawing
  check (the clean-room rerun and every plot's checks); a failing plot gets the one acceptance resume and is then left
  out and listed; a drawing that still fails after its resume journals `ticket_failed` with `next: none` and keeps its
  result's last accepted drawing: no tier up, no split, no ask. An accepted drawing writes `plots.json` and its record
  at its close, and earns no verdict.
- The paper order (decision 17; ticket 115, `wayline.paper`). While an order is open the run rests: running tickets
  finish and nothing new launches but the drawings of the results changed since their last drawing (rest `order`);
  once the order's batch is settled, one writer session composes the paper from that commit, and the run resumes, or,
  when the order was made with no run going, ends as the last one had. A composition that fails closes the order.
- The run-end gates (decision 17; ticket 103, `wayline.run_end`). After the drawings and before `run_ended`, the general
  report is rendered and its claims never sampled are sampled for verdicts, then the kill argument runs on it when it
  changed since the last one; each failure files a scope-down whose findings name in `replaces` what they narrow. At an
  end of the stopping rule (`frontier_empty` included) the scope-downs run alone, with their verdicts, until an end holds
  with no gate owed; after `budget_spent` and a strict stall the gates run once and their scope-downs wait for the next
  run; a stop or a switch takes none. A strict stall rests on its drawings and gates like any end (`_strict_stall`). The
  gates wait on a pause, pacing, and at an end of the rule on a verdict held on Fable; one nobody could take is said and
  passed over. A scope-down is the gates', as a drawing ticket is code's (ticket 137): no question of the planner's holds
  it off the frontier, no re-cut parks it, and one that reports a block fails up the ladder rather than wait for a
  re-cut, so the end holds only once it is done or needs a person; an ask of the owner's or code's that holds every
  ticket holds it, a resting wave included, and the run ends with it waiting. The account's first paragraph, and so the
  end notice, says what the gates came to at the end that held (`account._gates_at_the_end`).

The conductor never trusts the worker's own acceptance file. It runs the ticket's commands itself,
three times, and the ticket is `done` only once they passed on `main`. Nor does it trust the
worker's own account of its quality: `accepted` comes from a verifier on another model.
"""

import argparse
import functools
import json
import math
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from wayline import HARNESS_ROOT, code_repository, concerns, containment, decider, decisions, drawings, gates, git_command, methods, notify, numbers, objective_changes, objectives, pacing, proposals, references, replay, reproduce, resources, schedule, sections, software, stopping, survey, tick, tickets, verification, worker
from wayline import goal as goals
from wayline.tools import run_tool
from wayline.ledger import (
    ACCEPTANCE, CONTROL, DIFFICULTY_RAISED, DISCARDED, FEEDBACK, INTEGRATED, PROGRESS, JOB_FAILED, JOB_FINISHED, JOB_RETRIED, JOB_WAITING, PACING, PAUSED, RUN_ENDED, RUN_RETURNED, RUN_STARTED, TICKET_ACCEPTED, UNPAUSED,
    TICKET_BLOCKED, TICKET_CANCELLED, TICKET_DONE, TICKET_FAILED, TICKET_LAUNCHED, TICKET_NEEDS_HUMAN,
    TICKET_RERUN, TICKET_RESULT, TICKET_RESUMED, TICKET_SESSION, SLOT_SESSION, STALL, WAVE, ConductorBusy, Ledger, conductor_holder, closes_run, ends_run, now_ts,
)
from wayline.jsonschema import ValidationError
from wayline.project import (
    HARNESS_JSON, UPGRADE_HINT, ProjectError, ask_falls_back_at, check_policy, commit_command, commit_harness, consent_for,
    fallback_consent, falls_back_now, find_project, journal_written_answers, policy_for, read_harness, rung_label,
)

__all__ = [
    "ConductorError", "Conductor", "WaveResult", "Tier", "tier_for", "rung_tier", "rung_of", "rung_label", "ladder", "fallback_tier",
    "rung_family", "stepped_down", "FLOOR_RUNG",
    "porcelain_entries",
    "dirty_outside_research", "refuse_to_start", "run_command", "WORKTREES", "RESEARCH", "BRANCH",
]

MAIN = "main"
INTERACTIVE = "interactive"  # the autonomy under which a passage replacing an owner's is a notice (ticket 88)
CHECKPOINTS = "checkpoints"  # the autonomy under which a run coming to rest on the owner is a checkpoint pause (ticket 100)
RESEARCH = "research"
WORKTREES = ".worktrees"
BRANCH = "ticket/%s"
LEDGER_COMMIT = "ledger: wave %d"
# The acceptance result of a worktree that holds what the conductor must not follow (ticket 152).
PLANTED_CHECK = "what the worktree links to (ticket 152)"
# The acceptance result the declared-sections check of decision 17 adds in the worktree (ticket 86).
SECTIONS_CHECK = "wayline: the declared sections got their passages"
VERIFICATION_CHECK = "wayline: the verification names its route"  # ticket 97: a verification ticket's verdict, at its acceptance
INHERITED_FILE = "inherited.json"  # beside a ticket attempt's session: its verdicts on inherited claims, for its verdict (ticket 97)
VERDICT_SLOTS = 2  # `policy.max_parallel_verdicts` when the policy names none (ticket 129)
# The kinds of session a verdict slot holds (ticket 129), as `slot_session` journals them.
VERDICT_SLOT, DECISION_SLOT, PROPOSAL_SLOT, FRONTIER_SLOT, CLAIM_SLOT, KILL_SLOT = (
    "verdict", "decision", "proposal", "frontier", "claim", "kill")
DECIDER_SLOTS = (DECISION_SLOT, PROPOSAL_SLOT, FRONTIER_SLOT)
RUN_END_SLOTS = (CLAIM_SLOT, KILL_SLOT)
TICKET_SLOTS = (VERDICT_SLOT, DECISION_SLOT)  # whose subject is a ticket, which `slot_session` names on its event
SLOT_LAUNCHED, SLOT_READOPTED, SLOT_RESUMED, SLOT_ENDED = "launched", "readopted", "resumed", "ended"
SLOT_INVALID, SLOT_DIED, SLOT_TIMEOUT, SLOT_CARRIED, SLOT_SUPERSEDED = "invalid_answer", "died", "timeout", "carried", "superseded"
KILL_MEMO_STEP, KILL_ADJUDICATION_STEP = "memo", "adjudication"
# What a slot's session that died, or ran out of time, after a restart re-adopted it is resumed with, once.
SLOT_RESUME_DIED = ("Your session was interrupted before it returned its answer. Return it now, in the structured form the "
                    "schema asks for; do not start the reading again.")
SLOT_RESUME_TIMEOUT = ("You ran out of time: your session ran past its budget of %s minute(s). Return the answer you have now, "
                       "in the structured form the schema asks for.")
# What a session in a slot can fail with that is not a programming error: carried as the failure it is.
SESSION_FAILURES = (ValueError, OSError)
# The acceptance result the check of a ticket's references adds in the worktree (decision 17; ticket 98).
REFERENCES_CHECK = "wayline: every cited work is a dossier or listed, at a locator its level holds"
# The acceptance result the provenance linter adds in the worktree over a result's passages and findings (decision 17; ticket 88).
LINT_CHECK = "wayline: every claim sentence ends with a provenance tag that resolves"
# What the owner is told when the code repository's remote refuses code/'s split (decision 17; the `notified` event's `event`).
CODE_PUSH_REJECTED = "code_push_rejected"
# The heartbeat is rewritten every wave; committing it would make every wave a ledger commit.
HEARTBEAT_PATH = RESEARCH + "/conductor.json"

# How often a run waiting between waves looks at its sessions and at the journal, in seconds.
POLL_S = 2
TRACEBACK_CHARS = 20_000  # how much of a crash's traceback the journal keeps, from its end, which names the exception
# How long a cancel or a rerun waits for the worker it terminated before killing it outright.
STOP_WAIT_S = 15

# The gate a session answers (BRIEF 9.1): the launch, or the one resume each gate is given. The
# resume stages are the `ticket_resumed` reasons that spend them.
LAUNCH_STAGE = "launch"
INVALID_RESULT = "invalid_result"
ACCEPTANCE_FAILED = "acceptance_failed"
# What a worker that died before its session started waits for: a relaunch in the same attempt.
RELAUNCH = "relaunch"
# The gate a worker that ran past its budget is resumed at, once (decision 3).
TIMEOUT = "timeout"
# The role that finishes a conflicted rebase (decision 5), and what an attempt whose integration
# waits for the run to allow model work waits for.
INTEGRATOR = "integrator"
INTEGRATE = "integrate"

# The identity a conductor commits the ledger under when the project's repository has none.
IDENTITY = ("-c", "user.name=wayline", "-c", "user.email=wayline@localhost")

RESUME_INVALID = (
    "The result you returned could not be used: %s.\n\n"
    "Return the structured result now, through the structured output, matching the schema this "
    "session was launched with. Do not start new work."
)
RESUME_ACCEPTANCE = (
    "The machine acceptance failed in your worktree. The conductor ran the ticket's commands "
    "itself after you stopped:\n\n%s\n\n"
    "Fix what failed, run `wayline accept` again, commit on the ticket branch, and return the "
    "structured result."
)
RESUME_DIED = (
    "Your session was interrupted before it returned its result: the process running it died. "
    "Continue the ticket from where you left off, commit on the ticket branch, run `wayline accept`, "
    "and return the structured result."
)
RESUME_DIED_MESSAGE = "\n\nThe message your interrupted session was answering:\n\n%s"
RESUME_TIMEOUT = (
    "You ran out of time: this session passed its budget of %s minute(s). Return the structured result "
    "now, through the structured output, matching the schema this session was launched with. Do not "
    "start new work."
)
RESUME_LIMIT = (
    "Your session stopped at the subscription's usage limit before it returned its result, and the "
    "window has reset since. Continue the ticket from where you left off, commit on the ticket branch, "
    "run `wayline accept`, and return the structured result."
)
# What a session the service refused for its login after it had begun is told once a login works again (ticket 128).
RESUME_LOGIN = (
    "Your session stopped before it returned its result because the service refused the login, and the "
    "login works again now. Continue the ticket from where you left off, commit on the ticket branch, "
    "run `wayline accept`, and return the structured result."
)
# What a fresh Opus session is told when it takes over the work of a Fable session the hold keeps waiting (decision 15):
# one that stopped before it returned its result, and one that returned and is owed a gate's resume.
FALLBACK_PARTIAL = (
    "An earlier session on this ticket ran on Fable and stopped before it returned its result, and Fable's weekly "
    "window is spent. It left partial work in this worktree, on the ticket branch, committed or not. This session "
    "continues the ticket on Opus: read what is already there (the status and the log of the ticket branch, and the "
    "files in the touch set) and carry on from it rather than start over."
)
FALLBACK_RETURNED = (
    "An earlier session on this ticket ran on Fable and returned its result, and the conductor's follow-up to it, "
    "below, cannot go to Fable while Fable's weekly window is spent. Its work is in this worktree, on the ticket "
    "branch. This session takes the follow-up on Opus: read what is already there (the status and the log of the "
    "ticket branch, and the files in the touch set), then do what the follow-up asks, building on that work rather "
    "than starting over."
)
FALLBACK_LAST_MESSAGE = "The conductor's last message to that session, which this session answers in its place:\n\n%s"
# Where an attempt that fell back keeps the notes its prompt carries, so a restart that relaunches it says them again.
FALLBACK_NOTES = "fallback.json"
# The last failure a tier-up or redo attempt carries in its prompt (tickets 68, 134), kept in its attempt's directory so a
# restart that relaunches the attempt says it again.
LAST_FAILURE = "failure.json"
LAST_FAILURE_HEADING = worker.LAST_FAILURE_HEADING
# What `_start_wanted` returns when it started a fresh Opus session in place of one the hold kept waiting on Fable.
FALLEN_BACK = "fallen_back"
# What `_act_on` returns for a valid `running` result: its branch is integrated and its jobs left to the poller (ticket 19).
RUNNING = "running_jobs"
# The commit that reverts a discarded experiment's change on `main` (ticket 39); its trailer finds it again after a restart.
REVERT_TRAILER = "Wayline-Discarded: %s"
# Where a discarded attempt's change stays (ticket 39), out of the way of the ticket's next attempt.
DISCARDED_BRANCH = "ticket/%d-a%d"
DISCARDED_WORKTREE = "%d-a%d"
REVERT_MESSAGE = "ticket %d: discarded by keep-if-better\n\n" + REVERT_TRAILER
# The steps of the escalation chain (decision 5; ticket 38), as `ticket_failed` names them in `next`, defined with the
# journal's view that reads them back (`replay`). A step is not a rung: a rung is a rung of the rung ladder (decision 16).
RESUME, TIER_UP, REDO, SPLIT, NEEDS_HUMAN = replay.RESUME, replay.TIER_UP, replay.REDO, replay.SPLIT, replay.NEEDS_HUMAN
# The steps that open the ticket again for a fresh attempt the chain sent: one rung up, or again on the top rung (ticket
# 134). Its attempt carries the last failure in its prompt, and pacing never steps it down.
FRESH_STEPS = (TIER_UP, REDO)
# The step of a drawing that failed after its one resume (decision 17; ticket 100): none. Its result keeps its last
# accepted drawing, with no tier up, split, or ask.
NO_STEP = "none"
# Why a `ticket_needs_human` was journaled, when the chain ran out on the ladder's top rung (decision 16).
TOP_RUNG = "top_rung"
# How `status`, the dashboard, and `REPORT.md` say that a ticket ended with nowhere left to climb.
TOP_RUNG_NOTE = "at the ladder's top rung"
# The order is the owner's (2026-09-17): a split before a tier up, since a tier up (to Fable above all) is the dearer step.
# `tier_up` counts rungs of the rung ladder, so a tier up moves one rung (decision 16). `then` is the order
# after the resume while the tier up stays inside the failed attempt's model family; `_step_order` puts the
# split first when the next rung is on Fable, because the Fable week is scarcer than the planner's session.
LADDER = {"resume": 1, "then": [TIER_UP, SPLIT, NEEDS_HUMAN], "tier_up": 1, "raise_after_failures": 2}
# The floor of the step down at `pacing.cheap_at` (decision 16): pacing never runs a launch below
# this rung of the rung ladder, whatever the windows read (`stepped_down`).
FLOOR_RUNG = 2
# The stall's two actions, and the reason a strict stall ends the run with (decision 5).
REPLAN, STOP = "replan", "stop"
STALL_STRICT = "stall_strict"
STALL_WAVES = 2
RESUME_FAILED = (
    "The ticket failed after this session returned its result:\n\n%s\n\n"
    "The ticket file, %s, holds the whole failure output under its `## Result` section (the end of a job's log, "
    "a verifier's findings). Fix what failed in this worktree, which is checked out on the ticket branch, run "
    "`wayline accept`, commit on the ticket branch, and return the structured result."
)
TIER_UP_FAILED = (
    "The attempt before this one failed, and the escalation chain sent the ticket one rung up to this fresh "
    "session. The failure output its resume was given:\n\n%s\n\n"
    "The ticket file, %s, holds the whole failure output under its `## Result` section. Work already on `main` "
    "or on the ticket branch does not make the ticket done: mend what failed, then run `wayline accept`, commit "
    "on the ticket branch, and return the structured result."
)
# What a `redo` on the top rung carries in its prompt (ticket 134): the last failure, and what the verdict it rests on
# found when the last failure was another (a machine acceptance the resume failed after the verdict).
REDO_FAILED = (
    "The attempt before this one failed on the rung ladder's top rung, where no tier up is left, and a verdict named "
    "what to mend at a file and a line, so the escalation chain sent the ticket to this fresh session on the same rung. "
    "The failure output its resume was given:\n\n%s\n\n%s"
    "The ticket file, %s, holds the whole failure output under its `## Result` section. Work already on `main` "
    "or on the ticket branch does not make the ticket done: mend each point where it is located, then run "
    "`wayline accept`, commit on the ticket branch, and return the structured result."
)
REDO_VERDICT = "The %s verdict on %s it rests on found:\n\n%s\n\n"
# How much of a failed job's log the journal and the ticket's failure output carry.
LOG_TAIL_CHARS = 4000
REJECTED = (
    "the %s verdict failed: a fresh %s session that did not write this read it and found\n\n%s"
)


# What the conductor says when a `control` event another process appended arrives, by command.
ARRIVALS = {
    "pause": lambda args, by: "paused by %s" % by,
    "resume": lambda args, by: "resumed by %s" % by,
    "stop": lambda args, by: "asked by %s to stop %s" % (by, "once the running workers return" if args.get("drain") else "at this wave"),
    "autonomy": lambda args, by: "autonomy is now %s" % args.get("autonomy"),
    "model_fallback": lambda args, by: "fallback consent is now %s" % args.get("model_fallback"),
    "ladder_changes": lambda args, by: "ladder consent is now %s" % args.get("ladder_changes"),
    "pacing": lambda args, by: "pacing thresholds: %s" % ", ".join("%s %s" % (key, args[key]) for key in ("stop_at", "cheap_at") if key in args),
}


# The two pacing actions of a run (decision 16), by the attribute and the `pacing` key that hold them, each with the family
# whose rungs launch under it, which names the windows it is read from (`pacing.windows_for`): None for every rung off Fable.
ACTIONS = (("action", None), ("fable_action", pacing.FABLE))


class ConductorError(ValueError):
    """A run the conductor refuses to start, or a step of a wave that cannot be carried out."""


# --- git ------------------------------------------------------------------------------------


def _git_command(cwd, *args, identity=(), ok=(0,)):
    """One git command, captured; `ok=None` hands the caller the exit code instead of raising, unless git never finished."""
    return git_command.run(cwd, *args, identity=identity, ok=ok, fail=lambda done: ConductorError(
        "git %s failed in %s (exit %d): %s" % (args[0], cwd, done.returncode, git_command.said(done))))


def porcelain_entries(text):
    """The `(status, path)` pairs `git status --porcelain -z` reports, a rename's two fields included.

    With `-z` every entry is `XY <path>` up to a NUL, and a rename or a copy is followed by one
    more NUL-terminated field for the other path. Reading the fields in order is the only way to
    tell that second field from the next entry.
    """
    fields = [item for item in text.split("\0") if item != ""]
    entries, index = [], 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        entries.append((status, entry[3:]))
        if ("R" in status or "C" in status) and index < len(fields):
            entries.append((status, fields[index]))
            index += 1
    return entries


def dirty_outside_research(project):
    """The changed paths on the project's checkout that do not lie under `research/`, sorted."""
    text = _git_command(project, "status", "--porcelain", "-z").stdout
    return sorted({path for _, path in porcelain_entries(text)
                   if path != RESEARCH and not path.startswith(RESEARCH + "/")})


def refuse_to_start(project, harness_root=None):
    """Every reason this run must not start, with what to do about it; () when there is none.

    The branch is checked as well as the tree, because the fast-forward of the integration
    protocol is `git merge --ff-only` into whatever the project has checked out: on another
    branch it would quietly move that one instead of `main`.

    The third refusal of decision 5 is a harness checkout whose tag is not the project's pin
    (`evolve.pin_problem`, which names the `wayline upgrade` command that fixes it).
    """
    from wayline import evolve  # the evolve module imports the fixture runner; keep this module's import light

    harness_root = harness_root or HARNESS_ROOT
    branch = _git_command(project, "rev-parse", "--abbrev-ref", "HEAD", ok=None)
    if branch.returncode != 0:
        return ["%s is not a git repository, and the conductor branches worktrees from main: "
                "run wayline init %s" % (project, project)]
    problems = []
    if branch.stdout.strip() != MAIN:
        problems.append("the project is on the branch %r, not %s, and the conductor fast-forwards %s: "
                        "run git -C %s switch %s" % (branch.stdout.strip(), MAIN, MAIN, project, MAIN))
    dirty = dirty_outside_research(project)
    if dirty:
        # What the harness writes outside research/ it commits itself (ticket 127); a change left is the owner's,
        # each path named with the one command that commits them all.
        problems.append("%s has %d change(s) outside research/ (%s); commit them, then run again: %s"
                        % (project, len(dirty), ", ".join(dirty), commit_command(project, dirty)))
    pinned = evolve.pin_problem(project, harness_root)
    if pinned:
        problems.append(pinned)
    problems += containment_problems(project)
    # The rung ladder (decision 16): a policy the schema or the ladder refuses, an old-shape `difficulty` override first.
    try:
        check_policy(policy_for(project, harness_root), name="the policy of %s (policy.json under harness.json)" % project)
    except ValidationError as failure:
        problems.append(str(failure))
    return problems


def containment_problems(project):
    """Why this run's workers and jobs could not run contained (ticket 152); () when they can, or the owner turned it off."""
    from wayline import environment  # only this question needs it
    if not containment.active():
        return []
    problems = [containment.problem(), worker.token_problem()]
    try:
        containment.owner_reads()
    except containment.ContainmentError as failure:
        problems.append(str(failure))
    if environment.setting(project) == environment.CONTAINER:
        problems.append("the project's environment is a container, and Singularity cannot start inside containment: move the "
                        "project with wayline switch --environment shared (or conda, or venv), or set %s=none"
                        % containment.CONTAINMENT_ENV)
    # A worker writes the worktree these would be read from, by the git the conductor runs there.
    hooks = _git_command(project, "config", "--get", "core.hooksPath", ok=None).stdout.strip()
    if hooks and not os.path.isabs(os.path.expanduser(hooks)):
        problems.append("git's core.hooksPath is %r, relative to each worktree, so a worker could write a hook the conductor's git "
                        "runs: git -C %s config core.hooksPath \"$PWD/%s\"" % (hooks, project, hooks))
    if _git_command(project, "config", "--type=bool", "--get", "extensions.worktreeConfig", ok=None).stdout.strip() == "true":
        problems.append("git's extensions.worktreeConfig is on, so git reads a configuration in the worktree's own directory, which a "
                        "worker writes: git -C %s config --unset extensions.worktreeConfig" % project)
    return [problem for problem in problems if problem]


# --- the difficulty tier --------------------------------------------------------------------


@dataclass
class Tier:
    """What a ticket launches at: the rung of the rung ladder its difficulty names, resolved (decision 16).

    `model` is the rung's, an alias or a full version name, and `family` its family (`opus` for
    `claude-opus-4-8`), which keys the context cap and the verifier table. `rung` is the rung's 1-based
    index in `policy.tiers`, what `ticket_launched` and `verdict` carry and `wayline status` labels a launch
    by; None for a tier no rung made (a role's).
    """

    model: str
    effort: str
    max_turns: Optional[int] = None
    max_minutes: Optional[int] = None
    context_chars: Optional[int] = None
    rung: Optional[int] = None
    family: Optional[str] = None

    def __post_init__(self):
        if self.family is None:
            self.family = pacing.family(self.model)

    @property
    def label(self):
        """`r5 opus high`, the label of decision 16; without the index for a tier no rung made."""
        return rung_label(self.rung, self.model, self.effort)


def ladder(policy):
    """`policy.tiers`, the rung ladder: the rungs as listed, cheapest first."""
    rungs = policy.get("tiers")
    if not isinstance(rungs, list) or not rungs:
        raise ConductorError("policy.tiers, the rung ladder, is missing or empty")
    return rungs


def rung_tier(policy, rung, ticket_budget=None):
    """The tier of rung `rung` (its 1-based index in `policy.tiers`), under `budget` and `context_pack`, the ticket's budget winning.

    `context_pack.max_chars` is keyed by family and names only the three a worker runs on, so
    anything else (a `haiku` rung) takes the smallest cap rather than none at all.
    """
    rungs = ladder(policy)
    index = rung if isinstance(rung, int) and not isinstance(rung, bool) else None
    if index is None or not 1 <= index <= len(rungs):
        raise ConductorError("policy.tiers has no rung %r; the rung ladder has %d rung(s), 1 to %d" % (rung, len(rungs), len(rungs)))
    entry = rungs[index - 1]
    if not isinstance(entry, dict) or "model" not in entry or "effort" not in entry:
        raise ConductorError("policy.tiers rung %d is not a model, an effort, and a budget: %r" % (index, entry))
    family = pacing.family(entry["model"])
    if family is None:
        raise ConductorError("policy.tiers rung %d names the model %r, which is no alias (%s) and no full version name of one"
                             % (index, entry["model"], ", ".join(pacing.FAMILIES)))
    budget = dict((policy.get("budget") or {}).get(entry.get("budget")) or {})
    budget.update({key: value for key, value in (ticket_budget or {}).items() if value is not None})
    return Tier(
        model=entry["model"], effort=entry["effort"],
        max_turns=budget.get("max_turns"), max_minutes=budget.get("max_minutes"),
        context_chars=_context_cap(policy, family), rung=index, family=family,
    )


def rung_family(policy, rung):
    """The family of the model rung `rung` names, or None for a rung the ladder does not have."""
    rungs = ladder(policy)
    index = rung if isinstance(rung, int) and not isinstance(rung, bool) else None
    if index is None or not 1 <= index <= len(rungs):
        return None
    entry = rungs[index - 1]
    return pacing.family(entry.get("model")) if isinstance(entry, dict) else None


def stepped_down(policy, rung):
    """The rung a launch runs on while `cheap_at` is in force: one below `rung` (decision 16).

    Two floors hold. A launch never runs below `FLOOR_RUNG`, because a nearly spent window is a
    reason to spend less on a ticket, never a reason to hand a hard ticket to the cheapest model
    there is. And a launch on Fable never steps out of Fable: the step is read by family, never by
    index, so on a project's own Fable rungs (the shipped rung ladder has none since ticket 70) it takes a
    launch from the top Fable rung to the one below it, and the lowest Fable rung stays where it is,
    because leaving Fable is what the hold and the fallback do (decision 15), under the owner's
    consent, and not what pacing does.

    A rung the ladder does not have is returned as it came: the launch fails on it in `rung_tier`,
    where the owner reads why, rather than silently running one rung off.
    """
    below = rung - 1 if isinstance(rung, int) and not isinstance(rung, bool) else None
    if below is None or rung <= FLOOR_RUNG or rung_family(policy, rung) is None:
        return rung
    if rung_family(policy, rung) == pacing.FABLE and rung_family(policy, below) != pacing.FABLE:
        return rung
    return below


def rung_of(policy, difficulty):
    """The rung index `policy.difficulty` maps `difficulty` to; the old shape (a level mapped to a model) names `wayline upgrade`."""
    levels = policy.get("difficulty") or {}
    rung = levels.get(str(difficulty), levels.get(difficulty))
    if isinstance(rung, dict):
        raise ConductorError("policy.difficulty maps level %s to a model and an effort, the shape before the rung ladder; %s"
                             % (difficulty, UPGRADE_HINT))
    if not isinstance(rung, int) or isinstance(rung, bool):
        raise ConductorError("policy.difficulty has no rung for level %r; it has %s"
                             % (difficulty, ", ".join(sorted(map(str, levels))) or "none"))
    return rung


def tier_for(policy, difficulty, ticket_budget=None):
    """The tier of `difficulty`: the rung `policy.difficulty` maps it to, resolved by `rung_tier`."""
    return rung_tier(policy, rung_of(policy, difficulty), ticket_budget)


def _context_cap(policy, family):
    """`policy.context_pack.max_chars` for `family`; a family it does not name takes the smallest cap rather than none."""
    caps = (policy.get("context_pack") or {}).get("max_chars") or {}
    return caps.get(family, min(caps.values()) if caps else None)


def fallback_tier(policy, tier):
    """What a tier on Fable becomes while Fable work falls back (decision 15).

    Opus, at the same effort and the same turns and minutes, under `context_pack.max_chars.opus`: the
    difficulty, the rung, and the budget are the ticket's, and only the model and its context cap change.
    """
    return Tier(model=pacing.OPUS, effort=tier.effort, max_turns=tier.max_turns, max_minutes=tier.max_minutes,
                context_chars=_context_cap(policy, pacing.OPUS), rung=tier.rung, family=pacing.OPUS)


# --- what a wave did ------------------------------------------------------------------------


@dataclass
class WaveResult:
    """One pass of the loop, as the `run` verb and the tests read it.

    `launched` holds the tickets whose worker process started, in pick order: the same tickets the
    journal's `ticket_launched` events name, so a pick the launcher refused is counted as failed
    and nothing else. `failed` holds the tickets that were launched, did not reach `done`, and are not still
    running, whatever the reason: a failure, a block, or a question for a person. The journal
    says which.
    """

    number: int
    launched: list = field(default_factory=list)
    done: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    running: list = field(default_factory=list)
    accepted: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    # The decision tickets the decider answered this wave, and the parked proposals it reconsidered (ticket 31).
    decided: list = field(default_factory=list)
    reconsidered: list = field(default_factory=list)
    ended: bool = False
    reason: Optional[str] = None
    ledger_commit: Optional[str] = None
    # The worker outcomes this wave carried and the findings they filed: a wave that carried one is
    # a settling wave, and whether it filed anything is what the stall counter reads.
    outcomes: int = 0
    findings: int = 0
    # The jobs that exited 0 with outputs that parsed: progress, like a finding, for the stall counter (ticket 19).
    jobs_finished: int = 0
    # The changes keep-if-better kept: progress toward the goal, for the stall counter (ticket 39).
    kept: int = 0
    # The verdicts that passed in this wave: progress, for the stall counter (ticket 129).
    verdicts_passed: int = 0
    # The escalation steps this wave took, as `(ticket, step)`, and whether it journaled a stall (ticket 38).
    escalated: list = field(default_factory=list)
    stalled: bool = False

    @property
    def touched(self):
        """Whether this wave moved anything at all; a wave that did not cannot be repeated usefully.

        A wave that only drained the verdict queue moved something: the tickets it accepted
        released whatever waited on them, so the next wave has work the last one did not.
        """
        return bool(self.launched or self.done or self.failed or self.running
                    or self.accepted or self.rejected or self.decided or self.reconsidered or self.outcomes
                    or self.escalated or self.stalled)


@dataclass
class _Queued:
    """One done ticket's Type-B gate: every verdict it earned, and the attempt that earned it.

    The queue lives on the conductor for the length of the run. A process that dies with a
    verdict still queued loses it and leaves the ticket `done` and unaccepted, which is what
    `wayline status` and `schedule.held_back` then say; replaying the journal to find them again
    is part of the resume ticket 09 builds.
    """

    ticket: int
    attempt: int
    asks: list


class SlotKey(NamedTuple):
    """Which session a verdict slot holds (ticket 129): its kind and its subject, as `slot_session` journals them."""

    kind: str
    subject: str


@dataclass
class _SlotSession:
    """A session in a verdict slot (ticket 129; CONTEXT.md): a Type-B gate's verdict or the decider, beside the wave.

    `session` is a `gates.VerdictSession` or a `decider.DecisionSession`: its `request`, launched in a thread of its own
    that runs the launcher alone (or, for one a restart re-adopted, polled by `pid` and stream as a worker is), and its
    `read(envelope)`, which the wave calls once it returned. `carry(slot, answer, result)` is what the wave makes of the
    answer, or of the failure that ended the session; it returns `(session, step)` when another session follows in the
    same slot (the kill argument's adjudication after its memo). `state` is what the carry needs (the ticket's queued
    verdicts, a decision ticket, a parked proposal, a claim, the kill argument); `tree` the fixed tree a verdict reads;
    `busy` the directories its session writes while it runs, which the ledger commit leaves alone.
    """

    key: SlotKey
    what: str
    session: object
    carry: Callable
    step: Optional[str] = None
    attempt: Optional[int] = None
    fall_back: bool = False
    tree: Optional[Path] = None
    state: object = None
    busy: tuple = ()
    thread: Optional[threading.Thread] = None
    begun: threading.Event = field(default_factory=threading.Event)
    envelope: object = None
    failure: Optional[BaseException] = None
    # Where the session runs, once its process exists or from the journal for one a restart re-adopted.
    pid: Optional[int] = None
    run_dir: Optional[Path] = None
    tail: Optional[worker.StreamTail] = None
    started_at: Optional[str] = None
    terminated_at: Optional[float] = None
    adopted: bool = False
    died_resumed: bool = False
    # What the session answered, read and not carried yet: a carry that raised is tried again at the next wave.
    answer: object = None
    has_answer: bool = False


@dataclass
class _Want:
    """The session an attempt waits to start while the run holds model work.

    `stage` is the gate a resume answers (`invalid_result`, `acceptance_failed`), `worker_died` for
    the resume of a session that died, or `relaunch` for a worker that died before its session
    started; `message` is what a resume says. `answering` is the message the session that died was
    itself answering, when it was a resume, which a fresh session taking its place is given (decision 15).
    """

    stage: str
    message: Optional[str] = None
    answering: Optional[str] = None


class _Stop(NamedTuple):
    """A stop this run is to apply: whether it drains, and the reason its `run_ended` carries."""

    drain: bool
    reason: str


class _Conflict(NamedTuple):
    """A rebase that stopped: the paths git names as unmerged, each one's text with its markers, and git's words."""

    paths: list
    markers: list
    output: str


@dataclass
class _Attempt:
    """One attempt at one ticket, carried through the steps of the outcome."""

    ticket: dict
    body: str
    number: int
    worktree: Path
    role: Optional[worker.Role] = None
    tier: Optional[Tier] = None
    prompt: Optional[worker.Prompt] = None
    request: Optional[worker.LaunchRequest] = None
    envelope: Optional[worker.Envelope] = None
    session_id: Optional[str] = None
    resumed: bool = False
    # The commit `main` was fast-forwarded to, which is what a verdict on the diff reads.
    commit: Optional[str] = None
    no_diff: bool = False  # the integration added no commit of the ticket's own
    # The graph's effective difficulty, which is the ticket's unless the human pinned one.
    difficulty: Optional[int] = None
    # Whether a worker process actually started, which is when `ticket_launched` is journaled.
    started: bool = False
    # What the launch raised, when it did: a thread cannot fail its own wave, so the failure is
    # carried back to the main thread and the ticket is failed there, in pick order, like any other.
    failure: Optional[BaseException] = None
    # The gate the session in flight answers, and whether the result it returned is journaled yet.
    stage: str = LAUNCH_STAGE
    result_journaled: bool = False
    # The session in flight: its thread, the moment its process exists, and where to find it.
    thread: Optional[threading.Thread] = None
    begun: threading.Event = field(default_factory=threading.Event)
    pid: Optional[int] = None
    run_dir: Optional[Path] = None
    stream_path: Optional[Path] = None
    tail: Optional[worker.StreamTail] = None
    session_journaled: bool = False
    # The session the attempt waits to start while the run holds model work: a resume, or a relaunch.
    want: Optional[_Want] = None
    # Whether the wait for a free worker slot was said for the session it wants, which is said once.
    waiting_for_slot: bool = False
    # A session this conductor did not start (a restart re-adopted it): polled by stream and pid.
    adopted: bool = False
    # When a re-adopted session started, which its budget is counted from, and when the conductor
    # sent it SIGTERM for running past that budget.
    started_at: Optional[str] = None
    terminated_at: Optional[float] = None
    # The findings `_close` filed for this attempt.
    findings: int = 0
    # Whether the attempt passed every gate before the integration and waits to integrate, because
    # its rebase conflicted while the run held the integrator's launch.
    integrating: bool = False
    # How many of the session stream's `rate_limit_event`s pacing has already folded in.
    limits_read: int = 0
    # The Fable rung (`r7 fable high`) the attempt's session came from when it runs on Opus because
    # Fable work fell back (decisions 15 and 16), else None.
    fallback_from: Optional[str] = None
    # The rung the attempt would have run on had pacing not stepped it down one (decision 16), for the launch line.
    stepped_from: Optional[str] = None
    # What keep-if-better judged of this attempt (ticket 39), once it has, and whether the change was kept.
    judgment: Optional[goals.Judgment] = None
    kept: bool = False
    # The project's import path (ticket 133), read once per attempt by `Conductor._import_path`: the prompt's contract,
    # the session's `PYTHONPATH`, the integrator's, and every acceptance rerun all name the same entries.
    import_path: Optional[tuple] = None

    @property
    def id(self):
        return self.ticket["id"]

    @property
    def running(self):
        """Whether a session this conductor started for the attempt is still running in its thread."""
        return self.thread is not None and self.thread.is_alive()

    @property
    def has_a_session(self):
        """Whether a session of this attempt is running, or returned and is not carried yet (ticket 59).

        A session that returned holds its worker slot until the wave reads it, because the wave
        that carries it may resume it. An attempt that waits to start a session has none: its own
        was carried, and `thread` outlives the session that set it, so the dead thread of a carried
        session is not one. An attempt whose result was carried and that owes nothing has left `flight`.
        """
        if self.want is not None:
            return False
        return self.running or self.adopted or self.thread is not None

    @property
    def result(self):
        """The validated structured output, or an empty mapping before there is one."""
        return (self.envelope.structured_output or {}) if self.envelope is not None else {}


# --- the conductor --------------------------------------------------------------------------


class Conductor:
    """One `wayline run` over one project: the wave, and what a run carries between waves."""

    def __init__(self, project, harness_root=HARNESS_ROOT, policy=None, out=None):
        self.project = Path(project).resolve()
        self.harness_root = Path(harness_root).resolve()
        self.ledger = Ledger(self.project)
        self.policy = policy_for(self.project, self.harness_root) if policy is None else policy
        self.number = 0
        # What names this run's waves on a passage (`<run>/<number>`): wave numbers start again at every run, and two
        # replacements of one passage are kept side by side only when they land in the same wave (decision 17).
        self._run_key = uuid.uuid4().hex[:8]
        self.out = sys.stdout if out is None else out
        self._who_args = None
        # The Type-B queue of decision 11: what each done ticket earned, drained later in the wave
        # because a verdict is model work like any other and is paced like any other.
        self.verdicts = []
        # The sessions in verdict slots (ticket 129), by `SlotKey`: a ticket's verdict, the decider on a decision ticket, a parked
        # proposal, or an empty frontier, a sampled claim verdict, the kill argument. The wave polls them as it polls workers.
        self.in_slots = {}
        # The pacing action of wave step 8, computed from the latest reading of each window, and the
        # resource answer of step 7, which the job poller replaces with the free-slot rule of
        # `wayline.resources`. `clock` is the time pacing reads, which a test moves across a reset.
        self.action = schedule.NORMAL
        # The action a launch on a Fable rung runs under (decision 16): the same thresholds over the
        # windows a Fable rung reads, Fable's weekly window and the all-models week.
        self.fable_action = schedule.NORMAL
        # Which of the two actions is the blind `cheap_only` of ticket 144, by its attribute, and when it was journaled: a
        # reading observed after that, of a window the action reads, ends it.
        self._blind = {}
        # The epochs of the `ticket_launched` and `ticket_resumed` events the journal holds, which
        # `per_window_worker_budget` counts.
        self._launched = []
        self._said_cap = None
        self.windows = pacing.Windows()
        self.clock = time.time
        # The reading `run --simulate-limit cheap:[fable:]<seconds>` forces, as `(seconds, model)`, and the
        # moment it lapses; the demo forces a step down with it rather than waiting for a nearly spent window.
        self._simulated_step = self._simulated_until = None
        self._simulated_fable = False  # `run --simulate-limit fable:<seconds>`: its hold stands until its own reset
        # The wave `/usage` was last read for before it launched Fable work (decision 15): once a wave at most.
        self._usage_wave = None
        # Whether the last `/usage` read the windows, which only a login the service accepts is told (ticket 128), and the
        # wave the pause on a refused login last read it for: once a wave at most.
        self._usage_ok = None
        self._login_wave = None
        # What was last said of `/usage` giving no reading and of verdicts waiting on the hold, so a week-long hold says each once.
        self._usage_trouble = None
        self._said_waiting = None
        # The tickets last said to be waiting on a rung the subscription does not serve (decision 16), said on change.
        self._said_held_rungs = ()
        # The fallback consent as this wave read it, and the wave it read it for (decision 15).
        self._consent = self._consent_wave = None
        # The launches on Fable the hold dropped in this wave, which the ask of decision 15 names when the consent asks.
        self._dropped = []
        self._proposal_cap = {}
        self.resources_free = schedule.everything_free
        # What the wave's `software` step left (ticket 82): the tools gone without, the install and check jobs under
        # way, and why each ticket that needs a missing tool waits. `tools` is the record it read, `~/.wayline/tools/`.
        self.software = software.Settled()
        self.tools = None
        self._said_software = ()
        # The job runner of decision 6, made when a wave first has a job to poll or launch, and the machine readings the
        # free-slot rule places pending jobs by (`resources.read_readings`), which a test replaces with a recorded one.
        self.jobs_runner = None
        self.readings = None
        # The tool runner the push of the code repository's split goes through (decision 17, seam 6); a test records it.
        self.code_run = run_tool
        self.code_tools = None         # the `tools.json` `gh` is resolved through when the first push creates the remote (ticket 132)
        self.methods_run = run_tool    # the parsers of the rule from code to Methods (ticket 107); tests replay recordings
        self.methods_tools = None      # `tools.json` as the machine records it, unless a test hands one in
        # The embedding model the repeated-claims check at acceptance runs through (ticket 95); tests replay recordings.
        self.repeats_run = run_tool
        self.repeats_tools = None
        # The split the remote last refused, which this run does not push again (it is told to the owner once).
        self._code_rejected = None
        # The notifier the owner hears of a decision ticket through when this run opens one (decision 7), on a thread of
        # its own so a slow channel never holds a wave; a test stands in its own. `notifying` is those threads.
        self.notify = self._notify_in_background
        self.notifying = []
        # What a run carries between waves: the working view folded from the journal, the byte
        # offset read so far, the attempts whose sessions are in flight, and the heartbeat.
        self.view = replay.View()
        self.offset = 0
        self.flight = {}
        self._wake = threading.Event()
        self.heartbeat = None
        self.started_at = self.last_wave_at = self.harness_tag = None
        # Resume is start: the first wave takes over what the replayed journal says is owed.
        self.taken_over = False
        worker.take_answered_refusals()  # a refusal a session of another run carried is not this run's
        # The cancels and reruns that changed nothing, said once each rather than every wave.
        self.declined = set()
        # The planner's cut at the `split` step and at a stall (ticket 38): `planner(cut, fall_back)` returns what was
        # written, and a test stands in its own. `plan_pre_check` is the registry's free pre-check before a cut.
        # `reporter()` renders `REPORT.md` when a strict stall ends the run. `_replanned` is the stall whose replan
        # this run has taken, so a cut that failed is not launched again at every wave.
        self.planner = self._cut
        self.plan_pre_check = True
        # The fetcher the check of a ticket's references runs the scout on (ticket 98): None for the project's cache.
        self.scout_fetcher = None
        # The sentence classifier the linter at acceptance asks about a result's untagged sentences (ticket 88):
        # `classifier(texts) -> classes`, a haiku batch through the launcher; a test stands in its own.
        self.classifier = self._classify
        # The verifier the numbers check sends each sentence it cannot match to (ticket 90): `(attempt, check) -> Judged`.
        self.numbers_verifier = self._verify_numbers
        # The level-2 read a `dossier` ticket runs as its promotion, `(project, slug) -> report` (ticket 98): None for
        # `absorb.absorb_level_2`; and the inventory it builds first when the paper has none, None for `dossier.build_inventory`.
        self.absorb_dossier = None
        self.dossier_inventory = None
        self.reporter = self._render_report
        self._integrated_now = False  # a ticket was integrated in this wave, so the general report renders at its end
        # The end the stopping rule or a budget reached while drawings are still owed (ticket 100): the run goes on,
        # launching only drawings, and ends with this reason once none is. The clean room's interpreter for a drawing's
        # acceptance: the tools venv's by default; a test hands in its own.
        self._resting = self._said_resting = None
        # The run-end gates (ticket 103): what was said of them once, and whether a gate waits on Fable's held window.
        self._said_gates, self._gates_held = None, False
        # The run-end gates nobody could take in this run (a claim's subject, the kill argument's): each is said once and passed
        # over, as when the gates were taken in the wave, and a later run tries it again.
        self._passed_over = set()
        self.drawing_python = drawings.TOOLS_PYTHON
        self._closed_without_step = False  # a drawing closed failed in this wave: progress, as a closed ticket is
        self._said_order = None  # what was said of the paper order's rest point, once each (ticket 115)
        self._said_no_plotting = False  # the rest point that drew nothing for want of the tools venv's matplotlib was said
        self._replanned = None
        self._objectives_trouble = None
        self._harness_trouble = None
        self._objective_replans = set()
        self._answer_stamps = {}
        self._answers_tried = set()  # the objectives the answering verifier was launched on in this run (ticket 91)
        self._reopen_replans = set()  # the owner's reopens of answered or dropped objectives a cut was launched for (ticket 91)
        # The spec amendment for an objective an approved batch added or reframed (ticket 92): `amender(objective, fall_back)`
        # returns `specify.amend`'s report, and a test stands in its own; one that stopped is not tried again in this run.
        self.amender = self._amend
        self._amendments_tried = set()
        # The evolve loop (ticket 45, decision 12). A policy nobody handed in is read again every wave, so a local change
        # to `harness.json` is used from the next one. `evolver(fall_back)` is the evolver's session over the pending
        # feedback, `prover` runs a change's fixture on the old and the new subject, and `global_checks` runs the harness
        # tests and the fixture suite on a global change's branch; a test stands in its own for each.
        self._policy_given = policy is not None
        self._policy_stamp = self._policy_files()
        self._policy_trouble = None
        self.evolver = self._run_evolver
        self.prover = None
        self.global_checks = None
        self._changes = {}

    @property
    def policy(self):
        return self._policy

    @policy.setter
    def policy(self, value):
        """A policy assigned from outside is the caller's, and `_reread_policy` leaves it standing."""
        self._policy, self._policy_given = value, True

    def say(self, message):
        print(message, file=self.out, flush=True)

    # --- the loop ---

    def wave(self):
        """One pass of the loop (decision 5), called directly by tests.

        A wave does not wait for its workers. It carries the outcomes of the sessions that
        finished since the last wave, launches what the frontier allows, and returns; the sessions
        it started run on in their threads and are carried by a later wave.

        The sessions it does wait for (the planner's, the integrator's, a promotion through absorb) each beat
        the heartbeat as they start and end, so the tick, which ends a conductor that stopped beating, sees a
        long wave move (`worker.beating`).
        """
        with worker.beating(self._moves):
            return self._take_wave()

    def _take_wave(self):
        self.number += 1
        self.last_wave_at = now_ts()
        result = WaveResult(self.number)
        self._dropped = []
        self._proposal_cap = {}  # the per-radius count admitted this wave (ticket 37), shared across every result it carries
        self._beat()
        self._reread_policy()
        arrived = self._tail()
        self._fold_answered_refusals()
        self._pace()  # what `run` start and the journal read, before anything below can start a session
        first = not self.taken_over
        if first:
            self._take_over(result)
        self._apply_controls(arrived, first)
        self._unpause_at_reset()
        # Jobs need no model, so they are polled, retried, closed, and launched whatever the pacing says (wave steps 2 and 8).
        self._poll_jobs(result)
        self._poll(result)
        self._poll_slots(result)
        self._place_jobs(result)
        self._software(result)
        self._objective_changes()
        self._concerns()
        self._verifications()
        self._references()
        self._pace()
        if self.view.paper_order is not None and not result.ended:
            # A paper order rests the run (ticket 115): running tickets finish, only the drawings of the changed results
            # launch, and the paper is composed; then the run resumes, or ends as it had before the order.
            self._order_wave(result, self.view.paper_order)
        elif self._resting_on_rule_end(result):
            # An end holds and drawings are owed, or the run-end gates' scope-downs at an end of the rule: they alone run
            # before the run ends (tickets 100 and 103), with the verdicts a scope-down earned.
            if not self._holds_launches():
                self._escalate(result, only=self._rest_ids())
                picks = self._picks(self._rest_graph())
                if picks:
                    self._start(picks, result)
                self._drain_verdicts(result)
        elif not result.ended and not self._holds_launches() and not self._stops_at_stall(result):
            self._escalate(result)
            self._replan(result)
            self._decide(result)
            self._read_cited()
            self._replan_objectives(result)
            self._amend_objectives()
            self._answer_objectives(result)
            self._evolve(result)
            self._fold_answered_refusals()  # the decider, the planner, and the evolver answer in this wave
            picks = self._picks(self._graph())
            if picks:
                self._start(picks, result)
            self._drain_verdicts(result)
            self._reconsider_parked(result)
        self._ask_owner()
        self._journal_wave(result)
        self._check_stall(result)
        self._end(result)
        reported = False
        if self._integrated_now or result.findings:
            self._propose_outline_merges()
            reported = self._render_general_report()  # it renders the account and the outline in the same pass
        self._render_references()
        self._render_account()
        if not reported:
            self._render_outline()
        if result.ended:
            self._end_notice(result)
        result.ledger_commit = self._commit_ledger(self._render_reproduce())
        self._push_code()
        self._tail()
        self._moves()
        return result

    def _render_general_report(self):
        """`research/REPORT.md`, the general report, rendered by code after every wave that integrated a ticket (ticket 90).

        Offline: it launches no session, the classifier included. One that fails is said, and the tick renders it again
        when the journal moved; nothing in the run waits on it. Returns whether it rendered, the outline with it.
        """
        self._integrated_now = False
        from wayline import provenance  # the provenance module pulls in the gates and the report
        try:
            provenance.render_report(self.project, harness_root=self.harness_root, policy=self.policy, offline=True)
        except (ValueError, OSError) as failure:
            self.say("  REPORT.md was not rendered: %s; the tick renders it again" % failure)
            return False
        return True

    def _render_account(self):
        """`research/ACCOUNT.md` rendered by code at the end of every wave, so the wave's ledger commit carries it (ticket 89).

        A render that would leave the file as it is writes and journals nothing. One that fails is said, and the next wave
        renders it again: the account is a view of the journal, and nothing in the run waits on it.
        """
        from wayline import account  # the account reads every part of the ledger
        try:
            account.render_account(self.project)
        except (ValueError, OSError) as failure:
            self.say("  ACCOUNT.md was not rendered: %s; the next wave renders it again" % failure)

    def _render_references(self):
        """`research/sections/references.md` and `research/references.json` rendered by code at the end of every wave (ticket
        105), since a dossier's state moves with no section changing: a retry that found the work, or a flag that gave up.

        A render that would leave both as they are writes nothing; one that fails is said, and the next wave renders again.
        """
        try:
            references.render_references(self.ledger)
        except (ValueError, OSError) as failure:
            self.say("  References was not rendered: %s; the next wave renders it again" % failure)

    def _render_outline(self):
        """`research/OUTLINE.md` rendered by code at the end of every wave, taking the owner's edit of it in first (ticket 104).

        A render that would leave the file as it is writes nothing; one that fails is said, and the next wave renders it again.
        """
        from wayline import outline  # the outline reads every part of the ledger
        try:
            outline.render_outline(self.project)
        except (ValueError, OSError) as failure:
            self.say("  OUTLINE.md was not rendered: %s; the next wave renders it again" % failure)

    def _propose_outline_merges(self):
        """The outline's merge proposals after a wave that integrated (ticket 104): the embedding model, no tokens, over the
        headings of the results under each objective, when they changed. One that cannot run is said; nothing waits on it."""
        from wayline import outline, repeats  # the outline reads every part of the ledger
        try:
            batch = outline.propose_merges(self.project, run=self.repeats_run, tools=self.repeats_tools)
        except (repeats.RepeatsError, ValueError, OSError) as failure:
            self.say("  the outline proposed no merge: %s" % failure)
            return
        if batch is not None:
            self.say("  the outline proposes %d merge(s) of results whose headings sit close: %s" % (len(batch["items"]), batch["id"]))

    def _end_notice(self, result):
        """The one notice of this run's end, sent after `run_ended` and the gates (decision 17; ticket 89).

        It opens with the account's first paragraph, then "N decided for you, M waiting on you" and the path. Sent after
        `run_ended`, its `notified` claim follows the end, so the tick never sends it again; the tick sends it only when
        this conductor died between the two.
        """
        from wayline import account
        try:
            text = account.end_notice(self.project)
        except (ValueError, OSError) as failure:
            text = "%s: the run ended (%s); research/ACCOUNT.md could not be read: %s" % (self.project.name, result.reason, failure)
        self.notify(tick.GOAL_REACHED if result.reason == stopping.GOAL_REACHED else RUN_ENDED, text, self.project, None)

    def _push_code(self):
        """Push `code/`'s split once a wave changed it (decision 17): code, never a worker, keeps the code repository's remote.

        What was pushed last is the latest `code_pushed` the view folded, so a restart pushes nothing a run before it
        already pushed, and the split walks only what `main` gained since. A push the network or a credential failed
        is said and tried again by the next wave, and so is a remote the setup's answer left pending that `gh` could not
        create: the first push that has something to publish creates it (ticket 132). A push the remote refused (its branch holds commits the split does
        not descend from) is never forced: the owner is told once, and that split is not pushed again, since pushing
        it again cannot mend it; a later change to `code/` makes a new split, which is tried.
        """
        try:
            pushed = code_repository.push_if_changed(self.project, self.view.code_pushed, run=self.code_run,
                                                     skip=self._code_rejected, tools=self.code_tools)
        except code_repository.CodePushRejected as rejected:
            self._code_rejected = rejected.commit
            self.say("  the code repository refused the push: %s" % rejected)
            self.notify(CODE_PUSH_REJECTED, "%s: %s. Bring that branch into code/'s history, or answer the setup "
                        "question again with another remote." % (self.project.name, rejected), self.project)
            return None
        except code_repository.PublicStepFailed as failure:
            self.say("  the code repository: %s" % failure)  # what was pushed stands; the public step stays owed (ticket 132)
            return None
        except code_repository.CodeRepositoryError as failure:
            self.say("  the code repository was not pushed: %s; the next wave tries again" % failure)
            return None
        if pushed:
            self.say("  pushed code/ to the code repository as %s" % pushed[:12])
        return pushed

    def run(self, max_waves=None, resume=False, wait=None):
        """Take the heartbeat, journal `run_started`, and take waves until the run ends.

        Returns every wave's result. Between two waves the run waits up to `policy.poll_seconds`,
        waking early when a session it started has returned or another process appended to the
        journal; the wait lives here and not in the wave, so that no test sleeps (Testing
        Decisions, seam 4). `wait(seconds)` replaces it, which is how a test settles its workers
        between waves instead.

        `run_started` is journaled here rather than in the verb, because the dashboard calls this
        function in process. The heartbeat lock is taken first, so a second conductor on the same
        project is refused before it has journaled anything.

        An exception no wave handled ends the run here (ticket 146): it is journaled as `run_ended` with
        `reason: crashed` and the traceback once the heartbeat is let go, and raised on to the caller; an
        interrupt (Ctrl-C) is a kill, which journals nothing. A run `max_waves` stopped journals
        `run_returned`, which is no end: it says the run did not die.
        """
        harness = read_harness(self.project)
        try:
            self.heartbeat = self.ledger.heartbeat().acquire()
        except ConductorBusy as busy:
            raise ConductorError("%s; wayline stop --project %s stops it" % (busy, self.project)) from None
        started, crash = False, None
        try:
            with self.ledger.lock():
                # Read again under the ledger's lock now that the heartbeat is held: `wayline switch
                # --autonomy` lowers only while no conductor holds it, and a lowering written between
                # the read above and the heartbeat must not be undone by the autonomy this run announces.
                harness = read_harness(self.project)
                self.harness_tag, self.started_at = harness.get("harness_tag"), now_ts()
                self._beat()
                self.ledger.append_event(RUN_STARTED, {
                    "resume": bool(resume), "harness_tag": harness.get("harness_tag"),
                    "autonomy": harness.get("autonomy"), "radius": harness.get("radius"), "pid": os.getpid(),
                })
                started = True
            self._read_usage()
            self._usage_wave = self.number + 1  # the reading `run` start just took stands for its first wave
            waves = []
            wait = self._idle if wait is None else wait
            while True:
                waves.append(self.wave())
                if waves[-1].ended:
                    return waves
                if max_waves is not None and len(waves) >= max_waves:
                    self.ledger.append_event(RUN_RETURNED, {"waves": len(waves)})
                    return waves
                wait(self._wait_seconds())
        except Exception as failure:
            crash = failure if started else None
            raise
        finally:
            self.heartbeat.release()
            self.heartbeat = None
            if crash is not None:
                self._record_crash(crash)
            for thread in list(self.notifying):  # what this run claimed to the owner is sent before it returns
                thread.join()

    def _record_crash(self, failure):
        """Journal the exception that ended the run (ticket 146); the traceback goes to stderr when the journal takes nothing."""
        text = "".join(traceback.format_exception(type(failure), failure, failure.__traceback__))
        try:
            kept = text if len(text) <= TRACEBACK_CHARS else "[...]" + text[-TRACEBACK_CHARS:]
            kept = kept.encode("utf-8", "backslashreplace").decode("utf-8")  # a path in it may be no text the journal can hold
            self.ledger.append_event(RUN_ENDED, {"reason": "crashed", "traceback": kept})
        except Exception as unwritten:  # nothing here may hide the exception that ended the run
            print("wayline run: the crash could not be journaled (%s: %s):\n%s" % (type(unwritten).__name__, unwritten, text),
                  file=sys.stderr, flush=True)

    def settle(self, timeout=None):
        """Wait until every session this conductor started has returned, verdicts included; the next wave carries them."""
        for attempt in list(self.flight.values()):
            if attempt.thread is not None:
                attempt.thread.join(timeout)
        for slot in list(self.in_slots.values()):  # the verdict and decider sessions (ticket 129)
            if slot.thread is not None:
                slot.thread.join(timeout)
        for thread in list(self.notifying):
            thread.join(timeout)

    def _idle(self, seconds):
        """Wait up to `seconds` for something the next wave can act on, looking every `POLL_S`."""
        deadline = time.monotonic() + seconds
        while not self._ready():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self._wake.wait(min(remaining, POLL_S))
            self._wake.clear()

    def _ready(self):
        """Whether a session returned, or the journal grew past what this conductor has read."""
        # An attempt that waits for the run to allow model work again is woken by the journal
        # (`wayline resume`), not by its own finished thread, or the run would take waves back to back.
        if any(attempt.want is None and attempt.thread is not None and not attempt.running
               for attempt in self.flight.values()):
            return True
        if any(attempt.adopted and attempt.tail.read().result is not None for attempt in self.flight.values()):
            return True
        if any((slot.thread is not None and not slot.thread.is_alive())
               or (slot.adopted and slot.tail is not None and slot.tail.read().result is not None) for slot in self.in_slots.values()):
            return True  # a verdict or the decider returned (ticket 129)
        try:
            return self.ledger.journal_path.stat().st_size > self.offset
        except OSError:
            return False

    def _poll_seconds(self):
        seconds = self.policy.get("poll_seconds", 60)
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0:
            raise ConductorError("policy.poll_seconds is %r; it is a number of seconds, 0 or more" % (seconds,))
        return seconds

    def _beat(self):
        """Rewrite the heartbeat `research/conductor.json` (decision 5), when this conductor holds it."""
        if self.heartbeat is not None:
            self.heartbeat.write(pid=os.getpid(), started_at=self.started_at,
                                 last_wave_at=self.last_wave_at, harness_tag=self.harness_tag)

    def _moves(self):
        """Beat as of now: the wave got this far, so what it does next has the whole of the tick's patience (ticket 145).

        `_beat` alone writes the heartbeat with the time last taken; this takes the time first, so it is what says the
        wave moved."""
        self.last_wave_at = now_ts()
        self._beat()

    def _tail(self):
        """Fold what the journal gained since the last read into the working view (wave step 1)."""
        events, self.offset = self.ledger.read_events(self.offset)
        replay.replay(events, self.view)
        self._heard_pacing(events)
        self._launched.extend(pacing.launch_times(events))
        return events

    def _journal_wave(self, result):
        """The `wave` event of a settling wave, which is what lets a restart rebuild the stall counter."""
        closed, self._closed_without_step = self._closed_without_step, False
        if result.outcomes:
            # A drawing that failed with no step closed its ticket, which is progress as much as one done (ticket 100), and
            # a verdict that passed is progress too (ticket 129).
            progressed = bool(self._progressed(result) or closed)
            payload = {"number": self.number, "outcomes": result.outcomes, "progressed": progressed}
            if not progressed and self._work_moves():
                payload["waiting"] = True  # the stall counter skips the wave: a verdict or a job is under way (ticket 129)
            self.ledger.append_event(WAVE, payload)

    @staticmethod
    def _progressed(result):
        """Whether the wave closed a ticket, filed a finding, finished a job, kept a change, or passed a verdict."""
        return bool(result.done or result.findings or result.jobs_finished or result.kept or result.verdicts_passed)

    def _work_moves(self):
        """Whether a session runs in a verdict slot now, or a job runs within its wallclock bound (ticket 129).

        A wave that carried a failure while either holds is not a settling wave without progress: on ticket 122's live
        run, waves spent on verdicts started stall replans while the verdicts and the GPU jobs were the work. A verdict
        only queued (held on Fable's window, or waiting for a slot) is not work moving, and neither is a job past its
        `wallclock_minutes`, so a hold that lasts days or a job that hangs never switches the stall rule off.
        """
        if any(self._slot_runs(slot) for slot in self.in_slots.values()):
            return True
        now = self.clock()
        for job, known in self.view.jobs.items():
            if (known or {}).get("status") != "running":
                continue
            started = pacing.epoch(self.view.job_starts.get(job))
            try:
                bound = int((self.ledger.read_json("jobs/%s.json" % job) or {}).get("wallclock_minutes")
                            or resources.DEFAULT_WALLCLOCK_MINUTES)
            except (OSError, ValueError, TypeError):
                bound = resources.DEFAULT_WALLCLOCK_MINUTES
            if started is not None and now - started <= bound * 60:
                return True
        return False

    def _end(self, result):
        """`run_ended`: once a stop has been applied, or once the frontier is empty, nothing runs, and no verdict is queued.

        A stop without `drain` ends the run at this wave and leaves the workers still running to
        finish on their own, for the next run to re-adopt. A drain waits for them, and leaves a
        session that has not started yet to the next run, whose take-over finds it in the journal.
        """
        if result.ended:
            return  # the stopping rule or a budget ended the run earlier in this wave, which journaled `run_ended`
        requested = self._stop_requested()
        if requested is not None:
            if requested.drain:
                for identifier, attempt in list(self.flight.items()):
                    if attempt.want is not None and not attempt.running:
                        self.flight.pop(identifier)
                if self.flight or self.in_slots:
                    return
            else:
                left = sorted(identifier for identifier, attempt in self.flight.items() if attempt.running or attempt.adopted)
                if left:
                    self.say("  ticket(s) %s still have a worker running; it finishes on its own and the next run re-adopts it"
                             % ", ".join(str(identifier) for identifier in left))
            self.ledger.append_event(RUN_ENDED, {"reason": requested.reason})
            result.ended, result.reason = True, requested.reason
            return
        if self.view.paper_order is not None:
            return  # a paper order rests the run until its paper is composed (ticket 115)
        if self._resting is not None:
            return  # the run rests on an end that holds (the rule, a budget, a strict stall): that end, not this one, ends it
        if self._pass_owes_its_kill() and not any(key.kind in RUN_END_SLOTS for key in self.in_slots):
            # A pass of the run-end gates runs to its kill argument whatever its scope-downs are doing (ticket 129), as when
            # the gates were taken in one wave.
            self._gates_before_the_end(stopping.FRONTIER_EMPTY)
        if self.flight or self.verdicts or any(key.kind not in RUN_END_SLOTS for key in self.in_slots):
            # Queued verdicts wait on pacing or on the hold on Fable's weekly window, and are taken once it allows; the
            # verdict and decider sessions in slots are carried by a later wave (ticket 129). The run-end gates' own
            # sessions are the end's (`_gates_before_the_end`).
            return
        if self._owed_steps() or self._owed_replan() is not None or self._owed_objective_replans():
            return  # a failed ticket still waits on its step, a stall or an empty frontier on its replan: all wait, like any model work
        if self.software.in_flight:
            return  # an install or a licensed check runs as a job, and the tickets waiting on it launch once it is recorded
        graph = self._graph()
        running = [entry for entry in graph["tickets"] if entry["status"] == "running"]
        autonomy, decider = self._autonomy(), decisions.decider_ready(self.harness_root, self.project)
        # A decision ticket the owner answers stays on the frontier for them and no session takes it, so it keeps no run
        # going: the owner's answer is what the tick relaunches the conductor for (decision 7). A ticket that waits for a
        # tool nobody is installing keeps none going either: it waits on its software decision (ticket 82).
        if not [entry for entry in tickets.frontier(graph)
                if not schedule.awaits_owner(entry, autonomy, decider) and not self._needs_tools(entry)] and not running:
            rested = not self._decider_takes_the_frontier(autonomy, decider)
            if rested:
                if self._draws_before_the_end(self._rest_point(autonomy, decider)):
                    return  # the changed results are drawn before the run ends or pauses (ticket 100)
                if self._gates_before_the_end(stopping.FRONTIER_EMPTY):
                    return  # then the run-end gates, whose scope-downs continue the run (ticket 103)
            takes, notice = self._empty_frontier(autonomy, decider)
            if takes:
                return  # the decider takes this empty frontier's tickets at the next wave
            if rested and self._judges_the_order(stopping.FRONTIER_EMPTY) is not None:
                return  # under `autonomous` the decider's paper order, after the drawings and the gates (ticket 120)
            for line in schedule.held_back(graph, autonomy, decider):
                self.say(line)
            self.ledger.append_event(RUN_ENDED, {"reason": stopping.FRONTIER_EMPTY})
            result.ended, result.reason = True, stopping.FRONTIER_EMPTY  # `notice` was said; the end notice follows the wave

    def _graph(self):
        """`graph.json`, regenerated, with what the next attempt launches at: its difficulty and its rung.

        `difficulty` is `_effective_difficulty`, the level a pin or a kind raise moved; `rung` is
        `_effective_rung`, the rung of the rung ladder that level names, lifted by every tier up the
        escalation chain took (decision 16). Both are added to the entries this returns, not to the
        `graph.json` that `refresh_graph` has already written: the file holds each ticket's own
        difficulty, and what a run moved lives in the journal.
        """
        events, _ = self.ledger.read_events()
        graph, _ = tickets.refresh_graph(self.project, ledger=self.ledger, events=events)
        found = {fields["id"]: fields for fields in tickets.read_tickets(self.project)}
        for entry in graph["tickets"]:
            if entry["id"] in found:
                entry["difficulty"] = self._effective_difficulty(found[entry["id"]])
                try:
                    entry["rung"] = self._effective_rung(found[entry["id"]])
                except ConductorError:
                    pass  # a policy with no rung for the level: the launch fails on it, and says so there
        return graph

    # --- what this wave launches (decision 5, wave steps 7 to 9) ---

    def _software(self, result):
        """Wave step 2's software part (decision 17; ticket 82): marks and answers kept in step, installs as jobs, asks opened.

        The dry runs that size an ask, the installs, and the licensed check are jobs, so they run
        whatever the pacing says, and the conductor never waits on the network: `software.settle`
        launches them through the job runner, and the job poll of the next waves concludes them like
        any job. A refused launch or a tools error is said, and fails no wave.
        """
        from wayline.tools import Tools

        self.tools = Tools()
        try:
            self.software = software.settle(self.project, self._runner, tools=self.tools, notify=self.notify, say=self.say,
                                            harness_root=self.harness_root)
        except (ValueError, OSError, RuntimeError) as failure:  # a refused job launch (`resources.JobError`) or a tools error fails no wave
            self.say("  the software step could not run: %s" % failure)
            self.software = software.Settled()
        self._tail()

    def _objective_changes(self):
        """Wave step 2's objective-changes part (decision 17; ticket 91): answers and marks applied, upheld proposals gathered.

        Code alone: `objective_changes.settle` turns the answer to an "Objective changes" ticket into marks on its batch,
        makes each approved change with all that follows (tickets parked, claims set aside, Discussion passages), opens or
        joins the one open ticket for the upheld proposals, and keeps what it pauses exactly what its open items pause. It
        runs before the concerns' part, so a dropped objective's concerns placed in the same answer are not asked about on
        their own. An unreadable record is said, and fails no wave.
        """
        try:
            objective_changes.settle(self.project, notify=self.notify, say=self.say)
        except (objective_changes.ProposalError, objectives.ObjectivesUnreadable, tickets.TicketError, ValueError, OSError) as failure:
            self.say("  the objective changes could not be settled: %s" % failure)
        self._tail()

    def _answer_objectives(self, result):
        """The answering verifier (decision 17; ticket 91): one fresh `opus high` session per objective owed an answer as it stands.

        Owed when an empty frontier's ticket was answered "answer it as it stands", or an `answer` proposal was approved
        with no verifier's text. Model work, so it waits while pacing or the hold allows none; one that could not answer is
        said and the owner told, and is not tried again in this run.
        """
        try:
            owed = [entry for entry in objective_changes.owed_answers(self.project) if entry[0] not in self._answers_tried]
        except (objectives.ObjectivesUnreadable, tickets.TicketError, ValueError, OSError) as failure:
            self.say("  the objectives owed an answer could not be read: %s" % failure)
            return
        for identifier, by, why, proposal_id in owed:
            if self._holds_sessions():
                return
            self._answers_tried.add(identifier)
            try:
                report = objective_changes.answer_as_it_stands(self.project, identifier, by, why, proposal_id,
                                                               harness_root=self.harness_root, policy=self.policy)
            except gates.UsageLimited as refused:
                self._answers_tried.discard(identifier)
                self._pause(refused.limit, "the answering verifier on %s" % identifier)
                return
            except (objective_changes.ProposalError, worker.LaunchError, worker.RoleError, ValueError, OSError) as failure:
                words = "%s could not be answered as it stands: %s" % (identifier, failure)
                self.say("  " + words)
                self.notify(decisions.DECISION, "%s: %s; answer it with wayline objective answer %s \"<answer>\"" % (
                    self.project.name, words, identifier), self.project, None)
                continue
            self._tail()
            self.say("  %s answered as it stands by a fresh verifier; the answer is in the Discussion as %s" % (identifier, report["passage"]))

    def _concerns(self):
        """Wave step 2's concerns part (decision 17; ticket 96): marks taken, objectives followed, a decision per concern to sort.

        Code alone: `concerns.settle` answers a concern whose objectives are answered, follows a reframe, sends one
        whose objective dropped back to be sorted, and past setup opens one decision ticket of class `concern` for each
        concern that waits, placing it once the owner or the decider answers. An unreadable record is said, and fails
        no wave.
        """
        try:
            concerns.settle(self.project, notify=self.notify, say=self.say)
        except (concerns.ConcernError, concerns.ConcernsUnreadable, tickets.TicketError, ValueError, OSError) as failure:
            self.say("  the concerns could not be settled: %s" % failure)
        self._tail()

    def _verifications(self):
        """Wave step 2's verification part (decision 17; ticket 97): results followed, the objective answered, a decision per gap.

        Code alone: `verification.settle` takes in the inherited results and their standing, answers "Do the inherited
        results hold?" once each has a verdict or is unverifiable, and past setup opens one decision ticket of class
        `material` per gap, takes each answer, and makes a result unverifiable when its verification ended `needs_human`
        under `autonomous`, releasing what it blocked. An unreadable record is said, and fails no wave.
        """
        try:
            verification.settle(self.project, notify=self.notify, say=self.say)
        except (verification.VerificationError, verification.VerificationUnreadable, tickets.TicketError, ValueError,
                OSError) as failure:
            self.say("  the verifications could not be settled: %s" % failure)
        self._tail()

    def _references(self):
        """Wave step 2's references part (decision 17; ticket 105): each important unresolved reference whose failure became
        final, raised once, never while it is still retrying.

        Code alone: `references.raise_final` journals `reference_raised` past setup, under `interactive` with a notice
        linking to it; under `autonomous` setup asked and the account lists it. A failure to read is said, and fails no wave.
        """
        try:
            references.raise_final(self.project, notify=self.notify, say=self.say)  # real time, as the account reads it
        except (ValueError, OSError) as failure:
            self.say("  the unresolved references could not be read: %s" % failure)
        self._tail()

    def _read_cited(self):
        """The read route (decision 17; ticket 97): the inherited claims that cite a reference the project holds, read by the
        consultant one reference at a time, past setup and while the objective is open. A failure is said, and fails no wave."""
        try:
            if not verification.reading(self.project):
                return
            report = verification.read(self.project)
        except (verification.VerificationError, verification.VerificationUnreadable, ValueError, OSError) as failure:
            self.say("  the cited inherited claims could not be read: %s" % failure)
            return
        if report["asked"]:
            self.say("  read %d cited inherited claim(s) against %s: %d settled" % (
                sum(1 for _ in report["asked"]), ", ".join(report["asked"]), len(report["settled"])))
        self._tail()

    def _needs_tools(self, entry):
        """The tools this ticket needs that are neither recorded nor gone without: it is not launchable while any is (ticket 82)."""
        if not entry.get("software"):
            return []
        if self.tools is None:
            from wayline.tools import Tools
            self.tools = Tools()
        return self.software.missing(entry, self.tools)

    def _launch_room(self):
        """How many more launches `policy.per_window_worker_budget` allows now: the `ticket_launched` and `ticket_resumed`
        events of any five hours, counted from the journal, so a restart counts the same (ticket 144). Infinitely many
        when no cap is set. At the cap a launch waits until the oldest leaves the five hours, and the wave says so once.

        The journal is read first, on the wave's thread, so what this wave started already counts: a session's thread
        journals its launch before the wave goes on, and folds nothing itself."""
        cap = pacing.launch_cap(self.policy)
        if cap is None:
            return math.inf
        self._tail()
        now = self.clock()
        used, until = pacing.launch_wait(self._launched, cap, now)
        if until is None:
            self._said_cap = None
            return cap - used
        if self._said_cap != until:
            self.say("  launch cap: %d launches in the last five hours, at per_window_worker_budget %d; the next waits until %s"
                     % (used, cap, pacing.iso(until)))
            self._said_cap = until
        return 0

    def _picks(self, graph):
        """The tickets to launch now: the launchable subset of the frontier, in pick order.

        `max_parallel_workers` counts workers, so a wave fills only the slots that the attempts in
        flight leave free: a session still running, one that returned and is not carried yet, and
        one an attempt waits to start all hold theirs (`_takes_a_slot`, ticket 59). A ticket left
        `running` by jobs that outlived their worker holds its touch set against the frontier but
        occupies no worker slot, because that ticket has no worker.

        While the hold on Fable's weekly window stands, a ticket whose tier is Fable is dropped
        before the pick, so its slot goes to whatever else is launchable, unless the fallback consent
        is `auto`, when nothing is dropped and the Fable tickets launch on Opus (`_begin`). When the pick would launch
        Fable work and no hold stands, `/usage` is read first and the pick is made again under what
        it says: without the Fable tickets when it began the hold, and under the action it paced to.
        """
        running = [entry for entry in graph["tickets"] if entry["status"] == "running"]
        busy = self._busy()
        classes = self._objective_classes()
        autonomy = self._autonomy()
        decider = decisions.decider_ready(self.harness_root, self.project)

        def held(entry):
            if self.view.hold is not None and not self._falls_back() and self._on_fable(entry):
                return True
            return self._rung_held(entry) is not None

        def free(entry):
            return self.resources_free(entry) and not self._needs_tools(entry)

        def pick():
            return schedule.pick(
                graph, running=running, slots=max(0, min(self._slots() - busy, self._launch_room())), action=self.action,
                root=self.project, free=free, classes=classes,
                held=held, autonomy=autonomy, decider=decider,
            )

        picks = pick()
        if any(self._on_fable(entry) for entry in picks) and self._read_usage_before_fable():
            picks = pick()  # the reading may have begun the hold or moved the action: pick again under what it says
        waiting = []
        for entry in tickets.frontier(graph):
            if schedule.holds_model_work(self.action) or schedule.awaits_owner(entry, autonomy, decider):
                continue
            if self.view.hold is not None and not self._falls_back() and self._on_fable(entry):
                self._held_back("ticket %d" % entry["id"])
            holding = self._rung_held(entry)
            if holding is not None:
                waiting.append("  ticket %d waits: its rung's model is not served, and decision ticket %d holds that rung"
                               % (entry["id"], holding))
        if tuple(waiting) != self._said_held_rungs:  # a hold lasts until the owner answers; the wait is said on change
            for line in waiting:
                self.say(line)
            self._said_held_rungs = tuple(waiting)
        tools = tuple("  ticket %d waits: %s" % (entry["id"], "; ".join(self.software.waiting.get(entry["id"]) or
                                                                         ["it needs %s" % ", ".join(self._needs_tools(entry))]))
                      for entry in tickets.frontier(graph) if self._needs_tools(entry))
        if tools != self._said_software:  # a ticket waits for its tools until they are recorded; the wait is said on change
            for line in tools:
                self.say(line)
            self._said_software = tools
        return picks

    def _launch_rung(self, identifier, rung):
        """The rung this ticket's next attempt runs on: its level's, stepped down one at `cheap_at` (decision 16).

        The windows the rung's own family reads decide (`pacing.rung_action`, folded into `action`
        and `fable_action` by `_pace`), and the floors of `stepped_down` hold. An attempt that is
        itself a tier up of the escalation chain runs on the rung it climbed to whatever the windows
        read, or pacing would step the escalation back down and cancel it.
        """
        if not schedule.steps_down(self._rung_action(rung)) or self._climbed(identifier):
            return rung
        return stepped_down(self.policy, rung)

    def _drawing_tier(self, cheap=False, model=None, effort=None):
        """A drawing's tier, `(Tier, stepped_from)`: the plotter's, stepped down while pacing steps Opus work down (ticket 100)."""
        plotter = drawings.tier(self.policy, cheap=cheap, model=model, effort=effort)
        family = pacing.family(plotter.model)
        return Tier(model=plotter.model, effort=plotter.effort, max_turns=plotter.max_turns, max_minutes=plotter.max_minutes,
                    context_chars=_context_cap(self.policy, family), family=family), plotter.stepped_from

    def _lit_tier(self, ticket, model=None, effort=None):
        """A `lit` ticket's tier: the surveyor's model and effort (`policy.roles.surveyor`), whatever its difficulty, under the
        turns and minutes of the rung its difficulty names (decision 17; ticket 99). It is no rung, so pacing never steps it
        down and the escalation chain never tiers it up. `model` and `effort` name the tier a session under way launched on."""
        role_model, role_effort = survey.role_tier(self.policy)
        sized = rung_tier(self.policy, self._effective_rung(ticket), ticket.get("budget"))
        model = model or role_model
        family = pacing.family(model)
        return Tier(model=model, effort=effort or role_effort, max_turns=sized.max_turns, max_minutes=sized.max_minutes,
                    context_chars=_context_cap(self.policy, family), family=family)

    def _tier_ran(self, rung, difficulty, budget=None, ticket=None, replayed=None):
        """The tier of a session already under way: the rung `ticket_launched` named, else its difficulty's.

        A session is resumed and re-adopted on the model it was launched on, and a launch stepped down
        one rung at `cheap_at` (decision 16) ran below its level's rung. A journal written before the
        rung ladder carries no rung, and a rung this policy no longer has is read as its level's. A drawing
        (`ticket`) runs on the plotter's tier, the model and effort its launch (`replayed`) named.
        """
        if ticket is not None and drawings.is_drawing(ticket):
            return self._drawing_tier(model=getattr(replayed, "model", None), effort=getattr(replayed, "effort", None))[0]
        if ticket is not None and _is_lit(ticket):
            return self._lit_tier(ticket, model=getattr(replayed, "model", None), effort=getattr(replayed, "effort", None))
        if rung is not None:
            try:
                return rung_tier(self.policy, rung, budget)
            except ConductorError:
                pass
        return tier_for(self.policy, difficulty, budget)

    def _rung_action(self, rung):
        """The pacing action a launch on this rung runs under: `fable_action` for a Fable rung, `action` for every other."""
        return self.fable_action if rung_family(self.policy, rung) == pacing.FABLE else self.action

    def _climbed(self, identifier):
        """Whether the escalation chain has taken this ticket up a tier, or sent it again on the top rung (`redo`, ticket
        134), which pacing never steps back down."""
        known = self.view.tickets.get(identifier)
        return known is not None and any(known.taken(step) for step in FRESH_STEPS)

    def _rung_held(self, entry):
        """The decision ticket holding the rung this ticket would launch at, or None when nothing holds it (decision 16).

        A rung is held from the not-served failure that asked the owner about it until that ask is answered, so a
        ticket at that rung waits, a tier up onto it waits with it, and every other rung goes on launching.
        """
        held = self.view.held_rungs()
        if not held or _role_model(self.policy, entry) is not None:
            return None  # a drawing or a `lit` ticket runs on its role's tier, no rung, so no held rung holds it
        rung = entry.get("rung")  # the effective rung `_graph` put on the entry, which a tier up may have lifted
        if rung is None:
            try:
                rung = rung_of(self.policy, entry.get("difficulty"))
            except ConductorError:
                return None  # the launch fails on the missing rung, and says so there
        return held.get(rung)

    def _on_fable(self, entry):
        """Whether a ticket launches on Fable: the rung its next attempt launches on is on Fable (decisions 15 and 16).

        The rung is the one `_graph` put on the entry, which a tier up may have lifted past the level's own;
        an entry from anywhere else falls back to the tier of its difficulty.
        """
        model = _role_model(self.policy, entry)
        if model is not None:
            return pacing.family(model) == pacing.FABLE  # the role's own model, not a rung's
        try:
            rung = entry.get("rung")
            tier = rung_tier(self.policy, rung) if rung is not None else tier_for(self.policy, entry.get("difficulty"))
            return tier.family == pacing.FABLE
        except ConductorError:
            return False  # the launch fails on the missing tier, and says so there

    def _read_usage_before_fable(self):
        """Read `/usage` before this wave starts Fable work, once a wave and only while no hold stands; whether it read.

        Reading `/usage` takes no turn, so it is read before any wave that would launch Fable work
        (decision 15): a week spent since the last reading begins the hold before a launch is refused.
        The reading paces the run as well, so a caller that asked whether it may launch has to ask again.
        """
        if self.view.hold is not None or self._usage_wave == self.number:
            return False
        self._usage_wave = self.number
        self._read_usage()
        self._pace()
        return True

    def _fable_held(self):
        """Whether the hold on Fable's weekly window stands, reading `/usage` first when this wave has not.

        A refusal a session that answered carried is folded first, whenever it came: a stall's replan starts at
        the end of the very wave whose decider carried one, before the next wave's fold (the M5 overnight run).
        """
        self._fold_answered_refusals()
        self._read_usage_before_fable()
        return self.view.hold is not None

    def _held_on_fable(self, request):
        """Whether a session waits for the hold: it runs on Fable or defines an agent on Fable, and the hold stands."""
        return request is not None and worker.launches_on(request, pacing.FABLE) and self._fable_held()

    def _falls_back(self):
        """Whether Fable work falls back to Opus now: the hold stands and the consent falls back (decision 15).

        The consent is `project.fallback_consent`'s: a `control model_fallback` this run heard, else
        `harness.json`, read once a wave, so a changed consent applies at the next wave and one wave
        never falls back for one launch and waits for the next. `auto` falls back and `wait` waits;
        `ask`, and a project without the key, falls back once the ask about the hold's window is
        answered `fall back` or `always fall back` (`project.falls_back_now`), and waits until then.
        """
        if self.view.hold is None:
            return False
        if self._consent_wave != self.number:
            consent = consent_for(self.project, self.view)[0]
            self._consent, self._consent_wave = (consent, falls_back_now(consent, self.view)), self.number
        return self._consent[1]

    def _held_back(self, what):
        """Name a launch on Fable the hold dropped in this wave, for the ask of decision 15 (`_ask_owner`)."""
        if what not in self._dropped:
            self._dropped.append(what)

    def _ask_owner(self):
        """Under the fallback consent `ask`, open the ask about the hold's window once the hold dropped a launch (decision 15).

        One decision ticket per spent window, keyed by the hold's `resets_at`: once the journal holds an ask about
        that window nothing is opened again, and `open_decision`'s origin finishes one a crash left half written. A
        spent week with no Fable work waiting drops nothing and asks nothing. `ask` covers a project without the key.
        """
        dropped, self._dropped = self._dropped, []
        if not dropped or self.view.hold is None:
            return
        resets = self.view.hold.get("resets_at")
        if resets is None or self.view.ask_for(resets) is not None or consent_for(self.project, self.view)[0] != pacing.ASK:
            return
        try:
            report = decisions.open_fable_ask(self.project, resets, dropped, self.clock(), self.policy, notify=self.notify)
        except (ValueError, OSError) as failure:
            self.say("  the ask about Fable's weekly window could not be opened: %s" % failure)
            return
        self._tail()
        self.say("  Fable's weekly window is spent until %s and the consent asks: decision ticket %d asks the owner whether %s "
                 "falls back to Opus" % (resets, report["ticket"], ", ".join(dropped)))

    def _settle_asks(self):
        """Answer each ask of decision 15 nobody answered that the conductor closes, as a `decision` with `decided_by: conductor`.

        At the first wave past the reset of the window it asks about, or at a wave whose consent no longer asks
        (a `control model_fallback` set `auto` or `wait`, read as `_falls_back` reads it, so a consent set back to
        `ask` before the wave closes nothing), it is closed with `answer: superseded`, and Fable work goes on as the
        consent says. On a project that never recorded a consent, under autonomy `autonomous`, it is answered
        `fall back` for its window once `policy.model_fallback.ask_timeout_hours` passed (`project.ask_falls_back_at`);
        an explicit `ask` never times out. `_apply_answers` then closes the ticket as it closes any answered one.
        """
        now, closed = self.clock(), False
        consent = consent_for(self.project, self.view)[0] if self.view.asks else None
        for identifier, ask in sorted(self.view.asks.items()):
            if identifier in self.view.answers:
                continue
            resets = pacing.epoch(ask["resets_at"])
            if resets is not None and resets <= now:
                answer, why = pacing.SUPERSEDED, "Fable's weekly window reset at %s before the ask was answered" % ask["resets_at"]
            elif consent != pacing.ASK:
                answer, why = pacing.SUPERSEDED, "the fallback consent was set to %s while the ask was open" % consent
            else:
                try:
                    harness = read_harness(self.project)
                except (ProjectError, ValueError, OSError):
                    harness = {}
                at = ask_falls_back_at(harness, self.view, identifier, self._autonomy(), self.policy)
                if at is None or pacing.epoch(at) > now:
                    continue
                answer, why = pacing.FALL_BACK, (
                    "no answer within policy.model_fallback.ask_timeout_hours (%g) on a project that never recorded a fallback "
                    "consent, under autonomy autonomous: Fable work falls back to Opus until %s"
                    % (pacing.ask_hours(self.policy)[1], ask["resets_at"]))
            if decisions.close_ask(self.project, identifier, answer, why) is not None:
                closed = True
                self.say("  ticket %d, the ask about Fable's weekly window, closed by the conductor: %s (%s)" % (identifier, answer, why))
        if closed:
            self._tail()
            self._consent_wave = None  # a timeout's `fall back` is read again before this wave launches anything

    def _answered_frontier(self, fields, known):
        """Act on the answer to an empty-frontier ticket at its closing (ticket 87).

        `park it` and `drop it` close the objective, the owner's word; `replan for it` is owed to the planner
        (`_replan_objectives`); `answer it as it stands` is handed to the fresh verifier's path of decision 17, and the
        objective stays open until that path writes its answer. An answer that picks none of the four applies nothing.
        """
        identifier = stopping.frontier_objective(fields.get("origin"))
        if identifier is None:
            return
        choice = stopping.frontier_choice(known.get("answer"))
        if choice in (stopping.PARK, stopping.DROP):
            status = "parked" if choice == stopping.PARK else "dropped"
            by = "decider" if known.get("decided_by") == "decider" else "owner"
            try:
                records = objectives.read_objectives(self.project)
                found = objectives.named(records, identifier)
                if found is not None and objectives.is_open(found):
                    objectives.change_objective(self.project, identifier, status, by, answer="the frontier emptied with it open, and "
                                                "the %s chose to %s it (ticket %d)" % (by, choice.split()[0], fields["id"]))
                    self._tail()
            except (objectives.ObjectivesUnreadable, objectives.ObjectiveError, ValueError, OSError) as failure:
                self.say("  ticket %d: %s could not be %s: %s" % (fields["id"], identifier, status, failure))
                return
            self.say("  ticket %d: %s is %s" % (fields["id"], identifier, status))
        elif choice == stopping.REPLAN:
            self.say("  ticket %d: the planner replans for %s" % (fields["id"], identifier))
        elif choice == stopping.ANSWER:
            self.say("  ticket %d: %s is to be answered as it stands by a fresh verifier; it stays open until that answer is written"
                     % (fields["id"], identifier))
        else:
            self.say("  ticket %d: the answer picks none of %s, so nothing is applied to %s"
                     % (fields["id"], ", ".join(stopping.FRONTIER_OPTIONS), identifier))

    def _empty_frontier(self, autonomy, decider_ready):
        """At an empty frontier, the tickets the stopping rule asks for: `(takes, notice)`.

        `takes` is True when the decider takes them at the next wave; `notice` the end notice the run's end sends, or None.

        Under `stop_when: frontier`, or with no open objective the rule waits on, nothing is asked. Otherwise one
        decision ticket per such objective is opened, once per empty frontier (`stopping.empty_frontier_asks`).
        Under `autonomous`, with a decider, the run goes on so the decider answers them in one session; under
        `interactive` and `checkpoints` they wait for the owner, the run ends `frontier_empty`, and the tick
        relaunches it after the answer. The run's end says which objectives stay open.
        """
        harness = self._harness_for_rule()
        if harness is None:
            return False, None
        rule = stopping.rule_of(harness)
        records = self._objective_records() or []
        still = [record["id"] for record in records if objectives.is_open(record)]
        waiting = stopping.waited(rule, records)
        try:
            folded = objective_changes.waiting_batches(self.project) if waiting else {}
        except (objectives.ObjectivesUnreadable, ValueError, OSError):
            folded = {}
        # An "Objective changes" ticket still waiting is the ask about the objectives it names (decision 17; ticket 91).
        batched = sorted({folded[record["id"]] for record in waiting if record["id"] in folded})
        waiting = [record for record in waiting if record["id"] not in folded]
        if batched and not waiting:
            takable = {fields["id"] for fields in tickets.read_tickets(self.project)
                       if fields["status"] == "open" and not fields.get("human_only")}
            if set(batched) & takable and autonomy == schedule.AUTONOMOUS and decider_ready:
                return True, None
            return False, self._frontier_notice(
                "the frontier is empty and the stopping rule %s waits on objectives the Objective changes ticket(s) %s settle, "
                "which wait for the owner" % (stopping.describe_rule(rule), ", ".join(str(identifier) for identifier in batched)))
        if rule == stopping.FRONTIER or not waiting:
            if not still:
                return False, None
            return False, self._frontier_notice("the frontier is empty under the stopping rule %s; the objectives still open: %s"
                                                % (stopping.describe_rule(rule), ", ".join(still)))
        try:
            events, _ = self.ledger.read_events()
            opened, standing, settled = stopping.empty_frontier_asks(self.project, waiting, rule, events,
                                                                     tickets.read_tickets(self.project), notify=self.notify)
        except (ValueError, OSError) as failure:
            self.say("  the empty frontier's decision tickets could not be opened: %s" % failure)
            return False, None
        self._tail()
        for identifier in opened:
            self.say("  the frontier is empty with an objective the stopping rule waits on: decision ticket %d asks what to do" % identifier)
        asked = opened + standing + batched  # a waiting Objective changes ticket asks about the objectives it names
        # The decider takes an open one that is not human-only: one it was refused is the owner's now, and one it could not
        # answer (`needs_human`) waits for a person, so neither keeps the run going.
        takable = {fields["id"] for fields in tickets.read_tickets(self.project)
                   if fields["status"] == "open" and not fields.get("human_only")}
        if [identifier for identifier in asked if identifier in takable] and autonomy == schedule.AUTONOMOUS and decider_ready:
            return True, None
        words = ["the frontier is empty and the stopping rule %s waits on %s" % (stopping.describe_rule(rule),
                                                                                 ", ".join(record["id"] for record in waiting))]
        if asked:
            words.append("decision ticket(s) %s wait for the owner" % ", ".join(str(identifier) for identifier in asked))
        if settled:
            words.append("%s %s answered at the last empty frontier and nothing was created since" % (
                ", ".join(settled), "was" if len(settled) == 1 else "were"))
        return False, self._frontier_notice("; ".join(words))

    def _frontier_notice(self, words):
        """The end notice of a run whose frontier emptied with objectives open: said now, sent once `run_ended` is journaled."""
        self.say("  " + words)
        return words

    def _harness_for_rule(self):
        """`harness.json` for the stopping rule and the budgets, or None when it cannot be read, which is said once per run.

        A file that cannot be read ends nothing: falling back to the default rule could end a run its own rule would not.
        """
        try:
            harness = read_harness(self.project)
        except (ProjectError, ValueError, OSError) as failure:
            if str(failure) != self._harness_trouble:
                self._harness_trouble = str(failure)
                self.say("  harness.json cannot be read, so the stopping rule and the budgets end nothing until it reads: %s" % failure)
            return None
        self._harness_trouble = None
        return harness

    def _owed_objective_replans(self):
        """The empty-frontier tickets answered `replan for it` whose replan is still owed, by ticket id.

        Owed until this run cut it, or until a cut was written after the answer (`plan.json`'s `cut_at`).
        """
        from wayline import plan
        answers = {identifier: known for identifier, known in self.view.answers.items()
                   if identifier not in self._objective_replans and stopping.frontier_choice(known.get("answer")) == stopping.REPLAN}
        if not answers:
            return {}
        found = {fields["id"]: fields for fields in tickets.read_tickets(self.project)
                 if fields["id"] in answers and stopping.frontier_objective(fields.get("origin")) is not None}
        if not found:
            return {}
        record = plan.read_plan(self.project) or {}
        # Only a revise is a replan for an objective: a split the escalation wrote meanwhile replans nothing of it.
        cut_at = str(record.get("cut_at") or "") if record.get("cut") == "revise" else ""
        if any(identifier not in self._answer_stamps for identifier in found):
            events, _ = self.ledger.read_events()
            for event in events:
                payload = event.get("payload") or {}
                if event.get("event") == "decision" and payload.get("ticket") in found:
                    self._answer_stamps[payload["ticket"]] = event.get("ts") or ""
        return {identifier: fields for identifier, fields in found.items() if self._answer_stamps.get(identifier, "") > cut_at}

    def _owed_reopen_replans(self):
        """The owner's reopens of answered or dropped objectives the planner still owes fresh tickets for (ticket 91).

        Owed until this run cut for it, or until a revise was written after the reopen (`plan.json`'s `cut_at`), while the
        objective is still open.
        """
        from wayline import plan
        events, _ = self.ledger.read_events()
        found = [(identifier, ts) for identifier, ts in objective_changes.reopened(events) if (identifier, ts) not in self._reopen_replans]
        if not found:
            return []
        record = plan.read_plan(self.project) or {}
        cut_at = str(record.get("cut_at") or "") if record.get("cut") == "revise" else ""
        records = self._objective_records() or []
        return [(identifier, ts) for identifier, ts in found
                if (ts or "") > cut_at and objectives.is_open(objectives.named(records, identifier))]

    def _replan_objectives(self, result):
        """The planner's re-cut for the objectives an empty frontier's tickets were answered `replan for it` about (ticket 87),
        and for the answered or dropped objectives the owner reopened, which get fresh tickets (decision 17; ticket 91).

        One cut covers every objective owed, a revise that cuts new tickets serving each within the spec; it waits,
        like any model work, while pacing or the hold allows none.
        """
        owed = self._owed_objective_replans()
        reopened = self._owed_reopen_replans()
        if (not owed and not reopened) or self._holds_sessions():
            return
        from wayline import plan
        named = sorted({stopping.frontier_objective(fields.get("origin")) for fields in owed.values()})
        again = sorted({identifier for identifier, _ in reopened} - set(named))
        records = self._objective_records() or []

        def about(identifiers):
            return "; ".join("%s, \"%s\"" % (identifier, (objectives.named(records, identifier) or {}).get("text", "")) for identifier in identifiers)
        parts = []
        if named:
            parts.append("Replan for the open objective(s) %s: the frontier emptied with them open and the stopping rule waits on "
                         "them." % about(named))
        if again:
            parts.append("The owner reopened the objective(s) %s, which were answered or dropped: their old answers are kept as "
                         "superseded." % about(again))
        change = " ".join(parts) + " Cut new tickets that serve them within the spec; work already done stands."
        named = sorted(set(named) | set(again))
        outcome = self._launch_cut(plan.Cut("revise", change=change), "the planner's replan for %s" % ", ".join(named))
        if outcome is None:
            return
        self._objective_replans.update(owed)
        self._reopen_replans.update(reopened)
        self._tail()
        if isinstance(outcome, BaseException):
            words = "the planner could not replan for %s: %s" % (", ".join(named), outcome)
            self.say("  " + words)
            # Not tried again every wave: the owner is told, and answers again (wayline rerun on the ticket) once it is mended.
            # A notice about the decision answered, never a run's end, which has its one notice (ticket 89).
            self.notify(decisions.DECISION, "%s: %s; %s" % (
                self.project.name, words, "wayline rerun %s asks again" % " / ".join(str(identifier) for identifier in sorted(owed))
                if owed else "wayline plan --replan cuts the fresh tickets once it is mended"), self.project, None)
            return
        result.escalated.append((None, REPLAN))
        self.say("  the planner replanned for %s: ticket(s) %s written" % (
            ", ".join(named), ", ".join(str(item) for item in outcome.get("tickets") or []) or "none"))

    def _amend(self, identifier, fall_back):
        from wayline import specify  # the specify module pulls in the planner's session
        return specify.amend(self.project, identifier, harness_root=self.harness_root, policy=self.policy, fall_back=fall_back,
                             notify=self.notify, pre_check=self.plan_pre_check)

    def _amend_objectives(self):
        """The spec amendment for each objective an approved "Objective changes" batch added or reframed (decision 17; ticket 92).

        One specify session scoped to the objective appends claims under new ids, the verifier judges the amendment alone,
        the planner cuts tickets for the new claims alone (and a `lit` ticket when the Introduction does not cover it), and
        the confirmation follows the autonomy: a ticket pausing only the new tickets under `checkpoints`, the decider under
        `autonomous`, and the owner's word under `interactive`, which the owner is told it waits on. Model work, so it waits
        while pacing or the hold allows none; one that stopped is said, the owner told, and not tried again in this run.
        """
        from wayline import specify  # the specify module pulls in the planner's session
        try:
            owed = [identifier for identifier in specify.owed_amendments(self.project) if identifier not in self._amendments_tried]
        except (specify.SpecifyError, objectives.ObjectivesUnreadable, tickets.TicketError, ValueError, OSError) as failure:
            self.say("  the amendments owed could not be read: %s" % failure)
            return
        for identifier in owed:
            if self._holds_sessions():
                return
            what = "the spec amendment for %s" % identifier
            may, fall_back = self._planner_falls_back(what)
            if not may:
                return
            try:
                report = self.amender(identifier, fall_back)
            except (ValueError, OSError) as failure:  # a step the verb does not turn into its report fails no wave
                report = {"did": [], "waits": False, "stopped": str(failure), "state": None, "autonomy": None}
            self._tail()
            for line in report["did"]:
                self.say("  %s: %s" % (what, line))
            if isinstance(report["waits"], gates.FableHeld):
                self._held_back(what)
                return
            if isinstance(report["waits"], gates.UsageLimited):
                self._pause(report["waits"].limit, what)
                self.say("  %s: %s; it is launched again then" % (what, pacing.refusal(report["waits"].limit)))
                return
            if report["stopped"]:
                self._amendments_tried.add(identifier)
                words = "%s could not be made: %s" % (what, report["stopped"])
                self.say("  " + words)
                self.notify(decisions.DECISION, "%s: %s; wayline specify --amend %s tries again" % (self.project.name, words, identifier),
                            self.project, None)
                continue
            if report["state"]["state"] == "unasked" and report["autonomy"] == specify.INTERACTIVE:
                self.notify(decisions.DECISION, "%s: %s waits for your word: read the claims %s in research/SPEC.md, then wayline "
                            "specify confirm --amend %s, or wayline specify revise --amend %s \"<what to change>\"" % (
                                self.project.name, what, ", ".join(report["state"]["claims"]) or "it added", identifier, identifier),
                            self.project, None)

    def _answered_ask(self, identifier, known):
        """Say what the owner's answer to the ask of decision 15 does, at its closing; one that matches no option is also sent to the owner."""
        ask = self.view.asks.get(identifier)
        if ask is None or known.get("decided_by") != "human":
            return
        choice = pacing.ask_choice(known.get("answer"))
        if choice is not None:
            does = "falls back to Opus" if pacing.ask_falls_back(choice) else "waits for the reset"
            also = "; the fallback consent is now %s" % pacing.ALWAYS[choice] if choice in pacing.ALWAYS else ""
            self.say("  ticket %d: Fable work %s while Fable's weekly window is spent until %s%s" % (identifier, does, ask["resets_at"], also))
            return
        text = ("%s: the answer to decision ticket %d, \"%s\", matches none of %s, so it counts as wait: Fable work waits for the "
                "reset at %s. wayline rerun %d asks again, and wayline switch --fallback auto falls back from the next wave."
                % (self.project.name, identifier, known.get("answer"), ", ".join(pacing.ASK_OPTIONS), ask["resets_at"], identifier))
        self.say("  ticket %d: the answer matches no option and counts as wait; the owner is told" % identifier)
        self.notify(decisions.DECISION, text, self.project, identifier)

    def _busy(self, besides=None):
        """How many worker slots are taken now, counting every attempt this conductor owes a session (ticket 59).

        `max_parallel_workers` holds at every moment, not only at the moment a wave picks, so a
        session that returned between wave step 3 (the poll) and step 9 (the pick) still holds its
        slot: the wave after carries it, and may resume it. `besides` is the attempt about to take
        a slot itself, which is never counted against its own session.
        """
        return sum(1 for attempt in self.flight.values() if attempt is not besides and self._takes_a_slot(attempt))

    def _takes_a_slot(self, attempt):
        """Whether the attempt holds one of `max_parallel_workers` worker slots now (ticket 59).

        It holds one while a session of its own runs or waits to be carried, and while it waits to
        start the session it wants, because that session starts as soon as this wave or the next
        allows. Two things wait and hold nothing: an integration, whose integrator the wave that
        carries it launches rather than the attempt, and a session the hold on Fable's weekly window
        keeps waiting, whose slot goes to whatever else is launchable (decision 15, ticket 54). Both
        take a slot when they do start, which `_start_wanted` waits for.
        """
        if attempt.want is None:
            return attempt.has_a_session
        if attempt.want.stage == INTEGRATE:
            return False
        return not (self._held_on_fable(attempt.request) and not self._falls_back())

    def _free_slot(self, attempt):
        """Whether a slot is free for the session this attempt waits to start; the wait is said once.

        What is counted here is the sessions that run now, not the attempts that wait, so two
        attempts waiting for one slot never keep each other out: the first to be looked at starts,
        and its session is what the next one waits for. They can outnumber the slots (the hold on
        Fable's weekly window gives a waiting session's slot away, a restart re-adopts what the
        journal owes, `max_parallel_workers` is lowered between runs), and counting one waiting
        attempt against another would then leave every one of them waiting for good.
        """
        taken = sum(1 for other in self.flight.values() if other is not attempt and other.has_a_session)
        slots = self._slots()
        if taken < slots:
            return True
        if not attempt.waiting_for_slot:
            attempt.waiting_for_slot = True
            self.say("  ticket %d: its %s waits for a free worker slot (%d of %d taken)"
                     % (attempt.id, "relaunch" if attempt.want.stage == RELAUNCH else "resume", taken, slots))
        return False

    def _waits_for(self, attempt):
        """What the session this attempt did not start is waiting for, for the line its caller says."""
        return " once a worker slot is free" if attempt.waiting_for_slot else " once the run may launch again"

    def _whole_number(self, key, default, unit):
        """A policy count that is a whole number, at least 1 (`max_parallel_workers`, `max_parallel_verdicts`)."""
        value = self.policy.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ConductorError("policy.%s is %r; it is a whole number of %s, at least 1" % (key, value, unit))
        return value

    def _slots(self):
        """`policy.max_parallel_workers`: how many workers this conductor runs at once."""
        return self._whole_number("max_parallel_workers", 1, "workers")

    def _objective_classes(self):
        """The objective class of every ticket, by id, which the pick order reads after the critical path (ticket 81).

        A ticket serves the objectives it names and the goal it reports; which of them are open is
        `objectives.json`'s, the one record keep-if-better and the plan read too, and which the stopping
        rule waits on is `harness.json`'s `stop_when` (ticket 87: every open one under `objectives`, the
        open ones it names under a list, none under `frontier`). A record that cannot be read is said and
        counts no objective open, so every ticket is class 2 and the wave goes on in the order it had
        before objectives. `graph.json` carries the scheduling fields of decision 2 and `objectives` is
        not one of them, so the ticket files answer this; the conductor reads them for every launch anyway.
        """
        try:
            records = objectives.read_objectives(self.project)
        except objectives.ObjectivesUnreadable as failure:
            self.say("  %s; the pick order counts no objective open" % failure)
            records = []
        try:
            rule = stopping.rule_of(read_harness(self.project))
        except (ProjectError, ValueError, OSError):
            rule = stopping.OBJECTIVES
        pursued = {record["id"] for record in records if objectives.is_open(record)}
        waited = {record["id"] for record in stopping.waited(rule, records)}
        return {ticket["id"]: schedule.objective_class(objectives.served(ticket), pursued, waited)
                for ticket in tickets.read_tickets(self.project)}

    # --- the tickets of one wave ---

    def _start(self, picks, result):
        """Prepare every pick, start its session, and return once each worker process has started.

        The preparation is serial, because `git worktree add` writes the repository the other
        launches read and each launch says its line in pick order. The sessions then run in threads
        of their own; the wave waits only until each process exists or its launch failed, so
        `launched` names exactly the tickets whose `ticket_launched` was journaled.
        """
        attempts, promotions = [], []
        for entry in picks:
            ticket, body = self._ticket(entry["id"])
            if ticket["kind"] == tickets.DOSSIER:
                promotions.append(ticket)  # no worker session: a promotion through absorb, run once the workers started (ticket 98)
                continue
            attempt = _Attempt(ticket, body, int(entry.get("attempt") or 0) + 1, self._worktree(entry["id"]))
            try:
                self._begin(attempt, entry)
            except (ValueError, OSError) as failure:  # a role, a prompt, a settings file, or a git step
                self._fail(attempt, str(failure), "needs_human")
                result.failed.append(attempt.id)
                continue
            attempts.append(attempt)
            self._run_session(attempt, "launch")
        for attempt in attempts:
            attempt.begun.wait()
            if attempt.started:
                result.launched.append(attempt.id)
                self.flight[attempt.id] = attempt
            else:
                self._carry(attempt, result)  # the launcher refused it before a process started
        for ticket in promotions:
            self._moves()
            self._run_dossier(ticket, result)
            self._moves()

    def _run_dossier(self, ticket, result):
        """Run a `dossier` ticket as a promotion through absorb, with no worker session (decision 17; ticket 98).

        The level-2 read runs in the wave, as the decider's session does: it is code's and the absorb session's
        work, not a worker's, so no `ticket_launched` is journaled and nothing is owed a restarted conductor. Its
        `promoted` and `absorbed` are journaled by the promotion and the read, then `ticket_done`; a read that fails
        its coverage audit hands the ticket to a person, since no session of its own could be resumed. A promotion
        beyond the phase's budget opens its decision ticket and the dossier ticket waits on it, blocked by it.
        """
        from wayline import absorb
        identifier = ticket["id"]
        self.say("wave %d: ticket %d %s (a promotion through absorb, no worker session)" % (self.number, identifier, ticket["title"]))
        answers = {number: (answer or {}).get("answer") for number, answer in self.view.answers.items()}
        try:
            run = absorb.run_dossier_ticket(self.project, ticket, tickets_by_id={fields["id"]: fields for fields in tickets.read_tickets(self.project)},
                                            answers=answers, absorb=self.absorb_dossier, inventory=self.dossier_inventory, ledger=self.ledger)
        except (ValueError, OSError) as failure:
            run = {"outcome": absorb.FAILED, "slug": None, "reason": str(failure), "decision": None}
        if run["outcome"] == absorb.WAITS:
            fields, body = self._ticket(identifier)
            blocked = sorted(set(fields.get("blocked_by") or []) | {run["decision"]})
            tickets.write_ticket(self.ledger, dict(fields, blocked_by=blocked), body)
            self.say("  ticket %d waits on decision ticket %d: promoting %s is %s" % (identifier, run["decision"], run["slug"], run["reason"]))
            return
        if run["outcome"] == absorb.FAILED:
            question = "its promotion through absorb did not finish: %s" % run["reason"]
            self.ledger.append_event(TICKET_NEEDS_HUMAN, {"ticket": identifier, "question": question}, ticket=identifier)
            self._set_status(identifier, "needs_human", ["**Promotion:** %s." % run["reason"]])
            self.say("  ticket %d needs a person: %s" % (identifier, question))
            self._tell_owner(identifier, question)
            result.failed.append(identifier)
            return
        note = ("**Promotion:** the promotion of `%s` was answered no; nothing was read." % run["slug"] if run["outcome"] == absorb.DECLINED
                else "**Promotion:** `%s` read in full at level 2." % run["slug"])
        self.ledger.append_event(TICKET_DONE, {"ticket": identifier}, ticket=identifier)
        self._set_status(identifier, "done", [note])
        self.say("  ticket %d done: %s" % (identifier, note.split(":** ", 1)[1]))
        result.done.append(identifier)

    def _run_session(self, attempt, kind, message=None):
        """Start one session of an attempt, its launch or a resume, in a thread of its own."""
        attempt.envelope = attempt.failure = None
        attempt.result_journaled = attempt.adopted = False
        attempt.begun = threading.Event()
        attempt.thread = threading.Thread(target=self._session, args=(attempt, kind, message),
                                          name="wayline-ticket-%d" % attempt.id, daemon=True)
        attempt.thread.start()

    def _session(self, attempt, kind, message):
        """A session's thread: the launcher seam, blocking on its child until the child exits.

        Every `Exception` is carried to the main thread rather than raised here, where it would be
        printed and lost; `_carry` fails the ticket on the two a ticket can be failed on and raises
        the rest there. The thread is a daemon because a worker is a process of its own: a
        conductor that exits leaves it running, for the next conductor to re-adopt.
        """
        try:
            began = lambda started: self._began(attempt, started, kind)
            if kind == "launch":
                attempt.envelope = worker.launch(attempt.request, on_start=began)
            else:
                attempt.envelope = worker.resume(attempt.request, attempt.session_id, message, on_start=began)
        except Exception as failure:  # carried to the main thread, and raised again there
            attempt.failure = failure
        finally:
            attempt.begun.set()
            self._wake.set()

    def _began(self, attempt, started, kind):
        """The session's process exists: where to find it, and, for a launch, `ticket_launched` with its pid."""
        attempt.pid, attempt.run_dir, attempt.stream_path = started.pid, Path(started.run_dir), Path(started.stream_path)
        attempt.tail = worker.StreamTail(started.stream_path)
        attempt.limits_read = 0
        if kind == "launch":
            self._journal_launch(attempt, started)
        attempt.started = True
        attempt.begun.set()

    def _take_over(self, result):
        """Resume is start (decision 5): pick up every attempt the journal, replayed from byte zero, still owes.

        A session with no `ticket_result` is re-adopted when its stream already holds the result or
        its pid is still that session's worker, resumed by session id when it died after its session
        started, and relaunched in the same attempt when it died before. Each is journaled as
        `ticket_resumed` with its reason. A result no conductor carried is carried. This runs once,
        at the conductor's first wave.
        """
        self.taken_over = True
        self._reconcile_statuses()
        graph = {entry["id"]: entry for entry in self._graph()["tickets"]}
        for identifier, replayed in self.view.in_flight():
            if identifier not in graph:
                continue
            ticket, body = self._ticket(identifier)
            attempt = _Attempt(ticket, body, replayed.number, self._worktree(identifier))
            try:
                self._adopt(attempt, replayed, graph[identifier])
            except (ValueError, OSError) as failure:  # a role, a prompt, a settings file, or a git step
                self.flight.pop(attempt.id, None)
                self._fail(attempt, str(failure), "needs_human")
                result.failed.append(attempt.id)
        self._reconcile_worktrees(graph)
        self._take_over_slots(graph)
        self._requeue_verdicts(graph)

    def _reconcile_statuses(self):
        """Rewrite each ticket file whose status the journal contradicts (decision 5, resume).

        The journal wins, because a conductor killed between an event and the file it rewrites
        leaves the file one step behind. A ticket the journal never named whose file says `running`
        was being launched when the conductor died, and goes back to `open`. Nothing else in the
        file changes, so a hand-pinned difficulty and an `## Answer` section stay as they were left.
        """
        for ticket in tickets.read_tickets(self.project):
            known = self.view.tickets.get(ticket["id"])
            status = known.status if known is not None else None
            if status is None and ticket["status"] == "running":
                status = "open"
            if status is None or status == ticket["status"]:
                continue
            if known is not None and known.step in FRESH_STEPS and ticket["status"] == "open":
                continue  # opened again for its tier up or its redo, which the next `ticket_launched` journals
            if ticket["kind"] == tickets.DECISION and ticket["id"] in self.view.answers:
                continue  # an answered decision ticket is closed by `_apply_answers`, once, with what it says and does
            self._set_status(ticket["id"], status)
            self.say("  ticket %d: %s in its file and %s in the journal; the journal wins"
                     % (ticket["id"], ticket["status"], status))

    def _reconcile_worktrees(self, graph):
        """Remove the worktree and the branch of every ticket the journal closed (decision 5, resume)."""
        directory = self.project / WORKTREES
        if not directory.is_dir():
            return
        for path in sorted(directory.iterdir()):
            identifier = int(path.name) if path.name.isdigit() else None
            entry = graph.get(identifier)
            if entry is None or entry["status"] not in tickets.SATISFIED or identifier in self.flight:
                continue
            if identifier in self.view.discarded:
                continue  # keep-if-better keeps a discarded change's branch and worktree (ticket 39)
            self._remove_worktree(identifier)
            self.say("  removed the worktree of ticket %d, which the journal closed" % identifier)

    def _requeue_verdicts(self, graph):
        """Queue again the verdicts a done ticket earned and no conductor took (decision 11).

        The queue lived in the process that died. A verdict the journal already holds as passed is
        not taken twice, and a ticket all of whose verdicts passed is accepted here. A ticket whose verdict
        session a restart re-adopted (`_take_over_slots`, ticket 129) is in its verdicts already.
        """
        for identifier, entry in sorted(graph.items()):
            if identifier in self._in_verdicts():
                continue
            owed = self._owed_verdicts(identifier, entry)
            if owed is None:
                continue
            earned, number, asks = owed
            if asks:
                self.verdicts.append(_Queued(identifier, number, asks))
                self.say("  ticket %d is done and its %s verdict was never taken; queued again"
                         % (identifier, ", ".join(ask.verdict_type for ask in asks)))
            elif earned:
                self._set_status(identifier, "accepted")
                self.ledger.append_event(TICKET_ACCEPTED, {"ticket": identifier}, ticket=identifier)
                self.say("  ticket %d passed every verdict before the restart; accepted" % identifier)

    def _owed_verdicts(self, identifier, entry):
        """`(earned, attempt, owed)` for a done ticket as the journal stands (`gates.owed_asks`), or None when it is owed none:
        not done, never launched, or a discarded change, which is not on `main` and earns no verdict (ticket 39)."""
        known = self.view.tickets.get(identifier)
        launched = known.latest if known is not None else None
        if entry["status"] != "done" or launched is None or not launched.model or identifier in self.view.discarded:
            return None
        ticket, _ = self._ticket(identifier)
        difficulty = launched.difficulty if launched.difficulty is not None else entry.get("difficulty", ticket["difficulty"])
        earned, asks = gates.owed_asks(ticket, difficulty, launched.model,
                                       self.view.integrated.get(identifier), self.view.passed(identifier), rung=launched.rung,
                                       no_diff=identifier in self.view.integrated_empty,
                                       code_rule=methods.read_code_rule(worker.session_dir(self.project, identifier, launched.number)),
                                       inherited=self._inherited_items(identifier, launched.number),
                                       objectives=objective_changes.awaiting(self.project, identifier))
        return earned, launched.number, asks

    def _adopt(self, attempt, replayed, entry):
        """Take over one attempt a restart found still owed: carry its result, re-adopt it, resume it, or relaunch it."""
        attempt.role = worker.read_role(attempt.ticket["role"], self.harness_root, self.project)
        # The difficulty it launched at: a raise journaled since does not move an attempt already under way.
        attempt.difficulty = replayed.difficulty if replayed.difficulty is not None else entry.get("difficulty", attempt.ticket["difficulty"])
        # The rung it launched on, which a step down at `cheap_at` (decision 16) may have put below its level's.
        attempt.tier = self._tier_ran(replayed.rung, attempt.difficulty, attempt.ticket.get("budget"), attempt.ticket, replayed)
        if replayed.fallback_from:
            # Its session runs on Opus and is resumed there, whatever the hold and the consent say now.
            attempt.tier, attempt.fallback_from = fallback_tier(self.policy, attempt.tier), replayed.fallback_from
        attempt.stage, attempt.resumed = replayed.stage, bool(replayed.spent)
        attempt.session_id, attempt.session_journaled = replayed.session_id, replayed.session_id is not None
        self._prepare(attempt, self._fallback_notes(attempt) if replayed.fallback_from else ())
        session = replayed.sessions[-1]
        attempt.run_dir = self._session_path(attempt, session)
        attempt.stream_path = attempt.run_dir / "stream.jsonl" if attempt.run_dir else None
        attempt.pid = session.pid if session.kind == "launch" else _read_pid(attempt.run_dir)
        attempt.started_at = _session_started(attempt.run_dir) or session.ts
        attempt.tail = worker.StreamTail(attempt.stream_path or self._attempt_dir(attempt) / "missing")
        attempt.tail.read()
        self._journal_session(attempt)  # a session the stream saw and the journal missed
        attempt.started = True
        self.flight[attempt.id] = attempt
        if replayed.owed == replay.RESULT:
            if attempt.stream_path is None or not attempt.stream_path.is_file():
                raise ConductorError("ticket %d's result is journaled and its stream is gone; a person has to look"
                                     % attempt.id)
            attempt.envelope = worker.read_envelope(attempt.stream_path, attempt.request.schema_path, record=True)
            attempt.result_journaled = True
            self.say("  ticket %d: carrying the result its worker returned before the restart" % attempt.id)
        elif attempt.tail.result is not None or self._alive(attempt):
            self._journal_resumed(attempt, replay.READOPTED)
            attempt.adopted = True
            self.say("  ticket %d: re-adopted its worker (pid %s)" % (attempt.id, attempt.pid))
        else:
            self._died(attempt, session)

    def _died(self, attempt, session, why=RESUME_DIED, what="its worker died"):
        """A session that ended without its result: resumed by session id, or relaunched when it had none.

        `why` is what the resume says and `what` is what the conductor says happened: a worker that
        died, or a session a usage limit stopped. Either one waits, like any session that needs a
        model, while the run is paused or stopping.
        """
        if attempt.session_id:
            message = why
            previous = attempt.run_dir / "prompt.md" if session.kind == "resume" and attempt.run_dir else None
            answering = previous.read_text(encoding="utf-8").strip() if previous is not None and previous.is_file() else None
            if answering:
                message += RESUME_DIED_MESSAGE % answering
            attempt.want = _Want(replay.WORKER_DIED, message, answering)
            doing = "%s; resuming session %s" % (what, attempt.session_id)
        else:
            attempt.want = _Want(RELAUNCH)
            doing = "%s before its session started; relaunching it" % what
        self.flight[attempt.id] = attempt
        started = self._start_wanted(attempt)
        if started == FALLEN_BACK:
            return  # a fresh session on Opus took its place, which `_fall_back_session` said
        self.say("  ticket %d: %s%s" % (attempt.id, doing, "" if started else self._waits_for(attempt)))

    def _adopted_returned(self, attempt):
        """Whether a re-adopted session has returned; a dead one without a result is resumed or relaunched.

        The launcher stops the sessions it started at their budget, and a re-adopted worker is nobody's
        child, so the conductor holds it to the same budget (decision 3): past `max_minutes` it is sent
        SIGTERM, then SIGKILL if it outlasts `STOP_WAIT_S`, and once it is gone its session is resumed
        once with "you ran out of time".
        """
        attempt.tail.read()
        if attempt.tail.result is not None:
            attempt.envelope = worker.read_envelope(attempt.stream_path, attempt.request.schema_path, record=True)
            return True
        if self._alive(attempt):
            attempt.terminated_at = self._held_to_budget(
                attempt.pid, self._attempt_dir(attempt), attempt.started_at, attempt.tier.max_minutes if attempt.tier else None,
                attempt.terminated_at, "ticket %d: its re-adopted worker" % attempt.id)
            return False
        attempt.adopted = False
        if attempt.terminated_at is not None and attempt.session_id:
            attempt.want = _Want(TIMEOUT, RESUME_TIMEOUT % attempt.tier.max_minutes)
            self.flight[attempt.id] = attempt
            resumed_by = attempt.session_id
            started = self._start_wanted(attempt)
            if started != FALLEN_BACK:  # a fresh session on Opus took its place, which `_fall_back_session` said
                self.say("  ticket %d: resuming session %s out of time%s"
                         % (attempt.id, resumed_by, "" if started else self._waits_for(attempt)))
        else:
            self._died(attempt, replay.Session("launch" if attempt.run_dir == self._attempt_dir(attempt) else "resume"))
        return False

    def _alive(self, attempt):
        return attempt.pid is not None and worker.pid_alive(attempt.pid, self._attempt_dir(attempt))

    def _attempt_dir(self, attempt):
        return worker.session_dir(self.project, attempt.id, attempt.number)

    def _prepare(self, attempt, notes=()):
        """The worktree, the prompt, and the request an attempt taken over needs for its next session."""
        self._add_worktree(attempt)
        attempt.prompt = self._prompt(attempt, notes)
        attempt.request = self._request(attempt, attempt.prompt)

    def _session_path(self, attempt, session):
        """The directory a session wrote to: the attempt's own for a launch, its `resume-<k>` for a resume.

        A resume's directory is the one whose process started after the journal named the resume,
        which `env.json` records; None when no process ever started for it.
        """
        base = self._attempt_dir(attempt)
        if session.kind == "launch":
            return base
        numbered = []
        for candidate in base.glob("resume-*"):
            suffix = candidate.name.split("-", 1)[1]
            if suffix.isdigit():
                numbered.append((int(suffix), candidate))
        for _, candidate in sorted(numbered, reverse=True):
            started = _session_started(candidate)
            if started is None:
                continue
            if session.ts and started >= session.ts:
                return candidate
            break
        return None

    def _poll(self, result):
        """Wave step 3: journal the sessions that began, carry the ones that returned, start what waits.

        One attempt's unexpected exception does not abandon the others: every attempt is looked at,
        and then the first such exception is raised again. A carry frees the worker slot the attempt
        held, so the sessions still waiting for one are looked at again afterwards (ticket 59); that
        is what makes a waiting session start at the first wave with a free slot, whether the slot
        came free before this wave or in it.
        """
        escaped = None
        for identifier in sorted(self.flight):
            attempt = self.flight[identifier]
            try:
                self._journal_session(attempt)
                self._observe(attempt)
                if attempt.running:
                    continue
                if attempt.want is not None:
                    if attempt.want.stage != INTEGRATE:
                        self._start_wanted(attempt)
                        continue
                    if self._integrator_waits(attempt):
                        continue
                    attempt.want = None  # the integration it waited for may launch its integrator now

                if attempt.adopted and not self._adopted_returned(attempt):
                    continue
                self._carry(attempt, result)
            except Exception as failure:  # not one of the two a ticket can be failed on
                self.flight.pop(identifier, None)
                escaped = failure if escaped is None else escaped
        for identifier in sorted(self.flight):
            attempt = self.flight[identifier]
            try:
                if attempt.want is not None and attempt.want.stage != INTEGRATE and not attempt.running:
                    self._start_wanted(attempt)  # a carry above may have freed the slot it waits for
            except Exception as failure:
                self.flight.pop(identifier, None)
                escaped = failure if escaped is None else escaped
        if escaped is not None:
            raise escaped

    def _carry(self, attempt, result):
        """What a returned session came to, counted into the wave; nothing expected raises out.

        A session a usage limit stopped without a usable result is no outcome at all: it is the
        window's doing, so it spends no gate, is not counted as settling the wave, and waits to be
        resumed after the reset (`_wait_out`).
        """
        if attempt.thread is not None:
            attempt.thread.join()
        outcome, limited = "failed", False
        try:
            if attempt.failure is not None:
                raise attempt.failure
            if attempt.envelope is None:
                raise ConductorError("the worker thread ended without a result and without an error")
            attempt.session_id = attempt.session_id or attempt.envelope.session_id
            self._journal_session(attempt)
            self._observe(attempt)
            limit, written = self._limit_of(attempt)
            if limit is not None and limit.signal != pacing.EVENT_SIGNAL:  # a rejected event paused the run as it was read
                self._pause(limit, "ticket %d's worker" % attempt.id, written)
            limited = limit is not None and not attempt.envelope.valid
            outcome = self._wait_out(attempt, limit) if limited else self._advance(attempt)
        except (ValueError, OSError) as failure:  # a launch, a ticket file, or a git step
            self._fail(attempt, str(failure), "needs_human")
        finally:
            # An integration left waiting for the run to allow model work is counted by the wave that concludes it.
            if attempt.started and not limited and not attempt.integrating:
                result.outcomes += 1
        if outcome == "session":
            self.flight[attempt.id] = attempt
            return
        self.flight.pop(attempt.id, None)
        result.findings += attempt.findings
        result.kept += int(attempt.kept)
        if outcome not in ("done", "running"):
            self._cancel_jobs(attempt.id)  # the jobs a failed attempt wrote never run
        {"done": result.done, "running": result.running}.get(outcome, result.failed).append(attempt.id)

    def _journal_session(self, attempt):
        """`ticket_session`, once the stream's `system/init` says which session this is (decision 3)."""
        if attempt.session_journaled:
            return
        session_id = model = None
        if attempt.tail is not None:
            attempt.tail.read()
            session_id, model = attempt.tail.session_id, attempt.tail.model
        if session_id is None and attempt.envelope is not None:
            session_id, model = attempt.envelope.session_id, attempt.envelope.model
        if session_id is None:
            return
        attempt.session_id, attempt.session_journaled = session_id, True
        self.ledger.append_event(TICKET_SESSION, {
            "ticket": attempt.id, "attempt": attempt.number, "session_id": session_id, "model": model,
        }, ticket=attempt.id, session_id=session_id)
        self.say("  ticket %d session %s (%s)" % (attempt.id, session_id, model or "an unnamed model"))

    def _begin(self, attempt, entry):
        """Everything one launch needs: the role, the tier, the worktree, the prompt, the request.

        This is the serial half of a launch. Two workers may run at once but their worktrees are
        added one after another, because `git worktree add` writes the repository the other
        launches are reading, and both say their line in pick order rather than interleaved.
        """
        attempt.role = worker.read_role(attempt.ticket["role"], self.harness_root, self.project)
        # The level is what the difficulty adjustment counts failures by; the rung is what the attempt runs on,
        # and a tier up has moved the second without moving the first (decision 16).
        attempt.difficulty = entry.get("difficulty", attempt.ticket["difficulty"])
        rung = self._effective_rung(attempt.ticket)
        if drawings.is_drawing(attempt.ticket):
            # A drawing runs on the plotter's own tier, never on a rung (decision 17; ticket 100).
            attempt.tier, attempt.stepped_from = self._drawing_tier(cheap=schedule.steps_down(self.action))
            running = rung
        elif _is_lit(attempt.ticket):
            # A `lit` ticket runs on the surveyor's own tier, never on a rung (decision 17; ticket 99).
            attempt.tier, attempt.stepped_from = self._lit_tier(attempt.ticket), None
            running = rung
        else:
            running = self._launch_rung(attempt.id, rung)
            attempt.stepped_from = rung_tier(self.policy, rung, attempt.ticket.get("budget")).label if running != rung else None
            attempt.tier = rung_tier(self.policy, running, attempt.ticket.get("budget"))
        if attempt.tier.family == pacing.FABLE and self._falls_back():
            attempt.fallback_from, attempt.tier = attempt.tier.label, fallback_tier(self.policy, attempt.tier)
        self._add_worktree(attempt)
        self._write_ticket(attempt, "running")
        self._keep_last_failure(attempt)
        attempt.prompt = self._prompt(attempt)
        attempt.request = self._request(attempt, attempt.prompt)
        own = attempt.ticket.get("pinned_difficulty") or attempt.ticket["difficulty"]
        climbed = rung != rung_of(self.policy, attempt.difficulty) and not drawings.is_drawing(attempt.ticket)
        self.say("wave %d: ticket %d %s (%s, %s, attempt %d)%s%s%s%s" % (
            self.number, attempt.id, attempt.ticket["title"], attempt.role.name,
            attempt.tier.label, attempt.number,
            ", difficulty %s raised from %s" % (attempt.difficulty, own) if attempt.difficulty != own else "",
            ", one rung up the ladder" if climbed else "",
            ", stepping down one rung from %s" % attempt.stepped_from if attempt.stepped_from else "",
            ", falling back from %s" % attempt.fallback_from if attempt.fallback_from else ""))

    def _import_path(self, attempt):
        """The project's import path for this attempt (`objectives.import_path`), read on first use and kept (ticket 133)."""
        if attempt.import_path is None:
            attempt.import_path = objectives.import_path(self.project)
        return attempt.import_path

    def _prompt(self, attempt, notes=()):
        """The prompt of decision 3; a locator resolves in the worktree first, then in the project."""
        return worker.assemble_prompt(
            attempt.ticket, attempt.role,
            roots=(attempt.worktree, self.project),
            max_chars=attempt.tier.context_chars,
            budget={"max_turns": attempt.tier.max_turns, "max_minutes": attempt.tier.max_minutes},
            consult_max=(self.policy.get("consultant") or {}).get("max_questions_per_ticket", worker.CONSULT_MAX),
            scout_max=(self.policy.get("scout") or {}).get("calls_per_ticket", worker.SCOUT_MAX),
            search_max=(self.policy.get("scout") or {}).get("searches_per_ticket", worker.SEARCH_MAX),
            notes=notes,
            failure=self._last_failure(attempt),
            sections=self._paper_pack(attempt),
            import_path=self._import_path(attempt),
        )

    def _paper_pack(self, attempt):
        """The context pack's part on the paper: the declared sections, the verification, the concerns of the ticket's
        objectives (ticket 96), and their outline entries with the owner's notes (ticket 104), together kept to the tier's
        context cap."""
        from wayline import outline  # the outline reads every part of the ledger
        cap = attempt.tier.context_chars
        if drawings.is_drawing(attempt.ticket):
            # A drawing's brief, rendered by code at each launch (ticket 100): the owner's latest marks and notes are in it.
            return drawings.brief(self.project, attempt.ticket, self.policy)
        parts = [sections.pack_text(self.ledger, sections.declared(attempt.ticket), cap)]
        served = objectives.served(attempt.ticket)
        for build in (lambda left: verification.pack_text(self.ledger, attempt.ticket, left),
                      lambda left: concerns.pack_text(self.ledger, served, left),
                      lambda left: outline.pack_text(self.ledger, served, left)):
            left = None if cap is None else max(0, int(cap) - sum(len(part) for part in parts))
            parts.append(build(left))
        return "\n\n".join(part for part in parts if part)

    def _keep_last_failure(self, attempt):
        """Write `failure.json` for an attempt a tier up launches: the failure output of the attempt before it (ticket 68).

        A tier up opens a fresh session, which would otherwise start from the ticket as the planner wrote it,
        find the earlier work passing its machine criteria, and return `done` with nothing mended. A `redo` on the
        top rung (ticket 134) is a fresh session too, and carries what the verdict found with the last failure.
        """
        known = self.view.tickets.get(attempt.id)
        if known is None or not known.steps or known.steps[-1] not in FRESH_STEPS:
            return
        failure = known.failure or "no reason was recorded"
        if known.steps[-1] == TIER_UP:
            text = TIER_UP_FAILED % (failure, tickets.relative_path(attempt.ticket))
        else:
            failed = known.failed_verdict
            found = gates.findings_text(failed.findings if failed else ())
            verdict = "" if found in failure else REDO_VERDICT % (
                (failed and failed.verdict_type) or "last", (failed and failed.model) or "an unnamed model", found)
            text = REDO_FAILED % (failure, verdict, tickets.relative_path(attempt.ticket))
        self.ledger.write_json(self._attempt_dir(attempt).relative_to(self.ledger.research) / LAST_FAILURE,
                               {"failure": text})

    def _last_failure(self, attempt):
        """The failure a tier-up or redo attempt carries in its prompt, from `failure.json`; None for any other attempt."""
        try:
            text = json.loads((self._attempt_dir(attempt) / LAST_FAILURE).read_text(encoding="utf-8")).get("failure")
        except (OSError, ValueError, AttributeError):
            return None
        return text if isinstance(text, str) else None

    def _request(self, attempt, prompt):
        """The `LaunchRequest` of decision 3: the role's tools, the rendered guards, both add-dirs.

        An attempt that fell back launches every agent it defines on Fable on Opus with it (decision 15).
        """
        run_dir = worker.session_dir(self.project, attempt.id, attempt.number)
        settings = gates.write_worker_settings(run_dir / "settings.json", self.harness_root)
        request = worker.LaunchRequest(
            role=attempt.role.name,
            model=attempt.tier.model,
            effort=attempt.tier.effort,
            prompt=prompt.text,
            agent_json=attempt.role.agent_json(attempt.tier.model, attempt.tier.effort, attempt.tier.max_turns),
            allowed_tools=list(attempt.role.allowed_tools),
            disallowed_tools=list(attempt.role.disallowed_tools),
            settings_path=settings,
            add_dirs=[str(self.harness_root), str(self.project)],
            cwd=attempt.worktree,
            # The project's import path, so the worker runs its measure's code as `python3 -m <module>` (ticket 133).
            env=worker.session_env(self.project, attempt.id, attempt.number, attempt.ticket["touches"],
                                   harness_root=self.harness_root, import_path=self._import_path(attempt),
                                   cwd=attempt.worktree),
            schema_path=self.harness_root / "schemas" / ((attempt.role.output_schema or "result") + ".json"),
            max_minutes=attempt.tier.max_minutes,
            writable=[str(attempt.worktree)],
        )
        if attempt.fallback_from:
            # The role's own agent is on the tier's model, Opus already; this moves any other agent the launch defines on Fable.
            request, _ = worker.fall_back(request)
        return request

    def _journal_launch(self, attempt, started):
        attempt.started = True
        payload = {
            "ticket": attempt.id, "attempt": attempt.number, "role": attempt.role.name,
            "model": attempt.tier.model, "effort": attempt.tier.effort,
            "skills": list(attempt.ticket.get("skills") or []),
            "worktree": str(attempt.worktree), "pid": started.pid,
            "context_chars": attempt.prompt.context_chars, "prompt_sha256": attempt.prompt.sha256,
            "difficulty": attempt.difficulty, "rung": attempt.tier.rung,
        }
        if attempt.fallback_from:
            payload["fallback_from"] = attempt.fallback_from
        # The code the attempt runs at (decision 17): its worktree's HEAD, which a later attempt's reused branch keeps.
        commit = code_repository.head_commit(attempt.worktree)
        if commit:
            payload["commit"] = commit
        # Not folded here: this is the session's thread, and only the wave's own thread folds the journal (`_launch_room`).
        self.ledger.append_event(TICKET_LAUNCHED, payload, ticket=attempt.id)

    # --- jobs (decision 6, wave step 2; ticket 19) ---

    def _runner(self):
        """The job runner, made once a wave has a job to poll or launch; its backend is `WAYLINE_JOBS`'s or the machine's."""
        if self.jobs_runner is None:
            self.jobs_runner = resources.JobRunner(self.project)
        return self.jobs_runner

    def _job_records(self):
        """Every job file under `research/jobs/`, in id order; one that does not read is said and passed over."""
        records = []
        for path in sorted((self.ledger.research / "jobs").glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as failure:
                self.say("  the job file %s does not read: %s" % (path.name, failure))
                continue
            if isinstance(record, dict) and record.get("id"):
                records.append(record)
        return records

    def _owed_jobs(self):
        """`{ticket: (attempt, [job ids])}` for every ticket whose latest attempt is owed its jobs (a running result, integrated)."""
        owed = {}
        for identifier, known in self.view.tickets.items():
            attempt = known.latest
            if attempt is None or attempt.owed != replay.JOBS or known.status != "running":
                continue
            result = attempt.sessions[-1].result or {}
            owed[identifier] = (attempt.number, [str(job) for job in result.get("jobs") or []])
        return owed

    def _jobs_problem(self, attempt):
        """Why a `running` result's jobs cannot be left to the poller, or None: each is a pending job file of this ticket."""
        named = attempt.result.get("jobs") or []
        if not named:
            return "the result says running and names no job; a running result lists the job ids `wayline job add` printed"
        for job in named:
            try:
                record = self.ledger.read_json("jobs/%s.json" % job)
            except (OSError, ValueError):
                return "the result names job %s, and research/jobs/%s.json does not exist; write it with wayline job add" % (job, job)
            if record.get("ticket") != attempt.id:
                return "the result names job %s, which belongs to ticket %s" % (job, record.get("ticket"))
            if record.get("status") != "pending":
                return "the result names job %s, which is %s and not pending; a job is launched by the conductor" % (job, record.get("status"))
        return None

    def _leave_running(self, attempt):
        """A running result whose branch is on `main`: its jobs wait for the poller, and its worktree goes.

        A job path the worker spelled inside its worktree is spelled in the project instead, since the
        worktree is removed and the same files are on `main` now.
        """
        worktree, jobs = str(attempt.worktree), [str(job) for job in attempt.result.get("jobs") or []]
        for job in jobs:
            record = self.ledger.read_json("jobs/%s.json" % job)
            moved = _moved_out_of(record, worktree, str(self.project))
            if moved != record:
                self.ledger.write_json("jobs/%s.json" % job, moved, schema="job")
                self.say("  job %s named paths in the worktree of ticket %d; they now name the project" % (job, attempt.id))
        self._write_ticket(attempt, "running", attempt.result)
        if self._goal_ticket(attempt.ticket):
            self.say("  ticket %d reports the goal's metric: its branch and worktree stay until its jobs are judged" % attempt.id)
        else:
            self._remove_worktree(attempt.id)
        self._tail()
        self.say("  ticket %d is running %d job(s): %s" % (attempt.id, len(jobs), ", ".join(jobs)))

    def _poll_jobs(self, result):
        """Wave step 2: every job launched and not concluded is polled, and each one that ended is concluded.

        A job the journal names as launched (or retried) and nothing since is not concluded, whatever
        its file says: the tick polls jobs too, and writes what it read, and the conclusion (outputs,
        the ladder, the ticket) is this conductor's alone. Then every owed ticket whose jobs all
        exited 0 with outputs that parse is done.
        """
        concluded = False
        for record in self._job_records():
            if (self.view.jobs.get(record["id"]) or {}).get("status") != "running":
                continue
            state = self._job_state(record)
            if state is None or not state.terminal:
                continue
            record = self._runner().read(record["id"]) or record
            # Read again for every job: concluding the one before may have failed its ticket.
            self._conclude_job(record, state, self._owed_jobs(), result)
            concluded = True
        if concluded:
            self._tail()
        for identifier, (number, jobs) in sorted(self._owed_jobs().items()):
            if jobs and all(self._job_done(job) for job in jobs):
                self._close_jobs(identifier, number, jobs, result)

    def _job_state(self, record):
        """What the job is now: polled while its file says running, else what the file already recorded."""
        if record.get("status") == "running":
            try:
                return self._runner().poll(resources.handle_for(record))
            except (resources.JobError, OSError, ValueError) as failure:
                self.say("  job %s could not be polled: %s" % (record["id"], failure))
                return None
        if record.get("status") not in resources.JOB_STATES:
            return None
        attempts = record.get("attempts") or [{}]
        tail = resources.log_tail(record["log"]) if record["status"] in ("oom_gpu", "failed") else None
        result = attempts[-1].get("result")
        reason = "wallclock" if result == "timeout" else (
            "exited %s" % attempts[-1].get("exit_code") if result == "exit-code" else result)
        return resources.JobState(record["status"], result=result, exit_code=attempts[-1].get("exit_code"),
                                  reason=reason, log_tail=tail or None)

    def _job_done(self, job):
        known = self.view.jobs.get(job) or {}
        return known.get("status") == "exited" and known.get("exit_code") == 0

    def _conclude_job(self, record, state, owed, result):
        """One job that ended: its outputs checked and manifested, its ladder stepped, or its failure journaled."""
        job, ticket = record["id"], record["ticket"]
        mine = ticket in owed and job in owed[ticket][1]
        result.outcomes += 1
        if state.name == "exited" and (state.exit_code or 0) == 0:
            problems = [problem for problem in (self._output_problem(record, output) for output in record.get("expected_outputs") or [])
                        if problem is not None]
            self.ledger.append_event(JOB_FINISHED, {"job": job, "exit_code": 0, "seconds": _job_seconds(record),
                                                    "outputs_ok": not problems}, ticket=ticket, job=job)
            self._cleanup_job(record)
            if problems:
                self._job_failed(record, "its outputs do not parse: %s" % "; ".join(problems), "")
                if mine:
                    self._fail_jobs(ticket, owed[ticket], "job %s exited 0 and %s" % (job, "; ".join(problems)), result)
                return
            if mine:
                self._manifest_outputs(record, owed[ticket][0])
                result.jobs_finished += 1
            self.say("  job %s (ticket %d) exited 0 in %ss; outputs %s" % (
                job, ticket, _job_seconds(record), ", ".join(record.get("expected_outputs") or []) or "none expected"))
            return
        tail = (state.log_tail or resources.log_tail(record["log"]))[-LOG_TAIL_CHARS:]
        if state.oom is not None and mine:
            step = self._retry_step(record, state.oom)
            if step is not None:
                self._retry_job(record, state.oom, step)
                return
            why = "the %s OOM ladder is exhausted after %d attempt(s)" % (state.oom, len(record.get("attempts") or []))
        elif state.oom is not None:
            why = "a %s OOM" % state.oom
        else:
            why = state.reason or state.name
        self._cleanup_job(record)
        if record.get("status") == "killed" and not mine:
            return  # cancelled by the harness, which journaled `job_cancelled` then
        self._job_failed(record, why, tail)
        if mine:
            self._fail_jobs(ticket, owed[ticket], "job %s failed: %s" % (job, why), result, tail)

    def _output_problem(self, record, output):
        """`resources.output_problem`, and one more: an output the manifest cannot name lies outside the project."""
        problem = resources.output_problem(record["cwd"], output)
        if problem is not None:
            return problem
        path = Path(output) if os.path.isabs(output) else Path(record["cwd"]) / output
        if not _inside(path, self.project):
            return "%s lies outside the project, so the manifest cannot name it" % output
        return None

    def _manifest_outputs(self, record, number):
        from wayline import provenance  # the provenance module pulls in the gates and the report
        for output in record.get("expected_outputs") or []:
            path = Path(output) if os.path.isabs(output) else Path(record["cwd"]) / output
            relative = os.path.relpath(os.path.realpath(path), os.path.realpath(self.project))
            provenance.register_artifact(self.ledger, relative, record["id"], "t%d-a%d" % (record["ticket"], number), record["ticket"])

    def _job_failed(self, record, reason, tail):
        self.ledger.append_event(JOB_FAILED, {"job": record["id"], "reason": reason, "log_tail": tail},
                                 ticket=record["ticket"], job=record["id"])
        self.say("  job %s (ticket %d) failed: %s" % (record["id"], record["ticket"], reason))

    def _cleanup_job(self, record):
        try:
            self._runner().cleanup(resources.handle_for(record))
        except (resources.JobError, OSError) as failure:
            self.say("  job %s could not be cleaned up: %s" % (record["id"], failure))

    def _retry_step(self, record, oom):
        """The next footprint step after an OOM (decision 6), reading the machine only for a host OOM's doubling."""
        double = (self.policy.get("jobs") or {}).get("host_oom_first_doubles_memory", True)
        cap = 0.0
        if oom == "host" and double and float((record.get("devices") or {}).get("ram_gb") or 0) > 0:
            others = [other for other in self._job_records() if other["status"] == "running" and other["id"] != record["id"]]
            try:
                cap = resources.ram_cap_gb(self._read_readings(), others)
            except (resources.ResourceError, OSError, ValueError) as failure:
                self.say("  the free RAM could not be read (%s); job %s steps its ladder instead" % (failure, record["id"]))
        return resources.next_retry(record, oom, cap, double_first=double)

    def _retry_job(self, record, oom, step):
        """Relaunch an OOM'd job at once on the devices it just freed, under the next step, and journal `job_retried`."""
        job, number = record["id"], len(record.get("attempts") or []) + 1
        self.ledger.append_event(JOB_RETRIED, {"job": job, "attempt": number, "oom": oom, "overrides": step},
                                 ticket=record["ticket"], job=job)
        self._cleanup_job(record)
        # The log is appended to, so the attempt that ran out of memory is moved aside: the OOM rule reads only the last
        # bytes of the log, and the next attempt's failure must not be read by the signature this one left.
        log = Path(record["log"])
        try:
            log.replace(log.with_name("%s.%d%s" % (log.stem, number - 1, log.suffix)))
        except OSError:
            pass  # no log to keep, which the next attempt's tail reads as empty
        ahead = dict(record, attempts=list(record.get("attempts") or []) + [{"overrides": step}])
        devices = dict(record["devices"])
        if resources.RAM_OVERRIDE in step:
            devices["ram_gb"] = step[resources.RAM_OVERRIDE]
        self.say("  job %s (ticket %d) ran out of %s memory; retrying it as attempt %d with %s" % (
            job, record["ticket"], "host" if oom == "host" else "GPU", number, json.dumps(step, sort_keys=True)))
        self._launch_job(dict(record, devices=devices), resources.effective_overrides(ahead), step,
                         tuple(devices.get("gpu_indices") or ()))

    def _launch_job(self, record, overrides, step, gpu_indices):
        """Launch one job file's command under `overrides`; a launch the runner refuses fails the job and its ticket."""
        spec = resources.spec_from_record(record)
        argv, environment = resources.apply_overrides(spec.command, spec.env, overrides)
        spec = replace(spec, command=tuple(argv), env=environment)
        try:
            return self._runner().launch(spec, gpu_indices=gpu_indices, overrides=step)
        except (resources.JobError, OSError, ValueError) as failure:
            self._job_failed(record, "the launch was refused: %s" % failure, "")
            self._tail()
            owed = self._owed_jobs()
            if record["ticket"] in owed:
                self._fail_jobs(record["ticket"], owed[record["ticket"]], "job %s could not be launched: %s"
                                % (record["id"], failure), None)
            return None

    def _fail_jobs(self, identifier, owed, reason, result, tail=""):
        """Fail an experiment ticket from its jobs: the other jobs are cancelled, and the log tail is the failure output."""
        number, jobs = owed
        for job in jobs:
            record = self._runner().read(job)
            if record is not None and record.get("status") in resources.LIVE_JOB_STATUSES:
                self._runner().kill(resources.handle_for(record))
        note = [reason] + (["", "The end of the job's log:", "", "```", tail.rstrip("\n"), "```"] if tail else [])
        self._climb(identifier, number, self._step_for(identifier), reason, note)
        if result is not None:
            result.failed.append(identifier)

    def _close_jobs(self, identifier, number, jobs, result):
        """An experiment ticket whose jobs all exited 0 with their outputs manifested: done, and its verdicts queued."""
        ticket, body = self._ticket(identifier)
        known = self.view.tickets[identifier].latest
        attempt = _Attempt(ticket, body, number, self._worktree(identifier))
        attempt.difficulty = known.difficulty if known.difficulty is not None else (ticket.get("pinned_difficulty") or ticket["difficulty"])
        attempt.tier = Tier(model=known.model, effort=known.effort)
        attempt.commit = self.view.integrated.get(identifier)
        judgment = self._keep_if_better(attempt, self.project, self._seed_outputs(ticket, jobs),
                                        lambda reason: self._fail_jobs(identifier, (number, jobs), reason, result))
        if judgment == "failed":
            return
        note = ["Every job exited 0 and its outputs parsed: %s." % ", ".join(jobs)]
        if judgment is not None and not judgment.kept:
            self._discard_jobs(attempt, judgment, note, known, result)
            return
        if judgment is not None:
            self._journal_judgment(attempt, judgment)
            result.kept += 1
        # A goal ticket's worktree was kept for its judgment; kept, or no longer judged since GOAL.json changed, it goes.
        if (self._worktree(identifier) / ".git").exists():
            self._remove_worktree(identifier)
        # The passages its worker returned with the jobs it left (decision 17): its change stands on `main` now.
        note += self._file_passages(attempt, self._running_output(attempt, known).get("passages"))
        self._take_verdicts_on_inherited(attempt, self._running_output(attempt, known))
        self._set_status(identifier, "done", note)
        self.ledger.append_event(TICKET_DONE, {"ticket": identifier}, ticket=identifier)
        self._tail()
        if known.model:
            self._queue_verdicts(attempt)
        result.done.append(identifier)
        self.say("  ticket %d done: its %d job(s) exited 0 and their outputs are in the manifest" % (identifier, len(jobs)))

    # --- keep-if-better (ticket 39) ---

    def _goal_of(self, ticket):
        """`(goal, skip)`: the open goal this ticket reports, from `objectives.json`, and why keep-if-better does not judge it.

        `goal` is the objective record with its measure (`goals.goal_for`), None when `skip` says why not. An
        `objectives.json` that cannot be read judges nothing, with the reason: an integration never ends on a record
        it could not read.
        """
        if not ticket.get("goal") and not (ticket.get("objectives") and ticket.get("kind") in goals.ARTIFACT_KINDS):
            return None, "the ticket names no goal"  # nor serves a goal it could check (`goals.unchecked_goal_of`)
        try:
            records = objectives.read_objectives(self.project)
        except objectives.ObjectivesUnreadable as failure:
            return None, str(failure)
        return goals.goal_for(ticket, records)

    def _goal_ticket(self, ticket):
        """Whether keep-if-better judges this ticket: its `goal` names an open goal, an objective with a measure."""
        return self._goal_of(ticket)[1] is None

    def _keep_if_better(self, attempt, root, outputs, fail):
        """The `Judgment` of this attempt's seeds under `root`; None when it is not judged; `failed` when it ends here.

        None: the ticket is no goal ticket, or it serves a goal still unchecked without naming it and wrote no artifact.
        `failed`: `fail(reason)` ran (a measurement that failed, or fewer seeds than the policy asks for), or the ticket is
        held under a decision ticket because its goal's first check measured nothing (ticket 125). An attempt judged
        already (in flight, or before a restart, from its judgment record) is not measured again. A goal still
        unchecked is checked on the first seed artifact before every artifact is measured (`_check_goal_on_first_artifact`).
        """
        goal, skip = self._goal_of(attempt.ticket)
        if skip is not None:
            if attempt.ticket.get("goal"):
                self.say("  ticket %d: keep-if-better does not run: %s" % (attempt.id, skip))
            return None
        policy = self.policy.get("goal") or {}
        saved = attempt.judgment or self._read_judgment(attempt)
        if saved is not None and goals.run_id(attempt.id, attempt.number) in self.view.progress:
            attempt.judgment = saved  # journaled already: what it was judged then stands
            return saved
        if saved is not None:
            # Measured already, and not journaled yet: the seeds are not read again, but the best kept value may have
            # moved since (another ticket kept a change while this one waited to integrate), so they are judged again.
            values, artifacts = saved.values, None
        else:
            artifacts = goals.seed_artifacts(outputs, root)
            if objectives.is_unchecked(goal["measure"]):
                if not artifacts and not attempt.ticket.get("goal"):
                    return None  # it serves the goal without naming it, and wrote nothing the goal could be checked on
                if artifacts and not self._check_goal_on_first_artifact(attempt, goal, artifacts[0]):
                    return "failed"  # held under the decision ticket that sent the goal back
            try:
                values = goals.evaluate(goal["measure"], artifacts, self.project, self._timeout())
            except goals.GoalError as failure:
                fail("keep-if-better measured nothing: %s" % failure)
                return "failed"
        measure = goal["measure"]
        judgment = goals.judge(measure["metric"], values, goals.best_kept(self.view.progress.values(), goal), measure["direction"],
                               min_seeds=goals.min_seeds(measure, policy),
                               margin_sd=policy.get("margin_sd", goals.DEFAULT_MARGIN_SD))
        if saved is not None and judgment == saved:
            attempt.judgment = saved
            return saved
        self.say("  ticket %d: keep-if-better read %s" % (attempt.id, judgment.words()))
        if judgment.short is not None:
            fail("keep-if-better: %s" % judgment.short)
            return "failed"
        record = {"goal": goal["id"], "metric": judgment.metric, "values": list(judgment.values), "mean": judgment.mean,
                  "sd": judgment.sd, "best": judgment.best, "kept": judgment.kept}
        if artifacts is not None:
            record["artifacts"] = [str(path) for path in artifacts]
        self.ledger.write_json(self._judgment_record(attempt.id, attempt.number), record)
        attempt.judgment = judgment
        return judgment

    def _check_goal_on_first_artifact(self, attempt, goal, artifact):
        """Check a goal still unchecked on the first seed artifact this attempt produced (ticket 125); True when it stands.

        A ticket that serves the goal without naming it is named its goal ticket first (`goal` in its file), since its
        artifact is what measures the goal. A command that printed the metric there makes the goal checked, journaled
        `by: code`. One that exited non-zero, was killed, or printed no number sends the goal back to the owner
        (`objectives.send_back`, which takes the measure off) and holds the ticket under that decision ticket (`_hold_for_goal`).
        """
        if not attempt.ticket.get("goal"):
            fields, body = self._ticket(attempt.id)
            tickets.write_ticket(self.ledger, dict(fields, goal=goal["id"]), body)
            attempt.ticket = dict(attempt.ticket, goal=goal["id"])
            self.say("  ticket %d serves %s, whose goal is unchecked: it is that goal's ticket now" % (attempt.id, goal["id"]))
        try:
            goals.evaluate(goal["measure"], [artifact], self.project, self._timeout())
        except goals.GoalError as failure:
            report = objectives.send_back(self.project, goal["id"], attempt.id, attempt.number, failure.kind, failure.artifact,
                                          failure.tail, str(failure), notify=self.notify)
            self._hold_for_goal(attempt.id, report["ticket"], goal["id"])
            self.say("  ticket %d: %s's unchecked goal measured nothing on its first artifact (%s); decision ticket %d asks "
                     "the owner, and the ticket is held under it" % (attempt.id, goal["id"], failure, report["ticket"]))
            return False
        objectives.checked_on_artifact(self.project, goal["id"])
        self._tail()
        self.say("  ticket %d: %s's goal is checked: its command printed `%s` on %s" % (
            attempt.id, goal["id"], goal["measure"]["metric"], artifact))
        return True

    def _hold_for_goal(self, identifier, decision, goal):
        """Hold a ticket whose goal was sent back: `blocked` by the decision ticket, its branch and worktree kept, not integrated.

        The answer reopens it (`_answered_goal_check`), and its next attempt starts from the branch it left.
        """
        fields, body = self._ticket(identifier)
        blocked_by = sorted(set(fields.get("blocked_by") or []) | {decision})
        tickets.write_ticket(self.ledger, dict(fields, status="blocked", blocked_by=blocked_by), body)
        self.ledger.append_event(TICKET_BLOCKED, {"ticket": identifier, "path": "the goal of %s, sent back to the owner in "
                                                  "decision ticket %d" % (goal, decision)}, ticket=identifier)
        self._tail()

    def _answered_goal_check(self, fields):
        """Reopen the ticket an answered goal check held (ticket 125), once, while it is still blocked by that decision ticket.

        Its next attempt is judged by keep-if-better when the owner gave the goal a measure again, and integrated as any
        other ticket when the goal keeps none (`goals.goal_for`).
        """
        held = objectives.sent_back_ticket(fields.get("origin"))
        if held is None:
            return
        try:
            ticket, body = self._ticket(held)
        except ConductorError:
            return
        if ticket["status"] != "blocked" or fields["id"] not in (ticket.get("blocked_by") or []):
            return
        self.ledger.append_event(TICKET_RERUN, {"ticket": held, "by": "code"}, ticket=held)
        tickets.write_ticket(self.ledger, dict(ticket, status="open"), body)
        self.say("  ticket %d is open again: decision ticket %d answered its goal's check" % (held, fields["id"]))

    def _read_judgment(self, attempt):
        try:
            record = self.ledger.read_json(self._judgment_record(attempt.id, attempt.number))
            return goals.Judgment(record["metric"], tuple(record["values"]), record["mean"], record["sd"],
                                  record["best"], bool(record["kept"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def _judgment_record(identifier, number):
        return "sessions/%d/%d/%s" % (identifier, number, goals.JUDGMENT)

    @staticmethod
    def _integration_record(identifier, number):
        return "sessions/%d/%d/%s" % (identifier, number, goals.INTEGRATION)

    def _journal_judgment(self, attempt, judgment, kept=None):
        """`progress` for this evaluation, and `discarded` when the change was not kept; each once, across restarts."""
        kept = judgment.kept if kept is None else kept
        run_id = goals.run_id(attempt.id, attempt.number)
        if run_id not in self.view.progress:
            self.ledger.append_event(PROGRESS, {"metric": judgment.metric, "value": judgment.mean, "ticket": attempt.id,
                                                "run_id": run_id, "kept": kept, "goal": attempt.ticket.get("goal")}, ticket=attempt.id)
        if not judgment.kept and attempt.id not in self.view.discarded:
            self.ledger.append_event(DISCARDED, {"ticket": attempt.id, "metric": judgment.metric, "best": judgment.best,
                                                 "sd": judgment.sd, "seeds": judgment.seeds, "goal": attempt.ticket.get("goal")},
                                     ticket=attempt.id)
        self._tail()
        attempt.kept = kept
        self.say("  ticket %d: %s" % (attempt.id, "kept" if kept else (
            "not kept" if judgment.kept else "discarded; its branch stays as %s" % (DISCARDED_BRANCH % (attempt.id, attempt.number)))))

    def _discard_note(self, attempt, judgment):
        return ("Discarded by keep-if-better, and not integrated: %s, which is not better by more than %s standard "
                "deviation(s). The change stays on the branch %s, in the worktree %s; the findings are negative results, "
                "and only a new ticket citing new evidence revives the change." % (
                    judgment.words(), (self.policy.get("goal") or {}).get("margin_sd", goals.DEFAULT_MARGIN_SD),
                    DISCARDED_BRANCH % (attempt.id, attempt.number),
                    "%s/%s" % (WORKTREES, DISCARDED_WORKTREE % (attempt.id, attempt.number))))

    def _set_aside_discarded(self, identifier, number):
        """Move a discarded attempt's worktree and branch to names of its own; the worktree's path, or None when there is none.

        `ticket/<id>` and `.worktrees/<id>` are what the ticket's next attempt (a rerun) starts from, and a
        discarded change must neither be that start nor be removed when that attempt closes: its negative
        findings cite files in its worktree. A restart that finds it moved already moves nothing.
        """
        target = self.project / WORKTREES / (DISCARDED_WORKTREE % (identifier, number))
        if (target / ".git").exists():
            return target
        source = self._worktree(identifier)
        if not (source / ".git").exists():
            return None
        with self.ledger.lock():
            self._git(self.project, "worktree", "move", str(source), str(target))
            self._git(self.project, "branch", "-m", BRANCH % identifier, DISCARDED_BRANCH % (identifier, number))
        return target

    def _seed_outputs(self, ticket, jobs):
        """The ticket's outputs, then each job's `expected_outputs`, as paths relative to the project."""
        outputs = list(ticket.get("outputs") or [])
        for job in jobs:
            record = self._runner().read(job) or {}
            for output in record.get("expected_outputs") or []:
                path = Path(output) if os.path.isabs(output) else Path(record.get("cwd") or self.project) / output
                if _inside(path, self.project):
                    outputs.append(os.path.relpath(os.path.realpath(path), os.path.realpath(self.project)))
        return outputs

    def _discard_jobs(self, attempt, judgment, note, known, result):
        """An experiment ticket's discarded change: reverted on `main`, its findings negative, `done` without a verdict."""
        identifier = attempt.id
        problem = self._revert(attempt)
        if problem is not None:
            self._climb(identifier, attempt.number, NEEDS_HUMAN, problem, [problem])
            result.failed.append(identifier)
            return
        self._journal_judgment(attempt, judgment)
        worktree = self._set_aside_discarded(identifier, attempt.number)
        refused = self._file_findings(attempt, self._running_findings(attempt, known), True, worktree)
        result.findings += attempt.findings
        self._set_status(identifier, "done", note + refused + [self._discard_note(attempt, judgment)])
        self.ledger.append_event(TICKET_DONE, {"ticket": identifier}, ticket=identifier)
        self._tail()
        result.done.append(identifier)
        self.say("  ticket %d done and discarded: its change is reverted on main" % identifier)

    def _running_output(self, attempt, known):
        """The `running` result a job-bearing ticket's worker returned, read from its session; empty when it cannot be read."""
        session = known.sessions[-1] if known is not None and known.sessions else None
        run_dir = self._session_path(attempt, session) if session is not None else None
        try:
            returned = json.loads((run_dir / "result.json").read_text(encoding="utf-8")) if run_dir else {}
        except (OSError, ValueError):
            return {}
        if not isinstance(returned, dict):
            return {}
        output = returned.get("structured_output") if isinstance(returned.get("structured_output"), dict) else returned
        return output if isinstance(output, dict) else {}

    def _running_findings(self, attempt, known):
        """The findings of the `running` result an experiment ticket's worker returned, read from its session."""
        output = self._running_output(attempt, known)
        findings = output.get("findings") if isinstance(output.get("findings"), list) else []
        return [finding for finding in findings
                if isinstance(finding, dict) and isinstance(finding.get("text"), str) and isinstance(finding.get("provenance"), str)]

    def _revert(self, attempt):
        """Revert on `main` what a running goal ticket's fast-forward brought; None when done, else why it could not be.

        The range is the one `_integrate` recorded, and the revert commit carries it in a trailer, so a
        restart does not revert twice. A revert that conflicts is aborted, and `main` is left as it was
        for a person to look at.
        """
        try:
            record = self.ledger.read_json(self._integration_record(attempt.id, attempt.number))
            span = "%s..%s" % (record["base"], record["commit"])
        except (OSError, ValueError, KeyError, TypeError):
            return ("keep-if-better discarded ticket %d, whose branch reached main before its jobs, and the range its "
                    "fast-forward brought was not recorded, so it cannot be reverted" % attempt.id)
        with self.ledger.lock():
            if self._git(self.project, "log", "-1", "--format=%H", "--fixed-strings", "--grep", REVERT_TRAILER % span,
                         MAIN, ok=None).stdout.strip():
                return None  # reverted before a restart
            if not self._git(self.project, "rev-list", span, ok=None).stdout.strip():
                return None
            try:
                reverted = self._git(self.project, "revert", "--no-commit", span, ok=None)
            except ConductorError:  # stopped at its timeout: what it had begun is not left on main
                self._git(self.project, "revert", "--abort", ok=None)
                raise
            if reverted.returncode != 0:
                self._git(self.project, "revert", "--abort", ok=None)
                return ("keep-if-better discarded ticket %d, and reverting %s on main fails: %s" % (
                    attempt.id, span, (reverted.stderr or reverted.stdout).strip()))
            if self._git(self.project, "diff", "--cached", "--quiet", ok=None).returncode == 0:
                self._git(self.project, "revert", "--quit", ok=None)
                self.say("  ticket %d: %s is undone on main already; nothing to revert" % (attempt.id, span))
                return None
            self._git(self.project, "commit", "-q", "-m", REVERT_MESSAGE % (attempt.id, span))
            # The entries its integration gave the files it changed go with the change (ticket 138).
            try:
                _provenance().drop_reverted_run(self.ledger, span, goals.run_id(attempt.id, attempt.number))
            except (ValueError, OSError) as failure:  # as for a manifest that cannot follow an integration: the revert stands
                self.say("  ticket %d: the manifest could not follow the revert: %s" % (attempt.id, failure))
        self.say("  ticket %d: reverted %s on main; the branch %s keeps the change" % (attempt.id, span, BRANCH % attempt.id))
        return None

    def _objective_records(self):
        """`objectives.json`'s objectives, or None when the record cannot be read, which is said once per run."""
        try:
            return objectives.read_objectives(self.project)
        except objectives.ObjectivesUnreadable as failure:
            if str(failure) != self._objectives_trouble:
                self._objectives_trouble = str(failure)
                self.say("  %s; the stopping rule waits on no objective until it reads" % failure)
            return None

    def _write_reached(self, records):
        """Code writes each open goal whose best kept value reached its target answered, from the measured values; the records after."""
        progress = list(self.view.progress.values())
        reached = stopping.reached_goals(records, progress)
        for record in reached:
            measure = record["measure"]
            best = goals.best_kept(progress, record, baseline=False)
            kept = [payload.get("run_id") for payload in progress if payload.get("goal") == record["id"] and payload.get("kept")
                    and payload.get("value") == best]
            answer = "reached: the best kept %s is %s against the target %s (%s), measured by code%s" % (
                measure["metric"], goals.number(best), goals.number(measure.get("target")), measure["direction"],
                " on %s" % kept[-1] if kept else "")
            try:
                objectives.change_objective(self.project, record["id"], "answered", "code", answer=answer)
            except (objectives.ObjectiveError, ValueError, OSError) as failure:
                self.say("  goal %s reached, and it could not be written: %s" % (record["id"], failure))
                continue
            self.say("  goal %s %s" % (record["id"], answer))
        if not reached:
            return records
        self._tail()
        return self._objective_records() or records

    def _rule_ends(self, result):
        """Wave step 6 (decision 17; tickets 87 and 103): end the run when the stopping rule holds, a budget is spent, or a
        strict stall stopped it.

        Code first writes reached every open goal whose best kept value reached its target. Then the rule of
        `harness.json`'s `stop_when` is read, every wave: it ends the run `objectives_closed`, or `goal_reached` when
        every objective it closed was a goal that reached its target. A budget spent ends it `budget_spent`, and a strict
        stall journaled with no end after it `stall_strict`. Before the end the run rests on its drawings and then on its
        run-end gates (`_rests_before_the_end`). The workers still running finish on their own, as after a stop, and the
        owner is notified.
        """
        reason, words = self._end_that_holds()
        if reason is None:
            return False
        if self._rests_before_the_end(reason, words):
            return False
        self.ledger.append_event(RUN_ENDED, {"reason": reason})
        result.ended, result.reason = True, reason
        words = "%s; the run ended (%s)" % (words, reason)
        self.say("  " + words)
        left = sorted(identifier for identifier, attempt in self.flight.items() if attempt.running or attempt.adopted)
        if left:
            self.say("  ticket(s) %s still have a worker running; it finishes on its own and the next run re-adopts it"
                     % ", ".join(str(identifier) for identifier in left))
        return True  # the end notice follows the wave (`_end_notice`)

    def _end_that_holds(self):
        """`(reason, words)` of the end that holds now: a strict stall not yet ended, the stopping rule, or a spent budget;
        `(None, None)` when none does."""
        stalled = self._strict_stall()
        if stalled is not None:
            return STALL_STRICT, stalled
        records = self._objective_records()
        if records is not None:
            records = self._write_reached(records)
        harness = self._harness_for_rule()
        if harness is None:
            return None, None
        rule = stopping.rule_of(harness)
        reason = stopping.rule_end(rule, records, list(self.view.progress.values())) if records is not None else None
        if reason is not None:
            closed = [record["id"] for record in stopping.covered(rule, records)]
            words = ("every goal the stopping rule waits on is reached (%s)" if reason == stopping.GOAL_REACHED else
                     "the objectives the stopping rule waits on are closed (%s)") % ", ".join(closed)
            return reason, words
        if not stopping.stated(harness):
            return None, None
        events, _ = self.ledger.read_events()
        found = stopping.spent(harness, events, self.clock(), stopping.job_records(self.project))
        if not found:
            return None, None
        return stopping.BUDGET_SPENT, stopping.describe_spent(found)

    def _strict_stall(self):
        """What a strict stall journaled (`stall` with `action: stop`) says, when no run ended since it and no run the owner
        started afresh came after it; else None. The run it stopped rests on its drawings and its gates, then ends."""
        events, _ = self.ledger.read_events()
        stalled = None
        for event in events:
            name, payload = event.get("event"), event.get("payload") or {}
            if name == STALL and payload.get("action") == STOP:
                stalled = payload
            elif closes_run(event):
                stalled = None
        if stalled is None:
            return None
        return ("the run stalled: %s settling wave(s) without a closed ticket, a finding, or goal progress, and the radius is "
                "strict, so it stopped" % stalled.get("waves"))

    def _rests_before_the_end(self, reason, words):
        """Whether the run goes on before it ends `reason`: its drawings first (ticket 100), then its run-end gates and, at
        an end of the stopping rule, their scope-downs (ticket 103). Said once for each thing the end waits on."""
        if self._draws_before_the_end(drawings.RUN_END):
            waits = "its drawings are done"
        elif self._gates_before_the_end(reason):
            waits = "its run-end gates and their scope-downs are done"
        else:
            waits = self._judges_the_order(reason)  # then, under `autonomous`, the decider's paper order (ticket 120)
            if waits is None:
                return False
        if self._said_resting != (reason, waits):
            self.say("  %s; the run ends once %s" % (words, waits))
        self._resting = reason
        self._said_resting = (reason, waits)
        return True

    # --- the run-end gates (decision 17; ticket 103) ---

    def _gates_before_the_end(self, reason):
        """The run-end gates after the drawings: whether the run goes on before it ends `reason`.

        At an end of the stopping rule the scope-downs the gates filed run first; then the gates owed run, sampled
        verdicts before the kill argument, and the scope-downs they file continue the run. After `budget_spent` or
        `stall_strict` the gates run once and their scope-downs wait for the next run. After a stop or a switch none runs.
        The gates wait while the run holds model work, as a verdict does, and at an end of the rule while a verdict on
        Fable waits on the hold, which this run does not take the gates again for until it ends. A gate nobody could take
        is said and passed over: it is no reason to hold the run's end. At most `run_end.MAX_ROUNDS` kill arguments are
        taken in one run: after the last, its scope-downs wait for the next run, as after `budget_spent`.
        """
        from wayline import run_end
        if not run_end.runs_gates(reason):
            return False
        events, _ = self.ledger.read_events()
        rounds = run_end.rounds(events)
        scoped = run_end.continues(reason) and rounds < run_end.MAX_ROUNDS
        if scoped and self._scope_downs_owed() and not self._pass_owes_its_kill():
            return True
        if rounds >= run_end.MAX_ROUNDS:
            if self._said_gates != "rounds":
                self.say("  the kill argument ran %d times in this run; the run ends, and what it left standing is marked and "
                         "waits for the next run" % rounds)
                self._said_gates = "rounds"
            return False
        if self._gates_held and self.view.hold is not None and not self._falls_back():
            return scoped  # a gate waits on Fable's held window: nothing to take again until it lifts
        self._gates_held = False
        if not any(key.kind in RUN_END_SLOTS for key in self.in_slots):
            self._render_general_report()  # the gates read the report as the ledger stands now, this wave's work included
            if not run_end.pending(self.project):
                return False
        if self._holds_sessions():
            return True  # model work waits on the pause, the stop, or pacing; the gates are taken once it allows
        try:
            self._gates_held = self._take_gates(run_end, self._falls_back())
        except gates.UsageLimited as refused:
            self._pause(refused.limit, "the run-end gates")
            return True
        if any(key.kind in RUN_END_SLOTS for key in self.in_slots):
            return True  # the gates' sessions run beside the wave in verdict slots (ticket 129); later waves carry them
        if not run_end.continues(reason) or run_end.rounds(self.ledger.read_events()[0]) >= run_end.MAX_ROUNDS:
            return False
        return self._gates_held or bool(self._scope_downs_owed())

    def _take_gates(self, run_end, fall_back, result=None):
        """Open the run-end gates' sessions in verdict slots (ticket 129): the sampled claim verdicts first, each in a slot of
        its own as slots come free, then the kill argument's two threads, once no claim is owed or being judged. Whether a
        gate waits on Fable's weekly window.

        The claims are drawn (and their sentences classified, a haiku batch taken here) only while none is being judged;
        whether a claim's verdict falls back is decided once for the draw, as `wayline report --verify` does. The kill
        argument is told this wave's answer when it falls back, and otherwise has the journal decide. A gate that cannot
        be taken is said and passed over; a claim drawn and not judged is owed at the next end.
        """
        from wayline import provenance
        running = {key.kind for key in self.in_slots}
        text = run_end.report_text(self.project)
        waiting = False
        if text is not None and KILL_SLOT not in running:
            try:
                owed, drawn = run_end.owed_claims(self.project, text, provenance.REPORT_PATH, harness_root=self.harness_root,
                                                  policy=self.policy, classifier=self.classifier)
            except gates.UsageLimited:
                raise
            except SESSION_FAILURES as failure:
                self.say("  the run-end gates: the sampled verdicts could not be taken: %s; the claims drawn are owed at the "
                         "next end" % failure)
                owed, drawn = [], {"waiting": [], "new": 0, "sampled": 0}
            owed = [item for item in owed if item.subject not in self._passed_over]
            waiting = bool(drawn["waiting"])
            if drawn["new"]:
                self.say("  the run-end gates: %d claim(s) never sampled, %d drawn%s" % (
                    drawn["new"], drawn["sampled"],
                    "; %d wait for Fable's weekly window" % len(drawn["waiting"]) if drawn["waiting"] else ""))
            for item in owed:
                key = SlotKey(CLAIM_SLOT, item.subject)
                if key in self.in_slots:
                    continue
                if not self._may_open_slot():
                    break
                self._launch_claim(key, item, result)
            if owed or any(key.kind == CLAIM_SLOT for key in self.in_slots):
                return waiting  # the kill argument reads the report the sampled verdicts left
        if KILL_SLOT in running or not self._may_open_slot() or run_end.kill_owed(self.project) in self._passed_over:
            return waiting
        key = SlotKey(KILL_SLOT, "report")
        tree = None
        try:
            tree = self._fixed_tree(key, run_end.kill_paths(self.project))
            gate = run_end.kill_steps(self.project, harness_root=self.harness_root, policy=self.policy,
                                      fall_back=True if fall_back else None, cwd=tree)
        except gates.FableHeld as refused:
            self._remove_tree(tree)
            self.say("  the kill argument on REPORT.md waits: %s" % refused)
            return True
        except gates.UsageLimited:
            self._remove_tree(tree)
            raise
        except SESSION_FAILURES as failure:
            self._remove_tree(tree)
            self._passed_over.add(run_end.kill_owed(self.project))
            self.say("  the run-end gates: the kill argument on REPORT.md could not be taken: %s" % failure)
            return waiting
        if gate is None:
            self._remove_tree(tree)
            return waiting
        key = SlotKey(KILL_SLOT, gate.subject)
        try:
            session = gate.memo_session()
        except SESSION_FAILURES as failure:
            self._remove_tree(tree)
            self._passed_over.add(gate.subject)
            self.say("  the run-end gates: the kill argument on REPORT.md could not be taken: %s" % failure)
            return waiting
        self._open_slot(_SlotSession(key, "the kill argument on REPORT.md", session, self._carry_kill, step=KILL_MEMO_STEP,
                                     fall_back=bool(fall_back), tree=tree, state=gate, busy=(gate.run_dir,)))
        return waiting

    def _pass_owes_its_kill(self):
        """Whether a pass of the run-end gates is under way and still owes its kill argument (ticket 129).

        A pass is what only the run-end gates journal: it begins with a sampled claim verdict's or the kill argument's own
        `slot_session` in this run, and ends when the kill argument's session ends or the run does. While one is under way
        and the report owes a kill argument not passed over, the pass runs to it, as when the gates were taken in one wave,
        before the scope-downs it filed hold the gates. Read from the journal, so a restart finishes the pass its conductor
        began; claim verdicts another command journals (`wayline report --verify`) begin none.
        """
        from wayline import run_end
        if any(key.kind in RUN_END_SLOTS for key in self.in_slots):
            return True
        events, _ = self.ledger.read_events()
        under_way = False
        for event in events:
            name, payload = event.get("event"), event.get("payload") or {}
            if ends_run(event):
                under_way = False
            elif name == SLOT_SESSION and payload.get("kind") in RUN_END_SLOTS:
                if payload.get("action") == SLOT_LAUNCHED:
                    under_way = True
                elif payload.get("action") == SLOT_ENDED and payload.get("kind") == KILL_SLOT:
                    under_way = payload.get("step") == KILL_MEMO_STEP and payload.get("reason") == SLOT_CARRIED
        if not under_way:
            return False
        owed = run_end.kill_owed(self.project, events)
        return owed is not None and owed not in self._passed_over

    def _launch_claim(self, key, item, result, run_dir=None, tree=None):
        """One sampled claim's verdict opened in a verdict slot, reading a fixed tree of the artifacts it cites (ticket 129);
        with `run_dir`, the slot a restart re-adopts, returned unopened."""
        from wayline import provenance
        slot = _SlotSession(key, "the claim verdict on %s" % item.subject, None, self._carry_claim, step=gates.CLAIM_SUPPORT,
                            fall_back=bool(item.fall_back), state=item)
        try:
            slot.tree = tree if run_dir is not None else self._fixed_tree(key, item.paths)
            slot.session = gates.VerdictSession(provenance.CLAIM, item.subject, item.question, item.paths, provenance.CLAIM_SCOPE,
                                                project=self.project, author_model=item.author, verdict_type=gates.CLAIM_SUPPORT,
                                                harness_root=self.harness_root, policy=self.policy, fall_back=item.fall_back,
                                                told=item.told, cwd=slot.tree, run_dir=run_dir)
        except SESSION_FAILURES as failure:
            if run_dir is None:
                self._remove_tree(slot.tree)
            self._carry_at_once(slot, failure, result)
            return None
        slot.busy = (Path(slot.session.request.env["WAYLINE_RUN"]),)
        return slot if run_dir is not None else self._open_slot(slot)

    def _carry_claim(self, slot, answer, result):
        """A sampled claim's verdict: journaled once, and a failing claim's scope-down filed (ticket 103), at its carry."""
        item = slot.state
        if self._held_or_limited(answer, slot.what):
            return None
        if isinstance(answer, BaseException):
            self._passed_over.add(item.subject)
            self.say("  the run-end gates: the claim verdict on %s could not be taken: %s; it is passed over, and owed at the next end"
                     % (item.subject, answer))
            return None
        self._journal_once(answer)
        outcome = {"passed": [], "failed": [], "tickets": [], "fell_back": []}
        item.take(answer, outcome)
        self._heard_verdict(answer, slot.what)
        self.say("  the run-end gates: the claim verdict on %s %s%s" % (
            item.subject, "passed" if answer.passed else "failed",
            "; scope-down ticket(s) %s" % ", ".join(map(str, outcome["tickets"])) if outcome["tickets"] else ""))
        return None

    def _carry_kill(self, slot, answer, result):
        """The kill argument's threads in one slot (ticket 129): the memo, then the adjudication, which is journaled once
        and, on a fail, files the scope-down."""
        gate = slot.state
        if self._held_or_limited(answer, slot.what):
            return None
        if isinstance(answer, BaseException):
            self._passed_over.add(gate.subject)
            self.say("  the run-end gates: the kill argument on REPORT.md could not be taken: %s; it is passed over" % answer)
            return None
        if slot.step == KILL_MEMO_STEP:
            try:
                return gate.adjudication_session(answer), KILL_ADJUDICATION_STEP
            except SESSION_FAILURES as failure:
                self._passed_over.add(gate.subject)
                self.say("  the run-end gates: the kill argument on REPORT.md could not be taken: %s; it is passed over" % failure)
                return None
        journaled = self._journaled(answer)
        gate.conclude(answer, self.ledger, journal=not journaled)
        self._tail()
        self.say("  the run-end gates: the kill argument on REPORT.md %s on %s (session %s)" % (
            "passed" if answer.passed else "failed", answer.model or "an unnamed model", answer.session_id or "unknown"))
        self._heard_verdict(answer, slot.what)
        if not answer.passed:
            self._render_general_report()
        return None

    def _scope_downs_owed(self):
        """The run-end gates' scope-downs this run still finishes: running, in flight, owed a verdict, failed and waiting
        on a step, or open on the frontier."""
        from wayline import run_end
        frontier = {entry["id"] for entry in tickets.frontier(self._graph())}
        judged = self._in_verdicts()
        stepping = set(self._owed_steps())
        return [fields["id"] for fields in run_end.scope_downs(self.project)
                if fields["status"] == "running" or fields["id"] in self.flight or fields["id"] in judged
                or fields["id"] in stepping or (fields["status"] == "open" and fields["id"] in frontier)]

    # --- the decider orders the paper under `autonomous` (decision 17; ticket 120) ---

    def _judges_the_order(self, end):
        """At an end of the stopping rule, after the drawings and the run-end gates: what the end waits on for the paper
        order, or None once the run may end.

        Under `autonomous`, with the setup's yes, once per end (`paper_judge.considered`): code's checks first, and a
        failing one is journaled and launches nothing; then one decider session, which orders the paper or says why not.
        An order rests the run on it, and its run ends as `end` once the paper is made. The session waits on the pause,
        the stop, or pacing like any model work, and a usage window that refused it pauses the run.
        """
        from wayline import paper_judge
        waits = "the decider has judged the paper order"
        what = "the decider on the paper order"
        try:
            events, _ = self.ledger.read_events()
            if not paper_judge.considered(self.project, end, events):
                return None
            failed = paper_judge.checks(self.project, events)  # code's, with no model call: never held
            if failed:
                paper_judge.record_held(self.project, end, failed)
                self.say("  the decider does not judge the paper order: %s" % "; ".join(item["said"] for item in failed))
                return None
            # The session waits on the pause, the stop, pacing, and the hold on Fable's weekly window while the consent
            # waits, as every launch of the decider does.
            if self._holds_sessions():
                return waits
            on_fable = decider.decides_on_fable(self.policy) and self._fable_held()
            falls_back = on_fable and self._falls_back()
            if on_fable and not falls_back:
                self._held_back(what)
                return waits
            judged = paper_judge.judge(self.project, end, harness_root=self.harness_root, policy=self.policy,
                                       fall_back=falls_back, say=self.say)
        except gates.FableHeld:
            self._held_back(what)
            return waits
        except gates.UsageLimited as refused:
            self._pause(refused.limit, what)
            return waits
        except (ValueError, OSError) as failure:
            self.say("  the paper order was not judged: %s; the run ends without it" % failure)
            return None
        self._tail()
        return "the paper the decider ordered is made" if judged["ordered"] else None

    def _decider_chooses(self, order):
        """Once the builds of the decider's order settled: its pick among the writer's titles and the paper's other
        alternatives (ticket 120), under the hold on Fable's weekly window as any decider launch. One that cannot be taken
        is said and the writer's own choices stand; a usage window that refused it pauses the run as well."""
        from wayline import paper_judge
        what = "the decider on paper order %s's alternatives" % order.get("order")
        on_fable = decider.decides_on_fable(self.policy) and self._fable_held()
        falls_back = on_fable and self._falls_back()
        if on_fable and not falls_back:
            self.say("  %s waits on Fable's weekly window, held; the writer's own choices stand" % what)
            return
        try:
            paper_judge.choose_alternatives(self.project, order, harness_root=self.harness_root, policy=self.policy,
                                            fall_back=falls_back, say=self.say)
        except gates.UsageLimited as refused:
            self._pause(refused.limit, what)
            self.say("  %s: %s; the writer's own choices stand" % (what, pacing.refusal(refused.limit)))
        except (gates.FableHeld, ValueError, OSError) as failure:
            self.say("  %s: none was picked (%s); the writer's own choices stand" % (what, failure))

    # --- the paper order (decision 17; ticket 115) ---

    def _order_ids(self):
        """The tickets a wave resting on a paper order launches: the drawings alone."""
        return {fields["id"] for fields in tickets.read_tickets(self.project) if drawings.is_drawing(fields)}

    def _order_graph(self):
        graph = self._graph()
        wanted = self._order_ids()
        graph["tickets"] = [entry for entry in graph["tickets"] if entry["id"] in wanted or entry["status"] == "running"]
        return graph

    def _say_order(self, order, words):
        if self._said_order != (order.get("order"), words):
            self.say("  paper order %s %s" % (order.get("order"), words))
            self._said_order = (order.get("order"), words)

    def _order_wave(self, result, order):
        """A wave while a paper order is open: the drawings alone launch, with the verdicts owed; then `_take_order`."""
        if not self._holds_launches():
            self._escalate(result, only=self._order_ids())
            picks = self._picks(self._order_graph())
            if picks:
                self._start(picks, result)
            self._drain_verdicts(result)
        self._take_order(result, order)

    def _take_order(self, result, order):
        """The order's rest point, step by step: the running tickets finish, the changed results are drawn, the batch is
        settled, code takes its steps (`paper_code.step`: the tag `paper-N` and its push, the stale re-runs, `code/figures/`,
        the environment, the code-to-Methods check; ticket 119), and then the paper is composed from this commit
        (`paper.compose`). A run the order started for itself ends as the last run had (`run` on the order); one that was
        going resumes at the next wave. A composition that fails closes the order as failed, said; a usage window pauses the
        run, and the order is taken after it."""
        from wayline import paper, paper_code
        drawn = self._order_ids()
        running = sorted({identifier for identifier in self.flight if identifier not in drawn}
                         | {entry["id"] for entry in self._graph()["tickets"] if entry["status"] == "running" and entry["id"] not in drawn})
        if running:
            self._say_order(order, "waits for ticket(s) %s to finish; nothing new launches" % ", ".join(map(str, running)))
            return
        if self._draws_before_the_end(drawings.ORDER):
            self._say_order(order, "draws the changed results first")
            return
        if self._in_verdicts() and self.view.hold is None:
            # A failed verdict sends its ticket back, whose findings the paper is made from; one held on Fable's spent
            # window is not waited for, or the order would wait for the window.
            self._say_order(order, "waits for the verdicts of ticket(s) %s" % ", ".join(
                str(identifier) for identifier in sorted(self._in_verdicts())))
            return
        if self.in_slots:
            # The paper's builds and their gates run in the wave (`builds.take`): only here, where nothing else moves, no
            # ticket runs and no session is in a verdict slot (ticket 129).
            self._say_order(order, "waits for the sessions in its verdict slots: %s" % ", ".join(
                slot.what for slot in self.in_slots.values()))
            return
        batch = paper.waiting_on(self.project, order)
        if batch:
            self._say_order(order, "waits on its batch %s: the owner's marks, or wayline mark %s --defaults" % (batch, batch))
            return
        if self._holds_sessions():
            return  # the writer and the gates are model work: they wait on the pause, the stop, or pacing
        from wayline import builds
        try:
            # Code's steps before the writer (ticket 119): the tag and its push, the stale results re-run at it (jobs polled
            # once a wave, so this waits across waves), the scripts behind the figures, the environment, the Methods check.
            if not paper_code.step(self.project, order, run=self.code_run, tools=self.code_tools, methods_run=self.methods_run,
                                   methods_tools=self.methods_tools, policy=self.policy, harness_root=self.harness_root, say=self.say):
                self._say_order(order, "waits for its re-runs at %s to end" % (paper_code.TAG % order["order"]))
                self._tail()
                return
            # One build per wave (ticket 117): its composition when owed, then its three gates; the order stays open
            # until a build passes or the last one it allows fails.
            built = builds.take(self.project, order, harness_root=self.harness_root, policy=self.policy, say=self.say,
                                classifier=self.classifier)
        except gates.UsageLimited as refused:
            self._pause(refused.limit, "the paper's writer or its gates")
            return
        except gates.FableHeld:
            self._say_order(order, "waits for its gates on Fable's weekly window")
            return
        except (paper.PaperError, paper_code.PaperCodeError, gates.GateError, worker.LaunchError, worker.RoleError, ValueError, OSError) as failure:
            self.say("  paper order %s failed: %s" % (order.get("order"), failure))
            paper.fail(self.project, order, str(failure))
            builds.closing_note(self.project, "Paper order %s failed: %s. No further build was made or gated." % (
                order.get("order"), " ".join(str(failure).split())))
            ended = "failed: %s; nothing under research/paper/ changed" % failure
        else:
            self._tail()
            if built["outcome"] == builds.NEXT:
                return  # the next build is the next wave's
            if built["outcome"] == builds.NOT_PASSED:
                self._not_passed(order, built)
            if order.get("by") == "decider":
                self._decider_chooses(order)  # the title and the alternatives, before the paper is compiled (ticket 120)
            made = self._compile(order)
            ended = "composed%s: research/paper/PAPER.md says what was made%s" % (
                ", its gates not passed" if built["outcome"] == builds.NOT_PASSED else "",
                "; compiled as %s" % ", ".join(made) if made else "")
        # The order's end reaches the owner outside `autonomous` (ticket 121); `notify.holds` keeps it there otherwise.
        self.notify(notify.PAPER_ENDED, "%s: paper order %s %s" % (self.project.name, order.get("order"), ended), self.project, None)
        self._tail()
        if order.get("run"):
            self.ledger.append_event(RUN_ENDED, {"reason": order["run"]})
            result.ended, result.reason = True, order["run"]

    def _not_passed(self, order, built):
        """A paper whose last build failed (ticket 117): the owner chooses three more builds, keeping it, or the points as
        objectives. Under `interactive` and `checkpoints` the owner is told; under `autonomous` the paper stops under the
        account's "Waiting on you", and nothing is asked."""
        from wayline import builds
        words = ("%s: the paper (paper order %s) is not passed after build %d, with %d point(s) standing in "
                 "research/paper/PAPER.md; choose %s, %s, or %s" % (self.project.name, order.get("order"), built["build"],
                                                                    len(built["points"]), builds.CHOICES[builds.MORE],
                                                                    builds.CHOICES[builds.KEEP], builds.CHOICES[builds.OBJECTIVES]))
        if read_harness(self.project).get("autonomy") == "autonomous":
            self.say("  %s: it waits under \"Waiting on you\"" % words)
            return
        self.say("  " + words)
        self.notify(decisions.DECISION, words, self.project, None)

    def _compile(self, order):
        """Once the paper is composed: the scout's last retry and the order's compilations (ticket 118), code alone but for
        one fitting session when the paper exceeds a venue's limit. A compilation that cannot be made is said and never
        fails the order, whose paper stands. Returns the names of the compilations made, each with its outcome."""
        from wayline import compilations

        try:
            done = compilations.after_order(self.project, order, harness_root=self.harness_root, policy=self.policy,
                                            fetcher=self.scout_fetcher, say=self.say, beat=self._moves)  # a build of several minutes is the wave's work
        except (compilations.CompilationError, ValueError, OSError) as failure:
            self.say("  paper order %s: the compilations could not be made: %s" % (order.get("order"), failure))
            return []
        return ["%s (%s)" % (made["name"], made["outcome"]) for made in done["compilations"]]

    # --- drawings at rest points (decision 17; ticket 100) ---

    def _resting_on_rule_end(self, result):
        """Whether this wave runs only what is owed before an end (drawings, the gates' scope-downs): `_rule_ends` decides."""
        self._resting = None
        if self._rule_ends(result):
            return False
        return self._resting is not None

    def _rest_ids(self):
        """The tickets a wave resting on an end launches: its drawings, and at an end of the rule the gates' scope-downs."""
        from wayline import run_end
        scoped = run_end.continues(self._resting)
        return {fields["id"] for fields in tickets.read_tickets(self.project)
                if drawings.is_drawing(fields) or (scoped and run_end.is_scope_down(fields))}

    def _rest_graph(self):
        """The graph with only the tickets a wave resting on an end launches, and what runs. An open one stays only while
        the whole graph has it on its frontier: an ask of the owner's or code's blocking every ticket holds a drawing and a
        scope-down here as everywhere, which the graph cut down to them would forget (ticket 137)."""
        graph = self._graph()
        wanted = self._rest_ids()
        ready = {entry["id"] for entry in tickets.frontier(graph)}
        graph["tickets"] = [entry for entry in graph["tickets"] if entry["status"] == "running"
                            or (entry["id"] in wanted and (entry["status"] != "open" or entry["id"] in ready))]
        return graph

    def _drawings_owed(self):
        """The drawing tickets this run still finishes: running, in flight, failed and waiting on their resume, or open
        on the frontier. An open one a decision holds off the frontier (one blocking all) waits for the owner's answer
        and keeps no run going, or the run would neither end nor pause."""
        frontier = {entry["id"] for entry in tickets.frontier(self._graph())}
        owed = []
        for fields in tickets.read_tickets(self.project):
            if not drawings.is_drawing(fields):
                continue
            known = self.view.tickets.get(fields["id"])
            if fields["status"] == "running" or fields["id"] in self.flight \
                    or (fields["status"] == "open" and fields["id"] in frontier) \
                    or (fields["status"] == "failed" and known is not None and known.step == RESUME):
                owed.append(fields["id"])
        return owed

    def _plotting_python(self, ticket=None):
        """The interpreter a drawing is drawn and rerun in, or a test's (ticket 102).

        The drawing `ticket`'s own library, the one it was opened in; with no ticket, the library `harness.json` names now,
        which the next drawings open in.
        """
        if self.drawing_python is drawings.TOOLS_PYTHON:
            from wayline import plotting
            if ticket is not None:
                return plotting.interpreter(drawings.library_of(self.project, ticket))
            return plotting.interpreter(plotting.setting(read_harness(self.project)))
        return self.drawing_python

    def _draws_before_the_end(self, rest):
        """At a rest point, open the drawings of every changed result; whether any drawing is owed now (ticket 100).

        A drawing is drawn and accepted in the tools venv's Python, so with no `matplotlib` recorded none is opened, and
        that is said once. A drawing that fails to open is said and passed over: the rest point is no reason to hold the
        run's end.
        """
        opened = []
        if self._plotting_python() is None:
            if not self._said_no_plotting:
                self.say("  the results are not drawn at this rest point: tools.json records no tools for the plotting library "
                         "(wayline switch --plotting, or wayline tools install), and a drawing is drawn and rerun in them")
                self._said_no_plotting = True
        else:
            try:
                opened = drawings.open_drawings(self.project, rest)
            except (drawings.DrawingError, tickets.TicketError, ValueError, OSError) as failure:
                self.say("  the drawings of this rest point could not be opened: %s" % failure)
        if opened:
            self._tail()
            self.say("  a rest point (%s): drawing ticket(s) %s opened" % (rest, ", ".join(str(identifier) for identifier in opened)))
        return bool(self._drawings_owed())

    def _decider_takes_the_frontier(self, autonomy, decider):
        """Whether the decider will take this empty frontier's asks and the run go on: then it is no rest point (ticket 100).

        Under `autonomous` with a decider, an objective the stopping rule waits on is asked about (`_empty_frontier`), and
        the decider answers in the run; the results are drawn when the run truly comes to rest.
        """
        if autonomy != schedule.AUTONOMOUS or not decider:
            return False
        harness = self._harness_for_rule()
        if harness is None:
            return False
        rule = stopping.rule_of(harness)
        return rule != stopping.FRONTIER and bool(stopping.waited(rule, self._objective_records() or []))

    def _rest_point(self, autonomy, decider):
        """The rest point an empty frontier is: a checkpoint pause under `checkpoints` when a decision ticket waits for
        the owner, else a run end."""
        if autonomy == CHECKPOINTS:
            graph = self._graph()
            if any(schedule.awaits_owner(entry, autonomy, decider) for entry in tickets.frontier(graph)):
                return drawings.CHECKPOINT
        return drawings.RUN_END

    def _place_jobs(self, result):
        """Launch as many pending jobs of the owed tickets as the free-slot rule places; journal why the others wait."""
        owed = self._owed_jobs()
        wanted = {job for _, jobs in owed.values() for job in jobs}
        if not wanted:
            return
        records = self._job_records()
        pending = [record for record in records if record["id"] in wanted and record.get("status") == "pending"]
        if not pending:
            return
        running = [record for record in records if record.get("status") == "running"]
        try:
            readings = self._read_readings()
        except (resources.ResourceError, OSError, ValueError) as failure:
            self.say("  the machine could not be read (%s); %d job(s) wait" % (failure, len(pending)))
            return
        requests = {}
        for record in pending:
            ticket, _ = self._ticket(record["ticket"])
            requests[record["id"]] = resources.job_request(record, ticket.get("resources"))
        jobs_policy = self.policy.get("jobs") or {}
        placements, waiting = resources.place_jobs(
            pending, running, readings, requests,
            util_threshold=jobs_policy.get("gpu_util_free_below", resources.DEFAULT_GPU_UTIL_FREE_BELOW))
        by_id = {record["id"]: record for record in pending}
        for job, reason in sorted(waiting.items()):
            never = resources.never_fits(requests[job], readings)
            if never is not None and self._is_owed(by_id[job]):
                waiting.pop(job)
                self._runner().write(dict(self._runner().read(job) or by_id[job], status="failed"))
                self._job_failed(by_id[job], never, "")
                self._tail()
                self._fail_jobs(by_id[job]["ticket"], self._owed_jobs()[by_id[job]["ticket"]],
                                "job %s can never be placed: %s" % (job, never), result)
        for placement in placements:
            current = self._runner().read(placement.job)
            if current is None or current.get("status") != "pending" or not self._is_owed(current):
                continue  # its ticket failed a moment ago, and the job was cancelled with it
            # With the GPU memory a job declared (ticket 140), which the next placement reads its card as shared by.
            record = dict(by_id[placement.job], devices=placement.devices())
            if self._launch_job(record, resources.effective_overrides(record), {}, placement.gpu_indices) is not None:
                self.say("  job %s (ticket %d) launched on %s, cores %s" % (
                    placement.job, record["ticket"], "GPU %s" % ",".join(map(str, placement.gpu_indices)) if placement.gpu_indices else "no GPU",
                    resources._range_text(placement.cores)))
        for job, reason in sorted(waiting.items()):
            if job not in self._owed_ids():
                continue
            if _waiting_kind((self.view.jobs.get(job) or {}).get("waiting")) == _waiting_kind(reason):
                continue  # the same wait, whatever the load or the free RAM reads this wave
            self.ledger.append_event(JOB_WAITING, {"job": job, "ticket": by_id[job]["ticket"], "reason": reason},
                                     ticket=by_id[job]["ticket"], job=job)
            self.say("  job %s (ticket %d) waits: %s" % (job, by_id[job]["ticket"], reason))
        self._tail()

    def _owed_ids(self):
        return {job for _, jobs in self._owed_jobs().values() for job in jobs}

    def _is_owed(self, record):
        """Whether a job file belongs to a ticket still owed its jobs, as the view says now."""
        owed = self._owed_jobs().get(record.get("ticket"))
        return owed is not None and record.get("id") in owed[1]

    def _read_readings(self):
        """The machine as the free-slot rule reads it: `self.readings()` when a test set one, else `resources.read_readings`."""
        if self.readings is not None:
            return self.readings()
        jobs_policy = self.policy.get("jobs") or {}
        return resources.read_readings(read_harness(self.project),
                                       gpu_util_samples=jobs_policy.get("gpu_util_samples", resources.DEFAULT_GPU_UTIL_SAMPLES))

    def _cancel_jobs(self, identifier):
        """End every job of a cancelled or rerun ticket that is still on the machine or waiting to be."""
        for record in self._job_records():
            if record.get("ticket") == identifier and record.get("status") in resources.LIVE_JOB_STATUSES:
                self._runner().kill(resources.handle_for(record))
                self.say("  job %s of ticket %d cancelled" % (record["id"], identifier))

    # --- the worker outcome (BRIEF 9.1) ---

    def _advance(self, attempt):
        """Carry a returned session through the outcome (BRIEF 9.1): `done`, `running`, `failed`, or `session`.

        `attempt.stage` is the gate the session answers. A launch's result is validated and acted
        on, and an invalid one is resumed once with the error; the machine acceptance runs in the
        worktree, and a failure is resumed once with the output. A session answering one of those
        resumes continues from its gate, which is also where a restarted conductor picks an attempt
        up. `session` means a new session started, or waits to, and the attempt stays in flight.
        """
        if not attempt.result_journaled:
            self._journal_result(attempt)
            attempt.result_journaled = True
            wrong_model = self._model_that_ran(attempt)
            if wrong_model is not None:
                return wrong_model  # the session did not run on the rung's model (decision 16): no gate, no resume
        if attempt.integrating:
            attempt.integrating = False
            return self._finish(attempt)
        problem = self._invalid(attempt)
        if attempt.stage == ACCEPTANCE_FAILED:
            if problem is not None:
                self._fail(attempt, "the resumed session returned no usable result: %s" % problem, self._step_from(attempt.id))
                return "failed"
            # What the resumed session asked and proposed is taken, and a status other than done is acted on, as at a launch.
            carried = self._act_on(attempt)
            if carried not in ("done", RUNNING):
                return carried
            record = self._accept(attempt, "worktree", attempt.worktree)
            if not record["pass"]:
                reason = "the machine acceptance still failed in the worktree after one resume"
                if drawings.is_drawing(attempt.ticket):
                    reason += ":\n" + _failures(record["results"])  # what the account lists of a drawing that failed (ticket 100)
                self._fail(attempt, reason, self._step_from(attempt.id))
                return "failed"
        else:
            if problem is not None:
                if attempt.stage in (INVALID_RESULT, TIMEOUT):
                    self._fail(attempt, "the result was still unusable after one resume: %s" % problem, self._step_from(attempt.id))
                    return "failed"
                return self._want_resume(attempt, INVALID_RESULT, RESUME_INVALID % problem)
            carried = self._act_on(attempt)
            if carried not in ("done", RUNNING):
                return carried
            record = self._accept(attempt, "worktree", attempt.worktree)
            if not record["pass"]:
                return self._want_resume(attempt, ACCEPTANCE_FAILED, RESUME_ACCEPTANCE % _failures(record["results"]))
        return self._finish(attempt)

    def _finish(self, attempt):
        """The branch's commits integrated and the ticket closed: `done`, `failed`, or `session` while the integrator waits."""
        self._stop_integrator(attempt)
        running = attempt.result.get("status") == "running"
        if running:
            problem = self._jobs_problem(attempt)
            if problem is not None:
                self._fail(attempt, problem, self._next_step(attempt))
                return "failed"
        if not self._committed(attempt):
            return "failed"
        judgment = None
        if not running:  # a running result is judged once its jobs have written the seeds
            judgment = self._keep_if_better(attempt, attempt.worktree, attempt.ticket.get("outputs"),
                                            lambda reason: self._fail(attempt, reason, self._next_step(attempt)))
            if judgment == "failed":
                return "failed"
            if judgment is not None and not judgment.kept:
                self._journal_judgment(attempt, judgment)
                attempt.worktree = self._set_aside_discarded(attempt.id, attempt.number) or attempt.worktree
                self._close(attempt, discarded=judgment)
                return "done"
        record = self._change_record(attempt.id, attempt.ticket)
        if record is not None:
            # A harness ticket's fixture fails on the old subject and passes on the change before it is integrated (ticket 45).
            proven = self._prove(attempt, record)
            if proven is not True:
                return proven
            if record["scope_kind"] == "global":
                return self._finish_global(attempt, record)
        outcome = self._integrate(attempt)
        if record is not None and outcome == "done":
            from wayline import changes
            changes.set_status(self.project, record["id"], "applied")
        if outcome == "done" and running:
            self._leave_running(attempt)  # its passages wait for its jobs: written when they close and the change is kept
            return "running"
        if judgment is not None and outcome in ("done", "failed"):
            # A change judged better is kept only once it is on `main`; one whose integration failed was not kept.
            self._journal_judgment(attempt, judgment, kept=outcome == "done")
        if outcome == "done":
            self._close(attempt)
        return outcome

    def _invalid(self, attempt):
        """Why the envelope is not a result the conductor can act on, or None when it is one."""
        if attempt.envelope is None:
            return "the worker was never launched"
        if not attempt.envelope.valid:
            return "; ".join(attempt.envelope.errors) or "the session returned no structured result"
        returned = attempt.result.get("ticket_id")
        if returned != attempt.id:
            return "the result carries ticket_id %r, and this is ticket %d" % (returned, attempt.id)
        return None

    def _journal_result(self, attempt):
        envelope = attempt.envelope
        payload = {
            "ticket": attempt.id, "attempt": attempt.number, "session_id": attempt.session_id,
            "status": attempt.result.get("status"), "turns": envelope.num_turns,
            "duration_ms": envelope.duration_ms, "usage": envelope.usage,
            "permission_denials": envelope.permission_denials, "valid": self._invalid(attempt) is None,
        }
        if attempt.result.get("status") == "running":
            payload["jobs"] = [str(job) for job in attempt.result.get("jobs") or []]
        asked = self._launched_on(attempt)
        if asked is not None and worker.not_served(envelope) is None and not worker.ran_as_asked(asked, envelope):
            # The model that ran, when it was not the rung's (decision 16); a not-served refusal ran no model at all,
            # and its `modelUsage` holds only the Haiku preflight, so that failure names no model here.
            payload["model_ran"] = worker.model_ran(envelope)
        self.ledger.append_event(TICKET_RESULT, payload, ticket=attempt.id, session_id=attempt.session_id)

    @staticmethod
    def _launched_on(attempt):
        """The model this attempt's session was launched with: its request's, else its tier's; None when neither is known."""
        if attempt.request is not None:
            return attempt.request.model
        return attempt.tier.model if attempt.tier is not None else None

    def _model_that_ran(self, attempt):
        """`failed` when the session did not run on the model it was launched with, None when it did (decision 16).

        Neither failure is one a resume could mend, so both skip the ladder's resume and take the rung above it.
        A model name the subscription does not serve comes back as a 404 that spent no window and no turn: the
        rung is held and the owner asked (`_hold_rung`), because a policy naming a dead model needs an edit no
        conductor can make, while the rest of the run goes on at other rungs. A result whose `modelUsage` names
        no model of the rung's ran somewhere nobody asked for, which with the legacy remap off means a fallback
        or a remap; its `ticket_result` carries the model that ran.
        """
        envelope, asked = attempt.envelope, self._launched_on(attempt)
        if envelope is None or asked is None:
            return None
        refused = worker.not_served(envelope)
        if refused is not None:
            # A drawing runs on the plotter's tier and a `lit` ticket on the surveyor's, no rung of the ladder, so there is no
            # rung to hold: the drawing fails with no step, and the `lit` ticket takes the escalation chain's next one.
            held = None if _role_model(self.policy, attempt.ticket) is not None else self._hold_rung(attempt, refused)
            ruled = attempt.tier is not None and attempt.tier.rung is not None  # a role's own tier holds no rung
            self._fail(attempt, "model_not_served: the subscription does not serve %s, the model this launch named%s; "
                                "the attempt is not retried%s%s"
                       % (refused, " at rung %s" % attempt.tier.rung if ruled else "",
                          " and launches at that rung are held" if ruled else "",
                          " until decision ticket %d is answered" % held if held else ""),
                       # Straight to the tier up, skipping the split: a rung naming a model nobody serves is a policy
                       # typo, and re-cutting the ticket would spend the planner on it. A tier up onto a held rung waits.
                       # A `lit` ticket has no tier up, and its typo is in `policy.roles.surveyor`: a person fixes it.
                       NEEDS_HUMAN if _is_lit(attempt.ticket) else self._step_from(attempt.id, start=TIER_UP))
            return "failed"
        if worker.ran_as_asked(asked, envelope):
            return None
        self._fail(attempt, "model_mismatch: the launch named %s and the result says %s ran; the work is not what the "
                            "rung asked for, and the attempt is not resumed"
                   % (asked, worker.model_ran(envelope) or "another model"),
                   # As for a refusal: neither failure says anything about the work, so the split, which makes the
                   # work smaller, is skipped and the ladder goes straight to the tier up.
                   self._step_from(attempt.id, start=TIER_UP))
        return "failed"

    def _hold_rung(self, attempt, refused):
        """Hold every launch at the rung whose model the subscription refused, by asking the owner (decision 16).

        The hold is the open decision ticket: `View.held_rungs` reads it back from the journal, so a restarted
        conductor holds what a running one does and an answer lifts it. One ticket per held rung: a second
        refusal at a rung already held opens nothing, and `open_decision`'s origin finishes one a crash left
        half written. Returns the decision ticket's id, or None when there is nothing to hold or it could not
        be opened, which leaves the failure itself as the record.
        """
        rung = attempt.tier.rung if attempt.tier is not None else None
        if rung is None:
            self.say("  ticket %d named a model the subscription does not serve (%s), and no rung to hold" % (attempt.id, refused))
            return None
        self._tail()
        held = self.view.held_rungs().get(rung)
        if held is not None:
            self.say("  ticket %d met rung r%d's unserved model again; decision ticket %d already holds that rung" % (attempt.id, rung, held))
            return held
        try:
            report = decisions.open_not_served(self.project, rung, attempt.tier.model, refused,
                                               attempt.id, attempt.number, notify=self.notify)
        except (ValueError, OSError) as failure:
            self.say("  the ask about rung r%d's unserved model could not be opened: %s" % (rung, failure))
            return None
        self._tail()
        self.say("  rung r%d names %s, which this subscription does not serve: launches at that rung are held and "
                 "decision ticket %d asks the owner to edit the policy" % (rung, refused, report["ticket"]))
        return report["ticket"]

    def _want_resume(self, attempt, stage, message):
        """Spend a gate's one resume (BRIEF 9.1): now, or as soon as the run may start model work."""
        if not attempt.session_id:
            self._fail(attempt, "there is no session id to resume: %s"
                       % "; ".join(attempt.envelope.errors or ["the session never started"]), self._step_from(attempt.id))
            return "failed"
        if stage == ACCEPTANCE_FAILED:
            # The chain's first step (ticket 38): the failure is journaled with `next: resume`, then the session is resumed.
            self.ledger.append_event(TICKET_FAILED, {"ticket": attempt.id, "attempt": attempt.number,
                                                     "reason": "the machine acceptance failed in the worktree", "next": RESUME},
                                     ticket=attempt.id, session_id=attempt.session_id)
            self._tail()
        attempt.want = _Want(stage, message)
        self._start_wanted(attempt)
        return "session"

    def _start_wanted(self, attempt):
        """Start the session an attempt waits for, unless the run holds model work or the hold holds it on Fable.

        A session is a worker like any launch, so it also waits for a free worker slot when every slot
        is taken (ticket 59), as the escalation chain's resume does; the wait is said once and the session starts
        at the first wave with a free slot. It waits at `per_window_worker_budget` the same way (ticket 144), until the
        oldest launch leaves the five hours.

        Under the fallback consent `auto` the hold holds nothing back: a session it would keep waiting on
        Fable starts as a fresh Opus session in the same attempt instead (`_fall_back_session`). Returns
        True when it started the session, `FALLEN_BACK` when a fresh Opus session took its place, and
        False when nothing started.
        """
        if attempt.want is None or attempt.want.stage == INTEGRATE or self._holds_launches():
            return False  # an integration is carried again by `_poll`, not started as a session
        held = self._held_on_fable(attempt.request)
        if self._holds_launches() or (held and not self._falls_back()):
            # Resumed, or relaunched, on Fable once the hold ends; and the `/usage` the hold read may have said `stop`.
            if held and not self._holds_launches():
                self._held_back("ticket %d's session" % attempt.id)
            attempt.waiting_for_slot = False  # what it waits for now is the hold, and a slot's wait is said again after it
            return False
        if not self._free_slot(attempt):
            return False  # every slot is taken: it starts at the first wave one is free
        if self._launch_room() <= 0:
            attempt.waiting_for_slot = False  # what it waits for now is the cap, which `_launch_room` says
            return False
        want, attempt.want, attempt.waiting_for_slot = attempt.want, None, False
        if held:
            self._fall_back_session(attempt, want)
            attempt.begun.wait()
            return FALLEN_BACK
        if want.stage == RELAUNCH:
            self._journal_resumed(attempt, replay.WORKER_DIED)
            attempt.started = attempt.session_journaled = False
            attempt.tail = None
            self._run_session(attempt, "launch")
        else:
            self._journal_resumed(attempt, want.stage)
            if want.stage in replay.GATES:
                attempt.stage, attempt.resumed = want.stage, True
            self._run_session(attempt, "resume", want.message)
        attempt.begun.wait()
        return True

    def _fall_back_session(self, attempt, want):
        """Start a session the hold keeps waiting on Fable as a fresh Opus session in the same attempt and worktree.

        Never a resume: resuming a Fable transcript on Opus is unverified (decision 15). A session refused
        before its first turn left nothing, and is launched again on Opus. One that stopped before it
        returned (at the limit, or its worker died) left partial work in the worktree, and the prompt says
        so, with the message it was answering when it was a resume. One that returned and is owed a gate's
        resume is told it returned, and given the gate's message; the gate's one resume is spent as the
        resume would have spent it. The launched session's stream, stderr, and result are kept in
        `stopped-<n>/`, since the fresh launch writes over them, and the notes in `fallback.json`, so a
        restart that relaunches the attempt says them again. `ticket_resumed` is journaled with no session
        id, as for any relaunch in the same attempt, and the launch journals `ticket_launched` with `fallback_from`.
        """
        ran, gate = want.stage != RELAUNCH, want.stage in replay.GATES
        returned = want.stage in (INVALID_RESULT, ACCEPTANCE_FAILED)
        if ran:
            self._keep_session(attempt, "stopped")
        if gate:
            attempt.stage, attempt.resumed = want.stage, True
        attempt.session_id = None
        self._journal_resumed(attempt, want.stage if gate else replay.WORKER_DIED)
        attempt.started = attempt.session_journaled = False
        attempt.tail = None
        notes = [FALLBACK_RETURNED if returned else FALLBACK_PARTIAL] if ran else []
        last = want.message if gate else want.answering
        if ran and last:
            notes.append(FALLBACK_LAST_MESSAGE % last)
        if attempt.tier.family == pacing.FABLE:
            attempt.fallback_from, attempt.tier = attempt.tier.label, fallback_tier(self.policy, attempt.tier)
        elif not attempt.fallback_from:  # a tier no rung made, or one already moved: the rung it came from is unnamed
            attempt.fallback_from = pacing.FABLE
        if notes:
            self.ledger.write_json(self._attempt_dir(attempt).relative_to(self.ledger.research) / FALLBACK_NOTES,
                                   {"fallback_from": attempt.fallback_from, "notes": notes})
        attempt.prompt = self._prompt(attempt, notes)
        attempt.request = self._request(attempt, attempt.prompt)
        taken = ("its %s resume would run on Fable; a fresh session takes it" % want.stage if returned
                 else "its session on Fable stopped before it returned; a fresh session continues its partial work" if ran
                 else "its session on Fable never started work; it is launched again")
        self.say("  ticket %d: Fable's weekly window is spent and the fallback consent is auto; %s on %s %s, in the same attempt"
                 % (attempt.id, taken, attempt.tier.model, attempt.tier.effort))
        self._run_session(attempt, "launch")

    def _fallback_notes(self, attempt):
        """The notes a fallback launch of this attempt carried in its prompt, from `fallback.json`; () when there are none."""
        try:
            notes = json.loads((self._attempt_dir(attempt) / FALLBACK_NOTES).read_text(encoding="utf-8")).get("notes")
        except (OSError, ValueError, AttributeError):
            return ()
        return [note for note in notes if isinstance(note, str)] if isinstance(notes, list) else ()

    def _journal_resumed(self, attempt, reason):
        """`ticket_resumed` for the attempt's session, with the reason decision 2's table gives it."""
        self.ledger.append_event(TICKET_RESUMED, {
            "ticket": attempt.id, "attempt": attempt.number, "session_id": attempt.session_id, "reason": reason,
        }, ticket=attempt.id, session_id=attempt.session_id)

    def _open_requested(self, attempt):
        """Wave step 5: each of a valid result's `decision_requests` opens a decision ticket, pausing what waits on this one.

        A request the ledger refuses (a question with no text) is said aloud and left in the ticket's
        `## Result` section, where every request is written; it does not fail the work that asked it.
        """
        requests = attempt.result.get("decision_requests") or []
        if not requests:
            return
        try:
            reports = decisions.open_requested(self.project, attempt.id, attempt.number, requests, notify=self.notify)
        except (ValueError, OSError) as failure:  # a ticket the schema or the ledger refuses fails nothing the worker did
            self.say("  ticket %d asked a decision that could not be opened: %s" % (attempt.id, failure))
            return
        for report in reports:
            if report["opened"]:
                self.say("  ticket %d asked a decision: decision ticket %d, pausing %s" % (
                    attempt.id, report["ticket"],
                    "ticket(s) %s" % ", ".join(str(item) for item in report["paused"]) if report["paused"] else "no ticket yet"))

    def _admit_proposals(self, attempt):
        """Wave step 5: each of a valid result's `proposals` is admitted or parked (ticket 37).

        A proposal the ledger refuses (a launch failure of the dedup judge) is said aloud and left
        for a later wave to retry; it does not fail the work that proposed it.
        """
        requested = attempt.result.get("proposals") or []
        if not requested:
            return
        try:
            outcomes = proposals.admit_proposals(
                self.project, requested, origin_ticket=attempt.id, origin_prefix="ticket %d attempt %d" % (attempt.id, attempt.number),
                proposed_by="worker:%d" % attempt.id, policy=self.policy, harness_root=self.harness_root,
                wave_cap=self._proposal_cap, notify=self.notify)
        except gates.UsageLimited as refused:  # a refused dedup judge pauses the run rather than failing anything
            self._pause(refused.limit, "the dedup judge")
            self.say("  %s; the proposals it judged are not admitted" % refused)
            return
        except (ValueError, OSError) as failure:
            self.say("  ticket %d proposed ticket(s) that could not be admitted: %s" % (attempt.id, failure))
            return
        for outcome in outcomes:
            if outcome["outcome"] == "admitted":
                self.say("  ticket %d proposed a ticket: admitted as ticket %d" % (attempt.id, outcome["ticket"]))
            else:
                self.say("  ticket %d proposed a ticket: parked (%s)" % (attempt.id, outcome["reason"]))

    def _notify_in_background(self, event, text, project=None, ticket=None):
        """`wayline.notify.notify` on a thread of its own: hermes may take two minutes, and a wave does not wait for it.

        The notifier journals its claim before any channel runs and never raises. `settle` and the end of `run` wait
        for these threads, so what a run claimed to the owner is sent before the run returns.
        """
        thread = threading.Thread(target=notify.notify, args=(event, text), kwargs={"project": project, "ticket": ticket},
                                  name="wayline-notify")
        self.notifying = [item for item in self.notifying if item.is_alive()] + [thread]
        thread.start()
        return thread

    def _act_on(self, attempt):
        """What the result's own status asks for: `done`, `running`, or `failed` for the wave's count.

        The status is read before the acceptance is run, because only the worker can report that it
        is blocked or that it needs a person, and a ticket in either state must not spend its one
        resume on gates that were never going to pass. The decision tickets the result asks for are
        opened first, whatever its status, since a question is worth asking whether or not the work
        that raised it passes.
        """
        self._open_requested(attempt)
        self._admit_proposals(attempt)
        outside = attempt.result.get("touched_outside_declared") or []
        blocked_on = attempt.result.get("blocked_on")
        status = attempt.result.get("status")
        if not outside and (blocked_on or status in ("blocked", "needs_human")) and worker.simulated_failure(attempt.id) is not None:
            # The owner's simulated failure (`run --simulate-failure`) is what a worker told of it honestly reports as
            # blocked or for a person; either is this attempt failing, so the chain climbs as the flag exists to show.
            said = blocked_on or (attempt.result.get("summary") or "").strip() or status
            self._fail(attempt, "the worker reported %s under the simulated failure: %s"
                       % ("blocked" if blocked_on or status == "blocked" else status, said), self._next_step(attempt))
            return "failed"
        if outside or blocked_on:
            path = ", ".join(outside) if outside else blocked_on
            if drawings.is_drawing(attempt.ticket):
                # No cut of the graph takes a drawing ticket back (ticket 136), so one is never left blocked for a re-cut: it
                # fails by the drawings' rules (decision 17), its one resume and then no step, and the resume is told why.
                did = "wrote outside its touch set" if outside else "reported itself blocked on"
                self._fail(attempt, drawings.BLOCKED % (did, path), self._next_step(attempt))
                return "failed"
            if tickets.is_scope_down(attempt.ticket):
                # Nor a run-end gate's scope-down (ticket 137): it fails up the ladder, its resume told what it returns.
                from wayline import run_end
                did = "wrote" if outside else "reported itself blocked on"
                self._fail(attempt, run_end.BLOCKED % (did, path), self._next_step(attempt))
                return "failed"
            self._write_ticket(attempt, "blocked", attempt.result)
            self.ledger.append_event(TICKET_BLOCKED, {"ticket": attempt.id, "path": path}, ticket=attempt.id)
            gap = None if outside else software.gap_of(blocked_on)
            if gap is None and not outside and verification.gap_of(blocked_on) is not None and attempt.ticket.get("verifies"):
                # The verification lacks material it needs (ticket 97): a decision pausing only that verification.
                try:
                    report = verification.open_gap(self.project, attempt.id, blocked_on, notify=self.notify)
                except (verification.VerificationError, verification.VerificationUnreadable, tickets.TicketError, ValueError,
                        OSError) as failure:
                    self.say("  ticket %d is blocked on missing material, and its decision could not be opened: %s" % (attempt.id, failure))
                    return "failed"
                if report is not None:
                    self.say("  ticket %d is blocked: its verification lacks %s; decision ticket %d asks about it"
                             % (attempt.id, verification.gap_of(blocked_on)[1], report["ticket"]))
                    return "failed"
            if gap is None:
                self.say("  ticket %d is blocked on %s; the planner re-cuts it" % (attempt.id, path))
                return "failed"
            # An installed tool lacks what the code needs (ticket 82): code opens the decision, which only the owner answers.
            try:
                report = software.open_gap(self.project, attempt.id, gap[0], gap[1], notify=self.notify)
            except (ValueError, OSError, RuntimeError) as failure:
                self.say("  ticket %d is blocked on a gap in %s, and its decision could not be opened: %s" % (attempt.id, gap[0], failure))
                return "failed"
            self.say("  ticket %d is blocked: the installed %s lacks what its code needs (%s); decision ticket %d asks the owner"
                     % (attempt.id, gap[0], gap[1], report["ticket"]))
            return "failed"
        if status == "done":
            return "done"
        summary = (attempt.result.get("summary") or "").strip()
        if status == "running":
            # Decision 5: a running result names its jobs, and its branch is integrated like a done one's before
            # they launch, so the jobs run the code on `main`; the job poller then closes the ticket (ticket 19).
            problem = self._jobs_problem(attempt)
            if problem is None:
                return RUNNING
            if attempt.stage in (INVALID_RESULT, TIMEOUT, ACCEPTANCE_FAILED):
                self._fail(attempt, "the result was still unusable after one resume: %s" % problem, self._step_from(attempt.id))
                return "failed"
            return self._want_resume(attempt, INVALID_RESULT, RESUME_INVALID % problem)
        if status == "failed":
            self._fail(attempt, summary or "the worker reported a failure and left no summary",
                       self._next_step(attempt))
        elif status == "needs_human":
            self._needs_human(attempt, summary or "the worker asked for a person and left no question")
        else:
            self._fail(attempt, "the result carries the status %r, which the conductor does not act on"
                       % (status,), "needs_human")
        return "failed"

    def _holds_launches(self):
        """Whether this wave may start no session that needs a model (wave step 8).

        The owner paused the run, a usage limit paused it until its window resets, pacing says
        `stop`, or the run is stopping.
        """
        self._fold_answered_refusals()  # a refusal a session that answered carried pauses before anything launches
        return (self.view.paused_by_owner or self.view.pause is not None
                or schedule.holds_model_work(self.action) or self._stop_requested() is not None)

    def _stop_requested(self):
        """The stop this run is to apply, as a `_Stop`, or None.

        A stop given to this run, or a `switched` that took the project away, which drains: the
        workers running are waited for and nothing new starts (decision 1, one active project).
        """
        stop, switched = self.view.stop, self.view.switched
        away = bool(switched) and switched.get("from") == str(self.project) and switched.get("to") != str(self.project)
        if stop is None and not away:
            return None
        drain = True if stop is None else stop["drain"]
        return _Stop(drain, "switched" if away or (stop or {}).get("switch_to") else "stopped")

    # --- pacing and the pause (decision 5, wave step 8) ---

    def _read_usage(self):
        """The `/usage` reading of `run` start, through the launcher seam; a failure is said, never raised.

        `_usage_ok` keeps whether it read the windows: `/usage` asks the service for them and takes no turn, and a
        login the service refuses is told none (ticket 128), so a reading is also the word that the login works.
        """
        self._usage_ok = False
        try:
            text = worker.usage()
        except (worker.LaunchError, OSError) as failure:
            self._usage_says("/usage could not be read (%s); pacing waits for the workers' rate_limit_event" % failure)
            return
        now = self.clock()
        usage = pacing.parse_usage(text, now) if text is not None else None
        if usage is None:
            if text is not None:
                self._usage_says("/usage printed none of the windows; pacing waits for the workers' rate_limit_event")
            return
        self._usage_ok = True
        self._usage_trouble = None
        for name in pacing.READINGS:
            self.windows.record(name, getattr(usage, name), usage.resets.get(name), now)

    def _usage_says(self, message):
        """Say why `/usage` gave no reading once, not at every wave that reads it again."""
        if message != self._usage_trouble:
            self.say("  " + message)
        self._usage_trouble = message

    def _heard_pacing(self, events):
        """Take the readings in `pacing` events another process journaled (the tick's `/usage`) or a restart replays.

        Each is taken as read at its event's time, so it replaces only an older reading: the
        `/usage` a run read at its start is not undone by the journal it replays at its first wave.
        An event that says what this run's readings already say is its own, and is passed over.
        """
        for event in events:
            payload, observed = event.get("payload") or {}, pacing.epoch(event.get("ts"))
            if event.get("event") in (PAUSED, UNPAUSED) and payload.get("model") == pacing.FABLE and observed is not None:
                self._heard_hold(event["event"], payload, observed)
                continue
            if event.get("event") != PACING:
                continue
            self._heard_blind(payload, observed)
            now = self.clock()
            if observed is None or all(payload.get(name) == self.windows.utilization(name, now) for name in pacing.READINGS):
                continue
            for name in pacing.READINGS:
                self.windows.record(name, payload.get(name), None, observed)

    def _heard_blind(self, payload, observed):
        """Take what a `pacing` event says of the blind `cheap_only` (ticket 144), for the run's action and for a Fable rung's.

        One that names no window an action reads and has it at `cheap_only` makes that action blind, unless it is at
        `stop`; one journaled later that reads such a window ends it, for that action alone.
        """
        for name, family in ACTIONS:
            if pacing.is_blind(payload, family):
                if observed is not None and getattr(self, name) != schedule.STOP:
                    setattr(self, name, schedule.CHEAP_ONLY)
                    self._blind.setdefault(name, observed)
            elif name in self._blind and observed is not None and observed > self._blind[name] and any(
                    payload.get(window) is not None for window in pacing.windows_for(family)):
                del self._blind[name]

    def _heard_hold(self, name, payload, observed):
        """Take what a journaled hold says of Fable's weekly window (decision 15).

        Its `paused` is a reading of the week as spent at the moment it was journaled, so a `pacing`
        event from before it cannot end it at a restart. Its `unpaused` retires a reading that still
        has the week spent, because a `pacing` event names no reset and would begin the hold again.
        A hold the readings already put at `stop_at` or above (this run's own) is passed over, and one
        taken in is read as at least `stop_at`, so a refusal that reported less does not end its own hold.
        """
        held, stop_at = self.windows.readings.get(pacing.FABLE), self._thresholds()[0]
        if name == UNPAUSED:
            if held is not None and (held.observed_at is None or held.observed_at <= observed) and held.utilization >= stop_at:
                del self.windows.readings[pacing.FABLE]
            return
        if (self.windows.utilization(pacing.FABLE, self.clock()) or 0) >= stop_at:
            return
        utilization = payload.get("utilization")
        spent = max(stop_at, utilization if isinstance(utilization, (int, float)) and not isinstance(utilization, bool) else 1.0)
        resets = pacing.epoch(payload.get("resets_at"))
        self.windows.record(pacing.FABLE, spent, None if resets is None else int(resets), observed)

    def _observe(self, attempt):
        """Fold the `rate_limit_event`s a session's stream gained into the readings; a rejected one pauses the run.

        The action is computed again at once, before the caller carries or resumes anything, so a
        session waiting to start is held by the reading its own stream just gave.
        """
        if attempt.tail is None:
            return
        seen = attempt.tail.read().rate_limit_events
        if len(seen) < attempt.limits_read:  # a relaunch rewrote the stream
            attempt.limits_read = 0
        if len(seen) == attempt.limits_read:
            return
        now = self.clock()
        for event in seen[attempt.limits_read:]:
            # A stream does not say when it wrote an event, so while the hold stands its Fable reading is not taken:
            # an allowed event written before the refusal that began the hold would end it. `/usage` and the reset do.
            self.windows.observe(event, now, pacing.WINDOWS if self.view.hold is not None else pacing.READINGS)
            limit = pacing.rejected(event)
            if limit is not None:
                self._pause(limit, "ticket %d's worker" % attempt.id)
        attempt.limits_read = len(seen)
        self._pace()

    def _limit_of(self, attempt):
        """`(limit, written)`: the usage limit a returned session stopped at (or None), and when its stream was last written.

        A reset the message gives as a bare time (`resets 3:45pm`) is read against when the stream
        was last written, so a result a restart carries hours later does not pause until tomorrow.
        """
        reference = self.clock()
        if attempt.stream_path is not None:
            try:
                reference = min(reference, attempt.stream_path.stat().st_mtime)
            except OSError:
                pass
        limit = pacing.hit_limit(attempt.envelope, worker.stderr_tail(attempt.run_dir), reference,
                                 model=attempt.request.model if attempt.request is not None else None)
        return limit, reference

    def _wait_out(self, attempt, limit):
        """A session `limit` stopped: journal its result, then resume it after the reset rather than fail it.

        The resume is journaled `ticket_resumed` with `worker_died`, the reason decision 2 gives the
        resume of an interrupted session by its id (or the relaunch of one that never started), and
        like it spends no gate. A launch the limit refused before its first turn holds nothing to
        resume, so it is relaunched in the same attempt instead, never resumed (decision 15). A session
        the service refused for its login (`limit.login`, ticket 128) is waited out the same way until a
        login works again: relaunched when it was refused before its first turn, and resumed, keeping
        its work and spending no escalation step, when it had already answered or was itself a resume,
        told that the login was refused and works again (`RESUME_LOGIN`).
        """
        if not attempt.result_journaled:
            self._journal_result(attempt)
            attempt.result_journaled = True
        kind = "launch" if attempt.run_dir in (None, self._attempt_dir(attempt)) else "resume"
        if kind == "launch" and not attempt.envelope.answered:
            self._keep_session(attempt, "refused")
            attempt.session_id, attempt.want = None, _Want(RELAUNCH)
            self.flight[attempt.id] = attempt
            started = self._start_wanted(attempt)
            if started != FALLEN_BACK:  # a fresh session on Opus took its place, which `_fall_back_session` said
                self.say("  ticket %d's session before its first turn: %s; relaunching it%s"
                         % (attempt.id, pacing.refusal(limit), "" if started else self._waits_for(attempt)))
            return "session"
        self._died(attempt, replay.Session(kind), RESUME_LOGIN if limit.login else RESUME_LIMIT,
                   "its session stopped (%s)" % pacing.refusal(limit))
        return "session"

    def _keep_session(self, attempt, label):
        """Copy the attempt's launched session's stream, stderr, and result into `<label>-<n>/`, which a relaunch writes over.

        `label` is `refused` for a session a limit refused before its first turn, and `stopped` for one whose
        work a fresh session on Opus takes over (decision 15). The journal's `ticket_session` and
        `ticket_result` name the session, so what it wrote is kept beside them.
        """
        base = self._attempt_dir(attempt)
        number = 1
        while (base / ("%s-%d" % (label, number))).exists():
            number += 1
        kept = base / ("%s-%d" % (label, number))
        try:
            kept.mkdir(parents=True)
            for name in ("stream.jsonl", "stderr.txt", "result.json"):
                if (base / name).is_file():
                    shutil.copy2(base / name, kept / name)
        except OSError as failure:
            self.say("  ticket %d: the %s session could not be kept in %s (%s); its relaunch writes over it"
                     % (attempt.id, label, kept.name, failure))

    def _pause(self, limit, source, written=None):
        """Journal `paused` for a hit limit, unless its window has reset already or the run is paused as long.

        A limit on Fable's weekly window pauses nothing: it begins the hold on Fable launches (`_hold`).
        `written` is when the session that met the limit last wrote its stream, which a restart may carry long after.
        """
        if limit.login:
            self._pause_on_login(source)
            return
        if limit.model == pacing.FABLE:
            self._hold(limit, source, written)
            return
        if pacing.login_pause(self.view.pause):
            return  # the pause on the refused login already holds every launch, and lasts until a login works
        now = self.clock()
        resets = pacing.resets_at(limit, self.windows, now)
        if resets <= now:
            return
        held = pacing.epoch((self.view.pause or {}).get("resets_at"))
        if held is not None and held >= resets:
            return
        payload = pacing.paused_payload(limit, resets, self.windows)
        self.ledger.append_event(PAUSED, payload)
        self._tail()
        self.say("  %s hit the usage limit (%s, %s window); paused until %s: running workers finish, nothing that needs a model starts"
                 % (source, limit.signal, limit.window, payload["resets_at"]))

    def _pause_on_login(self, source):
        """Journal `paused` with `reason: login` for a session the service refused for its login, and ask the owner once (ticket 128).

        Nothing resets it: it lasts until a login works again (`_unpause_at_reset`). Running workers finish, nothing
        that needs a model starts, nothing is failed, and the refused session waits: relaunched when it was refused
        before its first turn (decision 15), resumed when it had begun (`_wait_out`). The owner is asked by the tick's
        own `human_only` login ticket (`tick.open_login_ticket`), which notifies as it opens: one ticket asks at a time,
        so one refusal sends one notice whichever of the conductor and the tick sees it first. A pause on the login
        that already stands journals nothing.
        """
        if pacing.login_pause(self.view.pause):
            return
        now = self.clock()
        self.ledger.append_event(PAUSED, {"reason": pacing.LOGIN})
        self._tail()
        self.say("  %s: %s; paused: running workers finish, nothing that needs a model starts, and nothing is failed. %s"
                 % (source, pacing.refusal(pacing.Limit(pacing.LOGIN)), worker.sign_in_again()))
        days = (self.policy.get("tick") or {}).get("login_warning_days", tick.LOGIN_WARNING_DAYS)
        try:
            tick.open_login_ticket(self.project, self.ledger, self.notify, now, tick.LoginState(tick.REFUSED), days,
                                   self.say, by="conductor", since=now)
        except (ValueError, OSError) as failure:  # the pause stands either way; the tick asks at its next run
            self.say("  the login ticket could not be opened: %s" % failure)

    def _login_works(self):
        """Whether a login works again: `/usage`, read once a wave, read the windows, which it asks the service for at no turn."""
        if self._login_wave != self.number:
            self._login_wave = self.number
            self._read_usage()
        return bool(self._usage_ok)

    def _unpause_at_reset(self):
        """`unpaused` once the window a pause or the hold waits for has reset; one whose reset cannot be read ends now.

        The pause on a refused login has no reset: it ends once `/usage` reads the windows again (ticket 128).
        """
        pause, hold = self.view.pause, self.view.hold
        if pacing.login_pause(pause):
            if self._login_works():
                self.ledger.append_event(UNPAUSED, {})
                self._tail()
                self.say("  the login works again (/usage read the windows); unpaused")
        elif pause is not None and not self._resets_later(pause):
            self.ledger.append_event(UNPAUSED, {})
            self._tail()
            self.say("  the %s window reset (%s); unpaused" % (pause.get("window") or "unknown", pause.get("resets_at")))
        if hold is not None and not self._resets_later(hold):
            self._unhold("Fable's weekly window reset (%s)" % hold.get("resets_at"))

    def _resets_later(self, stands):
        """Whether a pause or the hold waits for a reset that is still ahead."""
        resets = pacing.epoch(stands.get("resets_at"))
        return resets is not None and resets > self.clock()

    def _fold_answered_refusals(self):
        """Pause or hold on every refusal a session that still answered carried (`worker.take_answered_refusals`).

        A worker's stream is folded as it is read (`_observe`) and a verdict's as the gate returns it
        (`_heard_verdict`); the decider, the planner, and the evolver have no stream the conductor reads, so a Fable
        refusal riding one of their answers would begin no hold (decision 15). Folding one twice holds once.
        """
        for event in worker.take_answered_refusals():
            limit = pacing.rejected(event)
            if limit is not None:
                self._pause(limit, "a session that answered")

    def _hold(self, limit, source, written=None):
        """Journal the hold on Fable's weekly window, `paused` with `model: fable`, unless it stands as long already.

        A refusal is itself a reading of the week as spent, at `stop_at` at least, so neither its own
        figure nor an older `/usage` reading ends the hold at the next wave. A refusal met just now is
        the newest reading there is. One whose stream was `written` earlier (a result a restart carries)
        gives way to a reading taken since that puts Fable under `stop_at`: the week reset in between.
        Nothing else is held: the run goes on launching every session that is not on Fable (decision 15).
        """
        now = self.clock()
        resets = pacing.resets_at(limit, self.windows, now)
        if resets <= now:
            return
        if limit.signal != pacing.READING_SIGNAL:
            stop_at, held = self._thresholds()[0], self.windows.readings.get(pacing.FABLE)
            at = now if written is None or written >= now else written
            newer = held is not None and held.observed_at is not None and held.observed_at > at
            if at < now and newer and (self.windows.utilization(pacing.FABLE, now) or 0) < stop_at:
                return
            spent = max(stop_at, 1.0 if limit.utilization is None else limit.utilization)
            self.windows.record(pacing.FABLE, spent, resets, held.observed_at if newer else at)
        standing = pacing.epoch((self.view.hold or {}).get("resets_at"))
        if standing is not None and standing >= resets:
            return
        payload = pacing.paused_payload(limit, resets, self.windows)
        self.ledger.append_event(PAUSED, payload)
        self._tail()
        self.say("  %s: Fable's weekly window is spent (%s); Fable launches are held until %s and everything else keeps launching"
                 % (source, limit.signal, payload["resets_at"]))

    def _unhold(self, why):
        """Journal the end of the hold on Fable's weekly window: `unpaused` with `model: fable`."""
        self.ledger.append_event(UNPAUSED, {"model": pacing.FABLE})
        self._tail()
        self.say("  %s; Fable launches are no longer held" % why)

    def _pace(self):
        """Wave step 8: the action from the latest readings, journaled as `pacing` when the reading changed.

        With nothing read from either surface yet, the action stands as it is: a run is never
        slowed or stopped on a guess. `action` is the one a launch off Fable runs under, read from
        the five-hour and all-models windows, and `fable_action` the one a launch on a Fable rung
        runs under, read from Fable's weekly window and the all-models week (decision 16); the
        event carries both. Fable's weekly window never moves the run's action: at `stop_at` it
        begins or ends the hold on Fable launches (`_hold_by_reading`), and at `cheap_at` it steps
        a Fable launch one rung down, to the lowest Fable rung and no further.
        """
        self._force_reading()
        if not self.windows.known():
            return
        now = self.clock()
        stop_at, cheap_at = self._thresholds()
        fable = self.windows.utilization(pacing.FABLE, now)
        # A reading older than the blind `cheap_only` is no news (ticket 144): the action it blinded stands, and the reading
        # is not journaled as one.
        reading = {name: None if self._read_before_blind(name) else self.windows.utilization(name, now) for name in pacing.READINGS}
        for name, family in ACTIONS:
            windows = pacing.windows_for(family)
            if name in self._blind and all(reading[window] is None for window in windows):
                continue
            self._blind.pop(name, None)
            if self.windows.known(windows):
                setattr(self, name, pacing.rung_action(family, reading, stop_at, cheap_at))
        reading["action"], reading["fable_action"] = self.action, self.fable_action
        if reading != self.view.pacing:
            self.ledger.append_event(PACING, reading)
            self._tail()
            self.say("  pacing: %s (five_hour %s, seven_day %s, fable %s %s; stop at %s, cheap only at %s)"
                     % (self.action, reading["five_hour"], reading["seven_day"], reading["fable"],
                        self.fable_action, stop_at, cheap_at))
        self._hold_by_reading(fable, stop_at)

    def _read_before_blind(self, window):
        """Whether the reading held of a window is older than the blind `cheap_only` of an action that reads it (ticket 144)."""
        held = self.windows.readings.get(window)
        since = [self._blind[name] for name, family in ACTIONS if name in self._blind and window in pacing.windows_for(family)]
        return bool(held is not None and held.observed_at is not None and since and held.observed_at <= max(since))

    def simulate_step_down(self, seconds, model=None):
        """Force a reading past `cheap_at` and under `stop_at` for `seconds`: `run --simulate-limit cheap:[fable:]<seconds>`.

        On every model's windows, or on Fable's weekly window alone with `model` `fable`, so the M5
        demo can show launches one rung down without waiting for a window to be nearly spent. The
        reading is taken again at every wave, so a real one read meanwhile does not undo it, and it
        lapses on its own once the seconds are out, because a reading whose reset has passed is no
        reading (`Windows.utilization`). `seconds` None disarms it.
        """
        self._simulated_step = None if seconds is None else (float(seconds), model)
        self._simulated_until = None

    def simulate_fable_hold(self, on=True):
        """`run --simulate-limit fable:<seconds>`: the hold the simulated refusal begins stands until its own reset.

        The simulated refusal is written into one Fable session's stream; a real `/usage` reading taken before the
        next Fable wave would read the week as it truly is and end the hold at once, so nothing on Fable would ever
        be seen falling back (the M5 overnight run). While a hold stands, Fable's week is read as spent until the
        hold's reset, as `simulate_step_down` forces its reading for its seconds; past the reset nothing is forced.
        """
        self._simulated_fable = bool(on)

    def _force_fable_hold(self):
        """Read Fable's weekly window as spent while the simulated hold stands (`simulate_fable_hold`)."""
        hold = self.view.hold if self._simulated_fable else None
        resets = pacing.epoch((hold or {}).get("resets_at"))
        now = self.clock()
        if resets is not None and resets > now:
            self.windows.record(pacing.FABLE, 1.0, resets, now)

    def _force_reading(self):
        """Take the simulated reading of `simulate_step_down`, while its seconds last."""
        self._force_fable_hold()
        if self._simulated_step is None:
            return
        seconds, model = self._simulated_step
        now = self.clock()
        stop_at, cheap_at = self._thresholds()
        forced = round((cheap_at + stop_at) / 2, 4) if cheap_at < stop_at else cheap_at
        if self._simulated_until is None:
            self._simulated_until = now + seconds
            self.say("  simulating a reading of %s on %s until %s, at or above cheap_at %s and under stop_at %s"
                     % (forced, "Fable's weekly window" if model == pacing.FABLE else "the windows every model draws on",
                        pacing.iso(self._simulated_until), cheap_at, stop_at))
        if now >= self._simulated_until:
            self._simulated_step = None
            return
        for name in (pacing.FABLE,) if model == pacing.FABLE else pacing.WINDOWS:
            self.windows.record(name, forced, int(self._simulated_until), now)

    def _hold_by_reading(self, fable, stop_at):
        """The hold a reading of Fable's weekly window calls for: begun at `stop_at` or above, ended under it.

        `cheap_at` never applies, since Fable has no cheaper tier (decision 15). A reading under
        `stop_at` can end a hold only when it is newer than what began the hold, which `Windows`
        sees to: a reading is replaced only by one read at the same moment or later.
        """
        if fable is None:
            return
        if self.view.hold is None and fable >= stop_at:
            reading = self.windows.readings.get(pacing.FABLE)
            self._hold(pacing.Limit(pacing.READING_SIGNAL, reading.resets_at if reading else None, pacing.SEVEN_DAY,
                                    fable, pacing.FABLE), "Fable's weekly window reads %s, at or above stop_at %s" % (fable, stop_at))
        elif self.view.hold is not None and fable < stop_at:
            self._unhold("Fable's weekly window reads %s, under stop_at %s" % (fable, stop_at))

    def _thresholds(self):
        """`(stop_at, cheap_at)`: `policy.pacing`, under `harness.json`'s `pacing`, under a `control pacing` event's."""
        try:
            harness = read_harness(self.project)
        except (ProjectError, ValueError, OSError):
            harness = {}
        return pacing.thresholds(self.policy.get("pacing"), harness.get("pacing"), self.view.thresholds)

    def _autonomy(self):
        """The autonomy this run holds: the journal's (`run_started`, then `control autonomy`), else `harness.json`'s."""
        if self.view.autonomy:
            return self.view.autonomy
        try:
            return read_harness(self.project).get("autonomy")
        except (ProjectError, ValueError, OSError):
            return None

    def _wait_seconds(self):
        """How long `run` waits before the next wave: `policy.poll_seconds`, or less when a pause or the hold resets sooner."""
        seconds = self._poll_seconds()
        for stands in (self.view.pause, self.view.hold):
            resets = pacing.epoch((stands or {}).get("resets_at"))
            if resets is not None:
                seconds = max(0, min(seconds, resets - self.clock()))
        return seconds

    # --- what other processes asked for (decision 5, wave step 1) ---

    def _apply_controls(self, arrived, first):
        """Take in the control events and feedback the journal gained, and act on the ones that act here.

        At the first wave the journal was read from byte zero, so only what arrived after the last
        run ended is said aloud; what an earlier conductor already said is not said again. A stop
        acts in `_end`, at the close of the wave; a cancel, a rerun, and an answer act here.
        """
        if first:
            ends = [index for index, event in enumerate(arrived) if ends_run(event)]
            arrived = arrived[ends[-1] + 1:] if ends else arrived
        for event in arrived:
            self._say_arrival(event)
        for identifier in sorted(self.view.cancels):
            self._end_ticket(identifier, "cancel", self.view.cancels[identifier])
        for identifier in sorted(self.view.reruns):
            self._end_ticket(identifier, "rerun", self.view.reruns[identifier])
        self._tail()  # what the cancels and the reruns just journaled, before the answers are read
        self._apply_answers()

    def _apply_answers(self):
        """Wave step 4: an answered decision ticket is done, and an answer written in its file is the owner's.

        A `decision` event answers a ticket, from `wayline answer`, the dashboard, or a session. An
        answer a person wrote into the ticket's `## Answer` section is journaled here as theirs,
        and it wins over the answer the journal held, because the file is where a person answers
        (decision 2). Nothing new is journaled for the ticket's closing: the `decision` is the record.
        The asks of decision 15 the conductor answers itself are answered first (`_settle_asks`), so an
        answer written into the file of an ask closed as superseded is not taken.
        """
        self._settle_asks()
        written = journal_written_answers(self.project, self.ledger)
        for identifier in sorted(written):
            self.say("  ticket %d: the answer written in its file is journaled as the owner's" % identifier)
        placed = changes = False
        for ticket in tickets.read_tickets(self.project):
            if ticket["kind"] != tickets.DECISION:
                continue
            known = written.get(ticket["id"]) or self.view.answers.get(ticket["id"])
            if known is not None and ticket["status"] not in tickets.SATISFIED + ("parked",):
                self._set_status(ticket["id"], "done")
                self.say("  ticket %d answered by the %s: %s" % (ticket["id"], known.get("decided_by"), known.get("answer")))
                self._answered_ask(ticket["id"], known)
                self._answered_frontier(ticket, known)
                self._answered_goal_check(ticket)
                placed = placed or concerns.concern_of(ticket.get("origin")) is not None
                changes = changes or objective_changes.is_changes_ticket(ticket.get("origin"))
        if changes:
            self._objective_changes()  # the answer changes the objectives now, so what it parks never launches
        if placed:
            self._concerns()  # the answer places its concern now, even when the run ends with this wave

    def _say_arrival(self, event):
        payload = event.get("payload") or {}
        if event.get("event") == FEEDBACK:
            self.say("  feedback %s (%s) waits for the evolve loop" % (payload.get("id"), payload.get("source")))
            return
        say = ARRIVALS.get(payload.get("command")) if event.get("event") == CONTROL else None
        if say is not None:
            self.say("  " + say(payload.get("args") if isinstance(payload.get("args"), dict) else {}, payload.get("by")))

    def _terminate(self, attempt):
        """End one session, this process's child or a re-adopted worker, and wait for its thread."""
        if attempt.pid is not None and (attempt.adopted or attempt.running):
            worker.terminate(attempt.pid, self._attempt_dir(attempt))
        if attempt.thread is not None:
            attempt.thread.join(STOP_WAIT_S)
            if attempt.running and attempt.pid is not None:
                worker.terminate(attempt.pid, self._attempt_dir(attempt), hard=True)
                attempt.thread.join(STOP_WAIT_S)

    def _end_ticket(self, identifier, command, by):
        """A `cancel` parks the ticket and a `rerun` opens it again, ending its running worker first.

        A rerun of an answered decision ticket asks its question again, so the answer's heading is
        renamed and the file no longer closes the ticket at the next wave.
        """
        attempt = self.flight.get(identifier)
        try:
            ticket, _ = self._ticket(identifier)
        except ConductorError:
            ticket = None
        status = ticket["status"] if ticket else None
        if ticket is None or (command == "cancel" and status in ("done", "accepted", "parked")) \
                or (command == "rerun" and status == "open" and attempt is None):
            if (command, identifier) not in self.declined:
                self.declined.add((command, identifier))
                self.say("  a %s of ticket %s changes nothing: %s" % (command, identifier, "no such ticket" if ticket is None else "it is %s" % status))
            return
        if attempt is not None:
            self._terminate(attempt)
            self.flight.pop(identifier, None)
        self._cancel_jobs(identifier)
        self._retire_verdicts(identifier)
        if command == "cancel":
            self.ledger.append_event(TICKET_CANCELLED, {"ticket": identifier, "by": by}, ticket=identifier)
            self._set_status(identifier, "parked")
            self.say("  ticket %d cancelled by %s; it is parked" % (identifier, by))
        else:
            fresh = identifier in self.view.fresh_reruns
            self.ledger.append_event(TICKET_RERUN, dict({"ticket": identifier, "by": by}, **({"fresh": True} if fresh else {})),
                                     ticket=identifier)
            ticket, body = self._ticket(identifier)
            tickets.write_ticket(self.ledger, dict(ticket, status="open"), tickets.retire_answer(body))
            self.say("  ticket %d rerun by %s%s; it is open for a new attempt" % (identifier, by, ", fresh" if fresh else ""))

    def _place_staged(self, attempt):
        """What the worker could only stage under `.wayline-staged/` put under `.claude/` and committed on the ticket's branch.

        Claude Code refuses a headless session's writes under `.claude/` (`worker.STAGED`), so a local skill or role
        override arrives staged. `wayline accept` places it when the worker runs it; this places what is still staged
        and commits the placement either way, before the acceptance, the proof, and the integration read the branch.
        """
        touches = [touch for touch in attempt.ticket["touches"] if worker.staged_path(touch) is not None]
        if not touches:
            return
        worker.place_staged(attempt.worktree, touches)
        paths = [touch for touch in touches if (attempt.worktree / touch).exists()]
        if self._git(attempt.worktree, "ls-files", "--", worker.STAGED).stdout.strip():
            paths.append(worker.STAGED)
        if not paths:
            return
        self._git(attempt.worktree, "add", "-A", "-f", "--", *paths)  # a project may ignore .claude/; this touch is its work
        if self._git(attempt.worktree, "diff", "--cached", "--quiet", "--", *paths, ok=None).returncode != 0:
            self._git(attempt.worktree, "commit", "-q", "-m", "ticket %d: place the staged %s" % (attempt.id, ", ".join(touches)), "--", *paths)
            self.say("  ticket %d: placed the staged %s" % (attempt.id, ", ".join(touches)))

    def _accept(self, attempt, where, cwd):
        """Run the ticket's machine acceptance in `cwd` and journal it under the label `where`."""
        self._moves()  # each command has `policy.acceptance_timeout_s`, and a wave may carry several tickets
        if where == "worktree" and Path(cwd) == Path(attempt.worktree) and self._planted(attempt) is None:
            self._place_staged(attempt)
        planted = self._planted(attempt) if where != "main" else None
        commands = tickets.machine_acceptance(attempt.ticket) if planted is None else []
        # The import path the worker's session had, resolved in `cwd`, so a check that passed for the worker passes here (ticket 133).
        results = gates.run_machine_acceptance(commands, cwd, self._timeout(), import_path=self._import_path(attempt), project=self.project)
        if where != "main" and planted is None:
            planted = self._planted(attempt)  # the acceptance runs the worker's code too
        if planted is not None:
            results = list(results) + [planted]
        elif where == "worktree":
            results = (list(results) + self._sections_check(attempt) + self._lint_check(attempt) + self._numbers_check(attempt)
                       + self._references_check(attempt) + self._methods_check(attempt) + self._verification_check(attempt)
                       + self._drawing_check(attempt) + self._scope_down_check(attempt))
            results = results + self._repeats_check(attempt, results)
        simulated = worker.simulated_failure(attempt.id)  # `wayline run --simulate-failure` (ticket 38)
        if simulated is not None:
            results = list(results) + [simulated]
        record = gates.acceptance_file_record(results, where)
        self.ledger.append_event(ACCEPTANCE, {
            "ticket": attempt.id, "attempt": attempt.number, "where": where,
            "pass": record["pass"], "results": record["results"],
        }, ticket=attempt.id, session_id=attempt.session_id)
        self.say("  acceptance (%s): %s" % (where, "pass" if record["pass"] else "fail"))
        return record

    def _sections_check(self, attempt):
        """The declared-sections check of decision 17 as one acceptance result, or none for a ticket that declares none.

        A declared section that got no passage (Results, no finding) or a `replaces` naming nothing its section holds
        fails it, and the worker is sent back with the problems, as for any machine criterion that failed in its worktree.
        """
        # A drawing whose finding cites a number its script computes declares Methods for that passage (ticket 108).
        owes = drawings.is_drawing(attempt.ticket) and bool(drawings.methods_owed(attempt.ticket, attempt.result))
        if not sections.declared(attempt.ticket) and not owes:
            return []
        problems = sections.check_result(self.ledger, attempt.ticket, attempt.result)
        missing = drawings.methods_problem(attempt.ticket, attempt.result) if owes else None
        if missing is not None:
            problems.append("ticket %d's drawing %s" % (attempt.id, missing))
        return [{"cmd": SECTIONS_CHECK, "exit_code": 1 if problems else 0, "seconds": 0.0,
                 "tail": "\n".join(problems) if problems else "every declared section got its passage"}]

    def _drawing_check(self, attempt):
        """A drawing's acceptance (decision 17; ticket 100) as one result, or none for any other ticket.

        The clean-room rerun and every plot's checks. Answering the one acceptance resume (`ACCEPTANCE_FAILED`), a plot
        that still fails is left out and listed rather than failing the drawing; a problem of the drawing as a whole
        fails it. What it found is kept beside the session (`drawing.json`), which the close records.
        """
        if not drawings.is_drawing(attempt.ticket):
            return []
        try:
            checked = drawings.check(self.project, attempt.ticket, attempt.worktree, final=attempt.stage == ACCEPTANCE_FAILED,
                                     policy=self.policy, python=self._plotting_python(attempt.ticket))
        except (drawings.DrawingError, ValueError, OSError) as failure:
            return [{"cmd": drawings.DRAWING_CHECK, "exit_code": 1, "seconds": 0.0, "tail": "the drawing could not be checked: %s" % failure}]
        self.ledger.write_json(self._attempt_dir(attempt).relative_to(self.ledger.research) / DRAWING_CHECKED, checked.to_json())
        return [checked.acceptance_result()]

    def _scope_down_check(self, attempt):
        """A run-end gate's scope-down (decision 17; ticket 103) as one acceptance result, or none for any other ticket:
        each finding it returns names in `replaces` the finding it narrows. A failing one sends the worker back."""
        from wayline import run_end
        if not run_end.is_scope_down(attempt.ticket):
            return []
        problems = run_end.check_scope_down(attempt.ticket, attempt.result)
        return [{"cmd": run_end.SCOPE_CHECK, "exit_code": 1 if problems else 0, "seconds": 0.0,
                 "tail": "\n".join(problems) if problems else "every finding names the finding it narrows"}]

    def _verification_check(self, attempt):
        """A verification ticket's verdict (decision 17; ticket 97) as one acceptance result, or none for any other ticket.

        It names its route; `reproduced` runs at the commit intake recorded; a verdict on substitute data narrows each claim
        it replaces. A failing one sends the worker back with the problems.
        """
        if not attempt.ticket.get("verifies"):
            return []
        problems = verification.check_result(self.project, attempt.ticket, attempt.result)
        return [{"cmd": VERIFICATION_CHECK, "exit_code": 1 if problems else 0, "seconds": 0.0,
                 "tail": "\n".join(problems) if problems else "the verdict names its route"}]

    def _lint_check(self, attempt):
        """The provenance linter (decision 17; ticket 88) over the result's passages and findings, as one acceptance result.

        Every tag must resolve (a `code` tag against the ticket's worktree, the attempt's own `res` tags by the files of
        its worktree) and every sentence the classifier calls a claim must end with one; a failing sentence sends the
        worker back. The classifier is asked only about the sentences that end with no tag, one haiku batch through
        `self.classifier`; when it cannot answer, those sentences are listed in the tail, never failed. None for a result
        with no passage and no finding carrying a tag of its own, since a finding's provenance tags it.
        """
        result = attempt.result or {}
        tagged = [item for item in result.get("findings") or [] if isinstance(item, dict)
                  and _provenance().ANY_TAG_RE.search(str(item.get("text") or ""))]
        if not result.get("passages") and not tagged:
            return []
        classes = self.classifier(_provenance().result_sentences(result))
        lint = _provenance().lint_result(self.project, result, classes, code_root=attempt.worktree,
                                               run_id=goals.run_id(attempt.id, attempt.number))
        lines = ["%s (%s): %s%s; %s" % (problem["problem"], problem["passage"], problem["sentence"],
                                        " tag `%s`" % problem["tag"] if problem["tag"] else "", problem["detail"])
                 for problem in lint.problems]
        lines += ["listed, not failed: %s (%s): %s" % (item["problem"], item["passage"], item["sentence"]) for item in lint.listed]
        tail = "\n".join(lines) if lines else "every claim sentence ends with a provenance tag that resolves"
        return [{"cmd": LINT_CHECK, "exit_code": 0 if lint.passed else 1, "seconds": 0.0, "tail": tail}]

    def _numbers_check(self, attempt):
        """The numbers check (decision 17; ticket 90) over the result's findings as one acceptance result; none without a finding.

        Every number in a finding must match a value at its sentence's `res` locators, read in the ticket's worktree and
        then the project, a tag naming another run against that run's bytes (`provenance.run_reader`, ticket 138). Each
        sentence code cannot match goes to a fresh verifier through `self.numbers_verifier`; a failing verdict sends the
        worker back with the sentence. A verifier launches only when every other verdict would (pacing `normal` and no
        hold on launches); otherwise the sentences are listed, never failed.
        """
        findings = [item for item in (attempt.result or {}).get("findings") or [] if isinstance(item, dict)]
        if not findings:
            return []
        from wayline import provenance  # the provenance module pulls in the gates and the report
        outcome = numbers.check(findings, numbers.reader(attempt.worktree, self.project), numbers.spec_parameters(self.project),
                                own_run=goals.run_id(attempt.id, attempt.number), read_run=provenance.run_reader(self.project))
        if outcome.unmatched and self._holds_sessions():
            judged = numbers.Judged(outcome, [(sentence, None, "the run holds its verdicts now, so no verifier was launched")
                                              for sentence in outcome.unmatched])
        else:
            judged = self.numbers_verifier(attempt, outcome) if outcome.unmatched else numbers.Judged(outcome)
        return [numbers.acceptance_result(judged)]

    def _verify_numbers(self, attempt, outcome):
        """One fresh verifier per sentence whose numbers code could not match, on the verifier the table gives for its author."""
        return numbers.judge(self.project, outcome, ticket=attempt.id, author_model=attempt.tier.model, fall_back=self._falls_back(),
                             policy=self.policy, harness_root=self.harness_root, ledger=self.ledger, cwd=attempt.worktree)

    def _classify(self, texts):
        """The classifier's classes for `texts`, one haiku batch through the launcher for what the cache does not hold.

        A launch that fails or a usage window that refuses it leaves the sentences it did not reach unclassified, which
        the acceptance lists rather than fails: a closed window is no verdict on the worker's prose.
        """
        provenance = _provenance()
        if not texts or schedule.holds_model_work(self.action):  # a pacing stop launches no model, the classifier included
            return provenance.read_claims_cache(self.ledger)
        try:
            return provenance.classify(self.project, texts, harness_root=self.harness_root, policy=self.policy)
        except (provenance.ProvenanceError, worker.LaunchError, OSError) as failure:
            self.say("  the sentence classifier did not answer: %s" % failure)
            return provenance.read_claims_cache(self.ledger)

    def _references_check(self, attempt):
        """The check of a ticket's references (decision 17; ticket 98) as one acceptance result, or none for a result that cites nothing.

        Every cited work must be a dossier or listed in `references`, the scout runs free on the listed works no
        dossier holds, and a locator must name what the dossier holds at its level; a problem sends the worker back
        like any machine criterion that failed in its worktree, and a service failure passes with its flag.
        """
        result = attempt.result or {}
        if not result.get("references") and not references.cited(result):
            return []
        try:
            check = references.check_references(self.project, attempt.id, result, fetcher=self.scout_fetcher, ledger=self.ledger)
        except (ValueError, OSError) as failure:
            return [{"cmd": REFERENCES_CHECK, "exit_code": 1, "seconds": 0.0, "tail": "the references could not be checked: %s" % failure}]
        problems = check["problems"]
        tail = "\n".join(problems) if problems else "every cited work is a dossier or listed"
        if check["flagged"]:
            tail += "\naccepted with the retry flag, a service having failed: %s" % ", ".join(check["flagged"])
        return [{"cmd": REFERENCES_CHECK, "exit_code": 1 if problems else 0, "seconds": 0.0, "tail": tail}]

    def _methods_check(self, attempt):
        """The rule from code to Methods (decision 17, ticket 107) as one acceptance result; none when the diff changed no code.

        A developed method with no `code` tag in a current Methods passage, a used method no Methods passage names, or a
        parameter with no reason fails it, and the worker is sent back with the list. Code fills each `parameters` entry's
        value and default into the result, which `_close` keeps beside the attempt's session for the verdict that judges
        them. A reading a usage window refused fails the check and pauses the run.
        """
        try:
            outcome = methods.check(self.ledger, attempt.worktree, attempt.result, run=self.methods_run, tools=self.methods_tools,
                                    policy=self.policy, harness_root=self.harness_root, ticket=attempt.id, attempt=attempt.number)
        except (methods.MethodsError, OSError) as failure:
            self.say("  ticket %d: the code-to-Methods check could not read the diff: %s" % (attempt.id, failure))
            return []
        if outcome is None:
            return []
        if outcome.refused is not None:
            # A closed window, not a verdict on the work: the run pauses, and the files are read on the resume after it.
            self._pause(outcome.refused.limit, "ticket %d's code reading" % attempt.id)
        if outcome.parameters:  # entries come only from a result that gave some, so it is the envelope's own mapping
            attempt.result["parameters"] = outcome.parameters
        return [outcome.acceptance_result()]

    def _repeats_check(self, attempt, results=()):
        """The repeated-claims check (decision 17; ticket 95) as one acceptance result; none when nothing could be repeated.

        A new passage or finding that repeats a current passage without naming it in `replaces` sends the worker back with
        the passage it repeats. The embedding model runs with no tokens; the confirmer is a session on Opus, so a pacing
        stop leaves the check listed rather than run, and so does a model or a confirmer that cannot answer. A confirmer a
        usage window refused fails the check and pauses the run, as the code reading does. It is not run when an earlier
        result already sends the worker back: the text it would read is about to change.
        """
        from wayline import repeats  # the repeated-claims check reads every section
        result = attempt.result or {}
        if not result.get("passages") and not result.get("findings"):
            return []
        if any(item.get("exit_code") != 0 for item in results):
            return []
        if schedule.holds_model_work(self.action):
            return [{"cmd": repeats.REPEATS_CHECK, "exit_code": 0, "seconds": 0.0,
                     "tail": "listed, not failed: repeats not checked: a pacing stop launches no model"}]
        try:
            checked = repeats.check_result(self.project, result, run=self.repeats_run, tools=self.repeats_tools, policy=self.policy,
                                           harness_root=self.harness_root)
        except (repeats.RepeatsError, ValueError, OSError) as failure:
            return [{"cmd": repeats.REPEATS_CHECK, "exit_code": 0, "seconds": 0.0,
                     "tail": "listed, not failed: repeats not checked: %s" % failure}]
        if checked is None:
            return []
        if checked.refused is not None:
            # A closed window, not a verdict on the text: the run pauses, and the check runs again on the resume after it.
            self._pause(checked.refused.limit, "ticket %d's repeated-claims check" % attempt.id)
        return [checked.acceptance_result()]

    def _timeout(self):
        timeout = self.policy.get("acceptance_timeout_s", 600)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ConductorError("policy.acceptance_timeout_s is %r; it is a positive number of seconds"
                                 % (timeout,))
        return timeout

    def _planted(self, attempt):
        """What a room left in the worktree that the conductor must not read, as a failed acceptance result; None when nothing (ticket 152).

        Asked before git or anything else here reads the worktree: a link out of the project, or a repository of its own,
        whose configuration names commands the outer git would run.
        """
        if not containment.active():
            return None
        found = list(containment.planted(self.project, [attempt.worktree, self.project / "results"], repository=attempt.worktree))
        if not found:
            def links(ref):
                listed = self._git(attempt.worktree, *ref).stdout.splitlines()
                return {line.split("\t", 1)[1] for line in listed if line.startswith("160000 ")}
            found = ["%s is committed as a repository of its own" % path
                     for path in sorted(links(("ls-files", "-s")) - links(("ls-tree", "-r", MAIN)))]
        if not found:
            return None
        return {"cmd": PLANTED_CHECK, "exit_code": 1, "seconds": 0.0,
                "tail": "%s. Remove each one; a file the work needs is copied in, not linked." % "; ".join(found[:10])}

    def _committed(self, attempt):
        """The branch is what gets integrated, so work the worker left uncommitted is not a result.

        Without this the rebase below would refuse a worktree with tracked changes and the ticket
        would be reported as a conflict it never had, and an uncommitted new file would survive
        every acceptance in the worktree and fail only on `main`, after the fast-forward.

        Tracked changes always count. An untracked file counts when it lies in the ticket's touch
        set, which is where this ticket's work belongs; untracked noise elsewhere (a `__pycache__`
        the acceptance commands just made) is not the worker's doing and is not held against it.
        Bytecode (`__pycache__/`, `*.pyc`) never counts, inside the touch set or out.
        """
        dirty = [path for status, path in porcelain_entries(self._git(attempt.worktree, "status", "--porcelain", "-z").stdout)
                 if status != "??" or (_in_touch_set(path, attempt.ticket["touches"]) and not _bytecode(path))]
        if not dirty:
            return True
        self._fail(attempt, "the worker left %d path(s) uncommitted in its worktree (%s); the conductor "
                   "integrates the branch, not the working tree" % (len(dirty), ", ".join(sorted(dirty)[:5])),
                   self._next_step(attempt))
        return False

    # --- the integration protocol ---

    def _integrate(self, attempt):
        """The integration protocol of decision 5 for one ticket: `done`, `failed`, or `session`.

        Integrations are carried one at a time on the conductor's thread, and every git step that
        moves a branch or `main` holds the ledger lock, the lock any other process that writes the
        ledger takes. In the worktree, `git rebase main`; on a conflict the rebase is aborted and the
        integrator is launched once, which finishes the rebase itself (a commit on top of the old
        branch cannot help: the next rebase replays the commit that conflicted). The conductor then
        rebases again, and a second conflict fails the ticket with `next: split`. The integrator's
        session and every acceptance run outside the lock, because either may take minutes and
        `wayline answer`, `wayline consult`, and the dashboard write the ledger meanwhile.

        What the integrator hands back is checked, not trusted: the worktree must still be on the
        ticket branch, and the branch must still carry a change of its own and no path it did not
        change before. An integrator a restarted conductor finds already launched for this attempt
        is not launched again.

        A conflict met while the run holds launches leaves the integration waiting in flight
        (`session`); the wave after the hold ends carries it again from the rebase.

        After a clean rebase the acceptance reruns on the branch (`where: rebased`), `main` is
        fast-forwarded, the acceptance reruns there (`where: main`), and `integrated` records the
        commit and who resolved the conflict.
        """
        spent = self._integrator_spent(attempt)
        resolved_by = INTEGRATOR if spent else "none"
        problem = self._off_branch(attempt)
        if problem is not None:
            self._fail(attempt, problem, self._step_from(attempt.id, SPLIT) if spent else self._next_step(attempt))
            return "failed"
        before = self._branch_paths(attempt)
        self._commit_harness_json(attempt)
        with self.ledger.lock():
            conflict = self._rebase(attempt)
        if conflict is not None and spent:
            self._fail(attempt, "rebasing %s onto main conflicts in %s, and the integrator was already launched for "
                       "this attempt before the conductor restarted" % (BRANCH % attempt.id, ", ".join(conflict.paths)
                                                                        or "a path git did not name"), self._step_from(attempt.id, SPLIT))
            return "failed"
        if conflict is not None:
            if not conflict.paths:
                self._fail(attempt, "rebasing %s onto main failed and git named no conflicting path, so there is "
                           "nothing an integrator could resolve: %s" % (BRANCH % attempt.id, conflict.output), self._step_from(attempt.id, SPLIT))
                return "failed"
            if self._integrator_waits(attempt):
                attempt.integrating, attempt.want = True, _Want(INTEGRATE)
                self.say("  ticket %d: rebasing onto main conflicts in %s; the integrator waits until the run may launch again"
                         % (attempt.id, ", ".join(conflict.paths)))
                return "session"
            # Every path both sides changed may conflict, not only the one the rebase stopped on first.
            touches = sorted(set(conflict.paths) | (before & self._main_paths(attempt)))
            told = self._launch_integrator(attempt, conflict, touches)
            if told is None:  # a usage window refused it: it is not spent, and is launched again once the window allows
                attempt.integrating, attempt.want = True, _Want(INTEGRATE)
                return "session"
            resolved_by = INTEGRATOR
            planted = self._planted(attempt)
            if planted is not None:
                self._fail(attempt, "the integrator %s; %s" % (told, planted["tail"]), self._step_from(attempt.id, SPLIT))
                return "failed"
            with self.ledger.lock():
                again = self._rebase(attempt)
            if again is not None:
                self._fail(attempt, "rebasing %s onto main conflicted in %s; the integrator %s; the rebase after it "
                           "still fails%s" % (BRANCH % attempt.id, ", ".join(conflict.paths), told,
                                              " in " + ", ".join(again.paths) if again.paths else ": " + again.output),
                           self._step_from(attempt.id, SPLIT))
                return "failed"
            problem = self._off_branch(attempt) or _changed_by_integrator(before, self._branch_paths(attempt))
            if problem is not None:
                self._fail(attempt, "the integrator %s; %s" % (told, problem), self._step_from(attempt.id, SPLIT))
                return "failed"
        if not self._accept(attempt, "rebased", attempt.worktree)["pass"]:
            self._fail(attempt, "the machine acceptance failed after the rebase onto main", self._next_step(attempt))
            return "failed"
        with self.ledger.lock():
            base = self._head(self.project)
            merge = self._git(self.project, "merge", "--ff-only", BRANCH % attempt.id, ok=None)
            commit = attempt.commit = self._head(self.project) if merge.returncode == 0 else None
            if commit is not None and commit != base:
                self._follow_manifest(attempt, base, commit)
        if commit is not None and attempt.result.get("status") == "running" and self._goal_ticket(attempt.ticket):
            # Its jobs are judged after this fast-forward, and a discard reverts `base..commit` (ticket 39).
            self.ledger.write_json(self._integration_record(attempt.id, attempt.number), {"base": base, "commit": commit})
        if merge.returncode != 0:
            self._fail(attempt, "main could not be fast-forwarded to %s: %s"
                       % (BRANCH % attempt.id, (merge.stderr or merge.stdout).strip()), self._step_from(attempt.id, SPLIT))
            return "failed"
        if not self._accept(attempt, "main", self.project)["pass"]:
            self._fail(attempt, "the machine acceptance failed on main after the fast-forward to %s; main "
                       "carries the commit and a person has to look" % commit[:12], "needs_human")
            return "failed"
        if self.view.integrated.get(attempt.id) != commit:  # journaled already by a conductor that died after it
            integrated = {"ticket": attempt.id, "commit": commit, "resolved_by": resolved_by}
            if commit == base:
                integrated["empty"] = True  # the fast-forward moved nothing: the ticket added no commit of its own
                attempt.no_diff = True
            self.ledger.append_event(INTEGRATED, integrated,
                                     ticket=attempt.id)
        self._integrated_now = True  # the general report renders at the end of this wave (ticket 90)
        self.say("  integrated %s into main as %s%s" % (BRANCH % attempt.id, commit[:12],
                                                        " (resolved by the integrator)" if resolved_by == INTEGRATOR else ""))
        return "done"

    def _follow_manifest(self, attempt, base, commit):
        """A file the fast-forward changed that the manifest registers for an earlier run gains this attempt's entry, the
        earlier run's bytes staying reachable through their commit (ticket 138): a `res` tag resolves against the run it
        names. A manifest that cannot be followed is said and leaves the integration standing."""
        try:
            followed = _provenance().follow_integration(self.ledger, base, commit, goals.run_id(attempt.id, attempt.number), attempt.id)
        except (ValueError, OSError) as failure:
            self.say("  ticket %d: the manifest could not follow the files it changed: %s" % (attempt.id, failure))
            return
        if followed:
            self.say("  ticket %d changed %s, which an earlier run registered: the manifest keeps both runs' bytes"
                     % (attempt.id, ", ".join(entry["path"] for entry in followed)))

    def _rebase(self, attempt):
        """`git rebase main` in the worktree: None when it is clean, else the `_Conflict`, with no rebase left in progress.

        The conflicting files are read before the abort, because the markers exist only while the
        rebase is stopped. A rebase an integrator left in progress fails here as well, and is aborted.
        """
        try:
            rebased = self._git(attempt.worktree, "rebase", MAIN, ok=None)
        except ConductorError:  # stopped at its timeout: the ticket fails on it, and its worktree is left on its branch
            self._git(attempt.worktree, "rebase", "--abort", ok=None)
            raise
        if rebased.returncode == 0:
            return None
        paths = [line for line in self._git(attempt.worktree, "diff", "--name-only", "--diff-filter=U",
                                            ok=None).stdout.split("\n") if line.strip()]
        markers = [(path, _conflicted_text(attempt.worktree / path)) for path in paths]
        self._git(attempt.worktree, "rebase", "--abort", ok=None)
        return _Conflict(paths, markers, (rebased.stderr or rebased.stdout).strip())

    def _off_branch(self, attempt):
        """Why the worktree has no ticket branch checked out to integrate, or None when it has."""
        head = self._git(attempt.worktree, "symbolic-ref", "--quiet", "--short", "HEAD", ok=None)
        if head.returncode == 0 and head.stdout.strip() == BRANCH % attempt.id:
            return None
        return "the worktree of ticket %d is on %s, not %s, so the branch it would integrate is not the one it worked on" % (
            attempt.id, head.stdout.strip() or "a detached HEAD", BRANCH % attempt.id)

    def _branch_paths(self, attempt):
        """The paths the ticket branch changes since it left `main`."""
        return _names(self._git(self.project, "diff", "--name-only", "-z", "%s...%s" % (MAIN, BRANCH % attempt.id)).stdout)

    def _main_paths(self, attempt):
        """The paths `main` changed since the ticket branch left it."""
        return _names(self._git(self.project, "diff", "--name-only", "-z", "%s...%s" % (BRANCH % attempt.id, MAIN)).stdout)

    def _integrator_dir(self, attempt):
        return self._attempt_dir(attempt) / INTEGRATOR

    def _integrator_spent(self, attempt):
        """Whether this attempt's one integrator was already launched: its session left a stream."""
        return (self._integrator_dir(attempt) / "stream.jsonl").is_file()

    def _set_aside(self, run_dir):
        """Move a refused integrator's session directory aside, kept for the record, so its one launch is not spent."""
        number = 1
        while run_dir.with_name("%s-refused-%d" % (run_dir.name, number)).exists():
            number += 1
        aside = run_dir.with_name("%s-refused-%d" % (run_dir.name, number))
        run_dir.rename(aside)
        return aside

    def _stop_integrator(self, attempt):
        """An integrator a dead conductor launched: ended if it still runs, and the rebase it was in aborted.

        Nothing but the session directory records it, because its session is not journaled; a
        restarted conductor that carries the attempt would otherwise rebase the worktree under it.
        """
        if not self._integrator_spent(attempt) or not (attempt.worktree / ".git").exists():
            return
        run_dir = self._integrator_dir(attempt)
        pid = _read_pid(run_dir)
        if pid is not None and worker.pid_alive(pid, run_dir):
            worker.terminate(pid, run_dir)
            deadline = time.monotonic() + STOP_WAIT_S
            while worker.pid_alive(pid, run_dir) and time.monotonic() < deadline:
                time.sleep(0.2)
            if worker.pid_alive(pid, run_dir):
                worker.terminate(pid, run_dir, hard=True)
            self.say("  ticket %d: stopped the integrator (pid %d) a conductor launched before the restart" % (attempt.id, pid))
        self._git(attempt.worktree, "rebase", "--abort", ok=None)  # nothing to abort is not an error here

    def _launch_integrator(self, attempt, conflict, touches):
        """Launch the integrator once, in the worktree, with `touches` as its touch set; what it came to, in words, or None if refused.

        A session a usage window refused is no launch at all: the limit is journaled, its directory
        is set aside, and None tells the integration to wait and launch it again (decision 15).

        The session runs to its end on this thread, since nothing behind this ticket can integrate
        before it. Nothing about it is journaled as a `ticket_*` event: the attempt a restart
        replays is the worker's, and an integrator's session id there would be resumed as the
        worker's. The ticket file records the session instead, `integrated` records that the
        integrator resolved the conflict, and its session directory is what a restart finds.
        """
        told, session = None, None
        try:
            role = worker.read_role(INTEGRATOR, self.harness_root, self.project)
            tier = self._integrator_tier(attempt)
            run_dir = self._integrator_dir(attempt)
            prompt = worker.integrator_prompt(attempt.ticket, role, conflict.markers, touches=touches,
                                              max_chars=tier.context_chars,
                                              budget={"max_turns": tier.max_turns, "max_minutes": tier.max_minutes})
            env = worker.session_env(self.project, attempt.id, attempt.number, touches, harness_root=self.harness_root,
                                     import_path=self._import_path(attempt), cwd=attempt.worktree)
            env.update(WAYLINE_RUN=str(run_dir), TICKET_ACCEPTANCE_FILE=str(run_dir / "acceptance.json"),
                       GIT_EDITOR="true")  # `git rebase --continue` opens no editor in a session with no terminal
            request = worker.LaunchRequest(
                role=role.name, model=tier.model, effort=tier.effort, prompt=prompt.text,
                agent_json=role.agent_json(tier.model, tier.effort, tier.max_turns),
                allowed_tools=list(role.allowed_tools), disallowed_tools=list(role.disallowed_tools),
                settings_path=gates.write_worker_settings(run_dir / "settings.json", self.harness_root),
                add_dirs=[str(self.harness_root), str(self.project)], cwd=attempt.worktree, env=env,
                schema_path=self.harness_root / "schemas" / ((role.output_schema or "result") + ".json"),
                max_minutes=tier.max_minutes,
                writable=[str(attempt.worktree)],
            )
            self.say("  ticket %d: rebasing onto main conflicts in %s; launching the integrator (%s %s)"
                     % (attempt.id, ", ".join(conflict.paths), tier.model, tier.effort))
            envelope = worker.launch(request)
        except Exception as failure:  # a role, a prompt, a settings file, or the launch: the ticket is split, not the run
            told = "could not be launched (%s)" % failure
        else:
            limit = pacing.hit_limit(envelope, worker.stderr_tail(run_dir), self.clock(), model=tier.model)
            if limit is not None and not envelope.valid:
                self._pause(limit, "ticket %d's integrator" % attempt.id)
                self._git(attempt.worktree, "rebase", "--abort", ok=None)  # what the refused session began is not left in progress
                try:
                    aside = self._set_aside(run_dir)
                except OSError as failure:  # its one launch stays spent, and the rebase after it fails the ticket as it would
                    told = ("was refused (%s), and its session could not be set aside to be launched again (%s)"
                            % (pacing.refusal(limit), failure))
                else:
                    self.say("  ticket %d's integrator: %s; its session is kept in %s, and it is launched again, never "
                             "resumed, then" % (attempt.id, pacing.refusal(limit), aside.name))
                    return None
            else:
                session = "session `%s` on %s" % (envelope.session_id or "unknown", envelope.model or tier.model)
                result = envelope.structured_output if envelope.valid else None
                if result is None:
                    told = "returned no usable result (%s)" % ("; ".join(envelope.errors) or "no structured output")
                else:
                    told = "returned %s: %s" % (result.get("status"), (result.get("summary") or "").strip() or "no summary")
        self.say("  ticket %d: the integrator %s" % (attempt.id, told))
        attempt.body = tickets.with_result_note(attempt.body, [
            "**Integrator** (attempt %d), %s, on %s: it %s." % (
                attempt.number, session or "no session", ", ".join("`%s`" % path for path in touches), told),
        ])
        tickets.write_ticket(self.ledger, attempt.ticket, attempt.body)
        return told

    def _integrator_waits(self, attempt):
        """Whether the integrator may not launch now: the run holds model work, or it runs on Fable while the hold stands.

        Its request defines the one agent, on its tier's model, so that model says whether it is on Fable.
        The run is asked again after the hold, because the `/usage` the hold may read can say `stop`, and
        so is the tier, because under the fallback consent `auto` a hold that reading began moves it to Opus.
        """
        if self._holds_launches():
            return True
        if self._integrator_tier(attempt).family == pacing.FABLE and self._fable_held() and not self._falls_back():
            self._held_back("ticket %d's integrator" % attempt.id)
            return True
        return self._holds_launches()

    def _integrator_tier(self, attempt):
        """`policy.roles.integrator`'s model and effort, with the ticket's own budget and the model's context cap.

        On Fable while the hold stands under the fallback consent `auto`, it falls back to Opus like any launch.
        """
        entry = (self.policy.get("roles") or {}).get(INTEGRATOR) or {}
        model, effort = entry.get("model") or attempt.tier.model, entry.get("effort") or attempt.tier.effort
        caps = (self.policy.get("context_pack") or {}).get("max_chars") or {}
        tier = Tier(model=model, effort=effort, max_turns=attempt.tier.max_turns, max_minutes=attempt.tier.max_minutes,
                    context_chars=caps.get(pacing.family(model) or model, attempt.tier.context_chars))
        return fallback_tier(self.policy, tier) if tier.family == pacing.FABLE and self._falls_back() else tier

    # --- closing the ticket ---

    def _close(self, attempt, discarded=None, waits_for_owner=None):
        """The findings, the status, `ticket_done`, and the worktree the ticket no longer needs.

        A finding's provenance must resolve in the manifest (decision 6): a cited file on `main` that the
        manifest does not name yet is registered for this attempt, and a finding citing nothing that is
        either is refused, said, and noted on the ticket, without failing the work that filed it.

        A change keep-if-better `discarded` (a `Judgment`) is closed without its integration: its findings
        are negative results, a file they cite in the worktree is cited there, it earns no verdict, and its
        worktree and branch stay (ticket 39).

        A global change (ticket 45) is closed without an integration too: `waits_for_owner` is the note that says
        where its branch stands, it earns no verdict here because the owner reads the branch, and its worktree
        and branch stay.
        """
        notes = self._file_findings(attempt, attempt.result.get("findings") or [], discarded is not None, attempt.worktree)
        if discarded is None and waits_for_owner is None:
            notes += self._file_passages(attempt)  # its work is on `main` now; a change not integrated adds no passage
        if discarded is not None:
            notes.append(self._discard_note(attempt, discarded))
        if waits_for_owner is not None:
            notes.append(waits_for_owner)
        if notes:
            attempt.body = tickets.with_result_note(attempt.body, notes)
        rule = methods.code_rule(attempt.result)
        if rule is not None and discarded is None and waits_for_owner is None:
            # What the verdict judges, kept beside the session so a restarted conductor asks the same (ticket 107).
            methods.write_code_rule(self._attempt_dir(attempt), rule)
        if discarded is None and waits_for_owner is None:
            self._take_verdicts_on_inherited(attempt)
        self._write_ticket(attempt, "done", attempt.result)
        self.ledger.append_event(TICKET_DONE, {"ticket": attempt.id}, ticket=attempt.id)
        if discarded is not None:
            self.say("  ticket %d done and not integrated: its change was discarded" % attempt.id)
            return
        if waits_for_owner is not None:
            self.say("  ticket %d done and not integrated: its branch waits for the owner" % attempt.id)
            return
        if drawings.is_drawing(attempt.ticket):
            self._accept_drawing(attempt)  # a drawing's acceptance is its checks: it earns no verdict (ticket 100)
        else:
            self._queue_verdicts(attempt)
        self._remove_worktree(attempt.id)
        self.say("  ticket %d done" % attempt.id)

    def _accept_drawing(self, attempt):
        """Record an accepted drawing from what its last acceptance in the worktree found (ticket 100)."""
        try:
            value = json.loads((self._attempt_dir(attempt) / DRAWING_CHECKED).read_text(encoding="utf-8"))
            checked = drawings.Checked.from_json(value)
        except (OSError, ValueError, AttributeError):
            checked = drawings.check(self.project, attempt.ticket, self.project, final=True, policy=self.policy, python=self._plotting_python(attempt.ticket))
        try:
            record = drawings.accept(self.project, attempt.ticket, checked)
        except (drawings.DrawingError, ValueError, OSError) as failure:
            self.say("  ticket %d: its drawing could not be recorded: %s" % (attempt.id, failure))
            return
        drawn = [entry["id"] for entry in record["plots"] + record["tables"]]
        self.say("  ticket %d: drawing %s-%d accepted: %s%s" % (
            attempt.id, record["result"], record["version"], ", ".join(drawn) or "no plot",
            "; left out %s" % ", ".join(entry["what"] for entry in record["left_out"]) if record["left_out"] else ""))

    def _file_findings(self, attempt, findings, negative, worktree):
        """File each finding whose provenance resolves, negative when `negative`; the notes on those refused."""
        refused = []
        # An inference a drawing makes about the research is a finding under its result's heading (ticket 100).
        drawn = drawings.result_heading(self.project, attempt.ticket) if drawings.is_drawing(attempt.ticket) else None
        for index, finding in enumerate(findings, start=1):
            provenance = finding["provenance"]
            if negative:
                provenance = self._in_worktree(provenance, worktree)
            problem = self._unresolved(attempt, provenance)
            if problem is not None:
                refused.append("A finding was refused: %s (%s)" % (problem, finding["text"]))
                self.say("  ticket %d: a finding was refused: %s" % (attempt.id, problem))
                continue
            record = {
                "id": "t%d-a%d-f%d" % (attempt.id, attempt.number, index),
                "ticket": attempt.id,
                "text": finding["text"],
                "provenance": provenance,
                "negative": bool(negative or finding.get("negative", False)),
                # A finding is a Results passage (decision 17): its heading (the ticket's title when it named none),
                # the finding a scope-down narrows, and the ticket's objectives.
                "heading": drawn or finding.get("heading") or attempt.ticket["title"],
                # A discarded change displaces nothing: its findings stand beside what they would have replaced. Nor does a
                # drawing, which is read-only on the research (ticket 100).
                "replaces": None if negative or drawn else finding.get("replaces"),
                "objectives": list(attempt.ticket.get("objectives") or []),
                # What this project's evidence says of the inherited claim it replaces (ticket 93).
                "evidence": None if negative or drawn else finding.get("evidence"),
                # Why its evidence overrides the owner's passage it replaces (ticket 88).
                "reason": None if negative or drawn else finding.get("reason"),
            }
            if record["id"] in self.view.findings:
                continue  # filed before a restart
            if not negative:
                self._manifest_own_tags(attempt, finding["text"])
            try:
                line = sections.file_finding(self.ledger, record, wave=self._wave_key(), render=False)
            except sections.SectionError as failure:
                refused.append("A finding was refused: %s (%s)" % (failure, finding["text"]))
                self.say("  ticket %d: a finding was refused: %s" % (attempt.id, failure))
                continue
            attempt.findings += 1
            self._owner_overridden(attempt, line)
        if attempt.findings:
            sections.render_section(self.ledger, sections.RESULTS)
        return refused

    def _wave_key(self):
        """The wave a passage or a finding lands in, unique across runs: `<run>/<number>`."""
        return "%s/%d" % (self._run_key, self.number)

    def _file_passages(self, attempt, passages=None):
        """Write the passages the attempt returned (or `passages`), through the ledger, and render the sections they
        touched; the notes on those refused.

        Called once the ticket's work is on `main` (for a running result, once its jobs closed and its change was
        kept), under the ledger lock, so tickets adding to one section are written one at a time in the order the wave
        carries them, which is id order. A passage filed before a restart (the same `by`, section, heading, and text)
        is not filed again.
        """
        refused, touched = [], set()
        passages = attempt.result.get("passages") if passages is None else passages
        by = sections.by_ticket(attempt.id, attempt.number)
        with self.ledger.lock():
            filed = {(item.get("section"), item.get("heading"), item.get("text")) for item in sections.read_passages(self.ledger)
                     if item.get("by") == by}
            for item in [entry for entry in passages or [] if isinstance(entry, dict)]:
                key = (item.get("section"), " ".join(str(item.get("heading") or "").split()), str(item.get("text") or "").strip())
                if key in filed:
                    continue
                try:
                    self._manifest_own_tags(attempt, item.get("text"))
                    record = sections.add_passage(self.ledger, item.get("section"), item.get("heading"), item.get("text"), by=by,
                                                  replaces=item.get("replaces"), objectives=attempt.ticket.get("objectives") or [],
                                                  ticket=attempt.id, wave=self._wave_key(), render=False, evidence=item.get("evidence"),
                                                  reason=str(item.get("reason") or "").strip() or None)
                    touched.add(item.get("section"))
                    self._owner_overridden(attempt, record)
                except sections.SectionError as failure:
                    refused.append("A passage was refused: %s (%s)" % (failure, item.get("heading")))
                    self.say("  ticket %d: a passage was refused: %s" % (attempt.id, failure))
            sections.render_sections(self.ledger, only=[name for name in sections.SECTIONS if name in touched])
        return refused

    def _owner_overridden(self, attempt, record):
        """Under autonomy `interactive`, a passage or finding that replaced an owner's passage is a notice (ticket 88).

        The `passage` or `finding` event already carries `replaces_owner` and the reason, which the account lists under
        "Changed without asking you"; at the other autonomies that listing is the whole of it.
        """
        if not (record or {}).get("replaces_owner") or self._autonomy() != INTERACTIVE:
            return
        self.notify(sections.PASSAGE, "%s: ticket %d replaced your passage %s in %s: %s" % (
            self.project.name, attempt.id, record.get("replaces"), sections.TITLES.get(record.get("section"), "Results"),
            record.get("reason") or "no reason given"), self.project, attempt.id)

    def _manifest_own_tags(self, attempt, text):
        """A passage's or finding's `res` tags of the attempt's own run name files the linter took from its worktree, which
        its branch carried to `main`: manifest each under this run, the one the tag names, as the run that wrote it."""
        provenance = _provenance()
        own = goals.run_id(attempt.id, attempt.number)
        for sentence in provenance.sentences(str(text or "")):
            for found in sentence.tags:
                kind, parts = provenance.parse_tag(found)
                if kind != "res" or not parts or parts["run_id"] != own:
                    continue
                artifact = Path(parts["artifact"])
                path = self.project / artifact
                if artifact.is_absolute() or ".." in artifact.parts or not _inside(path, self.project) or not path.is_file():
                    self.say("  ticket %d: `{%s}` names no file on main, so it stays unresolved" % (attempt.id, found))
                    continue
                provenance.register_artifact(self.ledger, artifact.as_posix(), None, own, attempt.id)

    def _in_worktree(self, provenance, worktree):
        """A discarded change's `<path>#<locator>` spelled at the worktree it stays in, when the file is there.

        Its artifacts never reach `main`, so a path that names a file of the worktree names that file,
        not whatever `main` holds under the same name.
        """
        artifact, sep, locator = str(provenance).partition("#")
        if not sep or not artifact or Path(artifact).is_absolute() or ".." in Path(artifact).parts:
            return provenance
        if worktree is None or not (Path(worktree) / artifact).is_file():
            return provenance
        relative = (Path(worktree) / artifact).relative_to(self.project).as_posix()
        return "%s#%s" % (relative, locator)

    def _unresolved(self, attempt, provenance):
        """Why a finding's `<path>#<locator>` does not resolve in the manifest, registering a cited file on `main`; None when it does."""
        from wayline import provenance as provenance_module  # the provenance module pulls in the gates and the report
        artifact, sep, locator = str(provenance).partition("#")
        if not sep or not artifact or not locator:
            return "provenance %r is not <path>#<locator>" % provenance
        if artifact in provenance_module.manifest_paths(provenance_module.read_manifest(self.ledger)):
            return None
        path = self.project / artifact
        if Path(artifact).is_absolute() or ".." in Path(artifact).parts or not _inside(path, self.project) or not path.is_file():
            return "provenance %r cites %s, which is neither in manifest.json nor a file in the project" % (provenance, artifact)
        provenance_module.register_artifact(self.ledger, artifact, None, goals.run_id(attempt.id, attempt.number), attempt.id)
        return None

    # --- the decider (decision 10; ticket 31) ---

    def _decide(self, result):
        """Wave step 5: under autonomy `autonomous`, launch the decider on every open decision ticket not human-only.

        One session per ticket, taken here like a verdict rather than picked as a worker: at the decider's
        tier (`policy.roles.decider`), with `decision.json` as its schema and no worktree, since it writes
        nothing but its answer. It runs beside the wave in a verdict slot (ticket 129), and the wave that finds
        it returned carries it (`_carry_decision`). It is model work, so it waits under pacing and, when its
        tier is Fable, under the hold on Fable's weekly window, falling back to Opus when the consent says
        (decision 15). A ticket answered is closed in the wave that carries it, so what it paused launches in
        that wave; one the decider was refused turns human-only and waits for the owner; one nobody could
        decide is handed to a person (`ticket_needs_human`) rather than tried again every wave. The empty
        frontier's tickets are decided in one session of their own, in a slot the same way.
        """
        if not self._decider_takes():
            return
        try:
            asked = decisions.for_the_decider(self.project, self.view)
        except (ValueError, OSError) as failure:
            self.say("  the decision tickets could not be read for the decider: %s" % failure)
            return
        frontier = self._frontier_entries(asked)
        asked = [(fields, body, record) for fields, body, record in asked if stopping.frontier_objective(fields.get("origin")) is None]
        if frontier:
            key = SlotKey(FRONTIER_SLOT, _frontier_key(frontier))
            if key not in self.in_slots:
                if not self._may_open_slot():
                    return
                self._launch_decider(key, decider.frontier_subject(frontier), self._carry_frontier, frontier, result)
        for fields, body, record in asked:
            key = SlotKey(DECISION_SLOT, str(fields["id"]))
            if key in self.in_slots:
                continue  # its decider is running
            if not self._may_open_slot():
                return
            self._launch_decider(key, decider.Subject.from_ticket(fields, body, record), self._carry_decision,
                                 (fields, body, record), result)

    @staticmethod
    def _frontier_entries(asked):
        """The empty frontier's decision tickets among those put to the decider, as `decider.decide_frontier` takes them."""
        return [(fields, body, record, stopping.frontier_objective(fields.get("origin"))) for fields, body, record in asked
                if stopping.frontier_objective(fields.get("origin")) is not None]

    def _launch_decider(self, key, subject, carry, state, result, run_dir=None):
        """One decider session opened in a verdict slot (ticket 129), unless it waits on Fable's held window.

        The hold, the consent, and the fallback are read once, here, as for a verdict (`_falls_back_for`); a session that
        cannot even be prepared is carried at once as the failure it is.
        """
        what = "the decider on %s" % subject.name
        falls_back = self._falls_back_for(decider.decides_on_fable(self.policy), what)
        if falls_back is None:
            return
        try:
            session = decider.DecisionSession(subject, project=self.project, harness_root=self.harness_root, policy=self.policy,
                                              fall_back=falls_back, run_dir=run_dir)
        except SESSION_FAILURES as failure:
            self._carry_at_once(_SlotSession(key, what, None, carry, state=state), failure, result)
            return
        self._open_slot(_SlotSession(key, what, session, carry, fall_back=falls_back, state=state,
                                     busy=(Path(session.request.env["WAYLINE_RUN"]),)))

    def _carry_decision(self, slot, answer, result):
        """The decider's answer on one decision ticket (ticket 129). An answered ticket is closed at once, so what it
        paused is launchable in this same wave; an answer a restart found already journaled is applied, not written again."""
        fields, body, record = slot.state
        identifier = fields["id"]
        if self._held_or_limited(answer, slot.what):
            return None
        if self._journaled(answer):
            self.say("  ticket %d: the decider's answer was journaled before the restart; it is applied" % identifier)
            outcome = None
        else:
            outcome = decider.decide_ticket(self.project, fields, body, record, harness_root=self.harness_root, policy=self.policy,
                                            notify=self.notify, taken=answer)
            if outcome.status == "failed":
                self._decider_failed(identifier, outcome.why)
                return None
            self.say("  ticket %d: %s" % (identifier, outcome.line))
        if outcome is None or outcome.status == "decided":
            result.decided.append(identifier)
            self._tail()
            self._apply_answers()  # closed now, so what the answered ticket paused is launchable in this wave
        return None

    def _carry_frontier(self, slot, answer, result):
        """The decider's one answer on the empty frontier's tickets (ticket 87), carried as `_carry_decision` carries one."""
        entries = slot.state
        if self._held_or_limited(answer, slot.what):
            return None
        if self._journaled(answer):
            self._tail()
            self._apply_answers()
            return None
        outcome, decided = decider.decide_frontier(self.project, entries, harness_root=self.harness_root, policy=self.policy,
                                                   notify=self.notify, taken=answer)
        if outcome.status == "failed":
            for fields, _, _, _ in entries:
                self._decider_failed(fields["id"], outcome.why)
            return None
        self.say("  %s" % outcome.line)
        result.decided.extend(decided)
        if decided:
            self._tail()
            self._apply_answers()
        return None

    def _carry_proposal(self, slot, answer, result):
        """The decider's reconsideration of one parked proposal, carried by the wave that found it returned (ticket 129)."""
        if self._held_or_limited(answer, slot.what):
            return None
        if not self._journaled(answer):
            outcome = decider.decide_proposal(self.project, slot.state, harness_root=self.harness_root, policy=self.policy,
                                              notify=self.notify, taken=answer)
            if outcome.status == "failed":
                self.say("  parked proposal %s: the decider could not reconsider it: %s" % (slot.key.subject, outcome.why))
                return None
            self.say("  %s" % outcome.line)
        result.reconsidered.append(slot.key.subject)
        return None

    def _journaled(self, answer):
        """Whether the journal already holds what this session answered (a `verdict` or a `decision` from its session id):
        a conductor that died between the journal and the carry left it there, and it is carried, never written twice."""
        if isinstance(answer, BaseException):
            return False
        self._tail()
        if isinstance(answer, gates.Verdict):
            return bool(answer.session_id) and (answer.session_id, answer.subject, answer.verdict_type) in self.view.journaled_verdicts
        return bool(answer[1].session_id) and answer[1].session_id in self.view.journaled_decisions

    def _decider_takes(self):
        """Whether the decider is launched in this wave: autonomy `autonomous`, a decider role that reads, and pacing `normal`.

        Without the role every decision ticket waits for the owner (`schedule.awaits_owner`), and a max-effort
        session is never cheap, so `cheap_only` holds it as it holds a verdict.
        """
        return (self._autonomy() == schedule.AUTONOMOUS and not self._paced_down()
                and decisions.decider_ready(self.harness_root, self.project))

    def _decider_failed(self, identifier, why):
        """A decision ticket nobody could decide: `ticket_needs_human`, and the ticket waits for a person.

        The status leaves the frontier, so the run can end, while the ticket still pauses what it holds and
        `wayline answer` still takes the owner's answer; a retry every wave would spend a max-effort session
        each time on the same failure.
        """
        self.ledger.append_event(TICKET_NEEDS_HUMAN, {"ticket": identifier, "question": "the decider could not answer it: %s" % why},
                                 ticket=identifier)
        self._set_status(identifier, "needs_human", ["- the decider could not answer it: %s" % why])
        self.say("  ticket %d: the decider could not answer it (%s); it waits for a person" % (identifier, why))

    def _reconsider_parked(self, result):
        """The end of the wave: under `autonomous`, the decider reconsiders every parked proposal not yet reconsidered.

        Each answer is a `decision` with no ticket, `proposal <id>: admit` or `keep parked`. `decide_proposal`
        (ticket 31) only journals that opinion; `proposals.apply_admitted` (ticket 37) reads it back afterward and
        actually admits an `admit` within the cap, or leaves it parked for a later wave's cap to allow it. One
        already reconsidered is not asked again. The same pacing and hold rules as `_decide`, and the same slots:
        each session runs beside the wave in a verdict slot, and a later wave carries it (`_carry_proposal`, ticket 129).
        """
        if not self._decider_takes():
            return
        parked = decisions.parked_proposals(self.project)
        if parked:
            events, _ = self.ledger.read_events()
            taken = decider.reconsidered(self.project, events)
            for proposal in parked:
                key = SlotKey(PROPOSAL_SLOT, str(proposal["id"]))
                if key.subject in taken or key in self.in_slots or not self._may_open_slot():
                    continue
                self._launch_decider(key, decider.Subject.from_proposal(proposal), self._carry_proposal, proposal, result)
        try:
            admitted = proposals.apply_admitted(self.project, policy=self.policy, harness_root=self.harness_root,
                                                wave_cap=self._proposal_cap, notify=self.notify)
        except (ValueError, OSError) as failure:
            self.say("  a proposal the decider admitted could not be taken up: %s" % failure)
            return
        for outcome in admitted:
            if outcome["outcome"] == "admitted":
                self.say("  parked proposal %s: admitted as ticket %d" % (outcome["id"], outcome["ticket"]))

    # --- the Type-B gate (decision 11) ---

    def _take_verdicts_on_inherited(self, attempt, result=None):
        """A done ticket's verdicts on inherited claims (ticket 97): a verification ticket's verdict recorded with its route,
        and every verdict on an inherited claim kept beside the session for the fresh verifier, so a restart asks the same.
        `result` is the `running` result of a ticket whose jobs closed it, else the attempt's own."""
        result = attempt.result if result is None else result
        try:
            verification.take_result(self.project, attempt.ticket, result)
            items = verification.verdict_items(self.project, attempt.ticket, result)
        except (verification.VerificationError, verification.VerificationUnreadable, ValueError, OSError) as failure:
            self.say("  ticket %d's verdicts on inherited claims could not be recorded: %s" % (attempt.id, failure))
            return
        if items:
            path = self._attempt_dir(attempt) / INHERITED_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(items, indent=2) + "\n", encoding="utf-8")

    def _inherited_items(self, identifier, number):
        """The verdicts on inherited claims kept beside a ticket attempt's session (ticket 97), or None."""
        try:
            items = json.loads((worker.session_dir(self.project, identifier, number) / INHERITED_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return items if isinstance(items, list) and items else None

    def _queue_verdicts(self, attempt):
        """Queue the verdicts this done ticket earned; nothing is launched from here.

        The queue is drained later in the wave, once every worker's outcome has been carried,
        because a verdict is model work like any other: it is paced with the rest, and it must not
        hold the integration of the tickets behind it; it runs beside the wave, in a slot of its own (ticket 129).
        """
        outputs = attempt.result.get("outputs_written") or attempt.ticket.get("outputs") or []
        try:
            waiting = objective_changes.take_result(self.project, attempt.id, attempt.number, attempt.result.get("objective_proposals"))
        except (objective_changes.ProposalError, ValueError, OSError) as failure:
            self.say("  ticket %d's objective proposals could not be journaled: %s" % (attempt.id, failure))
            waiting = []
        asks = gates.ticket_asks(
            attempt.ticket, attempt.difficulty, attempt.tier.model,
            tickets.relative_path(attempt.ticket), commit=attempt.commit, outputs=outputs, rung=attempt.tier.rung,
            no_diff=attempt.no_diff or attempt.id in self.view.integrated_empty, code_rule=methods.code_rule(attempt.result),
            inherited=self._inherited_items(attempt.id, attempt.number), objectives=waiting,
        )
        if not asks:
            return
        self.verdicts.append(_Queued(attempt.id, attempt.number, asks))
        self.say("  ticket %d earned %d verdict(s): %s"
                 % (attempt.id, len(asks), ", ".join(ask.verdict_type for ask in asks)))

    def _drain_verdicts(self, result):
        """Launch the queued verdicts into free verdict slots (`policy.max_parallel_verdicts`), a ticket's one at a time.

        A verdict is a session the wave polls, as a worker is (ticket 129): it is launched here, carried by the wave that
        finds it returned (`_poll_slots`), and the wave goes on reading results, launching jobs, and launching tickets
        meanwhile. A ticket's verdicts are taken one after another, its next one launched in the same slot once the one
        before passed, and it is accepted only once every one of them passed.

        Pacing holds the whole queue rather than part of it: a ticket whose first verdict passed
        and whose second was never taken is neither accepted nor failed, and leaving one in that
        state across a window boundary is worse than leaving both for the next wave. `cheap_only`
        holds it too, because a verdict runs above the work it judges, is not on the rung ladder,
        and so is never stepped down to a cheaper rung the way a ticket launch is (decision 16).
        A verdict already running when pacing turns finishes, as a worker does.

        While the hold on Fable's weekly window stands, a done ticket any of whose verdicts runs on
        Fable keeps every one of them queued, and the other tickets' verdicts are taken, unless the
        fallback consent is `auto`: then a fresh Opus session takes each of them at the table's effort,
        and its `verdict` carries `fallback_from: fable` (decision 15).
        """
        if not self.verdicts:
            return
        if self._paced_down():
            self.say("  %d ticket(s) wait for a verdict; pacing says %s"
                     % (len(self.verdicts), self.action))
            return
        queued, self.verdicts = self.verdicts, []
        for entry in queued:
            if SlotKey(VERDICT_SLOT, str(entry.ticket)) in self.in_slots:
                self.verdicts.append(entry)  # never launched over the verdict already in its slot
                continue
            falls_back = self._falls_back_for(self._verdicts_on_fable(entry), "the verdicts on ticket %d" % entry.ticket)
            if falls_back is None or not self._may_open_slot():
                # The ticket's verdicts wait whole: on the hold, on a refusal or a `/usage` reading met in this wave, or on a slot.
                self.verdicts.append(entry)
                continue
            self._launch_ticket_verdict(entry, falls_back, result)
        waiting = (sorted(entry.ticket for entry in self.verdicts if self._verdicts_on_fable(entry))
                   if self.view.hold is not None and not self._falls_back() else None)
        if waiting and waiting != self._said_waiting:
            self.say("  ticket(s) %s wait for a verdict on Fable while Fable's weekly window is held"
                     % ", ".join(str(identifier) for identifier in waiting))
        self._said_waiting = waiting

    def _launch_ticket_verdict(self, entry, fall_back, result, run_dir=None, tree=None):
        """A ticket's next verdict, `entry.asks[0]`, opened in a verdict slot (or prepared for a restart to re-adopt).

        It reads a fixed tree (`_fixed_tree`), so `main` moving on through another ticket's integration cannot change what
        it reads. `fall_back` is this wave's answer for a verdict on Fable (`_drain_verdicts`), handed to the gate so that
        it never reads the consent apart from the wave: true takes it on Opus at the table's effort. Returns the slot.
        """
        ask = entry.asks[0]
        key = SlotKey(VERDICT_SLOT, str(entry.ticket))
        slot = _SlotSession(key, "ticket %d's %s verdict" % (entry.ticket, ask.verdict_type), None, self._carry_ticket_verdict,
                            step=ask.verdict_type, attempt=entry.attempt, fall_back=bool(fall_back), state=entry)
        try:
            slot.tree = tree if run_dir is not None else self._fixed_tree(key, ask.paths)
            slot.session = gates.session_for(ask, project=self.project, harness_root=self.harness_root, policy=self.policy,
                                             fall_back=bool(fall_back), told=self._pinned_for(entry.ticket), cwd=slot.tree,
                                             run_dir=run_dir)
        except SESSION_FAILURES as failure:
            if run_dir is None:
                self._remove_tree(slot.tree)
            self._carry_at_once(slot, failure, result)
            return None
        slot.busy = (Path(slot.session.request.env["WAYLINE_RUN"]),)
        return slot if run_dir is not None else self._open_slot(slot)

    def _carry_ticket_verdict(self, slot, answer, result):
        """What one ticket's verdict came to, carried by the wave that found it returned (ticket 129).

        A pass launches the ticket's next verdict in the same slot, or accepts the ticket when it was the last; a fail fails
        the ticket with the findings. A verdict the hold on Fable's window kept, or a usage window refused, is queued again
        whole from that verdict on; one nobody could take leaves the ticket `done` and unaccepted. A verdict the journal
        already holds from this session (a restart's re-adoption) is carried from it and not journaled again.
        """
        entry = slot.state
        ask = entry.asks[0]
        if self.in_slots.get(slot.key) is slot and self._stale_verdict(entry):
            self.say("  %s: the attempt it judged is no longer the ticket's done work; its answer is dropped" % slot.what)
            self._close_slot(slot, SLOT_SUPERSEDED)
            return None
        if self._held_or_limited(answer, slot.what):
            self.verdicts.insert(0, entry)
            if isinstance(answer, gates.FableHeld):
                self.say("  ticket %d: its %s verdict waits for Fable's weekly window" % (entry.ticket, ask.verdict_type))
            return None
        if isinstance(answer, BaseException):
            # A verdict nobody could take is not a verdict against the ticket. It keeps the
            # `done` its machine checks earned and is not accepted, which is what the status
            # verb shows and what holds any dependent of a difficulty-5 ticket.
            self.say("  ticket %d: the %s verdict could not be taken (%s); the ticket stays "
                     "done and unaccepted" % (entry.ticket, ask.verdict_type, answer))
            return None
        verdict = answer
        self.say("  ticket %d: the %s verdict %s on %s (session %s)%s"
                 % (entry.ticket, ask.verdict_type, "passed" if verdict.passed else "failed",
                    verdict.model or "an unnamed model", verdict.session_id or "unknown",
                    ", falling back from %s" % verdict.fallback_from if verdict.fallback_from else ""))
        if not self._journaled(verdict):
            # Its own effects first and its journal line last, so a verdict the journal holds has had them all: a carry
            # tried again after it raised, or a restart's re-adoption, takes none of them twice.
            self._heard_verdict(verdict, "ticket %d's %s verdict" % (entry.ticket, ask.verdict_type))
            self._admit_verdict_proposals(entry.ticket, ask, verdict)
            self._take_objective_judgments(entry, ask, verdict)
            self._journal_once(verdict)
        if not verdict.passed:
            self._reject(entry, verdict)
            result.rejected.append(entry.ticket)
            return None
        result.verdicts_passed += 1
        if len(entry.asks) > 1:
            # The ticket's next verdict, in the same slot, unless the run holds it now; then it is queued first.
            following = _Queued(entry.ticket, entry.attempt, entry.asks[1:])
            falls_back = self._falls_back_for(self._verdicts_on_fable(following), "the verdicts on ticket %d" % entry.ticket)
            if falls_back is None or self._holds_sessions():
                self.verdicts.insert(0, following)
                return None
            self._close_slot(slot)
            self._launch_ticket_verdict(following, falls_back, result)
            return None
        self._accept_ticket(entry, verdict)
        result.accepted.append(entry.ticket)
        return None

    def _stale_verdict(self, entry):
        """Whether a verdict's attempt is no longer the ticket's done work: the ticket was rerun, cancelled, or done again."""
        known = self.view.tickets.get(entry.ticket)
        latest = known.latest if known is not None else None
        try:
            status = self._ticket(entry.ticket)[0]["status"]
        except (ConductorError, ValueError, OSError):
            return True
        return status != "done" or latest is None or latest.number != entry.attempt

    def _retire_verdicts(self, identifier):
        """A rerun or a cancel ends the ticket's verdicts (ticket 129): the queued ones dropped, the one in its slot stopped and
        ended, so no answer about the attempt that is gone is carried against the one to come."""
        self.verdicts = [entry for entry in self.verdicts if entry.ticket != identifier]
        slot = self.in_slots.get(SlotKey(VERDICT_SLOT, str(identifier)))
        if slot is None:
            return
        base = Path(slot.session.request.env["WAYLINE_RUN"]) if slot.session is not None else None
        if slot.pid is not None and base is not None:
            worker.terminate(slot.pid, base)
        self._close_slot(slot, SLOT_SUPERSEDED)
        self.say("  %s: stopped, the attempt it judged is gone" % slot.what)

    def _journal_once(self, verdict):
        """Journal a verdict a slot carried, unless the journal already holds it from the same session (ticket 129)."""
        if not self._journaled(verdict):
            gates.journal_verdict(self.ledger, verdict)
            self._tail()

    # --- the verdict slots (ticket 129) ---

    def _verdict_slots(self):
        """`policy.max_parallel_verdicts`: the verdict and decider sessions this conductor runs at once, beside its workers."""
        return self._whole_number("max_parallel_verdicts", VERDICT_SLOTS, "sessions")

    def _paced_down(self):
        """Whether pacing holds the sessions that `cheap_only` holds: a verdict, the decider, a split, a replan, the run-end gates.

        A `cheap_only` a reading set holds them all. A blind one (ticket 144) holds them while a session of theirs is in a slot,
        so they are taken one at a time: a blind run with only those left would otherwise launch nothing, and no stream
        would ever end the blindness. The first session's stream is the reading.
        """
        if self.action == schedule.NORMAL:
            return False
        return not ("action" in self._blind and self.action == schedule.CHEAP_ONLY and not self.in_slots)

    def _holds_sessions(self):
        """Whether no session that pacing cannot step down a rung may start now: launches are held (`_holds_launches`), or
        pacing holds such a session (`_paced_down`)."""
        return self._holds_launches() or self._paced_down()

    def _may_open_slot(self):
        """Whether a verdict or decider session may start now: the run allows model work, pacing allows it, a slot is free."""
        return not self._holds_sessions() and len(self.in_slots) < self._verdict_slots()

    def _in_verdicts(self):
        """The tickets still in their verdicts: queued, or with one in a slot (ticket 129)."""
        return ({entry.ticket for entry in self.verdicts}
                | {int(key.subject) for key in self.in_slots if key.kind == VERDICT_SLOT})

    def _falls_back_for(self, on_fable, what):
        """The one check before a verdict or decider session on Fable starts (decision 15): whether it falls back to Opus,
        or None when it waits on Fable's held window, which is named for the ask of decision 15."""
        if not (on_fable and self._fable_held()):
            return False
        if self._falls_back():
            return True
        self._held_back(what)
        return None

    def _held_or_limited(self, answer, what):
        """The one reading of a slot session's failure (ticket 129): the hold on Fable's window named for the ask of
        decision 15, a usage window's refusal pausing the run, both True (the work is taken again later); any other
        failure a session can meet False, for the caller to say; anything else raised again."""
        if isinstance(answer, gates.FableHeld):
            self._held_back(what)
            return True
        if isinstance(answer, gates.UsageLimited):
            self._pause(answer.limit, what)
            self.say("  %s: %s; it is launched again, never resumed" % (what, pacing.refusal(answer.limit)))
            return True
        if isinstance(answer, BaseException) and not isinstance(answer, SESSION_FAILURES):
            raise answer
        return False

    def _fixed_tree(self, key, paths):
        """The tree a verdict reads, which the wave cannot change under it (ticket 129): `main` as it stands, checked out
        detached under `.worktrees/`, with each of the verdict's paths copied over it from the project as it stands now
        (a ticket file's `## Result`, an output git does not hold). Removed when the slot closes."""
        tree = self.project / WORKTREES / ("slot-%s-%s" % (key.kind, re.sub(r"[^A-Za-z0-9]+", "-", key.subject).strip("-")[:60]))
        self._remove_tree(tree)
        self._git(self.project, "worktree", "add", "-q", "--detach", str(tree), "HEAD")
        for entry in paths or ():
            relative = Path(str(entry))
            source = self.project / relative
            if relative.is_absolute() or ".." in relative.parts or not source.exists():
                continue
            target = tree / relative
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target)
        return tree

    def _remove_tree(self, tree):
        """Remove a verdict's fixed tree: only ever a directory directly under `.worktrees/` named for a slot."""
        if tree is None or not Path(tree).exists():
            return
        tree = Path(tree)
        if tree.parent.resolve() != (self.project / WORKTREES).resolve() or not tree.name.startswith("slot-"):
            raise ConductorError("%s is not a verdict's fixed tree; it is left where it is" % tree)
        self._git(self.project, "worktree", "remove", "--force", str(tree), ok=None)
        if Path(tree).exists():
            shutil.rmtree(tree, ignore_errors=True)
        self._git(self.project, "worktree", "prune", ok=None)

    def _open_slot(self, slot, adopted=None):
        """Put a session in its verdict slot: launched now, or `adopted` (its journal record) from a conductor that died."""
        self.in_slots[slot.key] = slot
        if adopted is None:
            self._start_slot(slot)
            return slot
        slot.adopted, slot.pid = True, adopted.get("pid")
        slot.run_dir = Path(adopted["run_dir"]) if adopted.get("run_dir") else Path(slot.session.request.env["WAYLINE_RUN"])
        slot.tail = worker.StreamTail(slot.run_dir / "stream.jsonl")
        slot.started_at = _session_started(slot.run_dir) or adopted.get("ts")
        slot.died_resumed = bool(set(adopted.get("resumed") or ()) & {SLOT_DIED, SLOT_TIMEOUT})
        self._journal_slot(slot, SLOT_READOPTED)
        self.say("  %s: re-adopted its session (pid %s)" % (slot.what, slot.pid))
        return slot

    def _start_slot(self, slot, resume=None, reason=None):
        """The slot's session started in a thread of its own: a launch, or a resume `(session id, message)` for `reason`.

        The thread runs the launcher alone; the wave reads, journals, and carries what it returned (`_poll_slots`). Its
        process is journaled as soon as it exists (`slot_session`), so a restart finds it to re-adopt.
        """
        slot.envelope = slot.failure = None
        slot.adopted, slot.begun = False, threading.Event()

        def began(started):
            slot.pid, slot.run_dir = started.pid, Path(started.run_dir)
            slot.tail = worker.StreamTail(started.stream_path)
            slot.started_at = now_ts()
            self._journal_slot(slot, SLOT_LAUNCHED if resume is None else SLOT_RESUMED, reason=reason)
            slot.begun.set()

        def run():
            try:
                if resume is None:
                    slot.envelope = worker.launch(slot.session.request, on_start=began)
                else:
                    slot.envelope = worker.resume(slot.session.request, resume[0], resume[1], on_start=began)
            except Exception as failure:  # carried to the main thread, and read there
                slot.failure = failure
            finally:
                slot.begun.set()
                self._wake.set()

        slot.thread = threading.Thread(target=run, name="wayline-slot-%s-%s" % slot.key, daemon=True)
        slot.thread.start()

    def _journal_slot(self, slot, action, reason=None, session_id=None):
        payload = {"action": action, "kind": slot.key.kind, "subject": slot.key.subject}
        for name, value in (("step", slot.step), ("attempt", slot.attempt), ("pid", slot.pid),
                            ("run_dir", str(slot.run_dir) if slot.run_dir else None),
                            ("worktree", str(slot.tree) if slot.tree else None), ("fall_back", slot.fall_back or None),
                            ("session_id", session_id), ("reason", reason)):
            if value is not None and value is not False:
                payload[name] = value
        if action == SLOT_ENDED:
            payload = {key: payload[key] for key in ("action", "kind", "subject", "step", "reason") if key in payload}
        self.ledger.append_event(SLOT_SESSION, payload, ticket=int(slot.key.subject) if slot.key.kind in TICKET_SLOTS else None)

    def _poll_slots(self, result):
        """Wave step 3 for the sessions in verdict slots (ticket 129): read each one that returned, resume it once when its
        answer cannot be taken yet, and carry it.

        A carry that raises leaves the session in its slot with its answer, which the next wave carries again, so a ticket's
        verdicts are never dropped; every slot is looked at, and the first such exception is raised again, as `_poll` does.
        """
        escaped = None
        for key in list(self.in_slots):
            slot = self.in_slots.get(key)
            if slot is None:
                continue
            try:
                self._poll_slot(slot, result)
            except Exception as failure:
                escaped = failure if escaped is None else escaped
        if escaped is not None:
            raise escaped

    def _poll_slot(self, slot, result):
        if not slot.has_answer:
            returned = self._slot_returned(slot)
            if returned is None:
                return
            if isinstance(returned, BaseException):
                answer = returned
            else:
                try:
                    answer = slot.session.read(returned)
                except SESSION_FAILURES as failure:
                    answer = failure
                if isinstance(answer, gates.Resume):
                    self._start_slot(slot, (returned.session_id, answer.message), SLOT_INVALID)
                    return
            slot.answer, slot.has_answer = answer, True
        self._carry_slot(slot, result)

    def _carry_slot(self, slot, result):
        following = slot.carry(slot, slot.answer, result)  # raises: the answer stays, and the next wave carries it again
        slot.answer, slot.has_answer = None, False
        if following is not None:
            self._journal_slot(slot, SLOT_ENDED, reason=SLOT_CARRIED)  # the step that ended, carried
            slot.session, slot.step = following
            self._start_slot(slot)
        elif self.in_slots.get(slot.key) is slot:
            self._close_slot(slot)

    def _carry_at_once(self, slot, failure, result):
        """A session that could not even be prepared, carried now as the failure it is; nothing held a slot."""
        slot.answer, slot.has_answer = failure, True
        slot.carry(slot, failure, result)

    def _close_slot(self, slot, reason=SLOT_CARRIED):
        self.in_slots.pop(slot.key, None)
        self._journal_slot(slot, SLOT_ENDED, reason=reason)
        self._remove_tree(slot.tree)

    def _slot_returned(self, slot):
        """What a slot's session returned (its envelope, or what its launch raised), or None while it runs."""
        if slot.thread is not None:
            if slot.thread.is_alive():
                return None
            slot.thread = None
            if slot.failure is not None:
                return slot.failure
            return slot.envelope if slot.envelope is not None else ConductorError("the session's thread ended without a result")
        if slot.adopted:
            return self._adopted_slot(slot)
        return None

    def _adopted_slot(self, slot):
        """A re-adopted session, polled without blocking as a re-adopted worker is (`_adopted_returned`): its envelope once
        its stream holds the result; None while its process runs (held to its budget); and once it is gone without one,
        its session resumed once by its id, or, when it had none or was resumed already, launched again in its place."""
        slot.tail.read()
        base = Path(slot.session.request.env["WAYLINE_RUN"])
        if slot.tail.result is not None:
            slot.adopted = False
            return worker.read_envelope(slot.tail.path, slot.session.request.schema_path, record=True)
        if slot.pid is not None and worker.pid_alive(slot.pid, base):
            slot.terminated_at = self._held_to_budget(slot.pid, base, slot.started_at, slot.session.request.max_minutes,
                                                      slot.terminated_at, "%s, re-adopted," % slot.what)
            return None
        slot.adopted = False
        session_id = slot.tail.session_id
        if session_id and not slot.died_resumed:
            slot.died_resumed = True
            timed_out = slot.terminated_at is not None
            message = (SLOT_RESUME_TIMEOUT % slot.session.request.max_minutes) if timed_out else SLOT_RESUME_DIED
            self.say("  %s: its session %s; resuming session %s" % (slot.what, "ran out of time" if timed_out else "died",
                                                                    session_id))
            self._start_slot(slot, (session_id, message), SLOT_TIMEOUT if timed_out else SLOT_DIED)
        else:
            self.say("  %s: its session died without its answer; it is launched again" % slot.what)
            self._start_slot(slot)
        return None

    def _held_to_budget(self, pid, where, started_at, max_minutes, terminated_at, what):
        """One session nobody's launcher is timing (a restart re-adopted it), held to its budget (decision 3): SIGTERM past
        `max_minutes` from `started_at`, then SIGKILL once it outlasts `STOP_WAIT_S`. Returns when SIGTERM was sent."""
        if terminated_at is None:
            started = _parse_ts(started_at)
            if started is None or not max_minutes or (datetime.now(timezone.utc) - started).total_seconds() <= max_minutes * 60:
                return None
            worker.terminate(pid, where)
            self.say("  %s ran past its budget of %s minute(s); sent it SIGTERM" % (what, max_minutes))
            return time.monotonic()
        if time.monotonic() - terminated_at > STOP_WAIT_S:
            worker.terminate(pid, where, hard=True)
        return terminated_at

    def _slot_runs(self, slot):
        """Whether a slot's session is running now: its thread, or a re-adopted process still alive."""
        if slot.thread is not None:
            return slot.thread.is_alive()
        return slot.adopted and slot.pid is not None and worker.pid_alive(slot.pid, Path(slot.session.request.env["WAYLINE_RUN"]))

    def _take_over_slots(self, graph):
        """Resume is start for the verdict slots (ticket 129): every session the journal holds as launched and not carried is
        re-adopted, as a worker is, while what it answers is still owed: a ticket's next verdict, an open decision ticket, a
        parked proposal not reconsidered, the same empty frontier, a sampled claim the report still owes, or a thread of
        the kill argument on the same report. One no longer owed is stopped and ended."""
        for (kind, subject), record in sorted(self.view.slot_sessions.items()):
            key = SlotKey(kind, subject)
            try:
                slot = self._readopted(key, record, graph)
            except SESSION_FAILURES as failure:
                self.say("  the %s session on %s could not be re-adopted: %s" % (kind, subject, failure))
                slot = None
            if slot is not None:
                self._open_slot(slot, adopted=record)
                continue
            orphan = _SlotSession(key, "the %s session on %s" % (kind, subject), None, None, step=record.get("step"))
            base = Path(record["run_dir"]) if record.get("run_dir") else None
            if record.get("pid") is not None and base is not None:
                worker.terminate(record["pid"], base.parent if base.name.startswith("resume-") else base)
            self._journal_slot(orphan, SLOT_ENDED, reason=SLOT_SUPERSEDED)
            if record.get("worktree"):
                self._remove_tree(Path(record["worktree"]))

    def _readopted(self, key, record, graph):
        """The slot a restart re-adopts for one journal record, or None when its work is no longer owed."""
        base = Path(record["run_dir"]) if record.get("run_dir") else None
        if base is not None and base.name.startswith("resume-"):
            base = base.parent
        if key.kind == VERDICT_SLOT:
            identifier = int(key.subject)
            entry = graph.get(identifier)
            owed = self._owed_verdicts(identifier, entry) if entry is not None else None
            if not owed or not owed[2] or owed[1] != record.get("attempt") or owed[2][0].verdict_type != record.get("step"):
                return None
            queued = _Queued(identifier, owed[1], owed[2])
            tree = Path(record["worktree"]) if record.get("worktree") else None
            slot = self._launch_ticket_verdict(queued, bool(record.get("fall_back")), None, run_dir=base, tree=tree)
        elif key.kind in DECIDER_SLOTS:
            slot = self._readopted_decider(key, record, base)
        elif key.kind == CLAIM_SLOT:
            slot = self._readopted_claim(key, record, base)
        else:
            slot = self._readopted_kill(key, record, base)
        if slot is not None and slot.session is not None:
            slot.session.resumed = SLOT_INVALID in (record.get("resumed") or ())
        return slot

    def _readopted_claim(self, key, record, base):
        """A sampled claim's verdict a restart re-adopts, while the report still owes it (ticket 129)."""
        from wayline import provenance, run_end
        text = run_end.report_text(self.project)
        if text is None:
            return None
        owed, _ = run_end.owed_claims(self.project, text, provenance.REPORT_PATH, harness_root=self.harness_root,
                                      policy=self.policy, classifier=self.classifier)
        item = next((item for item in owed if item.subject == key.subject), None)
        if item is None:
            return None
        tree = Path(record["worktree"]) if record.get("worktree") else None
        return self._launch_claim(key, item, None, run_dir=base, tree=tree)

    def _readopted_kill(self, key, record, base):
        """A thread of the kill argument a restart re-adopts, while the report it argues is still owed one (ticket 129):
        the memo's session, or the adjudication's, given the memo its stream holds."""
        from wayline import run_end
        if base is None:
            return None
        tree = Path(record["worktree"]) if record.get("worktree") else None
        gate = run_end.kill_steps(self.project, harness_root=self.harness_root, policy=self.policy,
                                  fall_back=True if record.get("fall_back") else None, cwd=tree, run_dir=base.parent)
        if gate is None or gate.subject != key.subject:
            return None
        if record.get("step") == KILL_MEMO_STEP:
            session = gate.memo_session()
        else:
            memo_session = gate.memo_session()
            memo = memo_session.read(worker.read_envelope(_last_stream(base.parent / KILL_MEMO_STEP),
                                                          memo_session.request.schema_path))
            if isinstance(memo, gates.Resume):
                return None
            session = gate.adjudication_session(memo)
        return _SlotSession(key, "the kill argument on REPORT.md", session, self._carry_kill, step=record.get("step"),
                            fall_back=bool(record.get("fall_back")), tree=tree, state=gate, busy=(base.parent,))

    def _readopted_decider(self, key, record, base):
        # A session already running is re-adopted whatever pacing says now; only the autonomy and the role decide (ticket 129).
        if self._autonomy() != schedule.AUTONOMOUS or not decisions.decider_ready(self.harness_root, self.project):
            return None
        if key.kind == PROPOSAL_SLOT:
            events, _ = self.ledger.read_events()
            if key.subject in decider.reconsidered(self.project, events):
                return None
            proposal = next((item for item in decisions.parked_proposals(self.project) if str(item["id"]) == key.subject), None)
            if proposal is None:
                return None
            subject, carry, state = decider.Subject.from_proposal(proposal), self._carry_proposal, proposal
        else:
            asked = decisions.for_the_decider(self.project, self.view)
            if key.kind == FRONTIER_SLOT:
                entries = self._frontier_entries(asked)
                if not entries or _frontier_key(entries) != key.subject:
                    return None
                subject, carry, state = decider.frontier_subject(entries), self._carry_frontier, entries
            else:
                found = next(((fields, body, record_) for fields, body, record_ in asked if str(fields["id"]) == key.subject), None)
                if found is None:
                    return None
                subject, carry, state = decider.Subject.from_ticket(*found), self._carry_decision, found
        session = decider.DecisionSession(subject, project=self.project, harness_root=self.harness_root, policy=self.policy,
                                          fall_back=bool(record.get("fall_back")), run_dir=base)
        return _SlotSession(key, "the decider on %s" % subject.name, session, carry, fall_back=bool(record.get("fall_back")),
                            state=state, busy=(base,) if base is not None else ())

    def _pinned_for(self, ticket):
        """What a ticket's verdicts are told about the `res` tags of its findings and passages whose files a later run
        changed: which bytes each pins and the commit to read them at (`provenance.pinned_note`, ticket 138)."""
        provenance = _provenance()
        try:
            manifest = provenance.read_manifest(self.ledger)
            texts = [provenance.finding_text(finding, manifest) for finding in provenance.read_findings(self.ledger)
                     if finding.get("ticket") == ticket]
            texts += [item.get("text") for item in sections.read_passages(self.ledger) if item.get("ticket") == ticket]
        except (OSError, ValueError):
            return None
        return provenance.pinned_note(self.project, texts, manifest)

    def _verdicts_on_fable(self, entry):
        """Whether any verdict a done ticket earned runs on Fable: its verifier's tier for the author names Fable."""
        return any(gates.verifies_on_fable(self.policy, ask.author_model) for ask in entry.asks)

    def _heard_verdict(self, verdict, source):
        """Fold the `rate_limit_event`s a verdict's sessions wrote into the readings, as `_observe` folds a worker's.

        The verdict answered, so it stands; a rejected event among them pauses the run, or on Fable's weekly
        window begins the hold (decision 15: a refusal can ride a session that still returned its answer).
        """
        events = list(getattr(verdict, "rate_limit_events", None) or [])
        if not events:
            return
        now = self.clock()
        for event in events:
            self.windows.observe(event, now, pacing.WINDOWS if self.view.hold is not None else pacing.READINGS)
            limit = pacing.rejected(event)
            if limit is not None:
                self._pause(limit, source)
        self._pace()

    def _admit_verdict_proposals(self, ticket, ask, verdict):
        """Admission on the critic's and the verifier's `proposals` (ticket 37), the same rules as a worker's result's.

        `proposed_by` is `verifier` for both roles the schema names it: the critic's depth spot-check
        is a Type-B verdict like the verifier's own, and the ticket schema names one author for both.
        """
        if not verdict.proposals:
            return
        try:
            outcomes = proposals.admit_proposals(
                self.project, verdict.proposals, origin_ticket=ticket,
                origin_prefix="ticket %d's %s verdict" % (ticket, ask.verdict_type), proposed_by="verifier",
                policy=self.policy, harness_root=self.harness_root, wave_cap=self._proposal_cap, notify=self.notify)
        except gates.UsageLimited as refused:  # a refused dedup judge pauses the run rather than failing anything
            self._pause(refused.limit, "the dedup judge")
            self.say("  %s; the proposals it judged are not admitted" % refused)
            return
        except (ValueError, OSError) as failure:
            self.say("  ticket %d's %s verdict proposed ticket(s) that could not be admitted: %s" % (ticket, ask.verdict_type, failure))
            return
        for outcome in outcomes:
            if outcome["outcome"] == "admitted":
                self.say("  ticket %d's %s verdict proposed a ticket: admitted as ticket %d" % (ticket, ask.verdict_type, outcome["ticket"]))
            else:
                self.say("  ticket %d's %s verdict proposed a ticket: parked (%s)" % (ticket, ask.verdict_type, outcome["reason"]))

    def _take_objective_judgments(self, entry, ask, verdict):
        """The verdict's judgment of the ticket's objective proposals, and the ones it made itself, journaled (ticket 91).

        Gathered into the "Objective changes" ticket at once, so what an upheld change pauses is paused before the next pick.
        """
        if not ask.objective_proposals and not verdict.objective_proposals:
            return
        judgments = verdict.objective_judgments
        if not verdict.passed:
            # The attempt that proposed them is redone: its proposals rest on work the verdict rejected (ticket 91).
            judgments = [{"proposal": number, "upheld": False, "why": "ticket %d's %s verdict failed, so the attempt that "
                          "proposed it is redone" % (entry.ticket, ask.verdict_type)}
                         for number in range(1, len(ask.objective_proposals or []) + 1)]
        try:
            if ask.objective_proposals:
                objective_changes.take_judgments(self.project, ask.objective_proposals, judgments)
            if verdict.objective_proposals:
                objective_changes.take_verdict(self.project, entry.ticket, entry.attempt, ask.verdict_type, verdict.objective_proposals)
        except (objective_changes.ProposalError, ValueError, OSError) as failure:
            self.say("  ticket %d's %s verdict judged objective proposals that could not be recorded: %s"
                     % (entry.ticket, ask.verdict_type, failure))
            return
        upheld = sum(1 for judgment in judgments if judgment.get("upheld"))
        self.say("  ticket %d's %s verdict upheld %d of %d objective proposal(s)%s" % (
            entry.ticket, ask.verdict_type, upheld, len(ask.objective_proposals or []),
            " and proposed %d itself" % len(verdict.objective_proposals) if verdict.objective_proposals else ""))
        self._objective_changes()

    def _accept_ticket(self, entry, verdict):
        """`done` to `accepted`: the one transition a passing quality verdict makes (decision 2)."""
        self._set_status(entry.ticket, "accepted", self._verdict_note(verdict))
        self.ledger.append_event(TICKET_ACCEPTED, {"ticket": entry.ticket}, ticket=entry.ticket)
        self.say("  ticket %d accepted" % entry.ticket)

    def _reject(self, entry, verdict):
        """A failed verdict: the ticket is failed with the findings as its failure output."""
        reason = REJECTED % (verdict.verdict_type, verdict.model or "verifier",
                             gates.findings_text(verdict.findings))
        self._climb(entry.ticket, entry.attempt, self._step_for(entry.ticket), reason, self._verdict_note(verdict),
                    session_id=verdict.session_id, said="failed its %s verdict" % verdict.verdict_type)

    def _verdict_note(self, verdict):
        """What a verdict has to say in the ticket file: who read it, on what, and what they found.

        The journal carries the same thing, but the ticket file is where a person looks and where
        the next attempt's prompt comes from, so a verdict that reached only the journal would
        have reached neither.
        """
        lines = ["**Verdict (%s): %s** by %s%s, session `%s`."
                 % (verdict.verdict_type, "passed" if verdict.passed else "failed",
                    verdict.model or "an unnamed model",
                    " in place of %s, whose weekly window was spent" % verdict.fallback_from if verdict.fallback_from else "",
                    verdict.session_id or "unknown")]
        if verdict.findings:
            lines.extend(["", gates.findings_text(verdict.findings)])
        return lines

    def _set_status(self, identifier, status, note=()):
        """Write one ticket's status, and any note, through the ledger, outside any attempt at it.

        The Type-B gate runs after the attempt was carried and its worktree removed, so there is
        no `_Attempt` left to write from and no new result to append.
        """
        ticket, body = self._ticket(identifier)
        if note:
            body = tickets.with_result_note(body, note)
        tickets.write_ticket(self.ledger, dict(ticket, status=status), body)

    def _next_step(self, attempt):
        """The step of the escalation chain this failure lands on: the one resume while it is unspent, else what is after it."""
        if not attempt.resumed and attempt.session_id and self._ladder()["resume"]:
            return RESUME
        return self._step_from(attempt.id)

    def _fail(self, attempt, reason, next_step):
        """Journal the failure and leave the worktree and the branch for the attempt that follows.

        A failure whose step is `needs_human` hands the ticket to a person at once (`_after_failure`). A drawing takes
        its one resume and then no step (`NO_STEP`, ticket 100).
        """
        if drawings.is_drawing(attempt.ticket) and next_step != RESUME:
            next_step = NO_STEP
        self.ledger.append_event(TICKET_FAILED, {
            "ticket": attempt.id, "attempt": attempt.number, "reason": reason, "next": next_step,
        }, ticket=attempt.id, session_id=attempt.session_id)
        self._write_ticket(attempt, "failed", attempt.result)
        self.say("  ticket %d failed: %s (next: %s)" % (attempt.id, reason, next_step))
        self._after_failure(attempt.id, next_step, reason)
        if next_step == NEEDS_HUMAN:
            attempt.ticket = dict(attempt.ticket, status="needs_human")

    def _needs_human(self, attempt, question):
        if drawings.is_drawing(attempt.ticket):
            # A drawing asks nobody (ticket 100): the plotter's question is its failure, which takes its resume or no step.
            self._fail(attempt, "the plotter asked for a person: %s" % question, self._next_step(attempt))
            return
        self.ledger.append_event(TICKET_NEEDS_HUMAN, {"ticket": attempt.id, "question": question},
                                 ticket=attempt.id)
        self._write_ticket(attempt, "needs_human", attempt.result)
        self.say("  ticket %d needs a person: %s" % (attempt.id, question))
        self._tell_owner(attempt.id, question)

    # --- the escalation chain and the difficulty adjustment (decision 5; ticket 38; by rung, decision 16) ---

    def _ladder(self):
        """`policy.escalation`, over the defaults of decision 14."""
        ladder = dict(LADDER)
        ladder.update(self.policy.get("escalation") or {})
        return ladder

    def _max_tier(self):
        """The highest difficulty `policy.difficulty` names: no tier up and no raise goes past it."""
        tiers = [int(key) for key in (self.policy.get("difficulty") or {}) if str(key).isdigit()]
        return max(tiers, default=tickets.HARDEST)

    def _effective_difficulty(self, fields):
        """The difficulty level the ticket's next attempt launches at.

        A `pinned_difficulty` wins, whatever the run raised. Otherwise the ticket's own difficulty, moved up by
        every raise the run journaled for its kind (`difficulty_raised` from that level); never past the top level.
        A ticket last rerun `--fresh` (ticket 128) is not moved by its kind's raises. A tier up no longer moves the
        level (decision 16): it counts rungs, and `_effective_rung` is where it lands.
        """
        pinned = fields.get("pinned_difficulty")
        if pinned is not None:
            return pinned
        known = self.view.tickets.get(fields["id"])
        if known is not None and known.fresh:
            return min(fields["difficulty"], self._max_tier())
        difficulty, raised, seen = fields["difficulty"], self.view.raised.get(fields["kind"]) or {}, set()
        while difficulty in raised and difficulty not in seen:
            seen.add(difficulty)
            difficulty = raised[difficulty]
        return min(difficulty, self._max_tier())

    # --- the rung the next attempt launches on (decision 16; ticket 61) ---

    def _top_rung(self):
        """The highest rung the rung ladder has: no tier up climbs past it."""
        return len(ladder(self.policy))

    def _effective_rung(self, fields):
        """The rung of the rung ladder the ticket's next attempt launches on.

        The level's own rung (`policy.difficulty` over `_effective_difficulty`, so a pin and a kind raise both
        count), lifted to the rung floor every tier up the chain took left behind: one rung above the rung the
        attempt it sent up ran on. A raise and a tier up do not add, they take the higher of the two. A journal
        written before the rung ladder carries no `rung` on its launches, so its floor is counted by tier ups
        from the level's rung instead. Never past the ladder's top rung.
        """
        rung = rung_of(self.policy, self._effective_difficulty(fields))
        known = self.view.tickets.get(fields["id"])
        if known is not None and known.taken(TIER_UP):
            floor = known.rung_floor if known.rung_floor is not None else rung + known.taken(TIER_UP)
            rung = max(rung, floor)
        return min(rung, self._top_rung())

    def _ran_on(self, identifier):
        """The rung the ticket's latest attempt ran on, or None when no journal records one."""
        known = self.view.tickets.get(identifier)
        latest = known.latest if known is not None else None
        return latest.rung if latest is not None else None

    def _next_rung(self, identifier):
        """The rung a tier up would launch the ticket's next attempt on, or None when there is none above it.

        One rung above the rung the attempt that failed ran on, and never below the rung the ticket would
        launch on anyway: a kind raise journaled since may already have lifted it that far, and then the
        tier up lands where the raise put it rather than a rung past it. A journal older than the rung
        ladder records no rung, so the rung the next attempt would launch on stands in for it.
        """
        fields = self._fields(identifier)
        if fields is None or _role_model(self.policy, fields) is not None:
            return None  # a drawing or a `lit` ticket runs on its role's tier, no rung, and has none to climb to
        rung, ran = self._effective_rung(fields), self._ran_on(identifier)
        rung = max(rung, ran + 1) if ran is not None else rung + 1
        return rung if rung <= self._top_rung() else None

    def _at_top_rung(self, identifier):
        """Whether the chain left this ticket with nowhere to climb: it has a ticket file, and no rung above it.

        A ticket whose file is gone has no rung at all, and is handed over without a reason rather than
        reported as one the ladder ran out on.
        """
        fields = self._fields(identifier)
        return fields is not None and _role_model(self.policy, fields) is None and self._next_rung(identifier) is None

    def _rung_family(self, rung):
        """The model family of a rung of the rung ladder, or None for a rung the ladder does not have."""
        rungs = ladder(self.policy)
        if not isinstance(rung, int) or isinstance(rung, bool) or not 1 <= rung <= len(rungs):
            return None
        entry = rungs[rung - 1]
        return pacing.family(entry.get("model")) if isinstance(entry, dict) else None

    def _tier_up_reaches_fable(self, identifier):
        """Whether a tier up would take this ticket onto Fable from a rung that is not.

        Rung 5 to rung 6 on the v1.0.0 rung ladder. Read by family, so only a project's own Fable
        rungs make it true: on the shipped rung ladder a tier up stays on Opus up to the top rung
        (ticket 70). That is the one step the split comes before (decision 16): Fable's weekly window
        is the scarce resource, so the cheaper remedy is tried first, and the ticket climbs onto Fable
        only after it. The family compared against is the one the attempt that failed ran on, not the
        one the rung below the tier up's happens to be: a kind raise can lift the target two rungs
        above the attempt, and the climb onto Fable is still a climb onto Fable.
        """
        above = self._next_rung(identifier)
        if above is None or self._rung_family(above) != pacing.FABLE:
            return False
        ran = self._ran_on(identifier)
        return self._rung_family(ran if ran is not None else above - 1) != pacing.FABLE

    def _fields(self, identifier):
        """The ticket's frontmatter, or None when no ticket file has that id."""
        return next((fields for fields in tickets.read_tickets(self.project) if fields["id"] == identifier), None)

    def _step_order(self, identifier):
        """The escalation steps after the resume, in the order this ticket takes them (decision 16).

        `policy.escalation.then` gives the order while the tier up stays inside the failed attempt's own model
        family: the tier up first, since one rung up is the cheaper remedy. When the tier up would take the
        ticket onto Fable and the failed attempt was not there, the split comes first, so the scarce Fable week
        is spent only after the planner has had its try.
        """
        order = [step for step in self._ladder()["then"] if step in (SPLIT, TIER_UP)]
        if SPLIT in order and TIER_UP in order and self._tier_up_reaches_fable(identifier):
            order = sorted(order, key=lambda step: 0 if step == SPLIT else 1)
        return order

    def _step_from(self, identifier, start=None):
        """The first step after the resume this ticket can still take, in `_step_order` order, from `start` on.

        A split is taken once, and never for a decision ticket, which is answered, nor for a ticket a split cut, so
        splits do not recurse, nor for the harness ticket of a change record, which the record owns as no cut of the
        graph takes it back (`plan.superseded_by`). A tier up is taken `policy.escalation.tier_up` times at most, and never for a pinned
        ticket or one already on the ladder's top rung, which has nowhere to climb (decision 16); there, under
        `autonomous`, the tier up's place takes a `redo` once when `_takes_redo` says so (ticket 134). A step already
        taken counts as spent, so a step that could not be taken sends the ticket on to the next. `start` is where a
        failure that names its own step begins (an integration that conflicted starts at the split); `needs_human`
        is what is left once every step is spent or none can be taken.
        """
        self._tail()  # what this wave journaled about the ticket so far counts
        ladder, known, fields = self._ladder(), self.view.tickets.get(identifier), self._fields(identifier)
        if fields is None:
            return NEEDS_HUMAN
        if drawings.is_drawing(fields):
            return NO_STEP  # a drawing past its resume takes no step (ticket 100)
        taken = known.taken if known is not None else (lambda name: 0)
        order = self._step_order(identifier)
        if start in order:
            # `start` is where this failure begins, not a cut: an integration that conflicted begins at the
            # split, and still goes on to the tier up when the split is spent, whichever order the two are in.
            order = [start] + [step for step in order if step != start]
        for step in order:
            if step == SPLIT and not taken(SPLIT) and fields["kind"] != tickets.DECISION and not self._cut_by_split(identifier) \
                    and self._change_record(identifier, fields) is None:
                return SPLIT
            if step == TIER_UP and taken(TIER_UP) < ladder["tier_up"] and fields.get("pinned_difficulty") is None \
                    and self._next_rung(identifier) is not None:
                return TIER_UP
            if step == TIER_UP and self._takes_redo(identifier):
                return REDO
        return NEEDS_HUMAN

    def _takes_redo(self, identifier):
        """Whether the tier up's place takes a `redo` for this ticket (ticket 134): under `autonomous`, on the rung
        ladder's top rung, once, after a verdict on the ticket's latest attempt failed on a concrete blocker.

        A ticket on the top rung has no tier up, and a split of a one-module ticket recuts the same work, so on ticket
        122's live run four tickets whose verdicts named what to mend at a file and a line waited the night on a person.
        The redo is the tier up's place, so the order of decision 16 stands: it comes before the split, as a tier up
        inside a family does, and it never climbs, onto Fable or anywhere (a project whose top rung is Fable redoes on
        Fable before its split too). A pinned ticket takes it: the redo stays on the rung the pin names. Under
        `interactive` and `checkpoints` the owner is there to be asked.
        """
        known = self.view.tickets.get(identifier)
        if known is None or known.taken(REDO) or self._autonomy() != schedule.AUTONOMOUS:
            return False
        failed = known.failed_verdict
        if failed is None or failed.attempt != known.attempt or not gates.concrete_findings(failed.findings):
            return False
        return self._at_top_rung(identifier)

    def _cut_by_split(self, identifier):
        """Whether a split cut this ticket, as the note its body carries says."""
        from wayline import plan  # the plan module pulls in the registry and the planner's session
        try:
            _, body = self._ticket(identifier)
        except ConductorError:
            return False
        return plan.split_from(body) is not None

    def _step_for(self, identifier):
        """The step of a failure met outside the attempt's own session (a job, a verdict): as `_next_step`, from the journal."""
        self._tail()  # the session this wave journaled for the attempt is the one to resume
        known = self.view.tickets.get(identifier)
        latest = known.latest if known is not None else None
        if latest is not None and latest.session_id and not latest.spent and self._ladder()["resume"]:
            return RESUME
        return self._step_from(identifier)

    def _climb(self, identifier, number, step, reason, note=(), session_id=None, said="failed"):
        """Journal `ticket_failed` with `step` for a ticket no attempt object is carrying, and act on it as `_fail` does."""
        if step != RESUME and drawings.is_drawing(self._fields(identifier)):
            step = NO_STEP
        self.ledger.append_event(TICKET_FAILED, {"ticket": identifier, "attempt": number, "reason": reason, "next": step},
                                 ticket=identifier, session_id=session_id)
        self._set_status(identifier, "failed", list(note))
        self.say("  ticket %d %s: %s (next: %s)" % (identifier, said, reason.split("\n")[0], step))
        self._after_failure(identifier, step, reason)

    def _after_failure(self, identifier, step, reason):
        """What every failure does once journaled: the difficulty adjustment, and a person told when the chain is spent.

        A ticket the chain leaves on the ladder's top rung, with nowhere to climb, is handed over with
        `reason: top_rung`, which `status`, the dashboard, and `REPORT.md` read as "at the ladder's top
        rung" (decision 16).
        """
        self._tail()
        if step == NO_STEP:
            # A drawing that still fails (ticket 100): its result keeps its last accepted drawing, listed in the account.
            fields = self._fields(identifier)
            try:
                drawings.fail(self.project, fields, reason)
            except (drawings.DrawingError, ValueError, OSError) as failure:
                self.say("  ticket %d: its failed drawing could not be recorded: %s" % (identifier, failure))
            self.say("  ticket %d: the drawing failed; its result keeps its last accepted drawing" % identifier)
            self._closed_without_step = True
            self._remove_worktree(identifier)  # no later attempt will use it: the drawing is closed for good
            return
        self._adjust_difficulty(identifier)
        if step != NEEDS_HUMAN:
            return
        top = self._at_top_rung(identifier)
        question = "it failed%s and no step of the escalation chain is left: %s" % (
            " on rung %d, the rung ladder's top rung" % self._top_rung() if top else "", reason)
        payload = {"ticket": identifier, "question": question}
        if top:
            payload["reason"] = TOP_RUNG
        self.ledger.append_event(TICKET_NEEDS_HUMAN, payload, ticket=identifier)
        self._set_status(identifier, "needs_human")
        self._tail()
        self.say("  ticket %d needs a person: its escalation chain is spent%s"
                 % (identifier, " and it is %s" % TOP_RUNG_NOTE if top else ""))
        self._tell_owner(identifier, question)

    def _tell_owner(self, identifier, question):
        """The notification of a ticket that needs a person (decision 7), claimed by this run so the tick does not send it again."""
        self.notify(TICKET_NEEDS_HUMAN, "%s: ticket %d needs a human: %s" % (self.project.name, identifier, question.split("\n")[0]),
                    self.project, identifier)

    def _adjust_difficulty(self, identifier):
        """Raise the ticket's kind one tier for the rest of the run once its attempts failed `raise_after_failures` times at a tier.

        The failures counted are the run's failed attempts (`View.failures`: an attempt that fell back to Opus is never
        among them, decision 15) of unpinned tickets of the same kind at the tier the failed attempt launched at. A kind
        is raised from a tier once; a pinned ticket neither counts nor is raised.
        """
        found = {fields["id"]: fields for fields in tickets.read_tickets(self.project)}
        fields, known = found.get(identifier), self.view.tickets.get(identifier)
        if fields is None or fields.get("pinned_difficulty") is not None or known is None or known.latest is None:
            return
        tier = self.view.failures.get((identifier, known.latest.number))
        kind = fields["kind"]
        if tier is None or tier >= self._max_tier() or tier in (self.view.raised.get(kind) or {}):
            return
        if not self._ran_at_its_level(identifier, known.latest.number):
            return
        failed = [key for key, difficulty in self.view.failures.items()
                  if difficulty == tier and (found.get(key[0]) or {}).get("kind") == kind
                  and (found.get(key[0]) or {}).get("pinned_difficulty") is None
                  and self._ran_at_its_level(*key)]
        if len(failed) < self._ladder()["raise_after_failures"]:
            return
        self.ledger.append_event(DIFFICULTY_RAISED, {"kind": kind, "from": tier, "to": tier + 1})
        self._tail()
        self.say("  %d %s attempt(s) failed at difficulty %d (%s); %s tickets at difficulty %d launch at %d for the rest of the run"
                 % (len(failed), kind, tier, ", ".join("ticket %d attempt %d" % key for key in sorted(failed)), kind, tier, tier + 1))

    def _ran_at_its_level(self, identifier, number):
        """Whether this failed attempt counts toward its kind's raise: it ran on the rung its level names.

        An attempt the escalation chain lifted a rung did not run at what its difficulty level says, so
        counting it would raise a whole kind off one ticket's own climb (decision 16). It is left out for
        the reason a fallback attempt is (decision 15): the level names one rung, and the attempt ran on
        another. A journal older than the rung ladder records no rung, and counts as it always did.
        """
        known = self.view.tickets.get(identifier)
        attempt = known.attempts.get(number) if known is not None else None
        if attempt is None or attempt.rung is None or attempt.difficulty is None:
            return True
        try:
            return attempt.rung == rung_of(self.policy, attempt.difficulty)
        except ConductorError:
            return True  # a policy with no rung for the level: the launch fails on it, and says so there

    def _owed_steps(self):
        """The failed tickets that wait on a step a wave takes (`replay.WAVE_STEPS`: resume, tier up, redo, split), by id."""
        found = {fields["id"]: fields for fields in tickets.read_tickets(self.project)}
        return [identifier for identifier, known in sorted(self.view.tickets.items())
                if known.step in replay.WAVE_STEPS and identifier not in self.flight
                and (found.get(identifier) or {}).get("status") == "failed"]

    def _escalate(self, result, only=None):
        """Take every failed ticket up the step its last `ticket_failed` names; model work, so only while launches are allowed.

        `only` names the tickets to take, every one when None: while the run rests on an end, its drawings alone.

        A step that sends the ticket on to another (a split that fails goes to the tier up) is followed in the same
        wave, so the tier up it lands on launches now rather than a wave later. Each step is looked at once a wave
        per ticket, and every step is taken a bounded number of times, so the pass ends.
        """
        seen = set()
        while True:
            owed = [(identifier, self.view.tickets[identifier].step) for identifier in self._owed_steps()
                    if only is None or identifier in only]
            owed = [item for item in owed if item not in seen]
            if not owed or self._holds_launches():
                return
            for item in owed:
                seen.add(item)
                self._take_step(item[0], result)

    def _take_step(self, identifier, result):
        """One failed ticket taken up its escalation step, unless pacing holds it."""
        if self._holds_launches():
            return
        step = self.view.tickets[identifier].step
        if step == SPLIT and self._paced_down():
            return  # the planner's session is never cheap, so `cheap_only` holds it as it holds a verdict
        try:
            if step == RESUME:
                took = self._resume_failed(identifier)
            elif step == TIER_UP:
                took = self._tier_up(identifier)
            elif step == REDO:
                took = self._redo(identifier)
            else:
                took = self._split(identifier)
        except (ValueError, OSError) as failure:  # a role, a prompt, a settings file, or a git step
            self.flight.pop(identifier, None)
            after = self._step_from(identifier)  # the step that could not be taken counts as taken
            self._climb(identifier, self.view.tickets[identifier].attempt, after,
                        "the %s step could not be taken: %s" % (step, failure))
            took = True
        if took:
            result.escalated.append((identifier, step))

    def _resume_failed(self, identifier):
        """The `resume` step: the failed attempt's session, resumed once with the failure output; whether it was taken.

        A failure met after the session returned (a job, a verdict, the integration) is given to that session, in the
        worktree it wrote, made again from the ticket branch or from `main` when the integration removed it. An attempt
        with no session to resume, or whose resume is spent, goes to the next step instead. The resume waits, like any
        on Fable, while the hold stands and the consent waits; under fallback a fresh Opus session takes it.
        """
        known = self.view.tickets[identifier]
        latest = known.latest
        if self._busy() >= self._slots() or schedule.holds_model_work(self.action) or self._launch_room() <= 0:
            return False  # a resume is a worker like any launch: it waits for a slot, and for the pacing to allow a session
        # A resume is the attempt's own session again, on the model it was launched on: pacing steps a
        # launch down a rung (decision 16), never a session already under way.
        if latest is None or not latest.session_id or latest.spent:
            self._climb(identifier, known.attempt, self._step_from(identifier),
                        "%s; its session cannot be resumed" % (known.failure or "it failed"))
            return True
        ticket, body = self._ticket(identifier)
        attempt = _Attempt(ticket, body, latest.number, self._worktree(identifier))
        attempt.role = worker.read_role(ticket["role"], self.harness_root, self.project)
        attempt.difficulty = latest.difficulty if latest.difficulty is not None else self._effective_difficulty(ticket)
        attempt.tier = self._tier_ran(latest.rung, attempt.difficulty, ticket.get("budget"), ticket, latest)
        if latest.fallback_from:
            attempt.tier, attempt.fallback_from = fallback_tier(self.policy, attempt.tier), latest.fallback_from
        attempt.session_id, attempt.session_journaled = latest.session_id, True
        attempt.started = True
        self._prepare(attempt, self._fallback_notes(attempt) if latest.fallback_from else ())
        if self._held_on_fable(attempt.request) and not self._falls_back():
            self._held_back("ticket %d's resume" % identifier)
            return False
        message = RESUME_FAILED % (known.failure or "no reason was recorded", tickets.relative_path(ticket))
        self._write_ticket(attempt, "running")
        attempt.want = _Want(ACCEPTANCE_FAILED, message)
        self.flight[identifier] = attempt
        started = self._start_wanted(attempt)
        if started is True:
            self.say("  ticket %d: resuming session %s once with the failure output (escalation: resume)" % (identifier, latest.session_id))
        return bool(started)

    def _tier_up(self, identifier):
        """The `tier_up` step: the ticket is opened again, and its next attempt launches one rung up in a new session.

        The rung is the one `_effective_rung` reads back from the journal's floor, so the launch itself needs
        nothing from here: it reads the same rung, and a Fable rung the hold is holding falls back, waits, or
        asks there as the fallback consent says (decision 15), like any other launch on Fable.
        """
        return self._open_for_a_fresh_attempt(
            identifier, "Escalated one rung up: the next attempt launches on rung %d (%s), in a new session.",
            "its next attempt launches one rung up, on rung %d (%s)")

    def _redo(self, identifier):
        """The `redo` step (ticket 134): the ticket is opened again, and its next attempt launches on the same top rung in a
        new session, handed what the verdict found (`_keep_last_failure`) as a tier up is handed the last failure."""
        return self._open_for_a_fresh_attempt(
            identifier, "Redone on rung %d (%s), the rung ladder's top rung, in a new session handed what the verdict found.",
            "its next attempt launches again on rung %d (%s), the top rung, handed what the verdict found")

    def _open_for_a_fresh_attempt(self, identifier, note, said):
        """Open the ticket again for the fresh attempt a `tier_up` or a `redo` sends, on the rung `_effective_rung` reads
        back from the journal; `note` goes in the ticket file and `said` to the run's output, each given the rung and its
        label. Returns True: the step is taken, and the launch does the rest."""
        fields = self._fields(identifier)
        rung = self._effective_rung(fields)
        tier = rung_tier(self.policy, rung, fields.get("budget"))
        self._set_status(identifier, "open", [note % (rung, tier.label)])
        self.say("  ticket %d: escalation: %s" % (identifier, said % (rung, tier.label)))
        return True

    def _planner_falls_back(self, what):
        """Whether the planner may launch now, and on what: `(may, fall_back)`; it waits when it is on Fable, held, and the consent waits."""
        from wayline import specify  # the specify module pulls in the gates and the planner's session
        if specify.planner_tier(self.policy)[0] != pacing.FABLE or not self._fable_held():
            return True, False
        if self._falls_back():
            return True, True
        self._held_back(what)
        return False, False

    def _cut(self, cut, fall_back):
        """The planner's cut of the graph, what `wayline plan --split` and `--replan` run (ticket 34); returns what was written."""
        from wayline import plan  # the plan module pulls in the registry and the planner's session
        return plan.cut_graph(self.project, cut, harness_root=self.harness_root, policy=self.policy, fall_back=fall_back,
                              notify=self.notify, say=lambda text: self.say("  " + text), pre_check=self.plan_pre_check)

    def _launch_cut(self, cut, what):
        """One cut of the graph under the wave's rules: what was written, None when it waits, or the failure it met."""
        may, fall_back = self._planner_falls_back(what)
        if not may:
            return None
        try:
            return self.planner(cut, fall_back)
        except gates.FableHeld:
            self._held_back(what)
            return None
        except gates.UsageLimited as refused:
            self._pause(refused.limit, what)
            self.say("  %s: %s; it is launched again then" % (what, pacing.refusal(refused.limit)))
            return None
        except (ValueError, OSError) as failure:
            return failure

    def _split(self, identifier):
        """The `split` step: the planner replaces the ticket with smaller ones, which parks it; a split that fails needs a person."""
        from wayline import plan
        outcome = self._launch_cut(plan.Cut("split", of=identifier), "the planner's split of ticket %d" % identifier)
        if outcome is None:
            return False
        self._tail()
        if isinstance(outcome, BaseException):
            known = self.view.tickets[identifier]
            self._climb(identifier, known.attempt, self._step_from(identifier), "the planner could not split it: %s" % outcome)
            return True
        self.say("  ticket %d: escalation: split by the planner into ticket(s) %s; it is parked"
                 % (identifier, ", ".join(str(item) for item in outcome.get("tickets") or []) or "none"))
        return True

    # --- the stall (decision 5; ticket 38) ---

    def _stall_waves(self):
        waves = (self.policy.get("stall") or {}).get("waves", STALL_WAVES)
        if isinstance(waves, bool) or not isinstance(waves, int) or waves < 1:
            raise ConductorError("policy.stall.waves is %r; it is a whole number of waves, at least 1" % (waves,))
        return waves

    def _radius(self):
        try:
            return read_harness(self.project).get("radius")
        except (ProjectError, ValueError, OSError):
            return None

    def _check_stall(self, result):
        """Wave step 10: at `policy.stall.waves` settling waves without progress, journal `stall` and act on it.

        The counter is the replayed journal's (`View.stall`), which the `wave` event this wave journaled has moved.
        Under radius `strict` the run ends with `stall_strict` and `REPORT.md` is rendered; otherwise the planner
        re-cuts the open tickets but the drawing tickets and the scope-downs (`_replan`), at this wave's end or as soon
        as the run may
        launch model work.
        """
        if not result.outcomes or result.ended:
            return
        self._tail()
        waves = self._stall_waves()
        if self.view.stall < waves:
            return
        strict = self._radius() == "strict"
        self.ledger.append_event(STALL, {"waves": self.view.stall, "action": STOP if strict else REPLAN})
        self._tail()
        result.stalled = True
        if not strict:
            self.say("  the run stalled: %d settling wave(s) without a closed ticket, a finding, or goal progress; the planner re-cuts "
                     "the open tickets, leaving out the drawing tickets, which code owns, and the scope-downs the run-end gates "
                     "filed" % waves)
            if not self._holds_launches():
                self._replan(result)
            return
        self.reporter()
        # The end of a strict stall (ticket 103): its drawings and its run-end gates once, then `run_ended`; the end notice
        # follows the wave (`_end_notice`). While they are owed the next waves rest on them (`_strict_stall`).
        self._rule_ends(result)

    def _stops_at_stall(self, result):
        """Whether this wave ends the run on a strict stall: then it launches nothing, since nothing would carry what it started."""
        if not result.outcomes or self._progressed(result) or self._work_moves():
            return False
        return self.view.stall + 1 >= self._stall_waves() and self._radius() == "strict"

    def _render_report(self):
        """P7 at a strict stall: `REPORT.md` rendered from the ledger, offline when the classifier cannot run; never raises."""
        from wayline import provenance  # the provenance module pulls in the gates and the report
        for offline in (False, True):
            try:
                rendered = provenance.render_report(self.project, harness_root=self.harness_root, policy=self.policy, offline=offline)
            except (ValueError, OSError) as failure:
                self.say("  REPORT.md could not be rendered%s: %s" % (" offline" if offline else "", failure))
                continue
            self.say("  rendered %s (linter %s)" % (rendered.path, "passed" if rendered.lint.passed else "failed"))
            return rendered
        return None

    def _owed_replan(self):
        """The time of the stall whose replan is still owed, or None: none was asked, this run took it, or a re-cut was written since."""
        stalled = self.view.replan_at
        if stalled is None or stalled == self._replanned:
            return None
        from wayline import plan
        record = plan.read_plan(self.project) or {}
        if record.get("cut") == "replan" and str(record.get("cut_at") or "") >= stalled:
            return None
        return stalled

    def _replan(self, result):
        """The stall's replan: the planner re-cuts every open or blocked ticket but the drawing tickets and the run-end
        gates' scope-downs, from what the journal says failed."""
        stalled = self._owed_replan()
        if stalled is None or self._holds_sessions():
            return
        from wayline import plan
        outcome = self._launch_cut(plan.Cut("replan"), "the planner's replan after the stall")
        if outcome is None:
            return
        self._replanned = stalled
        self._tail()
        if isinstance(outcome, BaseException):
            self.say("  the planner could not re-cut the graph after the stall: %s" % outcome)
            return
        result.escalated.append((None, REPLAN))
        self.say("  the planner re-cut the graph after the stall: ticket(s) %s written, %s parked%s" % (
            ", ".join(str(item) for item in outcome.get("tickets") or []) or "none",
            ", ".join(str(item) for item in outcome.get("superseded") or []) or "none",
            "; decision ticket %d asks to confirm it" % outcome["gate"] if outcome.get("gate") else ""))

    # --- the ticket file ---

    def _ticket(self, identifier):
        for ticket in tickets.read_tickets(self.project):
            if ticket["id"] == identifier:
                return ticket, tickets.read_ticket(tickets.tickets_dir(self.project) / tickets.filename(ticket))[1]
        raise ConductorError("no ticket in %s has id %s" % (tickets.tickets_dir(self.project), identifier))

    def _write_ticket(self, attempt, status, result=None):
        """The status and, once an attempt has a result, the `## Result` section (decision 2)."""
        attempt.ticket = dict(attempt.ticket, status=status)
        if result:
            attempt.body = tickets.with_result(attempt.body, attempt.number, result)
            for line in tickets.result_notes(result):
                self.say("  ticket %d %s" % (attempt.id, line))
        tickets.write_ticket(self.ledger, attempt.ticket, attempt.body)

    # --- the evolve loop (decision 12; ticket 45) ---

    def _policy_files(self):
        """`(st_mtime_ns, st_size)` of `harness.json` and the harness's `policy.json`: what says the policy may have changed."""
        stamp = []
        for path in (self.project / "harness.json", self.harness_root / "policy.json"):
            try:
                found = path.stat()
                stamp.append((found.st_mtime_ns, found.st_size))
            except OSError:
                stamp.append(None)
        return stamp

    def _reread_policy(self):
        """Read the policy again when `harness.json` changed, so a local change is used from this wave (decision 12).

        A policy a caller handed in or assigned stands. One the schema or the ladder refuses is said once and the policy
        the run already had stands, because a wave must not die on an override a harness ticket just wrote.
        """
        if self._policy_given:
            return
        stamp = self._policy_files()
        if stamp == self._policy_stamp:
            return
        self._policy_stamp = stamp
        try:
            policy = policy_for(self.project, self.harness_root)
            check_policy(policy, name="the policy of %s (policy.json under harness.json)" % self.project)
        except (ValidationError, ValueError, OSError) as failure:
            if str(failure) != self._policy_trouble:
                self._policy_trouble = str(failure)
                self.say("  harness.json changed, and the policy it gives is refused, so the one this run had stands: %s" % failure)
            return
        self._policy_trouble = None
        self._policy = policy
        self.say("  harness.json changed; this wave runs under the policy it gives")

    def _run_evolver(self, fall_back):
        """The evolver's session over the pending feedback, what `wayline evolve` runs; returns its report."""
        from wayline import changes  # the evolve loop pulls in the registry, the fixtures, and the session helpers
        return changes.evolve(self.project, harness_root=self.harness_root, policy=self.policy, fall_back=fall_back,
                              notify=self.notify, say=lambda text: self.say("  " + text), pre_check=self.plan_pre_check)

    def _evolve(self, result):
        """Launch the evolver when feedback is pending, so a local change is filed now and used from the next wave.

        It is a max-effort session like the decider's: `cheap_only` holds it, the hold on Fable's weekly window holds
        it or sends it to Opus as the fallback consent says, and a usage window that refuses it pauses the run. A list
        the evolver got wrong twice is marked read by `changes.evolve`, so it is said here and not launched again.
        """
        from wayline import changes
        # The journal this wave already folded names the items; a file the owner dropped since is found by one scan of
        # `research/feedback/`, and only then is the journal read again.
        journaled = {item["id"]: item["source"] for item in self.view.feedback}
        if not changes.pending_feedback(self.project, journaled=journaled):
            return
        what = "the evolver's session"
        if self._paced_down():
            return
        fall_back = False
        if changes.evolves_on_fable(self.policy) and self._fable_held():
            if not self._falls_back():
                self._held_back(what)
                return
            fall_back = True
        try:
            report = self.evolver(fall_back)
        except gates.FableHeld:
            self._held_back(what)
            return
        except gates.UsageLimited as refused:
            self._pause(refused.limit, what)
            self.say("  %s: %s; it is launched again then" % (what, pacing.refusal(refused.limit)))
            return
        except (ValueError, OSError) as failure:
            self.say("  %s failed, and the feedback it read waits for the owner: %s" % (what, failure))
            return
        self._tail()
        for line in changes.render_report(report).splitlines():
            self.say("  " + line)

    def _change_record(self, identifier, ticket=None):
        """The change record harness ticket `identifier` was filed for, read now; None for any other ticket."""
        if self._changes.get(identifier, True) is None:
            return None
        if ticket is None:
            try:
                ticket, _ = self._ticket(identifier)
            except ConductorError:
                return None
        if ticket.get("kind") != "harness" or not str(ticket.get("origin") or "").startswith("change "):
            self._changes[identifier] = None
            return None
        from wayline import changes
        record = changes.read_change(self.project, changes.change_of(ticket))
        self._changes[identifier] = None if record is None else record["id"]
        return record

    def _global_change(self, identifier):
        """The record of the global change ticket `identifier` works on, whose worktree is one of the harness repository's."""
        record = self._change_record(identifier)
        return record if record is not None and record["scope_kind"] == "global" else None

    def _prove(self, attempt, record):
        """The fixture run on the old subject, where it fails, and on the change, where it passes: True, `failed`, or `session`.

        The old subject of a local change is the project's `main`, the directory itself; that of a global change is
        the commit its branch left the harness `main` at, checked out for the length of the proof. A proven change's
        baseline is committed on the branch, so the registry finds a model-authored skill's fixture passed.
        """
        from wayline import changes
        proven = record.get("proof") or {}
        if proven.get("head") and proven["head"] == self._head(attempt.worktree):
            return True  # proven already, and the branch has not moved: an integration carried again is not proven again
        # The old subject of a local override or a new skill stands in from this conductor's own harness.
        prover = self.prover or functools.partial(changes.prove, harness_root=self.harness_root)
        holder = old = None
        try:
            if record["scope_kind"] == "global":
                holder = tempfile.mkdtemp(prefix="wayline-old-subject-")
                old = changes.old_subject(self.harness_root, record, holder)
            proof = prover(record["fixture"], old or self.project, attempt.worktree, self.policy)
        except (ValueError, OSError) as failure:
            self._fail(attempt, "the fixture %s could not be run: %s" % (record["fixture"], failure), self._next_step(attempt))
            return "failed"
        finally:
            if old is not None:
                changes.drop_old_subject(self.harness_root, old)
            if holder is not None:
                shutil.rmtree(holder, ignore_errors=True)
        if proof.waits:
            attempt.integrating, attempt.want = True, _Want(INTEGRATE)
            self.say("  ticket %d: the run of fixture %s stopped for cost before it could say; it is carried again" % (attempt.id, record["fixture"]))
            return "session"
        if proof.problem is not None:
            self._fail(attempt, proof.problem, self._next_step(attempt))
            return "failed"
        head = changes.commit_all(attempt.worktree, "ticket %d: the baseline of fixture %s" % (attempt.id, record["fixture"]))
        changes.set_status(self.project, record["id"], record["status"], proof={"old": proof.old or "", "new": proof.new or "", "head": head})
        self.say("  ticket %d: fixture %s fails on the old subject and passes on the change" % (attempt.id, record["fixture"]))
        return True

    def _finish_global(self, attempt, record):
        """A global change is never integrated here: its branch is checked and waits for the owner (decision 12).

        The harness tests and the full fixture suite run on `evolve/<id>`. A failure fails the attempt like a failed
        acceptance; a pass closes the ticket as done, leaves the branch and its worktree for the owner to read and
        merge, and marks the record `awaiting_owner`, which `wayline evolve` tags once the harness `main` holds it.
        """
        from wayline import changes
        try:
            commit, checks = changes.check_global(self.project, record, self.global_checks)
        except (ValueError, OSError) as failure:
            self._fail(attempt, "the branch %s could not be checked: %s" % (record["branch"], failure), self._next_step(attempt))
            return "failed"
        stored = [dict(item, tail=item.get("tail") or "") for item in checks]
        failed = [item for item in checks if item["exit_code"] != 0]
        if failed:
            changes.set_status(self.project, record["id"], record["status"], commit=commit, checks=stored)
            self._fail(attempt, "on %s, %s failed (exit %d): %s" % (record["branch"], failed[0]["name"], failed[0]["exit_code"],
                                                                  " | ".join((failed[0].get("tail") or "").splitlines()[-3:])),
                       self._next_step(attempt))
            return "failed"
        changes.set_status(self.project, record["id"], "awaiting_owner", commit=commit, checks=stored)
        self._close(attempt, waits_for_owner="The harness tests and the full fixture suite pass on `%s` at %s, in %s. It waits for the "
                    "owner to merge it into the harness main; `wayline evolve` then tags the result." % (record["branch"], commit[:12], record["worktree"]))
        return "done"

    # --- worktrees and commits ---

    def _worktree(self, identifier):
        record = self._global_change(identifier)
        if record is not None:
            return Path(record["worktree"])  # a global change works on `evolve/<id>`, in a worktree of the harness repository
        return self.project / WORKTREES / str(identifier)

    def _add_worktree(self, attempt):
        """`.worktrees/<id>` on `ticket/<id>` from `main`, reusing what an earlier attempt left."""
        record = self._global_change(attempt.id)
        if record is not None:
            from wayline import changes
            return changes.add_global_worktree(self.harness_root, record)
        self._commit_harness_json(attempt)
        branch = BRANCH % attempt.id
        if (attempt.worktree / ".git").exists():
            if self._git(attempt.worktree, "rev-parse", "--abbrev-ref", "HEAD", ok=None).stdout.strip() == branch:
                return attempt.worktree
            self._remove_worktree(attempt.id, branch=False)
        elif attempt.worktree.exists():
            raise ConductorError("%s exists and is not a worktree; remove it and run again" % attempt.worktree)
        self._git(self.project, "worktree", "prune")
        known = self._git(self.project, "rev-parse", "--verify", "--quiet",
                          "refs/heads/" + branch, ok=None).returncode == 0
        self._git(self.project, "worktree", "add", *([] if known else ["-b", branch]),
                  str(attempt.worktree), branch if known else MAIN)
        return attempt.worktree

    def _commit_harness_json(self, attempt):
        """Commit a `harness.json` left uncommitted, before a ticket that edits it leaves or rejoins `main`.

        Every writer commits the file itself (`project.write_harness`, ticket 127); what is left is an owner's hand edit
        or a commit git refused. A harness ticket whose touch set names the file (a local policy change, ticket 45)
        would otherwise branch from a stale copy and meet a fast-forward git refuses.
        """
        if HARNESS_JSON not in (attempt.ticket.get("touches") or []):
            return
        commit_harness(self.project, "as it stood before ticket %d" % attempt.id)

    def _remove_worktree(self, identifier, branch=True):
        record = self._global_change(identifier)
        if record is not None:
            from wayline import changes
            changes.remove_global_worktree(self.harness_root, record, branch=branch)
            return
        path = self._worktree(identifier)
        if path.exists():
            self._git(self.project, "worktree", "remove", "--force", str(path), ok=None)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
        self._git(self.project, "worktree", "prune")
        if branch:
            self._git(self.project, "branch", "-D", BRANCH % identifier, ok=None)

    def _render_reproduce(self):
        """Re-render `REPRODUCE.md`, `reproduce.json`, the locks, and `README.md` in `code/` (decision 17, ticket 106).

        Only after a wave that changed `code/` or ran a job a current finding cites (or changed which runs the findings
        cite); the paths written are committed with the wave, and the next push of the code repository carries them.
        A render that fails is said and tried again by the next wave.
        """
        try:
            return reproduce.render_if_changed(self.project)
        except (OSError, ValueError) as failure:
            self.say("  REPRODUCE.md was not rendered: %s; the next wave tries again" % failure)
            return []

    def _commit_ledger(self, rendered=()):
        """Commit what the wave wrote under `research/`, so `main` stays clean for the next fast-forward.

        The session directories of the attempts, verdicts, and decider sessions still in flight are left for a later wave. Their
        worker, or the thread waiting on it, is still writing there (`result.json`, the worker's
        `acceptance.json`), and a file renamed into place while `git add` reads the directory fails
        the whole add. The wave that carries an attempt commits its directory.
        """
        busy = [":(exclude)" + self._attempt_dir(attempt).relative_to(self.project).as_posix()
                for attempt in self.flight.values()]
        # The sessions in verdict slots write their own directories the same way (ticket 129).
        busy += [":(exclude)" + Path(os.path.realpath(path)).relative_to(self.project).as_posix()
                 for slot in self.in_slots.values() for path in slot.busy if _inside(Path(path), self.project)]
        planted = containment.planted(self.project, [self.ledger.research])
        for line in planted:
            self.say("  left out of the ledger's commit: %s" % line)
            busy.append(":(exclude)" + os.path.relpath(line.split(" is a ", 1)[0].removesuffix("/.git"), self.project))
        rendered = list(rendered)
        with self.ledger.lock():  # a commit to `main`, like the fast-forward of an integration
            self._git(self.project, "add", "--", RESEARCH, *busy, *rendered)
            if self._git(self.project, "diff", "--cached", "--name-only", "--", HEARTBEAT_PATH).stdout.strip():
                # A project laid out before the heartbeat was ignored: keep the file out of the commit.
                self._git(self.project, "reset", "-q", "--", HEARTBEAT_PATH)
            if self._git(self.project, "diff", "--cached", "--quiet", "--", RESEARCH, *rendered, ok=None).returncode == 0:
                return None
            self._git(self.project, "commit", "-q", "-m", LEDGER_COMMIT % self.number, "--", RESEARCH, *busy, *rendered)
            return self._head(self.project)

    def _head(self, path):
        return self._git(path, "rev-parse", "HEAD").stdout.strip()

    def _git(self, cwd, *args, ok=(0,)):
        """One git command under the project's committer identity; `ok=None` hands back the exit code."""
        return _git_command(cwd, *args, identity=self._who(), ok=ok)

    def _who(self):
        """A committer identity, only when the project's repository has none of its own."""
        if self._who_args is None:
            done = _git_command(self.project, "config", "user.email", ok=None)
            self._who_args = () if done.stdout.strip() else IDENTITY
        return self._who_args


# --- the resume message and the touch set ---------------------------------------------------


# What a drawing's last acceptance in its worktree found, kept beside its session for the close (ticket 100).
DRAWING_CHECKED = "drawing_check.json"


def _last_stream(run_dir):
    """The stream of a session directory's last session: its latest `resume-<k>`'s, else its own."""
    resumes = sorted((int(path.name.split("-", 1)[1]), path) for path in Path(run_dir).glob("resume-*")
                     if path.name.split("-", 1)[1].isdigit() and (path / "stream.jsonl").is_file())
    return (resumes[-1][1] if resumes else Path(run_dir)) / "stream.jsonl"


def _frontier_key(entries):
    """The subject of the decider's session on an empty frontier (ticket 129): its tickets, in id order."""
    return ",".join(str(fields["id"]) for fields in sorted((entry[0] for entry in entries), key=lambda fields: fields["id"]))


def _is_lit(fields):
    """Whether a ticket is a `lit` ticket, which runs on the surveyor's tier (decision 17; ticket 99)."""
    return (fields or {}).get("kind") == survey.KIND


def _role_model(policy, fields):
    """The model a ticket that runs on its role's own tier launches on, never a rung's: a drawing's the plotter's (ticket 100), a
    `lit` ticket's the surveyor's (ticket 99); None for every ticket that runs on a rung of the rung ladder.

    Where the conductor asks whether a ticket is on a rung (a held rung, the hold on Fable, a tier up, the ladder's top),
    it asks this once, so a kind that runs on a role's tier is read the same way everywhere.
    """
    if drawings.is_drawing(fields):
        return drawings.tier(policy).model
    if _is_lit(fields):
        return survey.role_tier(policy)[0]
    return None


def _job_seconds(record):
    """How long the job's last attempt ran, from its two timestamps; 0 when either is missing."""
    attempts = record.get("attempts") or [{}]
    started, ended = _parse_ts(attempts[-1].get("started_at")), _parse_ts(attempts[-1].get("ended_at"))
    if started is None or ended is None:
        return 0
    return max(0, int(round((ended - started).total_seconds())))


def _waiting_kind(reason):
    """What a wait is for, without the readings in its text: `needs 4 core(s)` of `needs 4 core(s) and the load is 7.5 ...`."""
    return None if reason is None else reason.split(" and ")[0]


def _provenance():
    from wayline import provenance  # the provenance module pulls in the gates and the report
    return provenance


def _inside(path, root):
    """Whether `path`, symlinks resolved, lies under `root`."""
    real, base = os.path.realpath(path), os.path.realpath(root)
    return real == base or real.startswith(base + os.sep)


def _moved_out_of(value, old, new):
    """`value` with every string that names `old` or a path under it naming the same path under `new` instead."""
    if isinstance(value, dict):
        return {key: _moved_out_of(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [_moved_out_of(item, old, new) for item in value]
    if isinstance(value, str) and (value == old or value.startswith(old + os.sep)):
        return new + value[len(old):]
    return value


def _session_started(run_dir):
    """When the session in `run_dir` started, as the launcher recorded it in `env.json`, or None."""
    try:
        return json.loads((Path(run_dir) / "env.json").read_text(encoding="utf-8")).get("started_at")
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def _parse_ts(value):
    """A journal timestamp (`ledger.now_ts`) as an aware datetime, or None when it is not one."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _conflicted_text(path):
    """A conflicting file as a stopped rebase left it, for the integrator's prompt; what git left instead when it is not text."""
    try:
        data = path.read_bytes()
    except OSError:
        return "(no file at this path in the stopped rebase: one side deleted it)\n"
    if b"\0" in data[:8000]:
        return "(a binary file of %d bytes; git cannot place conflict markers in it)\n" % len(data)
    return data.decode("utf-8", errors="replace")


def _names(text):
    """The paths `git diff --name-only -z` printed, as a set."""
    return {name for name in text.split("\0") if name}


def _changed_by_integrator(before, after):
    """Why a branch the integrator rebased is not the branch it was given, or None when it still is one."""
    if not after:
        return "the rebased branch carries no change of its own any more"
    extra = sorted(after - before)
    if extra:
        return "the rebased branch now changes %s, which the branch did not change before" % ", ".join(extra)
    return None


def _read_pid(run_dir):
    """The pid a backend wrote beside a session's stream, or None."""
    try:
        return int((Path(run_dir) / "pid").read_text(encoding="utf-8").strip())
    except (OSError, ValueError, TypeError):
        return None


def _failures(results):
    """The failing commands of an acceptance record, as the resume message quotes them."""
    failed = ["$ %s\n(exit %d)\n%s" % (result["cmd"], result["exit_code"], (result["tail"] or "").strip())
              for result in results or () if result["exit_code"] != 0]
    return "\n\n".join(failed) or "(no command reported a non-zero exit code)"


def _bytecode(path):
    """Whether an untracked path is Python bytecode: a `__pycache__/` directory or a `*.pyc` file."""
    path = path.rstrip("/")
    return "__pycache__" in path.split("/") or path.endswith(".pyc")


def _in_touch_set(path, touches):
    """Whether an untracked path lies in the ticket's touch set, as the touch-set guard reads one."""
    path = path.rstrip("/")
    for entry in touches or ():
        entry = str(entry).rstrip("/")
        if path == entry or path.startswith(entry + "/") or entry.startswith(path + "/"):
            return True
    return False


# --- the verb ---------------------------------------------------------------------------------

class _Simulated(NamedTuple):
    """What `--simulate-limit` asks for: how long, on whose windows, and whether it steps down or pauses."""

    seconds: float
    model: Optional[str]
    step_down: bool


def parse_simulated_limit(text):
    """`--simulate-limit`'s value as a `_Simulated`, or None when it is not one of its spellings.

    `S` arms a hit limit on every model's windows and `fable:S` one on Fable's weekly window, which
    pause the run and hold Fable launches (decisions 5 and 15). `cheap:S` and `cheap:fable:S` force a
    reading past `pacing.cheap_at` and under `pacing.stop_at` for that many seconds instead, on every
    model's windows or on Fable's alone, so a demo can show launches one rung down (decision 16).
    """
    rest, step_down = str(text), False
    if rest.startswith("cheap:"):
        rest, step_down = rest[len("cheap:"):], True
    model, _, seconds = rest.rpartition(":")
    if model not in ("", pacing.FABLE):
        return None
    try:
        value = float(seconds)
    except ValueError:
        return None
    return _Simulated(value, model or None, step_down) if 0 <= value < float("inf") else None


def run_command(args):
    """`wayline run`: the conductor over the active project, or the one `--project` names."""
    parser = argparse.ArgumentParser(prog="wayline run",
                                     description="run the conductor over a project until its frontier is empty")
    parser.add_argument("--project", help="the project to run; the active one by default")
    parser.add_argument("--resume", action="store_true", help="say in run_started that this run resumes one (every run replays the journal)")
    parser.add_argument("--detach", action="store_true", help="run as the transient user unit wayline-conductor, which outlives this shell")
    parser.add_argument("--simulate-limit", metavar="[cheap:][fable:]S",
                        help="the next launch carries a rejected rate_limit_event resetting S seconds ahead, which pauses the run; "
                             "with fable:S the next Fable launch is refused on Fable's weekly window, which holds only Fable launches; "
                             "with cheap:S (or cheap:fable:S) no launch is refused and a reading past cheap_at stands for S seconds, "
                             "under which every launch runs one rung down")
    parser.add_argument("--simulate-failure", metavar="ID", type=int,
                        help="every acceptance of ticket ID fails, on every attempt, so the escalation chain climbs one rung and on to the top")
    parser.add_argument("--max-waves", type=int, metavar="N", help="stop after N waves, whatever the frontier still holds")
    try:
        options = parser.parse_args(args)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else 2
    if options.simulate_failure is not None and options.simulate_failure < 1:
        print("wayline run: --simulate-failure takes a ticket id, a whole number from 1", file=sys.stderr)
        return 2
    simulated = None if options.simulate_limit is None else parse_simulated_limit(options.simulate_limit)
    if options.simulate_limit is not None and simulated is None:
        print("wayline run: --simulate-limit takes <seconds>, fable:<seconds> (Fable's weekly window alone), or either "
              "prefixed by cheap: (a reading past cheap_at for that long, rather than a hit limit); the seconds are 0 or more",
              file=sys.stderr)
        return 2

    try:
        project = find_project(options.project)
        problems = refuse_to_start(project)
        harness = read_harness(project)
    except (ProjectError, ConductorError, ValueError, OSError) as failure:
        print("wayline run: %s" % failure, file=sys.stderr)
        return 1
    if problems:
        for problem in problems:
            print("wayline run: %s" % problem, file=sys.stderr)
        return 2

    if options.detach:
        return _detach(project, options)
    announce_dashboard(project)
    conductor = Conductor(project)
    print("run      %s (%s, radius %s)" % (project, harness.get("autonomy"), harness.get("radius")))
    if containment.off():
        print(containment.OFF_LINE)
    containment.sweep()
    if simulated is not None and simulated.step_down:
        conductor.simulate_step_down(simulated.seconds, simulated.model)
        print("simulate a reading past cheap_at for %g second(s) on %s; every launch runs one rung down"
              % (simulated.seconds, "Fable's weekly window" if simulated.model else "every model's windows"))
    elif simulated is not None:
        worker.simulate_limit(simulated.seconds, simulated.model)
        conductor.simulate_fable_hold(simulated.model == pacing.FABLE)
    if options.simulate_failure is not None:
        worker.simulate_failure(options.simulate_failure)
        print("simulate every acceptance of ticket %d fails, on every attempt" % options.simulate_failure)
    try:
        waves = conductor.run(max_waves=options.max_waves, resume=options.resume)
    except (ConductorError, ValueError, OSError) as failure:
        print("wayline run: %s" % failure, file=sys.stderr)
        return 1
    finally:
        worker.simulate_limit(None)  # a limit no launch took must not reach the next run in this process
        worker.simulate_failure(None)
    done = [identifier for wave in waves for identifier in wave.done]
    failed = [identifier for wave in waves for identifier in wave.failed]
    running = [identifier for wave in waves for identifier in wave.running]
    accepted = [identifier for wave in waves for identifier in wave.accepted]
    rejected = [identifier for wave in waves for identifier in wave.rejected]
    print("%d wave(s), %d ticket(s) done, %d accepted, %d unfinished%s"
          % (len(waves), len(done), len(accepted), len(failed) + len(rejected),
             "; " + waves[-1].reason if waves and waves[-1].reason else ""))
    if rejected:
        # A rejected ticket reached `done` and was failed afterwards by its verdict, so it is in
        # neither the frontier nor the running set and nothing else here would mention it.
        print("ticket(s) %s were done and failed their quality verdict; the journal carries the findings"
              % ", ".join(str(identifier) for identifier in rejected))
    running = [identifier for identifier in running if identifier not in done and identifier not in failed]
    if running:
        print("ticket(s) %s still have jobs running; the next run polls them"
              % ", ".join(str(identifier) for identifier in running))
    if waves and waves[-1].ended:
        # After every `run_ended` the evolver runs a retrospective over the journal (decision 12); nothing in it fails this run.
        from wayline import changes  # the evolve loop pulls in the registry, the fixtures, and the session helpers
        changes.after_run(project, waves[-1].reason)
    return 1 if failed or rejected else 0


def _detach(project, options):
    """`run --detach`: the same run, started as the transient unit `wayline-conductor` (decision 5).

    The refusals a foreground run makes have already been made here, at the terminal, where the
    owner reads them; inside the unit they would only reach the manager's journal.
    """
    holder = conductor_holder(project)
    if holder is not None:
        print("wayline run: a conductor (pid %s) already runs on %s" % (holder.get("pid", "?"), project), file=sys.stderr)
        return 1
    run_args = ["--max-waves", str(options.max_waves)] if options.max_waves is not None else []
    if options.simulate_limit is not None:
        # Checked already, so the unit refuses nothing the terminal accepted; spelled as it was given.
        run_args += ["--simulate-limit", options.simulate_limit]
    if options.simulate_failure is not None:
        run_args += ["--simulate-failure", str(options.simulate_failure)]
    try:
        said = tick.launch_detached(project, run_args)
    except tick.UnitError as failure:
        print("wayline run: %s" % failure, file=sys.stderr)
        return 1
    print("detached %s as %s.service%s" % (project, tick.CONDUCTOR_UNIT, "  (%s)" % said if said else ""))
    print("  journalctl --user -u %s -f follows it; wayline status reads the project; wayline stop ends it" % tick.CONDUCTOR_UNIT)
    announce_dashboard(project)
    return 0


def announce_dashboard(project, out=None):
    """Print the dashboard's address and start its service when it is not active (decision 8).

    `run` never hosts the dashboard, so the address it prints is the service's, which outlives
    every conductor. Nothing here can fail the run: the dashboard is a view.
    """
    out = out or sys.stdout
    from wayline import dashboard  # the views import the project module this one does; keep the verb's import light
    state, detail = tick.ensure_dashboard()
    try:
        settings = dashboard.read_settings(project=project)
    except (ValueError, OSError) as failure:
        print("dashboard  unknown address: %s" % failure, file=out)
        return state
    notes = {
        "active": "",
        "started": "  (started %s)" % tick.DASHBOARD_SERVICE,
        "off": "  (%s; wayline serve runs it by hand)" % detail,
        "failed": "  (%s did not start: %s; wayline init installs it, wayline serve runs it by hand)" % (tick.DASHBOARD_SERVICE, detail),
    }
    # The token only at a terminal: a detached run's output goes to the user journal, which is kept.
    print("dashboard  %s%s" % (dashboard.dashboard_url(settings, with_token=dashboard.is_terminal(out)), notes[state]), file=out)
    print("  " + dashboard.tunnel_line(settings["port"]), file=out)
    return state
