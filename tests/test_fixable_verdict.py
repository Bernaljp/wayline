"""A fixable verdict at the top rung under `autonomous` (ticket 134; Implementation Decisions 5, 16, and 17).

On ticket 122's live run four code tickets reached `needs_human` overnight on the rung ladder's top rung with verdicts
that named what to mend at a file and a line, and the owner's stand-in reran each by hand. A ticket on the top rung has
no tier up, so its chain went from the resume to the split, which recut the same work, and then to a person. Under
`autonomous` the tier up's place on the top rung now takes a `redo`: one fresh attempt on the same rung, handed what the
verdict found, the way ticket 68 made the tier up carry the last failure.

The conductor is driven with the fake launcher over the one-ticket project, the worker scripted by ticket and the
verifier by role; a recorded journal, replayed by a fresh conductor, stands in for a restart. What is asserted is what
the owner and a restarted conductor see: the journal's steps, the launches and their prompts, `ticket_needs_human`, and
the ticket's status.
"""

import copy
import io
import json

from tests import machine
from tests.projects import SEVEN_RUNG_LADDER, fable_policy
from tests.test_conductor import WRONG, ConductorCase, done, patch
from tests.test_escalation import Planner
from tests.test_verdicts import failing as failing_verdict
from tests.test_verdicts import passing
from wayline import conductor, gates, project, replay, tickets, worker

# A blocker naming a file and a line and what the ticket asked: what a fresh attempt can mend (115 on the live run).
CONCRETE = "hello.txt says hullo where the ticket asked for hello."
LOCATOR = "hello.txt:1"


def concrete():
    return failing_verdict(text=CONCRETE, locator=LOCATOR)


def blocker(locator, text=CONCRETE, severity="blocker"):
    return {"text": text, "locator": locator, "severity": severity}


class TopRungCase(ConductorCase):
    """Ticket 1 at difficulty 4, rung 6 of the shipped rung ladder (its top) from its first launch, with a quality criterion."""

    def setUp(self):
        super().setUp()
        self.policy = copy.deepcopy(project.policy_for(self.project))
        self.policy["stall"]["waves"] = 99  # the chain's waves make no progress; the stall has tests of its own
        self.planner = Planner()
        self.notified = []
        self.set_fields(acceptance=dict(self.ticket()["acceptance"], quality=["Does hello.txt say what the ticket asked for?"]),
                        difficulty=4)
        self.set_autonomy("autonomous")

    def commit(self, message):
        self.git("add", "--", "research", project.HARNESS_JSON)
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)

    def set_fields(self, **changes):
        path = tickets.tickets_dir(self.project) / "01-write-the-hello-file.md"
        fields, body = tickets.read_ticket(path)
        tickets.write_ticket(self.ledger, dict(fields, **changes), body)
        self.commit("ticket 1 changed")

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
        self.recorded = len(self.events("ticket_launched"))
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
        """`(kind, rung)` of every worker call this conductor made: a launch is a fresh session, a resume the same one."""
        rungs = iter(item["payload"]["rung"] for item in self.events("ticket_launched")[self.recorded:])
        return [(call.kind, next(rungs) if call.kind == "launch" else None)
                for call in self.calls if call.request.role != gates.VERIFIER]

    def last_failure(self, launch=-1):
        """The `# The last failure` section of the prompt of the fresh launch `launch` (by index) this conductor made."""
        prompt = [call for call in self.calls if call.request.role != gates.VERIFIER and call.kind == "launch"][launch].request.prompt
        self.assertIn(conductor.LAST_FAILURE_HEADING, prompt)
        return prompt[prompt.index(conductor.LAST_FAILURE_HEADING):]


