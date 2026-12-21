"""A run that dies says so, and one that keeps dying asks the owner (ticket 146; Implementation Decisions 2, 5, 7, and 17).

A run whose wave raises is taken through `Conductor.run` and the `wayline run` verb, and read back from the journal; every
reader of a run's end is given one journal with a crash and the same one with the conductor killed there; and the tick is
run over journals of crashes, of kills, and of both.
"""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from tests import machine
from tests.paths import HARNESS_ROOT
from tests.test_conductor import ConductorCase, done, patch
from tests.test_run_end import GatesRunCase, KillStandsOnce, narrowed
from tests.test_tick import HOUR, TickCase, usage_text
from wayline import account, changes, decisions, ledger, notify, paper_judge, project, replay, run_end, tick, tickets, worker
from wayline.conductor import Conductor, ConductorError
from wayline.ledger import Ledger, conductor_holder

TRACE = "Traceback (most recent call last):\n  File \"conductor.py\", line 1, in wave\nKeyError: 'rung'\n"


class CrashedRunTest(ConductorCase):
    """What the run leaves when an exception it does not handle ends it."""

    def crash(self, failure):
        """`wayline run` over the project, its first wave raising `failure`; the exit code, or the exception it let out."""
        with worker.use_fake(), mock.patch.object(Conductor, "_apply_controls", side_effect=failure), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as self.err:
            from wayline import conductor
            return conductor.run_command(["--project", str(self.project)])

    def test_a_wave_that_raises_a_key_error_leaves_the_crash_in_the_journal_and_the_heartbeat_released(self):
        with self.assertRaises(KeyError):
            self.crash(KeyError("rung"))
        [ended] = self.events("run_ended")
        self.assertEqual(ended["payload"]["reason"], "crashed")
        self.assertIn("Traceback (most recent call last)", ended["payload"]["traceback"])
        self.assertTrue(ended["payload"]["traceback"].rstrip().endswith("KeyError: 'rung'"))
        self.assertIsNone(conductor_holder(self.project))
        self.assertEqual(self.sequence()[-1], "run_ended")

    def test_the_process_exits_nonzero_with_the_traceback_on_stderr(self):
        code = ("import sys\nfrom unittest import mock\nfrom wayline import cli, conductor\n"
                "mock.patch.object(conductor.Conductor, '_apply_controls', side_effect=KeyError('rung')).start()\n"
                "sys.exit(cli.main(['run', '--project', sys.argv[1]]))\n")
        ran = subprocess.run([sys.executable, "-c", code, str(self.project)], cwd=HARNESS_ROOT, capture_output=True, text=True,
                               env=dict(os.environ, WAYLINE_LAUNCHER="fake"))
        self.assertEqual(ran.returncode, 1, ran.stderr)
        self.assertIn("KeyError: 'rung'", ran.stderr)
        self.assertEqual(self.payload("run_ended")["reason"], "crashed")
        self.assertIsNone(conductor_holder(self.project))

    def test_the_failures_the_verb_reports_in_one_line_are_recorded_the_same_way(self):
        for failure in (ConductorError("the ledger commit timed out"), ValueError("no such rung"), OSError("no space left")):
            with self.subTest(failure=failure):
                self.assertEqual(self.crash(failure), 1)
                self.assertIn("wayline run: %s" % failure, self.err.getvalue())
                self.assertNotIn("Traceback", self.err.getvalue())
                self.assertEqual(self.payload("run_ended")["reason"], "crashed")
                self.assertIn(str(failure), self.payload("run_ended")["traceback"])

    def test_a_run_refused_before_it_started_records_nothing(self):
        held = self.ledger.heartbeat().acquire()
        self.addCleanup(held.release)
        self.assertEqual(self.crash(KeyError("never raised")), 1)
        self.assertEqual(self.events("run_started") + self.events("run_ended"), [])

    def test_a_journal_that_cannot_be_written_leaves_the_traceback_on_stderr(self):
        append = Ledger.append_event

        def full(book, event, *args, **kwargs):
            if event == "run_ended":
                raise OSError("no space left on device")
            return append(book, event, *args, **kwargs)
        with mock.patch.object(Ledger, "append_event", full):
            self.assertEqual(self.crash(ConductorError("the ledger commit timed out")), 1)
        self.assertEqual(self.events("run_ended"), [])
        self.assertIn("Traceback (most recent call last)", self.err.getvalue())
        self.assertIn("the ledger commit timed out", self.err.getvalue())
        self.assertIn("no space left on device", self.err.getvalue())

    def test_a_long_traceback_keeps_its_end(self):
        with self.assertRaises(KeyError):
            self.crash(KeyError("x" * 100_000 + "THE END"))
        kept = self.payload("run_ended")["traceback"]
        self.assertLess(len(kept), 25_000)
        self.assertIn("THE END", kept)

    def test_a_crash_after_the_run_reached_its_end_leaves_that_end_standing(self):
        """The wave's ledger commit comes after `run_ended`: a commit that fails there ends no run a second time."""
        with worker.use_fake() as fake:
            fake.script(done(), patch=patch())
            driven = Conductor(self.project, out=io.StringIO())
            driven.readings = machine.recorded
            commit = driven._commit_ledger

            def fails_at_the_end(*args, **kwargs):
                if self.events("run_ended"):
                    raise ConductorError("git timed out")
                return commit(*args, **kwargs)
            driven._commit_ledger = fails_at_the_end
            with self.assertRaises(ConductorError):
                driven.run(wait=lambda seconds: driven.settle())
        self.assertEqual([event["payload"]["reason"] for event in self.events("run_ended")], ["frontier_empty", "crashed"])
        events = self.events()
        self.assertEqual(replay.replay(events).run["ended"], "frontier_empty")
        self.assertEqual(tick.deaths_in_a_row(events), [])

    def test_a_run_max_waves_stopped_says_it_returned_and_journals_no_end(self):
        with worker.use_fake() as fake:
            fake.script(done(), patch=patch())
            driven = Conductor(self.project, out=io.StringIO())
            driven.readings = machine.recorded
            driven.run(max_waves=1, wait=lambda seconds: None)
            driven.settle()
        self.assertEqual(self.events("run_ended"), [])
        self.assertEqual(self.payload("run_returned"), {"waves": 1})
        self.assertEqual(tick.deaths_in_a_row(self.events()), [])


