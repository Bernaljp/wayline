"""A rejected login holds the run (ticket 128; Implementation Decisions 3, 5, 7, 15, and 16).

On the toy's live run the service rejected the units' token: every session came back at once with
`is_error`, `terminal_reason: api_error`, `api_error_status: 401`, and "Failed to authenticate. API
Error: 401 Invalid bearer token", and the launcher read that as a missing structured output, which
walked three tickets up the escalation chain to `needs_human` within a minute. The recorded stream
of that run (`tests/streams/toy-login-refused.jsonl`) is read by the launcher's own parser and
replayed through the fake launcher. What is asserted is what the owner and the next process see:
the journal, the notifications, the ticket statuses and escalation state, the launcher's calls, the
chat's reply, and the tick's word.
"""

import dataclasses
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_absorb_l1 import L1TestCase
from tests.test_chat import ChatCase, reply
from tests.test_conductor import drive
from tests.test_figures import _clock, _keep, fetcher
from tests.test_pacing import PacingCase
from tests.test_proposals import ProposalsCase, base_ticket, moderate
from tests.test_tick import LOGGED_IN, NOW, TickCase, ts
from tests.test_tick import usage_text as tick_usage_text
from tests.test_verdicts import passing
from tests.test_worker import SCHEMA, STREAMS
from wayline import conductor, dossier, figures, gates, notify, pacing, proposals, provenance, replay, tick, tickets, worker
from wayline.ledger import Ledger
from wayline.project import control, render_status, status_view
from wayline.worker import Envelope

LOGIN_STREAM = STREAMS / "toy-login-refused.jsonl"
# The lines of the CLI's debug log that a `/usage` on a refused `CLAUDE_CODE_OAUTH_TOKEN` (a made-up one) wrote.
REFUSED_DEBUG = (STREAMS / "usage-login-refused-debug.txt").read_text(encoding="utf-8")
REFUSED_TEXT = "Failed to authenticate. API Error: 401 Invalid bearer token"
# `/usage`'s result text on that refused token: exit 0, `num_turns: 0`, `is_error: false`, and no window's line.
REFUSED_USAGE = ("Estimated cost:        $0.0000\nTotal duration (API):  0s\nTotal duration (wall): 2s\n"
                 "Total code changes:    0 lines added, 0 lines removed\n"
                 "Usage:                 0 input, 0 output, 0 cache read, 0 cache write")


def recorded_refusal():
    """The toy's refused session, as the launcher's parser reads the recorded stream: exit 1, stderr empty."""
    return worker.read_envelope(LOGIN_STREAM, SCHEMA, exit_code=1)


def usage_text():
    """`/usage` as the CLI prints it for a login the service accepts: the windows' lines."""
    return tick_usage_text(12, 31)