class RedoTest(TopRungCase):

    def test_a_concrete_blocker_at_the_top_rung_launches_one_fresh_attempt_carrying_what_the_verdict_found(self):
        """Criterion 1: the resume, then a fresh session on the same rung, told what the verdict found, before a person."""
        self.conduct([(done(), patch()), (done(), None), (done(), None)],
                     [concrete(), concrete(), passing(), passing()])
        self.assertEqual(self.steps(), ["resume", "redo"])
        self.assertEqual(self.launches(), [("launch", 6), ("resume", None), ("launch", 6)])
        section = self.last_failure()
        for said in (CONCRETE, LOCATOR, "quality"):
            self.assertIn(said, section)
        self.assertEqual(self.planner.cuts, [], "no split: the fresh attempt mended it")
        self.assertEqual(self.events("ticket_needs_human"), [])
        self.assertEqual(self.ticket()["status"], "accepted")

    def test_the_redo_is_taken_once_and_then_the_split_and_a_person_follow(self):
        """The redo stands in the tier up's place, so the chain goes on as decision 16 says once it is spent."""
        self.conduct([(done(), patch()), (done(), None), (done(), None), (done(), None)],
                     [concrete(), concrete(), concrete(), concrete()])
        self.assertEqual(self.steps(), ["resume", "redo", "resume", "split", "needs_human"])
        self.assertEqual(self.launches(), [("launch", 6), ("resume", None), ("launch", 6), ("resume", None)])
        self.assertEqual(self.planner.cuts, [("split", 1, False)])
        self.assertEqual(self.payload("ticket_needs_human")["reason"], "top_rung")
        self.assertEqual(self.ticket()["status"], "needs_human")

    def test_under_checkpoints_the_owner_is_asked_as_before(self):
        self.set_autonomy("checkpoints")
        self.conduct([(done(), patch()), (done(), None)], [concrete(), concrete()])
        self.assertEqual(self.steps(), ["resume", "split", "needs_human"])

    def test_a_blocker_at_no_line_is_nothing_to_redo(self):
        """A blocker at a whole file names nothing a fresh session can go to: the chain is as before."""
        vague = failing_verdict(text=CONCRETE, locator="hello.txt")
        self.conduct([(done(), patch()), (done(), None)], [vague, vague])
        self.assertEqual(self.steps(), ["resume", "split", "needs_human"])

    def test_a_ticket_below_the_top_rung_climbs_rather_than_redoes(self):
        self.set_fields(difficulty=3)  # rung 5, one below the shipped ladder's top
        self.conduct([(done(), patch()), (done(), None), (done(), None)], [concrete(), concrete(), passing()])
        self.assertEqual(self.steps(), ["resume", "tier_up"])
        self.assertEqual(self.launches(), [("launch", 5), ("resume", None), ("launch", 6)])

    def test_a_pinned_ticket_on_the_top_rung_redoes_on_the_rung_its_pin_names(self):
        self.set_fields(pinned_difficulty=4)
        self.conduct([(done(), patch()), (done(), None), (done(), None)], [concrete(), concrete(), passing(), passing()])
        self.assertEqual(self.steps(), ["resume", "redo"])
        self.assertEqual(self.launches(), [("launch", 6), ("resume", None), ("launch", 6)])
        self.assertEqual([item["payload"]["difficulty"] for item in self.events("ticket_launched")], [4, 4])

    def test_on_a_project_whose_top_rung_is_fable_the_redo_still_comes_before_the_split(self):
        """The split goes first only for a climb onto Fable (decision 16); a redo on a Fable top rung climbs nowhere."""
        self.policy = fable_policy(self.policy, SEVEN_RUNG_LADDER)  # v1.0.0's seven rungs: rung 7 is `fable high`
        self.set_fields(difficulty=5)
        self.conduct([(done(), patch()), (done(), None), (done(), None)], [concrete(), concrete(), passing(), passing()])
        self.assertEqual(self.steps(), ["resume", "redo"])
        self.assertEqual(self.launches(), [("launch", 7), ("resume", None), ("launch", 7)])
        self.assertEqual([item["payload"]["model"] for item in self.events("ticket_launched")], ["fable", "fable"])
        self.assertEqual(self.planner.cuts, [])