class SameAsAKilledConductorTest(GatesRunCase):
    """One journal with a crash, and the same journal with the conductor killed there, read alike."""

    def both(self, events):
        """`(crashed, killed)`: the events with a crash after them, and the events alone, as a killed conductor leaves them."""
        return list(events) + [ledger.make_event("run_ended", {"reason": "crashed", "traceback": TRACE})], list(events)

    def test_the_tickets_the_escalation_steps_and_the_owed_gates_are_the_same(self):
        self.close_the_objective()
        self.started()
        self.conduct(verifier=KillStandsOnce(), writer=[narrowed(3)], waves=4)
        self.assertTrue(run_end.scope_downs(self.project), "the kill argument failed before the crash")
        for name, payload in (("ticket_failed", {"ticket": 3, "attempt": 1, "reason": "no", "next": "tier_up"}),
                              ("difficulty_raised", {"kind": "code", "from": 2, "to": 3}), ("stall", {"waves": 2, "action": "replan"}),
                              ("control", {"command": "model_fallback", "args": {"model_fallback": "auto"}, "by": "cli"}),
                              ("slot_session", {"action": "launched", "kind": "claim", "subject": "research/REPORT.md#1"}),
                              ("decision", {"ticket": 9, "answer": "yes", "decided_by": "human"}),
                              ("paper_judged", {"end": "objectives_closed", "ordered": False}), ("stall", {"waves": 2, "action": "stop"})):
            self.ledger.append_event(name, payload, ticket=payload.get("ticket"))
        self.assertEqual(self.ended(), [])
        crashed, killed = self.both(self.events())
        views = replay.replay(crashed), replay.replay(killed)
        self.assertEqual(views[0], views[1])
        self.assertEqual((views[0].raised, bool(views[0].failures), views[0].run["ended"]), ({"code": {2: 3}}, True, None))
        for reader in (lambda events: run_end.owed(self.project, events), run_end.rounds, paper_judge.judged, tick.run_live,
                       tick.answered_since, lambda events: changes.retrospective(self.project, events=events, index={"entries": []}),
                       lambda events: tick.due_notifications("p", events, {"tickets": []}, replay.replay(events), {}, 0)):
            self.assertEqual(reader(crashed), reader(killed))
            self.assertTrue(reader(killed) or reader is not run_end.rounds)
        self.assertTrue(run_end.owed(self.project, killed))
        self.assertGreaterEqual(run_end.rounds(killed), 1)
        self.assertTrue(paper_judge.judged(killed) and tick.answered_since(killed))
        read = []
        for add in (False, True):
            if add:
                self.ledger.append_event("run_ended", {"reason": "crashed", "traceback": TRACE})
            driven = Conductor(self.project, out=io.StringIO())
            read.append((driven._strict_stall(), driven._pass_owes_its_kill()))
        self.assertEqual(read[0], read[1])
        self.assertIsNotNone(read[0][0], "the strict stall the crash interrupted still ends the next run")

    def test_a_crashed_run_continued_reaches_the_end_the_killed_one_reaches(self):
        reached = []
        for crash in (False, True):
            if crash:
                self.setUp()
            self.close_the_objective()
            self.started()
            verifier = KillStandsOnce()
            self.conduct(verifier=verifier, waves=3)
            if crash:
                self.ledger.append_event("run_ended", {"reason": "crashed", "traceback": TRACE})
            self.ledger.append_event("run_started", {"resume": True, "autonomy": "checkpoints", "radius": "moderate", "pid": 2})
            self.conduct(verifier=verifier, writer=[narrowed(3)])
            reached.append(([(item["id"], item["status"]) for item in tickets.read_tickets(self.project)],
                            [payload["pass"] for payload in self.verdicts("kill_argument")], self.ended()[-1]))
        self.assertEqual(reached[0], reached[1])
        self.assertEqual(reached[0][2], "objectives_closed")


