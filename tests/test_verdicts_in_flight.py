"""Verdicts off the wave's path (ticket 129; Implementation Decisions 5, 11, and 14).

On ticket 122's live run every queued verdict, and the decider on every parked proposal, ran one at a time inside the
wave, and nothing else moved while they did: a worker's `running` result waited 58 minutes for its jobs. Verdict and
decider sessions now launch like workers, as sessions the wave polls, under `policy.max_parallel_verdicts`, and the
wave goes on reading results, launching jobs, and launching tickets.

The conductor is driven with the fake launcher and the fake job runner over the one-ticket project, with two more
tickets recorded in the journal as done and owed their verdicts. A scripted verdict holds its call (`delay`) until the
test releases it, which is how a test shows a verdict still running. What is asserted is what the next process and the
owner see: the journal, the ticket statuses, the launcher's calls, and the jobs launched.
"""

import io
import json
import time

from tests import machine
from tests.test_conductor import ConductorCase, done, patch
from tests.test_verdicts import passing
from wayline import conductor, gates, replay, resources, tickets, worker
from wayline.ledger import make_event

HELD = 60  # seconds a scripted verdict holds its call unless the test releases it first
QUALITY = "Does the note say what the ticket asked for?"


class InFlightCase(ConductorCase):
    """Ticket 1 is an experiment whose worker returns `running`; tickets 2, 3, 4 may be recorded done and owed a verdict."""

    def setUp(self):
        super().setUp()
        self.fake = self.enterContext(worker.use_fake())
        self.jobs = self.enterContext(resources.use_fake_jobs())
        self.made = []

    def tearDown(self):
        self.fake.release()  # nothing scripted outlives the test, whatever it asserted
        for made in self.made:
            made.settle(10)
        super().tearDown()

    def done_ticket(self, identifier, difficulty=1):
        """A ticket the journal holds as done on `main` and whose verdicts no conductor took: one, or two at difficulty 4."""
        fields = {
            "id": identifier, "title": "Write note %d" % identifier, "kind": "code", "difficulty": difficulty, "status": "done",
            "blocked_by": [], "touches": ["notes/%d.md" % identifier], "role": "coder", "skills": [],
            "outputs": ["notes/%d.md" % identifier], "acceptance": {"machine": ["true"], "quality": [QUALITY]},
            "context_pack": ["research/INTAKE.md"], "origin": "research/INTAKE.md#the-intent", "proposed_by": "planner",
            "demo": "`notes/%d.md` on main." % identifier,
        }
        tickets.write_ticket(self.ledger, fields, "## Demo\n\nThe note.\n")
        self.ledger.append_event("ticket_launched", {
            "ticket": identifier, "attempt": 1, "role": "coder", "model": "sonnet", "effort": "low", "skills": [],
            "worktree": str(self.worktree(identifier)), "pid": 1, "context_chars": 1, "prompt_sha256": "0" * 64,
            "difficulty": difficulty,
        }, ticket=identifier)
        self.ledger.append_event("ticket_result", {"ticket": identifier, "attempt": 1, "status": "done"}, ticket=identifier)
        self.ledger.append_event("integrated", {"ticket": identifier, "commit": self.git("rev-parse", "main")}, ticket=identifier)
        self.ledger.append_event("ticket_done", {"ticket": identifier}, ticket=identifier)

    def experiment(self):
        """Ticket 1 returns `running` with one job, as an experimenter does, once the test releases its worker."""
        resources.add_jobs(self.project, {"command": ["/bin/true"]}, ticket=1, backend="fake")
        envelope = done()
        envelope.structured_output.update({"status": "running", "jobs": ["t1-1"]})
        self.fake.script(envelope, patch=patch(), ticket=1, delay=HELD)
        self.jobs.script(["running"], job_id="t1-1")

    def commit_research(self):
        self.git("add", "--", "research")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "tickets recorded done")

    def conductor(self, **policy):
        made = conductor.Conductor(self.project, out=io.StringIO())
        if policy:
            made.policy = dict(made.policy, **policy)
        made.readings = machine.recorded
        self.made.append(made)
        return made

    def verifier_calls(self):
        return [call for call in self.fake.calls if call.request.role == gates.VERIFIER]

    def verdict_tickets(self):
        return sorted(event["ticket"] for event in self.events("verdict"))

    def accepted(self):
        return sorted(event["payload"]["ticket"] for event in self.events("ticket_accepted"))

    def settle_verdicts(self, made):
        """Wait for every verdict and decider session in flight to return; the next wave carries them."""
        for entry in list(made.judging.values()):
            entry.thread.join(10)

    def settle_worker(self, made, identifier=1):
        """Wait for one ticket's worker to return, leaving the verdicts running."""
        made.flight[identifier].thread.join(10)

    def wait_for(self, check, seconds=10):
        """Until `check()` holds: a session's thread runs on its own clock, which a test may only wait out."""
        deadline = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), deadline, "waited %s s in vain" % seconds)
            time.sleep(0.02)


