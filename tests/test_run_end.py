"""The run-end gates (Implementation Decision 17; ticket 103).

Two seams. `wayline.run_end` over a copy of the ended run (`fixtures/projects/ended-run/`): the sampled verdicts and the
kill argument on the general report, every session through the fake launcher, read back from the journal, the sample
cache, and the scope-downs filed. And the conductor over the one-ticket fixture with findings filed, the fake launcher
scripting the classifier, the plotter, the verifier, and both threads of the kill argument, read back from the journal
each end kind writes and from the tick's relaunch decision over it, a replayed wave included.
"""

import io
import json
import sys
import time
import unittest
from unittest import mock

from tests import machine
from tests.test_conductor import ConductorCase, done, drive
from tests.test_drawings import DrawingRunCase
from tests.test_report import Classifier, RunCase, verdict
from tests.test_results import file
from wayline import project as projects
from wayline import drawings, gates, provenance, run_end, sections, tick, tickets, worker
from wayline.conductor import Conductor
from wayline.decisions import open_decision
from wayline.ledger import Ledger
from wayline.worker import Envelope
from wayline.objectives import add_objective, change_objective

R1 = "Do the products raise the AUROC?"
CLAIM_ASKED = "Do the cited artifacts, at their locators, support this sentence"
HOUR = 3600
ORIGINAL = "`t1-a1-f1` The products"  # the first finding as the report lists it; its replacement names it too


def passing(request, message):
    return verdict()


def failing_on(marker):
    """The verifier: a claim verdict on the sentence carrying `marker` fails; every other verdict passes."""
    def respond(request, message):
        return verdict(passed=not (CLAIM_ASKED in request.prompt and marker in request.prompt),
                       text="The artifact holds 0.71 on one seed only.", locator="results/summary.json#auroc")
    return respond


class SampleCase(RunCase):
    """The ended run, its report rendered and every sentence classified."""

    def setUp(self):
        super().setUp()
        self.render()

    def sample(self, respond=passing, scripted=40):
        with worker.use_fake() as fake:
            for _ in range(scripted):
                fake.script(respond=respond, role="verifier")
            outcome = run_end.sampled_verdicts(self.project)
            self.calls = list(fake.calls)
        return outcome