class RecognisedTest(unittest.TestCase):
    """The launcher tells a refused login apart from a missing structured output."""

    def test_the_recorded_401_is_a_refused_login_and_not_a_usage_limit(self):
        envelope = recorded_refusal()
        self.assertEqual((envelope.is_error, envelope.api_error_status, envelope.answered), (True, 401, False))
        limit = pacing.hit_limit(envelope, "")
        self.assertEqual(limit.signal, pacing.LOGIN)
        self.assertTrue(limit.login)
        self.assertIsNone(limit.model, "a refused login holds every model, not Fable alone")

    def test_a_403_is_a_refused_login(self):
        envelope = Envelope(is_error=True, subtype="success", api_error_status=403, exit_code=1, result_text="API Error: 403")
        self.assertTrue(pacing.hit_limit(envelope).login)

    def test_the_text_alone_from_a_session_that_never_answered_is_a_refused_login(self):
        envelope = Envelope(is_error=True, exit_code=1, errors=[REFUSED_TEXT])
        self.assertTrue(pacing.hit_limit(envelope).login)

    def test_a_session_that_answered_and_only_wrote_the_words_is_not_refused(self):
        envelope = Envelope(is_error=True, exit_code=1, answered=True,
                            result_text="The push failed: Failed to authenticate with the remote.")
        self.assertIsNone(pacing.hit_limit(envelope))

    def test_the_launcher_says_the_login_was_refused_rather_than_that_no_structured_output_came_back(self):
        errors = " ".join(recorded_refusal().errors)
        self.assertIn("the service refused the login (api_error_status 401): " + REFUSED_TEXT, errors)
        self.assertNotIn("carries no structured_output", errors)

    def test_a_usage_limit_is_still_a_usage_limit(self):
        envelope = Envelope(is_error=True, subtype="success", api_error_status=429, exit_code=1, result_text="You've hit your session limit")
        limit = pacing.hit_limit(envelope)
        self.assertFalse(limit.login)
        self.assertEqual(limit.signal, pacing.API_SIGNAL)

    def test_one_wording_for_every_refusal(self):
        self.assertEqual(pacing.refusal(pacing.Limit(pacing.LOGIN)), "the login was refused, until a login works again")
        self.assertEqual(pacing.refusal(pacing.Limit(pacing.API_SIGNAL, 1789153800, "five_hour")),
                         "the usage limit refused it on the five_hour window, until 2026-09-11T19:10:00Z")
        self.assertEqual(pacing.refusal(pacing.Limit(pacing.EVENT_SIGNAL, None, "seven_day", None, pacing.FABLE)),
                         "Fable's weekly window refused it, until an unknown time")

    def test_the_gates_raise_a_refused_login_as_a_session_to_launch_again_and_say_so(self):
        """Verdicts, the decider, and the planner take `gates.raise_if_refused`; the writer `provenance.raise_if_refused`."""
        with self.assertRaises(gates.UsageLimited) as raised:
            gates.raise_if_refused(recorded_refusal(), "sonnet", "the decider on ticket 28")
        self.assertTrue(raised.exception.limit.login)
        self.assertEqual(str(raised.exception), "the decider on ticket 28: the login was refused, until a login works again")
        with self.assertRaises(provenance.UsageLimited) as raised:
            provenance.raise_if_refused(recorded_refusal(), "writer", "opus")
        self.assertEqual(str(raised.exception), "the writer: the login was refused, until a login works again")


class UsageEvidenceTest(unittest.TestCase):
    """The tick's check costs no turn and calls a login refused only on evidence of a refusal."""

    def test_the_debug_log_of_a_refused_usage_is_evidence(self):
        self.assertTrue(worker.login_refused({"is_error": False, "result": REFUSED_USAGE}, REFUSED_DEBUG))

    def test_a_json_result_with_the_401_is_evidence(self):
        self.assertTrue(worker.login_refused({"is_error": True, "api_error_status": 401, "result": REFUSED_TEXT}))

    def test_a_reworded_window_line_empty_text_or_a_network_failure_is_no_evidence(self):
        for result, log in (({"is_error": False, "result": "Weekly usage: 31% (all models)"}, ""),
                            ({"is_error": False, "result": ""}, ""),
                            ({"is_error": True, "result": "API Error: Connection error."},
                             "[ERROR] [Bootstrap] fetch failed: Error: connect ECONNREFUSED\n"
                             "[DEBUG] Policy limits: fetch failed from api.anthropic.com — Request failed with status code 503"),
                            ({}, "")):
            with self.subTest(result=result):
                self.assertFalse(worker.login_refused(result, log))

    def test_the_real_backend_reads_the_debug_log_of_the_call_and_leaves_no_file(self):
        """A stand-in executable answers as the CLI did for a refused token: its debug log carries the 401s."""
        folder = Path(tempfile.mkdtemp(prefix="wayline-t128-"))
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(folder)], check=False))
        stand_in = folder / "claude"
        stand_in.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            "debug = args[args.index('--debug-file') + 1]\n"
            "open(os.environ['STAND_IN_SEEN'], 'w').write(debug)\n"
            "open(debug, 'w').write(os.environ.get('STAND_IN_DEBUG', ''))\n"
            "print(json.dumps({'type': 'result', 'is_error': False, 'num_turns': 0, 'result': os.environ['STAND_IN_TEXT']}))\n",
            encoding="utf-8")
        stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
        seen = folder / "seen"
        environment = {"WAYLINE_CLAUDE": str(stand_in), "STAND_IN_SEEN": str(seen), "STAND_IN_TEXT": REFUSED_USAGE,
                       "STAND_IN_DEBUG": REFUSED_DEBUG}
        with mock.patch.dict(os.environ, environment):
            refused = worker.ClaudeCli().usage_reading()
        self.assertEqual(refused, worker.UsageReading(REFUSED_USAGE, True))
        self.assertFalse(Path(seen.read_text(encoding="utf-8")).exists(), "the debug log is removed once read")
        with mock.patch.dict(os.environ, dict(environment, STAND_IN_TEXT=usage_text(), STAND_IN_DEBUG="[DEBUG] fine\n")):
            self.assertEqual(worker.ClaudeCli().usage_reading(), worker.UsageReading(usage_text(), False))