class OffTheWavesPathTest(InFlightCase):
    """Criterion 1: verdicts run beside the wave, which goes on carrying results and launching their jobs."""

    def test_a_running_result_launches_its_jobs_in_the_wave_its_two_queued_verdicts_run_beside(self):
        self.done_ticket(2)
        self.done_ticket(3)
        self.commit_research()
        self.experiment()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        started = time.monotonic()
        first = made.wave()
        self.assertLess(time.monotonic() - started, HELD / 2, "the wave waited on its verdicts")
        self.assertEqual(first.launched, [1])
        self.wait_for(lambda: len(self.verifier_calls()) == 2)
        self.assertEqual(self.events("verdict"), [], "both verdicts are still running")
        self.fake.release(ticket=1)
        self.settle_worker(made)
        second = made.wave()
        self.assertLess(time.monotonic() - started, HELD / 2, "the wave waited on its verdicts")
        self.assertEqual(second.running, [1])
        self.assertEqual([spec.id for spec, _ in self.jobs.launched], ["t1-1"], "its job launched in this wave")
        self.assertEqual(self.events("verdict"), [], "beside the two verdicts, still running")
        self.assertEqual(self.fake.live(), 2)
        self.fake.release()
        made.settle()
        third = made.wave()
        self.assertEqual(sorted(third.accepted), [2, 3])
        self.assertEqual(self.accepted(), [2, 3])

    def test_the_verdicts_run_at_most_max_parallel_verdicts_at_once(self):
        for identifier in (2, 3, 4):
            self.done_ticket(identifier)
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor(max_parallel_verdicts=2)
        made.wave()
        self.wait_for(lambda: self.fake.live() == 2)
        made.wave()
        self.assertEqual(len(self.verifier_calls()), 2, "the third waits for a slot")
        self.fake.release()  # both return: their slots are free at the next wave, which launches the third
        self.settle_verdicts(made)
        made.wave()
        self.assertEqual(len(self.verifier_calls()), 3)
        self.wait_for(lambda: self.fake.live() == 1)
        self.fake.release()
        self.settle_verdicts(made)
        made.wave()
        self.assertEqual(self.fake.peak, 2)
        self.assertEqual(self.accepted(), [2, 3, 4])

    def test_a_policy_that_names_no_usable_number_of_verdicts_is_refused(self):
        self.done_ticket(2)
        self.commit_research()
        made = self.conductor(max_parallel_verdicts=0)
        with self.assertRaises(conductor.ConductorError) as caught:
            made.wave()
        self.assertIn("max_parallel_verdicts", str(caught.exception))

    def test_a_ticket_is_accepted_only_once_both_its_verdicts_are_in(self):
        self.done_ticket(2, difficulty=4)
        self.commit_research()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        made.wave()
        self.wait_for(lambda: len(self.verifier_calls()) == 1)
        self.fake.release()
        made.settle()
        between = made.wave()
        self.assertEqual((between.accepted, self.accepted()), ([], []), "one of its two verdicts is in")
        self.assertEqual(self.verdict_tickets(), [2])
        self.wait_for(lambda: len(self.verifier_calls()) == 2)
        self.fake.release()
        made.settle()
        last = made.wave()
        self.assertEqual((last.accepted, self.accepted()), ([2], [2]))
        self.assertEqual([event["payload"]["verdict_type"] for event in self.events("verdict")], [gates.QUALITY, gates.RESULT])