class SampleCacheTest(SampleCase):
    def test_a_rerun_with_no_new_claims_samples_nothing(self):
        first = self.sample()
        self.assertEqual(first["sampled"], 5, "five claims never sampled: all of them, since at least ten are read")
        self.assertEqual(len(self.calls), 5)
        second = self.sample()
        self.assertEqual((second["new"], second["sampled"]), (0, 0))
        self.assertEqual(self.calls, [], "nothing launched")

    def test_only_claims_never_sampled_are_taken(self):
        self.sample()
        self.book.append_record("findings.jsonl", {
            "id": "f-0006", "ticket": 1, "text": "The disagreement is 3.1 percent on the second split too.",
            "provenance": ["results/features/summary.json#label_disagreement"], "negative": False,
            "heading": "Do the two label sources agree?", "ts": "2026-09-12T05:00:00.000Z"})
        self.render()
        outcome = self.sample()
        self.assertEqual((outcome["new"], outcome["sampled"]), (1, 1))
        [call] = self.calls
        self.assertIn("`f-0006`", call.request.prompt)

    def test_ten_percent_of_the_new_claims_at_least_ten_plus_every_difficulty_5_claim(self):
        self.sample()
        for number in range(30):
            self.add("f-1%03d" % number, 1, "Seed %d leaves the disagreement at 3.1 percent." % number)
        for number in range(2):
            self.add("f-2%03d" % number, 3, "The interaction gain holds on fold %d." % number)
        self.render()
        outcome = self.sample()
        self.assertEqual((outcome["new"], outcome["sampled"]), (32, 12), "ten of the thirty, and both difficulty-5 claims")
        prompts = " ".join(call.request.prompt for call in self.calls)
        for number in range(2):
            self.assertIn("`f-2%03d`" % number, prompts)

    def test_a_failing_claim_files_a_scope_down_that_names_the_finding_it_narrows(self):
        outcome = self.sample(lambda request, message: verdict(passed="`f-0002`" not in request.prompt))
        [identifier] = outcome["tickets"]
        fields = {entry["id"]: entry for entry in tickets.read_tickets(self.project)}[identifier]
        self.assertTrue(run_end.is_scope_down(fields))
        self.assertEqual(fields["sections"], ["results"], "a scope-down returns findings")
        self.assertEqual(run_end.targets(fields), ["f-0002"])
        body = tickets.read_ticket(tickets.tickets_dir(self.project) / tickets.filename(fields))[1]
        self.assertIn("`replaces`", body)
        finding = {"text": "The baseline reaches 0.812.", "provenance": "results/baseline/summary.json#auroc_mean",
                   "heading": "Do interaction terms raise the held-out AUROC?"}
        self.assertEqual(run_end.check_scope_down(fields, {"findings": [dict(finding, replaces="f-0002")]}), [])
        self.assertTrue(run_end.check_scope_down(fields, {"findings": [dict(finding, replaces=None)]}))
        self.assertTrue(run_end.check_scope_down(fields, {"findings": [dict(finding, replaces="f-0001")]}))
        self.assertTrue(run_end.check_scope_down(fields, {"findings": []}))

    def argue(self, memo=passing, adjudication=passing):
        with worker.use_fake() as fake:
            fake.script(respond=memo, role="verifier")
            fake.script(respond=adjudication, role="verifier")
            taken = run_end.kill_argument(self.project)
            self.calls = list(fake.calls)
        return taken

    def kills(self):
        return [event["payload"] for event in self.events("verdict") if event["payload"]["verdict_type"] == "kill_argument"]

    def test_the_kill_argument_runs_on_the_general_report_and_not_again_while_it_is_unchanged(self):
        taken = self.argue()
        self.assertTrue(taken.passed)
        self.assertEqual(len(self.calls), 2, "the memo and its adjudication, two sessions")
        [kill] = self.kills()
        self.assertEqual(kill["subject_kind"], "report")
        self.assertTrue(kill["subject"].startswith("research/REPORT.md#kill-"))
        self.assertIn("research/REPORT.md", self.calls[0].request.prompt)
        self.render()  # the records change at every render; the report does not
        self.assertIsNone(self.argue())
        self.assertEqual(self.calls, [])
        self.add("f-0006", 1, "The disagreement is 3.1 percent on the second split too.")
        self.render()
        self.assertTrue(self.argue().passed, "a changed report is argued again")
        self.assertEqual(len(self.kills()), 2)

    def test_a_failed_kill_argument_files_one_scope_down_naming_the_findings_it_may_narrow(self):
        standing = lambda request, message: verdict(False, text="The gain is one split's.")
        taken = self.argue(memo=standing, adjudication=standing)
        self.assertFalse(taken.passed)
        [fields] = run_end.scope_downs(self.project)
        self.assertEqual((fields["origin"], fields["sections"], fields["touches"]), (run_end.KILL_ORIGIN, ["results"], []))
        body = tickets.read_ticket(tickets.tickets_dir(self.project) / tickets.filename(fields))[1]
        self.assertIn("The gain is one split's.", body)
        self.assertIn("`f-0003`", body)
        self.assertIn("`replaces`", body)
        self.add("f-0006", 1, "The disagreement is 3.1 percent on the second split too.")
        self.render()
        self.argue(memo=standing, adjudication=standing)
        self.assertEqual(len(run_end.scope_downs(self.project)), 1, "one open at a time")

    def add(self, identifier, ticket, text):
        artifact = "results/interactions/summary.json#auroc_mean" if ticket == 3 else "results/features/summary.json#label_disagreement"
        self.book.append_record("findings.jsonl", {
            "id": identifier, "ticket": ticket, "text": text, "provenance": [artifact], "negative": False,
            "heading": "Do the two label sources agree?", "ts": "2026-09-12T05:00:00.000Z"})


class Recorder:
    def __init__(self):
        self.sent = []

    def __call__(self, event, text, project=None, ticket=None):
        self.sent.append((event, text, ticket))


class KillStandsOnce:
    """The verifier: the first kill argument on the general report fails, both its threads leaving a point standing, and
    every later one passes, as every other verdict does."""

    def __init__(self):
        self.adjudicated = 0

    def __call__(self, request, message):
        if gates.ADJUDICATION_QUESTION in request.prompt:
            self.adjudicated += 1
            return verdict(passed=self.adjudicated > 1, text="The gain is one seed's.", locator="results/summary.json#auroc")
        if gates.MEMO_QUESTION in request.prompt:
            return verdict(passed=self.adjudicated > 0, text="The gain is one seed's.", locator="results/summary.json#auroc")
        return verdict()


def narrowed(ticket, replaces="t1-a1-f1"):
    """The writer's result on a scope-down: the finding narrowed, naming the one it narrows."""
    return done(ticket, summary="narrowed the claim to one seed", outputs_written=[], findings=[{
        "text": "On one seed the products raise the AUROC to 0.71.", "provenance": "results/summary.json#auroc",
        "heading": R1, "replaces": replaces}])


