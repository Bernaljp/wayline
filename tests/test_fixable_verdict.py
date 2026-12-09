"""A fixable verdict at the top rung under `autonomous` (ticket 134; Implementation Decisions 5, 16, and 17).

On ticket 122's live run four code tickets reached `needs_human` overnight on the rung ladder's top rung with verdicts
that named what to mend at a file and a line, and the owner's stand-in reran each by hand. A ticket on the top rung has
no tier up, so its chain went from the resume to the split, which recut the same work, and then to a person. Under
`autonomous` the tier up's place on the top rung now takes a `retry`: one fresh attempt on the same rung, handed the
verdict's findings the way ticket 68 made the tier up carry the last failure.

The conductor is driven with the fake launcher over the one-ticket project, the worker scripted by ticket and the
verifier by role, and a recorded journal stands in for a restart. What is asserted is what the owner and a restarted
conductor see: the journal's steps, the launches and their prompts, `ticket_needs_human`, and the ticket's status.
"""

import copy
import io
import json

from tests import machine
from tests.test_conductor import ConductorCase, done, patch
from tests.test_escalation import Planner
from tests.test_verdicts import failing as failing_verdict
from tests.test_verdicts import passing
from wayline import conductor, gates, project, replay, tickets, worker

# A blocker naming a file and a line and what the ticket asked: what a fresh attempt can mend (115 on the live run).
CONCRETE = "hello.txt says hullo where the ticket asked for hello."
LOCATOR = "hello.txt:1"


def concrete():
    return failing_verdict(text=CONCRETE, locator=LOCATOR)


class TopRungCase(ConductorCase):
    """Ticket 1 at difficulty 4, rung 6 of the shipped rung ladder (its top) from its first launch, with a quality criterion."""

    def setUp(self):
        super().setUp()
        self.policy = copy.deepcopy(project.policy_for(self.project))
        self.policy["stall"]["waves"] = 99  # the chain's waves make no progress; the stall has tests of its own
        self.planner = Planner()
        self.notified = []
        path = tickets.tickets_dir(self.project) / "01-write-the-hello-file.md"
        fields, body = tickets.read_ticket(path)
        fields["acceptance"] = dict(fields["acceptance"], quality=["Does hello.txt say what the ticket asked for?"])
        fields["difficulty"] = 4
        tickets.write_ticket(self.ledger, fields, body)
        self.commit("ticket 1 on the top rung, with a quality criterion")
        self.set_autonomy("autonomous")

    def commit(self, message):
        self.git("add", "--", "research", project.HARNESS_JSON)
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)

    def set_autonomy(self, autonomy):
        harness = project.read_harness(self.project)
        harness["autonomy"] = autonomy
        (self.project / project.HARNESS_JSON).write_text(json.dumps(harness, indent=2) + "\n", encoding="utf-8")
        self.commit("autonomy %s" % autonomy)

    def conductor(self):
        made = conductor.Conductor(self.project, policy=self.policy, out=io.StringIO())
        made.readings = machine.recorded
        made.planner = self.planner
        made.plan_pre_check = False
        made.notify = lambda event_name, text, project=None, ticket=None: self.notified.append((event_name, ticket, text))
        made.reporter = lambda: None
        return made

    def conduct(self, workers, verdicts, waves=30):
        """Waves until the run ends or nothing moves, the worker's calls scripted by ticket and the verdicts by role."""
        with worker.use_fake() as fake:
            for envelope, applied in workers:
                fake.script(envelope, patch=applied, ticket=1)
            for envelope in verdicts:
                fake.script(envelope, role=gates.VERIFIER)
            self.made = self.conductor()
            for _ in range(waves):
                result = self.made.wave()
                if result.ended or not (self.made.flight or self.made.in_slots or self.made._owed_steps()):
                    break
                self.made.settle()
            self.made.settle()
            self.calls = list(fake.calls)
        events, _ = self.ledger.read_events()
        self.assertEqual(replay.replay(events), replay.replay(events), "replaying twice yields a different view")
        half = len(events) // 2
        self.assertEqual(replay.replay(events[half:], replay.replay(events[:half])), replay.replay(events),
                         "a view kept by tailing the journal is not the view a restart rebuilds")

    def steps(self):
        return [item["payload"]["next"] for item in self.events("ticket_failed")]

    def launches(self):
        """`(kind, rung)` of every worker call: a launch is a fresh session, a resume the same one."""
        rungs = iter(item["payload"]["rung"] for item in self.events("ticket_launched"))
        return [(call.kind, next(rungs) if call.kind == "launch" else None)
                for call in self.calls if call.request.role != gates.VERIFIER]


