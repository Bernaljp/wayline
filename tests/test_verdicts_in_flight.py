"""Verdicts off the wave's path (ticket 129; Implementation Decisions 5, 11, and 14).

On ticket 122's live run every queued verdict, and the decider on every parked proposal, ran one at a time inside the
wave, and nothing else moved while they did: a worker's `running` result waited 58 minutes for its jobs. Verdict and
decider sessions now run in verdict slots: the wave launches them as it launches workers, polls them, and goes on reading
results, launching jobs, and launching tickets, under `policy.max_parallel_verdicts`.

The conductor is driven with the fake launcher and the fake job runner over the one-ticket project, with more tickets
recorded in the journal as done and owed their verdicts. A scripted verdict holds its call (`delay`) until the test
releases it, which is how a test shows a verdict still running; nothing here sleeps (Testing Decisions, seam 4): a test
waits on a session's own events and threads. What is asserted is what the next process and the owner see: the journal,
the ticket statuses, the launcher's calls, and the jobs launched.
"""

import io
import json
import time
from unittest import mock

from tests import machine
from tests.projects import SEVEN_RUNG_LADDER, on_fable
from tests.test_conductor import ConductorCase, done, failing, hold_the_ladder, patch
from tests.test_verdicts import failing as failing_verdict
from tests.test_verdicts import passing
from wayline import conductor, gates, pacing, replay, resources, tickets, worker
from wayline.conductor import SlotKey
from wayline.project import control, set_model_fallback

HELD = 600  # seconds a scripted call holds unless the test releases it, which every test does
QUALITY = "Does the note say what the ticket asked for?"
PID = 424242
SESSION = "s-verdict"


class InFlightCase(ConductorCase):
    """Ticket 1 of the one-ticket project, and tickets the test records done and owed their verdicts."""

    def setUp(self):
        super().setUp()
        self.fake = self.enterContext(worker.use_fake())
        self.jobs = self.enterContext(resources.use_fake_jobs())
        self.made = []

    def tearDown(self):
        self.fake.release()  # nothing scripted outlives the test, whatever it asserted
        for made in self.made:
            made.settle(30)
        super().tearDown()

    def ticket_fields(self, identifier, difficulty=1, quality=(QUALITY,), status="done"):
        return {
            "id": identifier, "title": "Write note %d" % identifier, "kind": "code", "difficulty": difficulty, "status": status,
            "blocked_by": [], "touches": ["notes/%d.md" % identifier], "role": "coder", "skills": [],
            "outputs": ["notes/%d.md" % identifier], "acceptance": {"machine": ["test -f notes/%d.md" % identifier],
                                                                      "quality": list(quality)},
            "context_pack": ["research/INTAKE.md"], "origin": "research/INTAKE.md#the-intent", "proposed_by": "planner",
            "demo": "`notes/%d.md` on main." % identifier,
        }

    def done_ticket(self, identifier, difficulty=1, model="sonnet"):
        """A ticket the journal holds as done on `main` and whose verdicts no conductor took: one, or two at difficulty 4."""
        tickets.write_ticket(self.ledger, self.ticket_fields(identifier, difficulty), "## Demo\n\nThe note.\n")
        self.ledger.append_event("ticket_launched", {
            "ticket": identifier, "attempt": 1, "role": "coder", "model": model, "effort": "low", "skills": [],
            "worktree": str(self.worktree(identifier)), "pid": 1, "context_chars": 1, "prompt_sha256": "0" * 64,
            "difficulty": difficulty,
        }, ticket=identifier)
        self.ledger.append_event("ticket_result", {"ticket": identifier, "attempt": 1, "status": "done"}, ticket=identifier)
        self.ledger.append_event("integrated", {"ticket": identifier, "commit": self.git("rev-parse", "main")}, ticket=identifier)
        self.ledger.append_event("ticket_done", {"ticket": identifier}, ticket=identifier)

    def retire_ticket_one(self):
        """Ticket 1 of the fixture out of the way, for a test about other tickets: done, never launched, owed nothing."""
        path = tickets.tickets_dir(self.project) / "01-write-the-hello-file.md"
        fields, body = tickets.read_ticket(path)
        tickets.write_ticket(self.ledger, dict(fields, status="done"), body)

    def open_ticket(self, identifier):
        """A code ticket open on the frontier, beside ticket 1: its own file to write."""
        tickets.write_ticket(self.ledger, self.ticket_fields(identifier, quality=(), status="open"), "## Demo\n\nThe note.\n")

    def experiment(self, wallclock_minutes=None):
        """Ticket 1 returns `running` with one job, as an experimenter does, once the test releases its worker."""
        spec = {"command": ["/bin/true"]}
        if wallclock_minutes is not None:
            spec["wallclock_minutes"] = wallclock_minutes
        resources.add_jobs(self.project, spec, ticket=1, backend="fake")
        envelope = done()
        envelope.structured_output.update({"status": "running", "jobs": ["t1-1"]})
        self.fake.script(envelope, patch=patch(), ticket=1, delay=HELD)
        self.jobs.script(["running"] * 50, job_id="t1-1")

    def commit_research(self):
        self.git("add", "--", "research")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "tickets recorded")

    def conductor(self, **policy):
        made = conductor.Conductor(self.project, out=io.StringIO())
        if policy:
            made.policy = dict(made.policy, **policy)
        made.readings = machine.recorded
        made.plan_pre_check = False
        self.made.append(made)
        return made

    def verifier_calls(self):
        return [call for call in self.fake.calls if call.request.role == gates.VERIFIER]

    def accepted(self):
        return sorted(event["payload"]["ticket"] for event in self.events("ticket_accepted"))

    def slot(self, made, identifier, kind="verdict"):
        return made.in_slots[SlotKey(kind, str(identifier))]

    def begun(self, made, *identifiers):
        """Wait until each ticket's verdict session exists: its slot's own event, set when its process started."""
        for identifier in identifiers:
            self.assertTrue(self.slot(made, identifier).begun.wait(30), "ticket %d's verdict never started" % identifier)

    def settle_slots(self, made):
        """Wait for every session in a verdict slot to return; the next wave carries them."""
        for slot in list(made.in_slots.values()):
            if slot.thread is not None:
                slot.thread.join(30)

    def settle_worker(self, made, identifier=1):
        """Wait for one ticket's worker to return, leaving the verdicts running."""
        made.flight[identifier].thread.join(30)

    def slot_events(self, action=None):
        return [event["payload"] for event in self.events("slot_session") if action is None or event["payload"]["action"] == action]