class GatesRunCase(ConductorCase):
    """The conductor at a run end over the one-ticket fixture: ticket 1 done, one finding filed, the general report
    rendered; no drawing (no plotting interpreter), so the gates are what the end waits on."""

    def setUp(self):
        super().setUp()
        fields = self.ticket(1)
        _, body = tickets.read_ticket(tickets.tickets_dir(self.project) / tickets.filename(fields))
        tickets.write_ticket(self.ledger, dict(fields, status="done"), body)
        (self.project / "results").mkdir(exist_ok=True)
        (self.project / "results" / "summary.json").write_text('{"auroc": 0.71, "loss": 0.25}\n', encoding="utf-8")
        provenance.register_artifact(self.ledger, "results/summary.json", None, "t1-a1", 1)
        file(self.ledger, "t1-a1-f1", "The products raise the AUROC to 0.71.", R1, ticket=1)
        provenance.render_report(self.project, offline=True)
        self.recorder = Recorder()
        self.commit("the finding")

    def ticket(self, identifier):
        return {fields["id"]: fields for fields in tickets.read_tickets(self.project)}[identifier]

    def commit(self, message):
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)

    def close_the_objective(self, other=True):
        add_objective(self.project, R1)
        change_objective(self.project, "O1", "answered", "owner", answer="Yes.", evidence=["res:t1-a1/results/summary.json#auroc"])
        if other:
            other = dict(self.ticket(1), id=2, status="open", title="Write another file", touches=["other.txt"], outputs=["other.txt"])
            tickets.write_ticket(self.ledger, other, "\nAnother.\n")
        self.commit("an objective answered")

    def started(self):
        self.ledger.append_event("run_started", {"resume": False, "harness_tag": "v1.1.0", "autonomy": "checkpoints",
                                                 "radius": "moderate", "pid": 1})

    def set_harness(self, **changes):
        harness = json.loads((self.project / "harness.json").read_text(encoding="utf-8"))
        harness.update(changes)
        (self.project / "harness.json").write_text(json.dumps(harness, indent=2) + "\n", encoding="utf-8")
        self.commit("the harness")

    def conduct(self, verifier=passing, writer=(), clock=None, waves=16):
        with worker.use_fake() as fake:
            for _ in range(6):
                fake.script(respond=Classifier(), role="classifier")
            for _ in range(24):
                fake.script(respond=verifier, role="verifier")
            for envelope in writer:
                fake.script(envelope, role="writer")
            self.conductor = Conductor(self.project, out=io.StringIO())
            self.conductor.readings = machine.recorded
            self.conductor.drawing_python = None
            self.conductor.notify = self.recorder
            if clock is not None:
                self.conductor.clock = clock
            results = []
            while len(results) < waves and not (results and results[-1].ended):
                results += drive(self.conductor, 1)
                self.conductor.settle()
            self.calls = list(fake.calls)
        return results

    def verdicts(self, kind=None):
        return [event["payload"] for event in self.events("verdict")
                if kind is None or event["payload"]["verdict_type"] == kind]

    def index(self, name, predicate=lambda payload: True):
        events = self.events()
        return [position for position, event in enumerate(events) if event["event"] == name and predicate(event["payload"])]

    def report(self):
        return (self.project / provenance.REPORT_PATH).read_text(encoding="utf-8")

    def ended(self):
        return [event["payload"]["reason"] for event in self.events("run_ended")]