class ConductorTest(PacingCase):
    """A ticket's session refused for its login pauses the run, notifies once, fails nothing, and is relaunched."""

    def take(self, driven, count):
        results = []
        for _ in range(count):
            results.append(driven.wave())
            driven.settle()
        return results

    def kinds(self, identifier):
        return [call.kind for call in self.fake.calls if call.request.env.get("WAYLINE_TICKET") == str(identifier)]

    def claims(self):
        """The notices claimed in the journal: the first `notified` of each, written before any channel runs."""
        return [(item["payload"]["event"], item["ticket"]) for item in self.events("notified") if item["payload"].get("channel") is None]

    def login_tickets(self):
        return [item for item in tickets.read_tickets(self.project) if str(item.get("origin") or "").startswith(tick.LOGIN_ORIGIN)]

    def test_a_recorded_401_pauses_the_run_with_one_notice_and_leaves_the_escalation_state_as_it_was(self):
        self.add(1, difficulty=3)
        self.add(2, difficulty=3)
        driven = self.conductor()
        self.script(1, envelope=recorded_refusal())
        self.script(1)
        self.script(2)
        self.take(driven, 4)
        driven.settle()

        self.assertEqual([item["payload"] for item in self.events("paused")], [{"reason": "login"}])
        [asked] = self.login_tickets()
        self.assertEqual((asked["title"], asked["human_only"], asked["proposed_by"]),
                         ("Sign in again: the service refused the login", True, "conductor"))
        self.assertEqual(self.claims(), [("decision_opened", asked["id"])], "one notice, not one a wave")
        self.assertEqual(self.events("ticket_failed"), [], "a refused login fails nothing")
        self.assertEqual(self.events("ticket_needs_human"), [])
        self.assertEqual(self.events("stall"), [], "a wave whose only outcome was the refusal settled nothing")
        self.assertEqual(self.kinds(1), ["launch"], "nothing more is launched while the login is refused")
        self.assertEqual(self.kinds(2), [])
        view = replay.replay(self.events())
        self.assertEqual((view.tickets[1].steps, view.tickets[1].rung_floor), ([], None))
        self.assertEqual({key: value for key, value in self.statuses().items() if key in (1, 2)}, {1: "running", 2: "open"})
        self.assertIn("the login was refused", driven.out.getvalue())

        self.fake.usage_text = usage_text()  # the owner signed in again: `/usage` reads the windows
        drive(driven)
        self.assertEqual([item["payload"] for item in self.events("unpaused")], [{}])
        self.assertEqual(self.kinds(1), ["launch", "launch"], "refused before its first turn: relaunched, never resumed")
        launches = [item["payload"] for item in self.events("ticket_launched") if item["payload"]["ticket"] == 1]
        self.assertEqual([(launch["attempt"], launch["rung"]) for launch in launches], [(1, launches[0]["rung"])] * 2,
                         "the relaunch is the same attempt, on the same rung")
        self.assertEqual({key: value for key, value in self.statuses().items() if key in (1, 2)}, {1: "done", 2: "done"})
        kept = self.project / "research" / "sessions" / "1" / "1" / "refused-1" / "stream.jsonl"
        self.assertIn("Invalid bearer token", kept.read_text(encoding="utf-8"), "the refused stream is kept beside its relaunch")

    def test_a_session_refused_after_it_answered_is_resumed_and_told_the_login_was_refused(self):
        """It keeps its work and spends no escalation step; its resume names the login, not a usage window."""
        self.add(1, difficulty=3)
        driven = self.conductor()
        self.script(1, envelope=dataclasses.replace(recorded_refusal(), answered=True, session_id="s-answered"))
        self.script(1)
        self.take(driven, 3)
        self.assertEqual(self.kinds(1), ["launch"], "the resume waits for the login")
        self.fake.usage_text = usage_text()
        drive(driven)
        self.assertEqual(self.kinds(1), ["launch", "resume"])
        resume = [call for call in self.fake.calls if call.kind == "resume"][0]
        self.assertEqual(resume.session_id, "s-answered")
        self.assertEqual(resume.message, conductor.RESUME_LOGIN)
        self.assertIn("the service refused the login", resume.message)
        self.assertNotIn("usage limit", resume.message)
        self.assertEqual(self.events("ticket_failed"), [])
        self.assertEqual(self.statuses()[1], "done")

    def test_one_refusal_sends_one_notice_whichever_of_the_conductor_and_the_tick_sees_it_first(self):
        for first in ("conductor", "tick"):
            with self.subTest(first=first):
                self.setUp()
                self.add(1, difficulty=3)
                driven = self.conductor()
                self.fake.auth = LOGGED_IN
                self.fake.usage_refused = True  # the same env file: the tick's `/usage` shows the refusal too
                if first == "tick":
                    self.run_tick()
                self.script(1, envelope=recorded_refusal())
                self.take(driven, 2)
                if first == "conductor":
                    self.run_tick()
                    self.run_tick()
                [asked] = self.login_tickets()
                self.assertEqual(self.claims(), [("decision_opened", asked["id"])])
                self.assertEqual([item["payload"] for item in self.events("paused")], [{"reason": "login"}])
                driven.settle()

    def run_tick(self):
        told = []
        machine = tick.Machine(clock=lambda: self.now[0], conductor=lambda path: None, credentials=self.temp / "none.json",
                               environ={}, notify=lambda event, text, path, ticket: notify.notify(event, text, project=path, ticket=ticket),
                               relaunch=lambda path: told.append(path), render=lambda path: None, poll_jobs=lambda path: [])
        return tick.tick(project=self.project, machine=machine, out=io.StringIO())

    def test_a_ticket_failed_by_the_old_reading_is_rerun_fresh_at_its_first_rung_though_its_kind_was_raised(self):
        """Before this ticket two 401s read as missing outputs: each spent its resume, was tiered up, and raised the kind.

        `wayline rerun` clears the chain's steps but not the run's raise of the kind, so the ticket would relaunch a
        level up; `wayline rerun --fresh` drops that too, and the new attempt starts on the ticket's own first rung.
        """
        self.add(1, difficulty=1)
        self.add(2, difficulty=1)
        self.add(3, difficulty=5)
        driven = self.conductor(workers=2)
        driven.policy = dict(driven.policy, escalation={"resume": 1, "tier_up": 1, "then": ["tier_up", "needs_human"],
                                                        "raise_after_failures": 2}, stall={"waves": 99})
        self.script(3, delay=600)  # a ticket still running keeps the run, and its raise, alive across the reruns
        refused_then = Envelope(session_id="s", is_error=True, subtype="success", exit_code=1)  # what the old reading saw
        for identifier in (1, 2):
            for _ in range(4):  # the launch, its resume, the tier up, its resume
                self.fake.script(dataclasses.replace(refused_then), ticket=identifier)
        until_quiet(driven, 1, 2)
        self.assertEqual({key: value for key, value in self.statuses().items() if key in (1, 2)},
                         {1: "needs_human", 2: "needs_human"})
        self.assertEqual([item["payload"] for item in self.events("difficulty_raised")], [{"kind": "code", "from": 1, "to": 2}])
        first = [item["payload"]["rung"] for item in self.events("ticket_launched") if item["payload"]["ticket"] == 1][0]

        control(self.project, "rerun", {"ticket": 2})
        self.script(2)
        until_quiet(driven, 2)
        rerun = [item["payload"] for item in self.events("ticket_launched") if item["payload"]["ticket"] == 2][-1]
        self.assertEqual((rerun["difficulty"], rerun["rung"] > first), (2, True), "a plain rerun keeps the kind's raise")

        self.fake.script(dataclasses.replace(refused_then), ticket=1)  # the rerun's own attempt is not what is asserted
        self.assertEqual(steer(self.project, 1), 0)
        self.script(1)
        until_quiet(driven, 1)
        self.assertEqual(self.events("run_ended"), [], "the raise was the run's all along")
        self.assertEqual(self.payload_of("ticket_rerun", 1), {"ticket": 1, "by": "cli", "fresh": True})
        fresh = [item["payload"] for item in self.events("ticket_launched") if item["payload"]["ticket"] == 1][-1]
        self.assertEqual((fresh["attempt"], fresh["difficulty"], fresh["rung"]), (3, 1, first), "rerun fresh at its first rung")

    def payload_of(self, name, identifier):
        return [item["payload"] for item in self.events(name) if item["ticket"] == identifier][-1]

    def test_status_says_the_run_is_paused_on_the_refused_login(self):
        self.ledger.append_event("paused", {"reason": "login"})
        window = status_view(self.project)["window"]
        self.assertEqual((window["paused"], window["reason"]), (True, "login"))
        line = [line for line in render_status(status_view(self.project)).splitlines() if line.startswith("window")][0]
        self.assertIn("paused: the service refused the login", line)
        self.assertNotIn("until", line, "nothing resets a refused login")

    def test_a_verdict_refused_for_the_login_pauses_the_run_and_stays_queued(self):
        self.add(1, difficulty=3)  # difficulty 3 queues a Type-B verdict on the done ticket
        driven = self.conductor()
        self.script(1)
        self.fake.script(recorded_refusal(), role="verifier")
        self.fake.script(passing(), role="verifier")
        self.take(driven, 3)
        self.assertEqual([item["payload"] for item in self.events("paused")], [{"reason": "login"}])
        self.assertEqual((self.events("verdict"), self.events("ticket_failed")), ([], []))
        self.assertEqual(self.statuses()[1], "done", "the ticket stays done, its verdict queued")
        self.assertEqual(len([call for call in self.fake.calls if call.request.role == "verifier"]), 1)

        self.fake.usage_text = usage_text()
        self.take(driven, 2)
        verifiers = [call for call in self.fake.calls if call.request.role == "verifier"]
        self.assertEqual([call.kind for call in verifiers], ["launch", "launch"], "launched again, never resumed")
        self.assertEqual(self.statuses()[1], "accepted")