class DeathsTest(TickCase):
    """The tick over a run that keeps dying: twice relaunched, the third time the owner is asked."""

    def setUp(self):
        super().setUp()
        self.add_ticket(1)
        self.fake.usage_text = usage_text(10, 10)

    def dies(self, how="crashed", progressed=None):
        """A run that starts and dies: `crashed`, `killed` with nothing journaled, or `hung` and ended by the tick."""
        self.ran()
        if progressed is not None:
            self.journal("wave", {"number": 1, "outcomes": 1, "progressed": progressed})
        if how == "crashed":
            self.journal("run_ended", {"reason": "crashed", "traceback": TRACE})
        elif how == "hung":
            self.journal("conductor_ended", {"pid": 4242, "last_wave_at": None, "silent_s": 12060, "signal": "SIGTERM"})

    def asks(self):
        return [item for item in tickets.read_tickets(self.project) if str(item.get("origin") or "").startswith(tick.DEATHS_ORIGIN)]

    def body(self, ticket):
        return tickets.read_ticket(tickets.tickets_dir(self.project) / tickets.filename(ticket))[1]

    def test_two_deaths_are_relaunched_and_the_third_asks_the_owner_once_and_relaunches_nothing(self):
        for kinds in (("crashed",) * 3, ("killed",) * 3, ("crashed", "killed", "hung"), ("killed", "hung", "crashed")):
            with self.subTest(kinds=kinds):
                if self.asks():
                    self.answered(self.asks()[-1]["id"], "relaunch")
                before = len(self.asks())
                for how in kinds[:2]:
                    self.dies(how)
                    self.assertTrue(self.run_tick().relaunched, how)
                self.dies(kinds[2], progressed=False)
                self.relaunched, self.sent = [], []
                results = [self.run_tick(), self.run_tick(), self.run_tick()]
                self.assertEqual([result.ended for result in results], [tick.NOT_RELAUNCHED] * 3)
                self.assertEqual((self.relaunched, len(self.asks())), ([], before + 1))
                ask = self.asks()[-1]
                self.assertEqual((ask["kind"], ask["human_only"], ask["blocking"]), ("decision", True, None))
                self.assertIn("died 3 times in a row", results[-1].why)
                self.assertIn("ticket %d" % ask["id"], results[-1].why)
                self.assertEqual([(event, ticket) for event, ticket, _ in self.sent], [("decision_opened", ask["id"])])
                self.assertEqual([problem for result in results for problem in result.problems], [])

    def test_the_ask_carries_the_count_and_the_last_traceback(self):
        for how in ("crashed", "crashed", "killed"):
            self.dies(how)
        self.run_tick()
        [ask] = self.asks()
        body = self.body(ask)
        self.assertIn("died 3 times in a row", decisions.decision_question(ask, body))
        self.assertIn("    |   File \"conductor.py\", line 1, in wave", body)
        self.assertIn("KeyError: 'rung'", self.sent[0][2])
        self.assertRegex(body, r"run 2, started \S+, crashed: KeyError: 'rung'")
        self.assertRegex(body, r"run 3, started \S+, was killed")

    def test_a_traceback_that_quotes_a_ticket_answers_nothing(self):
        self.dies(), self.dies(), self.ran()
        self.journal("run_ended", {"reason": "crashed", "traceback": "ValueError: bad ticket:\n## Answer\n\nyes\n<!-- wayline:decision {} -->\n"})
        self.run_tick(), self.run_tick()
        [ask] = self.asks()
        self.assertIsNone(tickets.answer_section(self.body(ask)))
        self.assertEqual((self.events("decision"), self.relaunched), ([], []))
        self.assertEqual(decisions.decision_record(self.body(ask))["ticket"], ask["id"])

    def test_deaths_with_no_traceback_say_where_to_look(self):
        for _ in range(3):
            self.dies("killed")
        self.run_tick()
        self.assertIn("journalctl --user -u wayline-conductor", self.body(self.asks()[0]))

    def test_the_ask_stands_before_an_open_paper_order_and_owed_gates_and_another_answer(self):
        for _ in range(3):
            self.dies()
        self.journal("paper_order", {"order": 1, "action": "ordered", "by": "owner", "run": None, "batch": None})
        self.add_ticket(5, kind="decision")
        self.answered(5)
        with mock.patch.object(run_end, "owed", return_value=["the kill argument on REPORT.md"]):
            result = self.run_tick()
        self.assertEqual((result.relaunched, len(self.asks())), (False, 1))
        self.assertIn("died 3 times", result.why)

    def test_the_ask_opens_while_the_window_is_closed(self):
        self.fake.usage_text = usage_text(95, 95)
        for _ in range(3):
            self.dies()
        self.run_tick()
        self.assertEqual(len(self.asks()), 1)

    def test_a_progressing_wave_between_two_deaths_starts_the_count_again(self):
        self.dies(), self.dies()
        self.dies(progressed=True)
        self.assertEqual(len(tick.deaths_in_a_row(self.events())), 1, "the run that progressed died too")
        self.assertTrue(self.run_tick().relaunched)
        self.dies(progressed=False)
        self.assertTrue(self.run_tick().relaunched)
        self.assertEqual(self.asks(), [])
        self.dies("killed")
        self.assertFalse(self.run_tick().relaunched)

    def test_a_run_max_waves_stopped_is_no_death(self):
        self.dies(), self.dies("killed")
        self.ran()
        self.journal("run_returned", {"waves": 1})
        self.assertEqual(len(tick.deaths_in_a_row(self.events())), 2)
        self.assertTrue(self.run_tick().relaunched)
        self.assertEqual(self.asks(), [])

    def test_an_end_the_run_reached_starts_the_count_again(self):
        self.dies(), self.dies()
        self.ran(ended="frontier_empty")
        self.dies()
        self.assertEqual(len(tick.deaths_in_a_row(self.events())), 1)

    def test_the_owners_answer_relaunches_the_run_and_the_count_starts_from_zero(self):
        for _ in range(3):
            self.dies()
        self.run_tick()
        [ask] = self.asks()
        self.answered(ask["id"], "relaunch: the disk was full")
        result = self.run_tick()
        self.assertTrue(result.relaunched)
        self.assertIn("a decision ticket was answered", result.why)
        self.set_status(ask["id"], "done")  # the relaunched conductor closes it
        for _ in range(2):
            self.dies()
            self.assertTrue(self.run_tick().relaunched)
        self.dies()
        self.assertFalse(self.run_tick().relaunched)
        self.assertEqual(len(self.asks()), 2, "three more deaths ask again")

    def test_an_answer_written_in_the_tickets_file_relaunches_it_too(self):
        for _ in range(3):
            self.dies()
        self.run_tick()
        [ask] = self.asks()
        tickets.write_ticket(self.ledger, ask, tickets.with_answer(self.body(ask), "relaunch"))
        self.assertTrue(self.run_tick().relaunched)

    def test_an_ask_a_tick_left_half_opened_is_completed(self):
        for _ in range(3):
            self.dies()
        append = Ledger.append_event

        def dies_first(book, event, *args, **kwargs):
            if event == "ticket_created":
                raise OSError("the tick died here")
            return append(book, event, *args, **kwargs)
        with mock.patch.object(Ledger, "append_event", dies_first):
            result = self.run_tick()
        self.assertEqual((result.relaunched, len(result.problems), self.sent), (False, 1, []))
        self.run_tick(), self.run_tick()
        [ask] = self.asks()
        self.assertEqual([event["ticket"] for event in self.events("decision_opened")], [ask["id"]])
        self.assertEqual([event for event, _, _ in self.sent], ["decision_opened"])
        self.answered(ask["id"])
        self.assertTrue(self.run_tick().relaunched)

    def test_an_ask_left_open_over_a_run_that_progressed_does_not_silence_the_next_deaths(self):
        for _ in range(3):
            self.dies()
        self.run_tick()
        self.dies(progressed=True)  # the owner mended it and ran it by hand, leaving the ticket open
        self.dies(), self.dies()
        self.sent = []
        self.run_tick()
        self.assertEqual((len(self.asks()), [event for event, _, _ in self.sent]), (2, ["decision_opened"]))

    def test_a_project_switched_away_from_is_not_asked_about(self):
        for _ in range(3):
            self.dies()
        self.journal("switched", {"from": str(self.project.resolve()), "to": str(self.temp / "other")})
        self.assertIn("switched away from", self.run_tick().why)
        self.assertEqual(self.asks(), [])

    def test_the_notice_goes_out_under_every_autonomy(self):
        path = self.project / "harness.json"
        for autonomy in ("autonomous", "checkpoints", "interactive"):
            with self.subTest(autonomy=autonomy), mock.patch("wayline.stopping.setup_ended_at", return_value=0):
                path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), autonomy=autonomy)), encoding="utf-8")
                if self.asks():
                    self.answered(self.asks()[-1]["id"])
                for _ in range(3):
                    self.dies()
                before = len(self.events("notified"))
                self.run_tick(), self.run_tick()
                sent = [event for event in self.events("notified")[before:] if event["payload"]["event"] == "decision_opened"]
                self.assertEqual([event["ticket"] for event in sent], [self.asks()[-1]["id"]] * 2, "one claim and one outcome")

    def test_a_crash_sends_no_end_notice(self):
        self.interactive()
        self.dies()
        self.run_tick()
        self.assertEqual([event for event, _, _ in self.sent if event in notify.END_NOTICES], [])


class AccountOfACrashTest(TickCase):
    def test_the_account_says_the_run_crashed_and_not_that_it_runs(self):
        self.ran()
        self.journal("run_ended", {"reason": "crashed", "traceback": TRACE}, at=self.now + HOUR)
        stands = account.account_view(self.project)["stands"]
        self.assertIn("The last run (run 1) crashed", stands)
        self.assertIn("KeyError: 'rung'", stands)
        self.assertNotIn("Running since", stands)
        runs = "\n".join(account.account_view(self.project)["sections"]["Runs"])
        self.assertIn("crashed", runs)
        self.ran()
        self.assertIn("Running since", account.account_view(self.project)["stands"])
        self.assertIn("| crashed |", "\n".join(account.account_view(self.project)["sections"]["Runs"]))


if __name__ == "__main__":
    unittest.main()