class FrontierEmptyTest(GatesRunCase):
    def test_the_gates_run_sampled_verdicts_then_the_kill_argument_before_the_run_ends_and_its_notice(self):
        results = self.conduct()
        self.assertEqual(self.ended(), ["frontier_empty"])
        [claim] = self.index("verdict", lambda payload: payload["verdict_type"] == "claim_support")
        [kill] = self.index("verdict", lambda payload: payload["verdict_type"] == "kill_argument")
        [end] = self.index("run_ended")
        self.assertLess(claim, kill)
        self.assertLess(kill, end)
        self.assertTrue(results[-1].ended)
        self.assertEqual([event for event, _, _ in self.recorder.sent], ["run_ended"], "one end notice, after the gates")

    def gate_calls(self, marker):
        return [call for call in self.calls if call.request.role == "verifier" and marker in call.request.prompt]

    def test_a_kill_argument_nobody_could_take_is_said_and_passed_over(self):
        """Ticket 129: a gate whose session fails is passed over, as when the gates ran in the wave, and the run ends."""
        def respond(request, message):
            if "- subject: the report " in request.prompt:
                return Envelope(subtype="error_max_structured_output_retries", is_error=True)
            return verdict()
        self.conduct(verifier=respond)
        self.assertEqual(self.ended(), ["frontier_empty"])
        self.assertEqual(len(self.gate_calls("- subject: the report ")), 2, "the memo's launch and its one resume, then no more")
        self.assertIn("the kill argument on REPORT.md could not be taken", self.conductor.out.getvalue())

    def test_a_claim_verdict_nobody_could_take_is_said_and_passed_over(self):
        def respond(request, message):
            if CLAIM_ASKED in request.prompt:
                return Envelope(subtype="error_max_structured_output_retries", is_error=True)
            return verdict()
        self.conduct(verifier=respond)
        self.assertEqual(self.ended(), ["frontier_empty"])
        self.assertEqual(len(self.gate_calls(CLAIM_ASKED)), 2, "the claim's launch and its one resume, then no more")
        self.assertEqual(len(self.verdicts("kill_argument")), 1, "the kill argument is still taken")

    def test_the_kill_arguments_threads_each_journal_their_own_end(self):
        self.conduct()
        ended = [event["payload"] for event in self.events("slot_session")
                 if event["payload"]["kind"] == "kill" and event["payload"]["action"] == "ended"]
        self.assertEqual([payload["step"] for payload in ended], ["memo", "adjudication"])

    def test_a_report_verified_by_hand_starts_no_gate_pass_at_the_next_wave(self):
        """`wayline report --verify` journals claim verdicts with no kill argument: no run-end gate pass is under way."""
        with worker.use_fake() as fake:
            fake.script(respond=Classifier(), role="classifier")
            fake.script(respond=passing, role="verifier")
            provenance.render_report(self.project)
            provenance.verify_claims(self.project)
        self.assertTrue(self.verdicts("claim_support"))
        other = dict(self.ticket(1), id=2, status="open", title="Write another file", touches=["other.txt"], outputs=["other.txt"])
        tickets.write_ticket(self.ledger, other, "\nAnother.\n")
        self.commit("another ticket")
        with worker.use_fake() as fake:
            fake.script(done(2, outputs_written=["other.txt"]), ticket="2", delay=600)
            driven = Conductor(self.project, out=io.StringIO())
            driven.readings = machine.recorded
            driven.drawing_python = None
            self.addCleanup(driven.settle, 30)
            first = driven.wave()
            opened = list(driven.in_slots)
            fake.release()
        self.assertEqual(first.launched, [2])
        self.assertEqual(opened, [], "no run-end gate was opened")

    def test_a_failing_claim_continues_the_run_with_its_scope_down_until_no_gate_is_owed(self):
        self.conduct(verifier=failing_on(ORIGINAL), writer=[narrowed(2)])
        [fields] = run_end.scope_downs(self.project)
        self.assertEqual(fields["id"], 2)
        self.assertIn(fields["status"], ("done", "accepted"))
        current = [finding["id"] for finding in provenance.current_findings(self.project)]
        self.assertEqual(current, ["t2-a1-f1"], "the narrowed finding replaces the one it narrows")
        self.assertEqual(self.ended(), ["frontier_empty"])
        self.assertEqual(len(self.verdicts("kill_argument")), 2, "the report changed, so it was argued again")
        claims = self.verdicts("claim_support")
        self.assertEqual([payload["pass"] for payload in claims], [False, True], "the narrowed claim was never sampled")
        runs = (self.project / "research" / "ACCOUNT.md").read_text(encoding="utf-8").split("## Runs")[1]
        self.assertIn("The run-end gates:", runs)
        self.assertIn("`claim_support` on the claim", runs)
        self.assertIn("`kill_argument` on the report", runs)
        self.assertIn("scoped down by ticket 2", runs)