def until_quiet(driven, *identifiers):
    """Waves until none of `identifiers` is in flight, settling the sessions in between (another ticket stays running)."""
    for _ in range(60):
        driven.wave()
        if not any(identifier in driven.flight for identifier in identifiers):
            return
        driven.settle(0.3)
    raise AssertionError("tickets %s never came to rest" % (identifiers,))


def steer(project, identifier):
    """`wayline rerun <id> --fresh`, as the owner types it."""
    from wayline import cli
    with mock.patch("sys.stdout", io.StringIO()):
        return cli.main(["rerun", str(identifier), "--fresh", "--project", str(project)])


class OtherLaunchPathsTest(ProposalsCase):
    """The dedup judge, the shape classifier, and the L1 skim take a refused login as a refusal, not a failure."""

    def test_a_refused_dedup_judge_raises_the_refusal_the_conductor_pauses_on(self):
        self.write(base_ticket(1, "Sweep the interaction strength across seeds", status="done"))
        with worker.use_fake() as fake:
            fake.script(recorded_refusal(), role=proposals.DEDUP_ROLE)
            with self.assertRaises(gates.UsageLimited) as raised:
                self.admit([moderate(title="Sweep interaction magnitude across different seeds")])
        self.assertTrue(raised.exception.limit.login)

    def test_a_refused_shape_classifier_stops_the_build_at_its_first_refusal(self):
        with worker.use_fake() as fake:
            for _ in range(6):
                fake.script(recorded_refusal(), role=figures.SHAPE_ROLE)
            with self.assertRaises(figures.FigureIndexRefused) as raised:
                figures.build_index(fetcher(), clock=_clock, url_filter=_keep, shapes=figures.ShapeClassifier(self.project))
            self.assertEqual(len(fake.calls), 1, "no other entry is asked to be refused too")
        self.assertIn("the shape classifier: the login was refused", str(raised.exception))