class RetryTest(TopRungCase):

    def test_a_concrete_blocker_at_the_top_rung_launches_one_fresh_attempt_carrying_the_findings(self):
        """Criterion 1: the resume, then a fresh session on the same rung, told what the verdict found, before a person."""
        self.conduct([(done(), patch()), (done(), None), (done(), None)],
                     [concrete(), concrete(), passing(), passing()])
        self.assertEqual(self.steps(), ["resume", "retry"])
        self.assertEqual(self.launches(), [("launch", 6), ("resume", None), ("launch", 6)])
        prompt = [call for call in self.calls if call.request.role != gates.VERIFIER][-1].request.prompt
        self.assertIn(conductor.LAST_FAILURE_HEADING, prompt)
        section = prompt[prompt.index(conductor.LAST_FAILURE_HEADING):]
        for said in (CONCRETE, LOCATOR, "quality"):
            self.assertIn(said, section)
        self.assertEqual(self.planner.cuts, [], "no split: the fresh attempt mended it")
        self.assertEqual(self.events("ticket_needs_human"), [])
        self.assertEqual(self.ticket()["status"], "accepted")

    def test_the_retry_is_taken_once_and_then_the_split_and_a_person_follow(self):
        """The retry stands in the tier up's place, so the chain goes on as decision 16 says once it is spent."""
        self.conduct([(done(), patch()), (done(), None), (done(), None), (done(), None)],
                     [concrete(), concrete(), concrete(), concrete()])
        self.assertEqual(self.steps(), ["resume", "retry", "resume", "split", "needs_human"])
        self.assertEqual(self.launches(), [("launch", 6), ("resume", None), ("launch", 6), ("resume", None)])
        self.assertEqual(self.planner.cuts, [("split", 1, False)])
        self.assertEqual(self.payload("ticket_needs_human")["reason"], "top_rung")
        self.assertEqual(self.ticket()["status"], "needs_human")

    def test_under_checkpoints_the_owner_is_asked_as_before(self):
        self.set_autonomy("checkpoints")
        self.conduct([(done(), patch()), (done(), None)], [concrete(), concrete()])
        self.assertEqual(self.steps(), ["resume", "split", "needs_human"])

    def test_a_blocker_at_no_line_is_no_fix_to_try(self):
        """A finding at a whole file or a heading names nothing a fresh session can go to: the chain is as before."""
        for locator, severity in (("hello.txt", "blocker"), ("OBJECTIVES.md#o1", "blocker"), ("hello.txt:1", "major")):
            with self.subTest(locator=locator, severity=severity):
                self.assertEqual(gates.concrete_findings([{"text": CONCRETE, "locator": locator, "severity": severity}]), [])
        for locator in ("hello.txt:1", "src/toy/paired.py:12-20", "hello.txt#L2", "verdict.json, line 3"):
            with self.subTest(locator=locator):
                self.assertEqual(len(gates.concrete_findings([{"text": CONCRETE, "locator": locator, "severity": "blocker"}])), 1)
        vague = failing_verdict(text=CONCRETE, locator="hello.txt")
        self.conduct([(done(), patch()), (done(), None)], [vague, vague])
        self.assertEqual(self.steps(), ["resume", "split", "needs_human"])

    def test_a_ticket_below_the_top_rung_climbs_rather_than_retries(self):
        self.set_fields(difficulty=3)  # rung 5, one below the shipped ladder's top
        self.conduct([(done(), patch()), (done(), None), (done(), None)], [concrete(), concrete(), passing()])
        self.assertEqual(self.steps(), ["resume", "tier_up"])
        self.assertEqual(self.launches(), [("launch", 5), ("resume", None), ("launch", 6)])

    def set_fields(self, **changes):
        path = tickets.tickets_dir(self.project) / "01-write-the-hello-file.md"
        fields, body = tickets.read_ticket(path)
        tickets.write_ticket(self.ledger, dict(fields, **changes), body)
        self.commit("ticket 1 changed")