class RuleEndTest(GatesRunCase):
    def test_at_objectives_closed_only_the_scope_down_runs_and_the_run_ends_once_no_gate_is_owed(self):
        self.close_the_objective()
        self.conduct(verifier=failing_on(ORIGINAL), writer=[narrowed(3)])
        launched = [event["payload"]["ticket"] for event in self.events("ticket_launched")]
        self.assertEqual(launched, [3], "the scope-down alone, never ticket 2")
        self.assertEqual(self.ended(), ["objectives_closed"])
        [end] = self.index("run_ended")
        self.assertLess(max(self.index("verdict")), end)

    def confirm_open(self):
        """The planner's confirmation of a re-cut graph, open and holding every ticket (`blocking: all`), as a stall's
        replan leaves it (ticket 137: the toy's live run, decision 157)."""
        identifier = open_decision(self.project, "Confirm the re-cut graph?", options=["confirm", "revise"], blocking="all",
                                   proposed_by="planner", origin="plan: confirm research/graph.json",
                                   notify=lambda *args: None)["ticket"]
        self.commit("the planner's confirmation")
        return identifier

    def test_a_failed_kill_argument_continues_the_run_past_the_planners_question_until_the_gates_pass(self):
        """Ticket 137: the objectives closed with the planner's confirmation open; the kill argument failed and the run
        ended two seconds later, its scope-down held off the frontier. The scope-down is the gates': no planner's
        question holds it, and the run ends once the gates run again and pass."""
        self.close_the_objective()
        decision = self.confirm_open()
        scope_down = decision + 1
        self.conduct(verifier=KillStandsOnce(), writer=[narrowed(scope_down)])
        launched = [event["payload"]["ticket"] for event in self.events("ticket_launched")]
        self.assertEqual(launched, [scope_down], "the scope-down alone: never ticket 2, which the question holds")
        self.assertEqual([payload["pass"] for payload in self.verdicts("kill_argument")], [False, True],
                         "the gates ran again on the narrowed report, and passed")
        self.assertEqual(self.ended(), ["objectives_closed"])
        [end] = self.index("run_ended")
        [done_at] = self.index("ticket_done", lambda payload: payload["ticket"] == scope_down)
        self.assertLess(done_at, end)
        self.assertLess(max(self.index("verdict")), end)
        self.assertEqual(self.ticket(decision)["status"], "open", "the question waits for its answer; the end does not")
        said = ("The run-end gates at its end: 2 claim verdicts, all passed; 2 kill arguments on REPORT.md, the last passed; "
                "scope-down ticket %d done." % scope_down)
        [(event, notice, _)] = self.recorder.sent
        self.assertEqual(event, "run_ended")
        self.assertIn(said, notice, "the end notice names the gates' outcome at the end that held")
        stands = (self.project / "research" / "ACCOUNT.md").read_text(encoding="utf-8").split("## ")[1]
        self.assertIn(said, stands, "so does the account's first paragraph")

    def test_a_scope_down_that_reports_blocked_fails_and_its_resume_is_told_what_a_scope_down_does(self):
        """No cut takes a scope-down back (ticket 137), so one is never left `blocked` for a planner's re-cut: it fails up
        the ladder, its resume told what a scope-down returns, and the run ends once the gates pass."""
        self.close_the_objective()
        blocked = done(3, status="blocked", summary="the seeds are elsewhere", outputs_written=[], blocked_on="results/raw/seeds.csv")
        self.conduct(verifier=KillStandsOnce(), writer=[blocked, narrowed(3)])
        self.assertEqual(self.events("ticket_blocked"), [], "a scope-down is never left blocked for a planner's re-cut")
        [failed] = self.events("ticket_failed")
        self.assertEqual((failed["payload"]["ticket"], failed["payload"]["next"]), (3, "resume"))
        self.assertIn("results/raw/seeds.csv", failed["payload"]["reason"])
        resumed = [call for call in self.calls if call.request.role == "writer"][1]
        self.assertIn("data it lacks narrows the claim further, never a block", resumed.message)
        self.assertIn(self.ticket(3)["status"], ("done", "accepted"))
        self.assertEqual([payload["pass"] for payload in self.verdicts("kill_argument")], [False, True])
        self.assertEqual(self.ended(), ["objectives_closed"])

    def test_an_owners_ask_holding_every_ticket_holds_the_scope_down_while_the_run_rests_on_its_gates(self):
        """The owner's or code's `blocking: all` ask holds a scope-down as it holds a drawing ticket (ticket 136): a wave
        resting on the end's gates launches none it holds, and the run ends with the scope-down waiting."""
        self.close_the_objective(other=False)
        waiting = gates.file_writing_ticket(
            self.project, self.ledger, title=run_end.KILL_TITLE, touches=[], inputs=["research/REPORT.md"], quality=["Narrowed?"],
            origin=run_end.KILL_ORIGIN, sections=["results"], demo="The report renders the narrowed findings.",
            body="## What the kill argument left standing\n\n- The gain is one seed's.\n")
        open_decision(self.project, "Hold everything?", options=["hold", "go on"], blocking="all", human_only=True,
                      proposed_by="human", notify=lambda *args: None)
        self.commit("a scope-down waiting from an earlier run, and the owner's ask")
        self.conduct()
        self.assertTrue(self.verdicts("claim_support"), "the gates ran beside the wave, in slots, while the run rested")
        self.assertEqual(self.events("ticket_launched"), [], "the ask holds the scope-down, as it holds every ticket")
        self.assertEqual(self.ticket(waiting)["status"], "open")
        self.assertEqual(self.ended(), ["objectives_closed"])

    def test_the_tick_relaunches_a_run_that_continues_for_its_scope_down_and_not_one_that_ended(self):
        self.close_the_objective()
        self.started()
        with mock.patch.object(Conductor, "_start", lambda self, picks, result: None):
            # The conductor dies with the scope-down filed: the claim's verdict launched in a slot, then carried (ticket 129).
            self.conduct(verifier=failing_on(ORIGINAL), waves=2)
        self.assertEqual(self.ended(), [])
        self.assertTrue(run_end.scope_downs(self.project))
        reason, why = tick.relaunch_decision(self.project, self.ledger, self.conductor.policy, None, time.time())
        self.assertIsNotNone(reason, why)
        self.assertIn("scope-down", reason)
        self.conduct(verifier=failing_on(ORIGINAL), writer=[narrowed(3)])
        self.assertEqual(self.ended(), ["objectives_closed"])
        reason, why = tick.relaunch_decision(self.project, self.ledger, self.conductor.policy, None, time.time())
        self.assertIsNone(reason)
        self.assertIn("objectives_closed", why)

    def test_a_replayed_wave_takes_no_gate_twice(self):
        """A conductor that dies with a gate's session returned and not carried: the next re-adopts it (ticket 129)."""
        self.close_the_objective()
        self.conduct(verifier=failing_on(ORIGINAL), writer=[narrowed(3)], waves=1)  # dies with the claim's verdict uncarried
        gated = lambda: [payload for payload in self.verdicts() if payload["subject"].startswith("research/REPORT.md#")]
        self.assertEqual(gated(), [])
        launched = [event["payload"] for event in self.events("slot_session") if event["payload"]["action"] == "launched"]
        self.assertEqual([payload["kind"] for payload in launched], ["claim"])
        self.conduct(verifier=failing_on(ORIGINAL), writer=[narrowed(3)])  # a new conductor replays the journal and carries it
        readopted = [event["payload"] for event in self.events("slot_session") if event["payload"]["action"] == "readopted"]
        self.assertEqual([(payload["kind"], payload["subject"]) for payload in readopted], [("claim", launched[0]["subject"])])
        self.assertEqual([payload["verdict_type"] for payload in gated()],
                         ["claim_support", "kill_argument", "claim_support", "kill_argument"],
                         "after the scope-down only the narrowed claim and the changed report are owed a gate")
        claim_calls = [call for call in self.calls if call.request.role == "verifier" and "- subject: the claim " in call.request.prompt]
        self.assertEqual(len(claim_calls), 1, "the claim it re-adopted was not judged again; only the narrowed one was")
        self.assertEqual(len(run_end.scope_downs(self.project)), 1, "no scope-down is filed again")
        self.assertEqual(self.ended(), ["objectives_closed"])