class SkimTest(L1TestCase):
    def test_a_refused_l1_skim_stops_and_says_the_login_was_refused(self):
        self.seed("arXiv:1706.03762", "vaswani-2017-attention")
        with worker.use_fake() as fake:
            fake.script(recorded_refusal(), role="reader")
            report = dossier.absorb_level_1(self.project, ["vaswani-2017-attention"])
        self.assertEqual(report["stopped"], "the login was refused, until a login works again")
        self.assertIn("the L1 session: the login was refused", report["problems"][0]["problem"])
        self.assertEqual(dossier.read_dossier(self.ledger, "vaswani-2017-attention")["level"], dossier.LEVEL_0)


class ChatTest(ChatCase):
    """The chat answers a refused login with the login, not with a structured-output error."""

    def test_the_chat_answers_a_401_with_the_login_was_refused(self):
        self.script(recorded_refusal())
        record = self.say("How does it stand?")
        self.assertEqual(record["status"], "refused")
        self.assertIn("the login was refused", record["reply"])
        self.assertIn("auth login", record["reply"], "it says how to sign in again")
        self.assertNotIn("structured_output", json.dumps(record))

    def test_a_run_paused_on_the_login_does_not_say_a_usage_window_was_hit(self):
        """The dashboard may run on another login than the conductor, so the chat tries, and a refusal costs no turn."""
        Ledger(self.project).append_event("paused", {"reason": "login"})
        self.script(reply("Here."))
        self.assertEqual(self.say("How does it stand?")["status"], "answered")