class ReadoptionTest(InFlightCase):
    """What to build, bullet 3: a conductor restarted while verdicts run re-adopts them as it re-adopts workers."""

    PID = 424242
    SESSION = "s-verdict"

    def killed(self):
        """Ticket 2's quality verdict as a SIGKILL of its conductor leaves it: the session's record and its stream begun."""
        self.done_ticket(2)
        self.commit_research()
        self.run_dir = self.project / "research" / "sessions" / "verdicts" / "ticket-2" / "1"
        self.run_dir.mkdir(parents=True)
        self.stream = self.run_dir / "stream.jsonl"
        self.stream.write_text(json.dumps({"type": "system", "subtype": "init", "session_id": self.SESSION,
                                           "model": "claude-opus-5"}) + "\n", encoding="utf-8")
        where = worker.session_dir(self.project, 2, 1) / conductor.VERDICT_SESSION_FILE
        where.parent.mkdir(parents=True, exist_ok=True)
        where.write_text(json.dumps({"verdict_type": gates.QUALITY, "pid": self.PID, "run_dir": str(self.run_dir),
                                     "stream": str(self.stream), "resumed": False, "fall_back": False,
                                     "started_at": time.time()}), encoding="utf-8")

    def verdict_returns(self):
        """What the verifier writes after its conductor died: its result, at the end of its stream."""
        result = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 4, "duration_ms": 9000, "usage": {},
                  "permission_denials": [], "session_id": self.SESSION, "structured_output": passing().structured_output}
        with open(self.stream, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(result) + "\n")

    def test_a_verdict_a_dead_conductor_launched_is_readopted_and_not_launched_again(self):
        self.killed()
        self.fake.alive[self.PID] = True
        made = self.conductor()
        made.wave()
        self.assertIn("re-adopted its verdict session (pid %d)" % self.PID, made.out.getvalue())
        self.assertEqual(self.events("verdict"), [])
        self.verdict_returns()
        self.fake.alive[self.PID] = False
        self.settle_verdicts(made)
        last = made.wave()
        self.assertEqual(self.verifier_calls(), [], "the verdict was neither launched again nor resumed")
        self.assertEqual(last.accepted, [2])
        (verdict,) = self.events("verdict")
        self.assertEqual(verdict["payload"]["session_id"], self.SESSION)
        self.assertFalse((worker.session_dir(self.project, 2, 1) / conductor.VERDICT_SESSION_FILE).exists())

    def test_a_verdict_that_returned_while_no_conductor_watched_is_carried_from_its_stream(self):
        self.killed()
        self.verdict_returns()
        made = self.conductor()
        made.wave()
        self.settle_verdicts(made)
        last = made.wave()
        self.assertEqual((self.verifier_calls(), last.accepted), ([], [2]))

    def test_a_readopted_verdict_past_its_budget_is_sent_sigterm_and_resumed_once(self):
        """Decision 3's timeout, for the verdict nobody's launcher is timing: the one a restart re-adopted."""
        self.killed()
        where = worker.session_dir(self.project, 2, 1) / conductor.VERDICT_SESSION_FILE
        record = json.loads(where.read_text(encoding="utf-8"))
        where.write_text(json.dumps(dict(record, started_at=time.time() - 24 * 3600)), encoding="utf-8")
        self.fake.alive[self.PID] = True
        self.fake.script(passing(), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()
        self.settle_verdicts(made)
        last = made.wave()
        self.assertFalse(self.fake.alive[self.PID], "the verdict was not sent SIGTERM")
        (call,) = self.verifier_calls()
        self.assertEqual((call.kind, call.session_id), ("resume", self.SESSION), "its own session, resumed once")
        self.assertEqual(last.accepted, [2])

    def test_a_verdict_whose_session_died_without_its_answer_is_launched_again(self):
        self.killed()
        self.fake.script(passing(), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()
        self.assertIn("died without its answer; it is launched again", made.out.getvalue())
        self.settle_verdicts(made)
        last = made.wave()
        (call,) = self.verifier_calls()
        self.assertEqual((call.kind, call.session_id), ("launch", None), "launched fresh, never resumed")
        self.assertEqual(last.accepted, [2])


class StallTest(InFlightCase):
    """Criterion 2 and bullet 4: a wave with a verdict passed, a ticket in its verdicts, or a job running does not stall."""

    def test_two_waves_spent_on_verdicts_with_a_passing_verdict_start_no_stall_replan(self):
        """Replayed: the journal ticket 122's run left, two settling waves without a closed ticket while verdicts ran."""
        events = [
            make_event("wave", {"number": 1, "outcomes": 1, "progressed": False, "waiting": True}),
            make_event("verdict", {"subject_kind": "ticket", "subject": "research/tickets/03-a.md", "verdict_type": "quality",
                                   "pass": True, "session_id": "s", "model": "claude-opus-5", "findings": []}, ticket=3),
            make_event("wave", {"number": 2, "outcomes": 1, "progressed": True}),
            make_event("wave", {"number": 3, "outcomes": 1, "progressed": False, "waiting": True}),
        ]
        view = replay.replay(events)
        self.assertEqual(view.stall, 0)
        self.assertIsNone(view.replan_at)

    def test_a_wave_carrying_a_failure_while_verdicts_run_is_journaled_waiting_and_counts_nothing(self):
        self.done_ticket(2)
        self.commit_research()
        self.experiment()
        self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor(stall={"waves": 1})
        made.wave()
        self.fake.release(ticket=1)
        self.settle_worker(made)
        made.wave()  # ticket 1 carried `running`: an outcome, no progress, while ticket 2 is in its verdicts
        (wave,) = [event["payload"] for event in self.events("wave")]
        self.assertTrue(wave["waiting"])
        self.assertEqual(self.events("stall"), [])
        self.fake.release()
        made.settle()
        made.wave()
        self.assertEqual(self.events("stall"), [])

    def test_a_passing_verdict_is_progress_for_the_wave_that_carries_it(self):
        self.done_ticket(2)
        self.commit_research()
        self.experiment()
        self.fake.script(passing(), role=gates.VERIFIER)
        made = self.conductor()
        made.wave()
        self.settle_verdicts(made)  # the verdict returns; ticket 1's worker still runs
        self.fake.release(ticket=1)
        self.settle_worker(made)
        made.wave()
        (wave,) = [event["payload"] for event in self.events("wave")]
        self.assertTrue(wave["progressed"], wave)