class OnceEndTest(GatesRunCase):
    def test_after_budget_spent_the_gates_run_once_their_scope_down_waits_and_the_claim_is_marked(self):
        self.set_harness(budgets={"wallclock_hours": 1})
        self.ledger.append_event("run_started", {"resume": False, "harness_tag": "v1.1.0", "autonomy": "checkpoints",
                                                 "radius": "moderate", "pid": 1})
        self.conduct(verifier=failing_on(ORIGINAL), clock=lambda: time.time() + 2 * HOUR)
        self.assertEqual(self.ended(), ["budget_spent"])
        [fields] = run_end.scope_downs(self.project)
        self.assertEqual(fields["status"], "open", "it waits for the next run")
        self.assertEqual(self.events("ticket_launched"), [])
        [end] = self.index("run_ended")
        self.assertLess(max(self.index("verdict")), end)
        banner = self.report().split("## 1.")[0]
        self.assertIn("ticket %d" % fields["id"], banner)
        self.assertIn("The products raise the AUROC to 0.71.", banner)
        [(_, notice, _)] = self.recorder.sent
        self.assertIn("The run-end gates at its end: 1 claim verdict, 1 failed; the kill argument on REPORT.md passed; "
                      "scope-down ticket %d waits for the next run." % fields["id"], notice)

    def test_after_a_strict_stall_the_gates_run_once_and_the_run_ends_stall_strict(self):
        self.ledger.append_event("stall", {"waves": 3, "action": "stop"})
        self.conduct(verifier=failing_on(ORIGINAL))
        self.assertEqual(self.ended(), ["stall_strict"])
        [fields] = run_end.scope_downs(self.project)
        self.assertEqual(fields["status"], "open")
        self.assertEqual(self.events("ticket_launched"), [])
        self.assertTrue(self.verdicts("kill_argument"))