class RecordedRetryTest(TopRungCase):
    """A restart reads the step from the journal: a recorded `retry` launches its fresh attempt, carrying the findings."""

    def record(self, last_failure):
        """Attempt 1 on rung 6, done, its quality verdict failed on a concrete blocker, then `last_failure` sent it to retry."""
        launched = {"ticket": 1, "attempt": 1, "role": "coder", "model": "opus", "effort": "high", "skills": [], "pid": 1,
                    "worktree": str(self.worktree()), "context_chars": 1, "prompt_sha256": "0" * 64, "difficulty": 4, "rung": 6}
        self.ledger.append_event("ticket_launched", launched, ticket=1)
        self.ledger.append_event("ticket_session", {"ticket": 1, "attempt": 1, "session_id": "s-1", "model": "claude-opus-5-5"},
                                 ticket=1, session_id="s-1")
        self.ledger.append_event("ticket_done", {"ticket": 1}, ticket=1)
        findings = [{"text": CONCRETE, "locator": LOCATOR, "severity": "blocker"}]
        self.ledger.append_event("verdict", {"subject_kind": "ticket", "subject": "1", "verdict_type": "quality", "pass": False,
                                             "session_id": "s-v", "model": "claude-opus-5-5", "findings": findings},
                                 ticket=1, session_id="s-v")
        rejected = conductor.REJECTED % ("quality", "claude-opus-5-5", gates.findings_text(findings))
        self.ledger.append_event("ticket_failed", {"ticket": 1, "attempt": 1, "reason": rejected, "next": "resume"}, ticket=1)
        self.ledger.append_event("ticket_resumed", {"ticket": 1, "attempt": 1, "session_id": "s-1", "reason": "acceptance_failed"},
                                 ticket=1, session_id="s-1")
        self.ledger.append_event("ticket_failed", {"ticket": 1, "attempt": 1, "reason": last_failure, "next": "retry"}, ticket=1)
        self.set_fields(status="failed")

    set_fields = RetryTest.set_fields

    def test_a_recorded_retry_launches_a_fresh_attempt_on_the_top_rung_with_the_findings(self):
        self.record("acceptance failed: `test -f hello.txt` exited 1")
        self.conduct([(done(), patch())], [passing(), passing()])
        self.assertEqual(self.launches(), [("launch", 6)])
        self.assertEqual([item["payload"]["attempt"] for item in self.events("ticket_launched")], [1, 2])
        prompt = self.calls[0].request.prompt
        section = prompt[prompt.index(conductor.LAST_FAILURE_HEADING):]
        for said in ("test -f hello.txt", CONCRETE, LOCATOR, "quality verdict"):
            self.assertIn(said, section)
        self.assertEqual(self.ticket()["status"], "accepted")

    def test_a_retry_after_the_verdict_itself_says_its_findings_once(self):
        findings = [{"text": CONCRETE, "locator": LOCATOR, "severity": "blocker"}]
        self.record(conductor.REJECTED % ("quality", "claude-opus-5-5", gates.findings_text(findings)))
        self.conduct([(done(), patch())], [passing(), passing()])
        prompt = self.calls[0].request.prompt
        self.assertEqual(prompt[prompt.index(conductor.LAST_FAILURE_HEADING):].count(CONCRETE), 1)