class OffTheWavesPathTest(InFlightCase):
    """Criterion 1 and bullet 1: verdicts run in slots beside the wave, which goes on carrying results and launching jobs."""

    def test_a_running_result_launches_its_jobs_in_the_wave_its_two_queued_verdicts_run_beside(self):
        """Ticket 122's 15:16 result, whose jobs waited until 16:14: the result arrives while two verdicts launched earlier
        still run, and the wave that carries it launches its job with both verdicts still in their slots."""
        self.done_ticket(2)
        self.done_ticket(3)
        self.commit_research()
        self.experiment()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        first = made.wave()
        self.assertEqual(first.launched, [1])
        self.begun(made, 2, 3)
        self.assertEqual(self.fake.live(), 3, "the worker and both verdicts run at once")
        self.fake.release(ticket=1)
        self.settle_worker(made)
        second = made.wave()
        self.assertEqual(second.running, [1])
        self.assertEqual([spec.id for spec, _ in self.jobs.launched], ["t1-1"], "its job launched in this wave")
        self.assertEqual(self.events("verdict"), [], "beside the two verdicts, still running")
        self.assertEqual(self.fake.live(), 2)
        self.fake.release()
        self.settle_slots(made)
        third = made.wave()
        self.assertEqual(sorted(third.accepted), [2, 3])
        self.assertEqual(self.accepted(), [2, 3])
        # Tickets 2 and 3 finish in one wave, and their verdicts queue in the order their results are read, either first.
        self.assertEqual(sorted((item["subject"], item["step"]) for item in self.slot_events("launched")),
                         [("2", "quality"), ("3", "quality")])
        self.assertEqual(sorted(item["subject"] for item in self.slot_events("ended")), ["2", "3"])

    def test_the_verdicts_run_at_most_max_parallel_verdicts_at_once(self):
        self.retire_ticket_one()
        for identifier in (2, 3, 4):
            self.done_ticket(identifier)
        self.commit_research()
        for _ in range(3):
            self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor(max_parallel_verdicts=2)
        made.wave()
        self.begun(made, 2, 3)
        made.wave()
        self.assertEqual(len(self.verifier_calls()), 2, "the third waits for a slot")
        self.fake.release()
        self.settle_slots(made)
        made.wave()
        self.begun(made, 4)
        self.assertEqual(len(self.verifier_calls()), 3)
        self.fake.release()
        self.settle_slots(made)
        made.wave()
        self.assertEqual(self.fake.peak, 2)
        self.assertEqual(self.accepted(), [2, 3, 4])

    def test_a_policy_that_names_no_usable_number_of_verdicts_is_refused(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        made = self.conductor(max_parallel_verdicts=0)
        with self.assertRaises(conductor.ConductorError) as caught:
            made.wave()
        self.assertIn("max_parallel_verdicts", str(caught.exception))

    def test_a_ticket_is_accepted_only_once_both_its_verdicts_are_in(self):
        self.retire_ticket_one()
        self.done_ticket(2, difficulty=4)
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        made.wave()
        self.begun(made, 2)
        self.fake.release()
        self.settle_slots(made)
        between = made.wave()
        self.assertEqual((between.accepted, self.accepted()), ([], []), "one of its two verdicts is in")
        self.begun(made, 2)
        self.assertEqual(self.slot(made, 2).step, gates.RESULT, "its next verdict runs in the slot the first one left")
        self.fake.release()
        self.settle_slots(made)
        last = made.wave()
        self.assertEqual((last.accepted, self.accepted()), ([2], [2]))
        self.assertEqual([event["payload"]["verdict_type"] for event in self.events("verdict")], [gates.QUALITY, gates.RESULT])

    def test_a_carry_that_raises_keeps_the_verdict_for_the_next_wave(self):
        """Finding 4: the answer stays in its slot until a carry succeeds; it is neither dropped nor journaled twice."""
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()
        self.settle_slots(made)
        accept = conductor.Conductor._accept_ticket
        broken = [True]

        def accept_once_broken(driven, entry, verdict):
            if broken.pop() if broken else False:
                raise RuntimeError("the ticket file could not be written")
            return accept(driven, entry, verdict)

        with mock.patch.object(conductor.Conductor, "_accept_ticket", accept_once_broken):
            with self.assertRaises(RuntimeError):
                made.wave()
            self.assertIn(SlotKey("verdict", "2"), made.in_slots, "the verdict is kept, not dropped")
            again = made.wave()
        self.assertEqual(again.accepted, [2])
        self.assertEqual(len(self.events("verdict")), 1)
        self.assertEqual(len(self.verifier_calls()), 1)

    def test_a_verdict_reads_a_fixed_tree_that_main_moving_on_does_not_change(self):
        """Finding 5: the verifier's working directory is `main` as it stood, with the verdict's own paths laid over it."""
        self.retire_ticket_one()
        self.done_ticket(2)
        (self.project / "notes").mkdir()
        (self.project / "notes" / "2.md").write_text("the note\n", encoding="utf-8")
        self.commit_research()
        self.git("add", "--", "notes")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "ticket 2's note")
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        made.wave()
        self.begun(made, 2)
        (call,) = self.verifier_calls()
        tree = call.request.cwd
        self.assertEqual(tree.parent, self.project / conductor.WORKTREES)
        self.assertIn("Write note 2", (tree / tickets.relative_path({"id": 2, "title": "Write note 2"})).read_text(encoding="utf-8"))
        # `main` moves on under it, as another ticket's integration moves it.
        (self.project / "notes" / "2.md").write_text("rewritten by a later ticket\n", encoding="utf-8")
        self.git("add", "--", "notes")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "a later ticket")
        self.assertEqual((tree / "notes" / "2.md").read_text(encoding="utf-8"), "the note\n")
        self.fake.release()
        self.settle_slots(made)
        made.wave()
        self.assertFalse(tree.exists(), "the tree goes with its slot")
        self.assertEqual(self.accepted(), [2])