class RuleEndEdgeTest(GatesRunCase):
    def test_a_rule_end_resting_on_a_scope_down_with_the_frontier_empty_ends_with_the_rules_reason(self):
        self.close_the_objective(other=False)
        self.conduct(verifier=failing_on(ORIGINAL), writer=[narrowed(2)])
        self.assertEqual(self.ended(), ["objectives_closed"], "never frontier_empty while the rule's end holds")

    def test_the_kill_argument_runs_at_most_max_rounds_times_in_a_run_and_its_last_scope_down_waits(self):
        self.close_the_objective()
        standing = lambda request, message: verdict(passed=not any(question in request.prompt for question in (
            gates.MEMO_QUESTION, gates.ADJUDICATION_QUESTION)), text="The gain is one seed's.", locator="results/summary.json#auroc")
        self.conduct(verifier=standing, writer=[narrowed(3), narrowed(4, replaces="t3-a1-f1")], waves=24)
        self.assertEqual(self.ended(), ["objectives_closed"])
        self.assertEqual(len(self.verdicts("kill_argument")), run_end.MAX_ROUNDS)
        last = run_end.scope_downs(self.project)[-1]
        self.assertEqual((last["status"], last["origin"]), ("open", run_end.KILL_ORIGIN), "the last waits for the next run")
        self.assertIn("scope-down ticket %d" % last["id"], self.report().split("## 1.")[0])


class EndKindTest(unittest.TestCase):
    def test_what_each_end_kind_does_with_the_gates(self):
        for reason in ("objectives_closed", "goal_reached", "frontier_empty"):
            self.assertEqual((run_end.runs_gates(reason), run_end.continues(reason)), (True, True), reason)
        for reason in ("budget_spent", "stall_strict"):
            self.assertEqual((run_end.runs_gates(reason), run_end.continues(reason)), (True, False), reason)
        for reason in ("stopped", "switched"):
            self.assertEqual((run_end.runs_gates(reason), run_end.continues(reason)), (False, False), reason)


class ScopeDownWordsTest(unittest.TestCase):
    def test_the_frontier_knows_a_scope_down_by_the_words_the_gates_file_it_with(self):
        """`tickets.is_scope_down` is the one predicate, which the frontier reads (ticket 137): its words are the gates'."""
        self.assertEqual((tickets.WRITING, tickets.VERIFIER, tickets.SCOPE_DOWN_ORIGIN),
                         (sections.WRITING, gates.VERIFIER, provenance.REPORT_PATH + "#"))


class OwedTest(SampleCase):
    def test_a_scope_down_failed_and_waiting_on_its_step_is_still_owed(self):
        outcome = self.sample(lambda request, message: verdict(passed="`f-0002`" not in request.prompt))
        [identifier] = outcome["tickets"]
        fields = {entry["id"]: entry for entry in tickets.read_tickets(self.project)}[identifier]
        body = tickets.read_ticket(tickets.tickets_dir(self.project) / tickets.filename(fields))[1]
        tickets.write_ticket(self.book, dict(fields, status="failed"), body)
        self.book.append_event("ticket_failed", {"ticket": identifier, "attempt": 1, "reason": "x", "next": "resume"}, ticket=identifier)
        self.assertIn("1 scope-down(s) of the run-end gates", run_end.owed(self.project))

    def test_a_claims_scope_down_that_names_no_finding_wants_findings_without_replaces(self):
        fields = {"kind": "writing", "proposed_by": "verifier", "origin": "research/REPORT.md#claim-0123456789abcdef", "inputs": []}
        finding = {"text": "It holds on one seed.", "provenance": "results/x.json#k", "heading": "H", "replaces": None}
        self.assertEqual(run_end.check_scope_down(fields, {"findings": [finding]}), [])
        self.assertTrue(run_end.check_scope_down(dict(fields, origin=run_end.KILL_ORIGIN), {"findings": [finding]}))