class ConcreteTest(TopRungCase):
    """`gates.concrete_findings`: a blocker whose locator names a file and a line, with text saying what is wrong there."""

    def assertConcrete(self, locator, concrete=True, **finding):
        found = gates.concrete_findings([blocker(locator, **finding)])
        self.assertEqual(len(found), 1 if concrete else 0, "%r, %r" % (locator, finding))

    def test_a_file_and_a_line_in_each_form(self):
        for locator in ("hello.txt:1", "src/toy/paired.py:12-20", "hello.txt#L2", "verdict.json, line 3",
                        "analysis/E3/verdict.json lines 5, 141, 143", "Makefile:12", "Dockerfile:3", "src/Makefile:4"):
            with self.subTest(locator=locator):
                self.assertConcrete(locator)

    def test_a_whole_file_a_heading_no_file_or_no_line_is_not(self):
        for locator in ("hello.txt", "OBJECTIVES.md#o1", "research/OBJECTIVES.md", "the ticket", "see line 12", "lines 5, 6"):
            with self.subTest(locator=locator):
                self.assertConcrete(locator, concrete=False)

    def test_a_major_or_minor_point_or_one_saying_nothing_is_not(self):
        self.assertConcrete("hello.txt:1", concrete=False, severity="major")
        self.assertConcrete("hello.txt:1", concrete=False, severity="minor")
        self.assertConcrete("hello.txt:1", concrete=False, text="  ")


class ReplayedRedoTest(TopRungCase):
    """A recorded journal up to a failed verdict, replayed by a fresh conductor, which chooses the step itself."""

    def record(self):
        """Attempt 1 on rung 6 done, its quality verdict failed on a concrete blocker, and the chain sent it to its resume."""
        launched = {"ticket": 1, "attempt": 1, "role": "coder", "model": "opus", "effort": "high", "skills": [], "pid": 1,
                    "worktree": str(self.worktree()), "context_chars": 1, "prompt_sha256": "0" * 64, "difficulty": 4, "rung": 6}
        self.ledger.append_event("ticket_launched", launched, ticket=1)
        self.ledger.append_event("ticket_session", {"ticket": 1, "attempt": 1, "session_id": "s-1", "model": "claude-opus-5-5"},
                                 ticket=1, session_id="s-1")
        self.ledger.append_event("ticket_result", {"ticket": 1, "attempt": 1, "status": "done"}, ticket=1)
        self.ledger.append_event("ticket_done", {"ticket": 1}, ticket=1)
        findings = [blocker(LOCATOR)]
        self.ledger.append_event("verdict", {"subject_kind": "ticket", "subject": "1", "verdict_type": "quality", "pass": False,
                                             "session_id": "s-v", "model": "claude-opus-5-5", "findings": findings},
                                 ticket=1, session_id="s-v")
        rejected = conductor.REJECTED % ("quality", "claude-opus-5-5", gates.findings_text(findings))
        self.ledger.append_event("ticket_failed", {"ticket": 1, "attempt": 1, "reason": rejected, "next": "resume"}, ticket=1)
        self.set_fields(status="failed")

    def test_the_replayed_verdict_sends_the_failed_resume_to_one_redo_then_the_split_and_a_person(self):
        """Criterion 1: the resume's verdict fails again, the conductor chooses `redo`, and the chain ends after the split."""
        self.record()
        self.conduct([(done(), patch()), (done(), None), (done(), None)], [concrete(), concrete(), concrete()])
        self.assertEqual(self.steps(), ["resume", "redo", "resume", "split", "needs_human"])
        self.assertEqual(self.launches(), [("resume", None), ("launch", 6), ("resume", None)])
        self.assertEqual([item["payload"]["attempt"] for item in self.events("ticket_launched")], [1, 2])
        for said in (CONCRETE, LOCATOR, "quality"):
            self.assertIn(said, self.last_failure())
        self.assertEqual(self.planner.cuts, [("split", 1, False)])
        self.assertEqual(self.payload("ticket_needs_human")["reason"], "top_rung")

    def test_ticket_116s_path_a_machine_acceptance_failed_after_the_verdict_still_redoes_with_both(self):
        """The resume fails its machine acceptance; the verdict before it still names the fix, and both reach the redo."""
        self.record()
        self.conduct([(done(), patch(files=WRONG)), (done(), patch())], [passing(), passing()])
        self.assertEqual(self.steps(), ["resume", "redo"])
        self.assertEqual(self.launches(), [("resume", None), ("launch", 6)])
        section = self.last_failure()
        for said in ("machine acceptance still failed", CONCRETE, LOCATOR, "quality verdict"):
            self.assertIn(said, section)
        self.assertEqual(section.count(CONCRETE), 1)
        self.assertEqual(self.ticket()["status"], "accepted")