class TickTest(TickCase):
    """The tick asks the service with `/usage`, which takes no turn, and notices a login it refuses."""

    def setUp(self):
        super().setUp()
        self.fake.auth = LOGGED_IN  # `auth status` reads only what is stored, so it reports a refused token as a login
        self.ran()
        self.add_ticket(1)

    def test_the_tick_notices_a_refused_login_asks_the_owner_once_and_does_not_relaunch(self):
        self.fake.usage_text, self.fake.usage_refused = REFUSED_USAGE, True
        result = self.run_tick()
        self.assertTrue(result.login["refused"])
        self.assertEqual(result.ended, tick.LAPSED)
        self.assertFalse(result.relaunched)
        self.assertIn("the service refused the login", self.out.getvalue())
        [opened] = self.login_tickets()
        self.assertEqual((opened["title"], opened["human_only"]), ("Sign in again: the service refused the login", True))
        self.assertEqual([(event, ticket) for event, ticket, _ in self.sent], [("decision_opened", opened["id"])])

        self.now += 900
        self.run_tick()
        self.assertEqual((len(self.login_tickets()), len(self.sent)), (1, 1), "asked once, not at every tick")

    def test_text_the_tick_cannot_read_is_no_reading_and_the_tick_goes_on(self):
        for text in ("Weekly usage: 31% (all models)", "", worker.LaunchError("connect ECONNREFUSED")):
            with self.subTest(text=text):
                self.fake.usage_text, self.fake.usage_refused = text, False
                result = self.run_tick()
                self.assertFalse(result.login["refused"])
                self.assertEqual(self.login_tickets(), [])
                self.assertTrue(result.relaunched, "as on master: no reading, and the window is open")

    def test_a_run_paused_on_the_login_without_a_reading_is_not_relaunched(self):
        self.journal("paused", {"reason": "login"})
        result = self.run_tick()
        self.assertFalse(result.relaunched)
        self.assertIn("the login was refused", result.why)

    def test_a_login_that_works_again_unpauses_the_run_and_relaunches_it(self):
        self.journal("paused", {"reason": "login"})
        self.fake.usage_text = tick_usage_text(10, 20)
        result = self.run_tick()
        self.assertEqual([event["payload"] for event in self.events("unpaused")], [{}])
        self.assertTrue(result.relaunched)

    def test_a_live_conductor_paused_on_the_login_is_told_of_and_not_unpaused_by_the_tick(self):
        """The conductor's unit loaded the env file when it started: a token written since never reaches it."""
        self.journal("paused", {"reason": "login"})
        self.fake.usage_text = tick_usage_text(10, 20)
        self.heartbeat = {"pid": 4242, "started_at": ts(NOW - 3600), "last_wave_at": ts(NOW - 30), "harness_tag": "v0.0.0"}
        self.holding = True
        result = self.run_tick()
        self.assertEqual((result.ended, self.events("unpaused")), (tick.CONDUCTOR_ALIVE, []))
        self.assertIn("wayline stop", result.why)


if __name__ == "__main__":
    unittest.main()