class TiedToItsAttemptTest(InFlightCase):
    """A verdict in a slot belongs to the attempt it judges: a rerun retires it, and nothing is launched over it."""

    def test_a_rerun_while_its_verdict_runs_retires_the_verdict_and_nothing_accepts_the_ticket(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        made.wave()
        self.begun(made, 2)
        control(self.project, "rerun", {"ticket": 2})
        made.wave()
        self.assertNotIn(SlotKey("verdict", "2"), made.in_slots)
        self.assertEqual([(item["subject"], item["reason"]) for item in self.slot_events("ended")], [("2", "superseded")])
        self.fake.release()
        made.settle(30)
        made.wave()
        self.assertEqual(self.events("ticket_accepted"), [], "the old attempt's verdict accepts nothing")
        self.assertNotEqual(self.ticket(2)["status"], "accepted")

    def test_a_ticket_with_a_verdict_in_its_slot_is_never_launched_over(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        made.wave()
        self.begun(made, 2)
        held = self.slot(made, 2)
        made.verdicts.append(conductor._Queued(2, 1, list(held.state.asks)))  # owed again while the first still runs
        made.wave()
        self.assertIs(self.slot(made, 2), held)
        self.assertTrue(held.tree.exists(), "its tree was not taken from under it")
        self.assertEqual(len(self.verifier_calls()), 1)

    def test_a_verdict_that_cannot_be_prepared_leaves_no_tree_behind(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        made = self.conductor()
        with mock.patch.object(gates, "session_for", side_effect=gates.GateError("the verifier role cannot be read")):
            made.wave()
        self.assertIn("could not be taken", made.out.getvalue())
        self.assertEqual(list((self.project / conductor.WORKTREES).glob("slot-*")), [])
        self.assertNotIn("slot-", self.git("worktree", "list"))

    def test_a_carry_tried_again_admits_the_verdicts_proposals_once(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        self.fake.script(passing(proposals=[{"title": "Sweep the interaction strength", "kind": "experiment",
                                              "why": "the note leaves it open"}]), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()
        self.settle_slots(made)
        accept = conductor.Conductor._accept_ticket
        broken = [True]

        def accept_once_broken(driven, entry, verdict):
            if broken and broken.pop():
                raise RuntimeError("the ticket file could not be written")
            return accept(driven, entry, verdict)

        admit, judge = conductor.Conductor._admit_verdict_proposals, conductor.Conductor._take_objective_judgments
        taken = []

        def admitting(driven, *args):
            taken.append("proposals")
            return admit(driven, *args)

        def judging(driven, *args):
            taken.append("objective judgments")
            return judge(driven, *args)

        with mock.patch.object(conductor.Conductor, "_accept_ticket", accept_once_broken), \
                mock.patch.object(conductor.Conductor, "_admit_verdict_proposals", admitting), \
                mock.patch.object(conductor.Conductor, "_take_objective_judgments", judging):
            with self.assertRaises(RuntimeError):
                made.wave()
            made.wave()
        self.assertEqual(taken, ["proposals", "objective judgments"], "each of the verdict's own effects taken once")
        self.assertEqual(len(self.events("proposal_parked")), 1)
        self.assertEqual(self.accepted(), [2])


class StallTest(InFlightCase):
    """Criterion 2 and bullet 4: the stall rule counts only work that runs in a slot or a job within its bound."""

    def two_failing_tickets(self):
        """Tickets 4 and 5 open; each worker fails when released (the ladder held), so they settle one wave apart."""
        hold_the_ladder(self)
        for identifier in (4, 5):
            self.open_ticket(identifier)
            self.fake.script(failing(identifier), ticket=identifier, delay=HELD)

    def test_two_waves_spent_on_verdicts_with_a_passing_verdict_start_no_stall_replan(self):
        """Replayed from the journal the conductor writes, at `stall.waves` 2: before ticket 129, the two settling waves
        without a closed ticket (ticket 4's failure, then ticket 5's) started a stall replan while verdicts were the work."""
        self.retire_ticket_one()
        self.done_ticket(2)
        self.done_ticket(3)
        self.two_failing_tickets()
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        planned = []
        made = self.conductor(stall={"waves": 2}, max_parallel_workers=2)
        made.planner = lambda cut, fall_back: planned.append(cut)
        self.assertEqual(sorted(made.wave().launched), [4, 5])
        self.slot(made, 2).thread.join(30)  # ticket 2's verdict returns; ticket 3's still runs
        self.fake.release(ticket=4)
        self.settle_worker(made, 4)
        made.wave()  # ticket 4 failed, and ticket 2's verdict passed
        self.fake.release(ticket=5)
        self.settle_worker(made, 5)
        made.wave()  # ticket 5 failed, while ticket 3's verdict runs
        view = replay.replay(self.events())
        self.assertEqual([event["payload"]["outcomes"] > 0 for event in self.events("wave")], [True, True], "two settling waves")
        self.assertEqual(view.stall, 0)
        self.assertIsNone(view.replan_at)
        self.assertEqual((self.events("stall"), planned), ([], []))

    def test_a_held_verdict_does_not_switch_the_stall_rule_off(self):
        """Finding 2: a verdict queued behind Fable's held window runs nowhere; tickets failing every wave still stall."""
        on_fable(self.project, "verifier.opus", SEVEN_RUNG_LADDER)  # an Opus author's verifier is on Fable, which the hold holds
        set_model_fallback(self.project, "wait")
        self.ledger.append_event("paused", {"resets_at": pacing.iso(time.time() + 36000), "window": "seven_day",
                                            "utilization": 1.0, "model": "fable"})
        self.retire_ticket_one()
        self.done_ticket(2, model="opus")
        self.two_failing_tickets()
        self.commit_research()
        planned = []
        made = self.conductor(stall={"waves": 2}, max_parallel_workers=2)
        made.planner = lambda cut, fall_back: planned.append(cut) or None
        made.wave()
        self.assertEqual(self.verifier_calls(), [], "ticket 2's verdict waits on the hold")
        for identifier in (4, 5):
            self.fake.release(ticket=identifier)
            self.settle_worker(made, identifier)
            made.wave()
        self.assertEqual([event["payload"].get("waiting") for event in self.events("wave")], [None, None])
        self.assertEqual(len(self.events("stall")), 1, "two settling waves without progress, and nothing running")

    def test_a_job_past_its_wallclock_bound_does_not_switch_the_stall_rule_off(self):
        """Finding 2: a job running past `wallclock_minutes` is hung, not work moving."""
        self.experiment(wallclock_minutes=1)
        self.two_failing_tickets()
        self.commit_research()
        made = self.conductor(stall={"waves": 2}, max_parallel_workers=3)
        made.planner = lambda cut, fall_back: None
        made.wave()
        self.fake.release(ticket=1)
        self.settle_worker(made, 1)
        made.wave()  # ticket 1 runs its job, which this wave launched
        self.assertTrue(self.events("job_launched"))
        later = made.clock() + 2 * 60 * 60
        made.clock = lambda: later  # two hours on: past the job's one minute
        for identifier in (4, 5):
            self.fake.release(ticket=identifier)
            self.settle_worker(made, identifier)
            made.wave()
        self.assertEqual(len(self.events("stall")), 1)

    def test_a_wave_carrying_a_failure_while_a_verdict_runs_is_journaled_waiting(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.two_failing_tickets()
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor(stall={"waves": 1}, max_parallel_workers=2)
        made.planner = lambda cut, fall_back: None
        made.wave()
        self.begun(made, 2)
        self.fake.release(ticket=4)
        self.settle_worker(made, 4)
        made.wave()
        (wave,) = [event["payload"] for event in self.events("wave")]
        self.assertEqual((wave["progressed"], wave.get("waiting")), (False, True))
        self.assertEqual(self.events("stall"), [])


class ReadoptionTest(InFlightCase):
    """Bullet 3: a conductor restarted while verdicts run re-adopts them as it re-adopts workers."""

    def killed(self, init=True, started_at=None):
        """Ticket 2's quality verdict as a SIGKILL of its conductor leaves it: journaled as launched, its stream begun."""
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        self.run_dir = self.project / "research" / "sessions" / "verdicts" / "ticket-2" / "1"
        self.run_dir.mkdir(parents=True)
        self.stream = self.run_dir / "stream.jsonl"
        lines = [{"type": "system", "subtype": "init", "session_id": SESSION, "model": "claude-opus-5"}] if init else []
        self.stream.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        if started_at is not None:
            (self.run_dir / "env.json").write_text(json.dumps({"started_at": started_at}), encoding="utf-8")
        self.ledger.append_event("slot_session", {"action": "launched", "kind": "verdict", "subject": "2", "step": "quality",
                                                  "attempt": 1, "pid": PID, "run_dir": str(self.run_dir)}, ticket=2)

    def verdict_returns(self, envelope=None):
        """What the verifier writes after its conductor died: its result, at the end of its stream."""
        result = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 4, "duration_ms": 9000, "usage": {},
                  "permission_denials": [], "session_id": SESSION,
                  "structured_output": (envelope or passing()).structured_output}
        with open(self.stream, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(result) + "\n")

    def test_a_live_verdict_is_readopted_polled_each_wave_and_carried_when_it_returns(self):
        self.killed()
        self.fake.alive[PID] = True
        made = self.conductor()
        made.wave()
        made.wave()  # the wave does not wait on it: it looks at the stream and the pid, and goes on
        self.assertEqual([item["subject"] for item in self.slot_events("readopted")], ["2"])
        self.assertEqual(self.events("verdict"), [])
        self.verdict_returns()
        self.fake.alive[PID] = False
        last = made.wave()
        self.assertEqual(self.verifier_calls(), [], "the verdict was neither launched again nor resumed")
        self.assertEqual(last.accepted, [2])
        (verdict,) = self.events("verdict")
        self.assertEqual(verdict["session_id"], SESSION)

    def test_a_verdict_that_returned_while_no_conductor_watched_is_carried_from_its_stream(self):
        self.killed()
        self.verdict_returns()
        last = self.conductor().wave()
        self.assertEqual((self.verifier_calls(), last.accepted), ([], [2]))

    def test_a_verdict_journaled_before_its_conductor_died_is_carried_and_not_journaled_again(self):
        """Finding 1: the failed verdict reached the journal and the carry never ran; the restart carries it once."""
        self.killed()
        self.verdict_returns(failing_verdict())
        self.ledger.append_event("verdict", {"subject_kind": "ticket", "subject": "research/tickets/02-write-note-2.md",
                                             "verdict_type": "quality", "pass": False, "session_id": SESSION,
                                             "model": "claude-opus-5", "findings": failing_verdict().structured_output["findings"]},
                                 ticket=2, session_id=SESSION)
        hold_the_ladder(self)
        last = self.conductor().wave()
        self.assertEqual(last.rejected, [2])
        self.assertEqual(len(self.events("verdict")), 1, "carried from the journal, not journaled twice")
        self.assertEqual(self.first("ticket_failed")["ticket"], 2)

    def test_a_dead_verdict_whose_session_started_is_resumed_by_its_session_id(self):
        self.killed()
        self.fake.script(passing(), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()
        self.settle_slots(made)
        last = made.wave()
        (call,) = self.verifier_calls()
        self.assertEqual((call.kind, call.session_id), ("resume", SESSION))
        self.assertIn("interrupted", call.message)
        self.assertEqual([item["reason"] for item in self.slot_events("resumed")], ["died"])
        self.assertEqual(last.accepted, [2])

    def test_a_dead_verdict_that_never_said_who_it_was_is_launched_again(self):
        self.killed(init=False)
        self.fake.script(passing(), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()
        self.settle_slots(made)
        last = made.wave()
        (call,) = self.verifier_calls()
        self.assertEqual((call.kind, call.session_id), ("launch", None))
        self.assertEqual(last.accepted, [2])

    def test_a_readopted_verdict_past_its_budget_is_sent_sigterm_and_resumed_once_out_of_time(self):
        """Decision 3's timeout for the verdict nobody's launcher times, held the way a re-adopted worker is."""
        self.killed(started_at="2020-01-01T00:00:00.000Z")
        self.fake.alive[PID] = True
        self.fake.script(passing(), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()  # re-adopted, and past its budget: SIGTERM
        self.assertFalse(self.fake.alive[PID], "the verdict was not sent SIGTERM")
        made.wave()  # gone without its answer: resumed once, out of time
        self.settle_slots(made)
        last = made.wave()
        (call,) = self.verifier_calls()
        self.assertEqual((call.kind, call.session_id), ("resume", SESSION))
        self.assertIn("ran out of time", call.message)
        self.assertEqual(last.accepted, [2])

    def test_a_run_end_gate_session_left_running_is_stopped_and_ended_not_left_unwatched(self):
        self.retire_ticket_one()
        self.commit_research()
        run_dir = self.project / "research" / "sessions" / "verdicts" / "claim-x" / "1"
        run_dir.mkdir(parents=True)
        self.ledger.append_event("slot_session", {"action": "launched", "kind": "claim", "subject": "research/REPORT.md#s1",
                                                  "step": "claim_support", "pid": PID, "run_dir": str(run_dir)})
        self.fake.alive[PID] = True
        self.conductor().wave()
        self.assertFalse(self.fake.alive[PID], "the orphan was stopped")
        self.assertEqual([(item["kind"], item["reason"]) for item in self.slot_events("ended")], [("claim", "superseded")])
        self.assertEqual(replay.replay(self.events()).slot_sessions, {})