class NoGateTest(GatesRunCase):
    def test_after_stopped_or_switched_no_gate_runs(self):
        for args, reason in (({"drain": False}, "stopped"), ({"drain": True, "switch_to": "/elsewhere"}, "switched")):
            with self.subTest(reason=reason):
                self.setUp()
                self.close_the_objective()
                projects.control(self.project, "stop", args)
                self.conduct()
                self.assertEqual(self.ended(), [reason])
                self.assertEqual(self.verdicts(), [])
                self.assertEqual([call.request.role for call in self.calls], [])


class DrawingsFirstTest(DrawingRunCase):
    def test_the_drawings_come_first_then_the_sampled_verdicts_then_the_kill_argument(self):
        with worker.use_fake() as fake:
            fake.script(respond=self.plotter(), role=drawings.ROLE)
            for _ in range(3):
                fake.script(respond=Classifier(), role="classifier")
            for _ in range(6):
                fake.script(respond=passing, role="verifier")
            self.conductor = Conductor(self.project, out=io.StringIO())
            self.conductor.readings = machine.recorded
            self.conductor.drawing_python = sys.executable
            results = []
            while len(results) < 12 and not (results and results[-1].ended):
                results += drive(self.conductor, 1)
                self.conductor.settle()
        order = [(event["event"], (event["payload"].get("outcome") or event["payload"].get("verdict_type")))
                 for event in self.events() if event["event"] in ("drawing", "verdict", "run_ended")]
        steps = [step for step in order if step in (("drawing", "accepted"), ("verdict", "claim_support"),
                                                    ("verdict", "kill_argument"), ("run_ended", None))]
        self.assertEqual(steps, [("drawing", "accepted"), ("verdict", "claim_support"), ("verdict", "kill_argument"),
                                 ("run_ended", None)])
        self.assertEqual(self.payload("run_ended")["reason"], "frontier_empty")


class DrawingOwedAtTheRuleEndTest(DrawingRunCase):
    """Ticket 137 with a drawing owed: the objectives closed with the planner's confirmation open, the kill argument fails
    once, and the scope-down's narrowed finding changes R1, which is owed a drawing again."""

    def test_the_run_waits_for_the_drawing_its_scope_down_owes_then_runs_the_gates_again_and_ends(self):
        from wayline.objectives import change_objective
        add_objective(self.project, R1)
        change_objective(self.project, "O1", "answered", "owner", answer="Yes.", evidence=["res:t1-a1/results/summary.json#auroc"])
        open_decision(self.project, "Confirm the re-cut graph?", options=["confirm", "revise"], blocking="all",
                      proposed_by="planner", origin="plan: confirm research/graph.json", notify=lambda *args: None)
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "an objective answered, a re-cut to confirm")
        with worker.use_fake() as fake:
            for _ in range(2):
                fake.script(respond=self.plotter(), role=drawings.ROLE)
            for _ in range(6):
                fake.script(respond=Classifier(), role="classifier")
            verifier = KillStandsOnce()
            for _ in range(24):
                fake.script(respond=verifier, role="verifier")
            fake.script(respond=lambda request, message: narrowed(int(request.env["WAYLINE_TICKET"])), role="writer")
            self.conductor = Conductor(self.project, out=io.StringIO())
            self.conductor.readings = machine.recorded
            self.conductor.drawing_python = sys.executable
            results = []
            while len(results) < 24 and not (results and results[-1].ended):
                results += drive(self.conductor, 1)
                self.conductor.settle()
        self.assertEqual(self.payload("run_ended")["reason"], "objectives_closed")
        events = self.events()
        at = lambda predicate: [index for index, event in enumerate(events) if predicate(event["event"], event["payload"])]
        drawn = at(lambda name, payload: name == "drawing" and payload.get("outcome") == "accepted")
        self.assertEqual([events[index]["payload"]["version"] for index in drawn], [1, 2], "R1 drawn, then drawn again")
        [scoped] = [fields["id"] for fields in run_end.scope_downs(self.project)]
        [done_at] = at(lambda name, payload: name == "ticket_done" and payload["ticket"] == scoped)
        kills = at(lambda name, payload: name == "verdict" and payload["verdict_type"] == "kill_argument")
        self.assertEqual([events[index]["payload"]["pass"] for index in kills], [False, True])
        [end] = at(lambda name, payload: name == "run_ended")
        self.assertLess(drawn[0], kills[0], "the drawings first, then the gates")
        self.assertLess(done_at, drawn[1], "the scope-down lands and its result is drawn again")
        self.assertLess(drawn[1], kills[1], "the gates run again once the drawing owed is done")
        self.assertLess(kills[1], end)
