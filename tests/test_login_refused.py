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

import json
import unittest

from tests.test_chat import ChatCase, reply
from tests.test_conductor import drive
from tests.test_pacing import PacingCase
from tests.test_tick import LOGGED_IN, NOW, TickCase, ts
from tests.test_tick import usage_text as tick_usage_text
from tests.test_verdicts import passing
from tests.test_worker import SCHEMA, STREAMS
from wayline import gates, pacing, provenance, replay, tick, worker
from wayline.ledger import Ledger
from wayline.project import control, render_status, status_view
from wayline.worker import Envelope

LOGIN_STREAM = STREAMS / "toy-login-refused.jsonl"
REFUSED_TEXT = "Failed to authenticate. API Error: 401 Invalid bearer token"


def recorded_refusal():
    """The toy's refused session, as the launcher's parser reads the recorded stream: exit 1, stderr empty."""
    return worker.read_envelope(LOGIN_STREAM, SCHEMA, exit_code=1)


class RecognisedTest(unittest.TestCase):
    """The launcher tells a refused login apart from a missing structured output."""

    def test_the_recorded_401_is_a_refused_login_and_not_a_usage_limit(self):
        envelope = recorded_refusal()
        self.assertEqual((envelope.is_error, envelope.api_error_status, envelope.answered), (True, 401, False))
        limit = pacing.hit_limit(envelope, "")
        self.assertIsNotNone(limit)
        self.assertEqual(limit.signal, pacing.LOGIN_SIGNAL)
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
        self.assertIn("refused the login", errors)
        self.assertNotIn("carries no structured_output", errors)

    def test_a_usage_limit_is_still_a_usage_limit(self):
        envelope = Envelope(is_error=True, subtype="success", api_error_status=429, exit_code=1, result_text="You've hit your session limit")
        limit = pacing.hit_limit(envelope)
        self.assertFalse(limit.login)
        self.assertEqual(limit.signal, pacing.API_SIGNAL)

    def test_the_gates_raise_a_refused_login_as_a_session_to_launch_again_and_say_so(self):
        """Verdicts, the decider, and the planner take `gates.raise_if_refused`; the writer `provenance.raise_if_refused`."""
        with self.assertRaises(gates.UsageLimited) as raised:
            gates.raise_if_refused(recorded_refusal(), "sonnet", "the decider on ticket 28")
        self.assertTrue(raised.exception.limit.login)
        self.assertIn("the decider on ticket 28 was refused: the service refused the login", str(raised.exception))
        with self.assertRaises(provenance.UsageLimited) as raised:
            provenance.raise_if_refused(recorded_refusal(), "writer", "opus")
        self.assertTrue(raised.exception.limit.login)
        self.assertIn("the writer was refused: the service refused the login", str(raised.exception))


def usage_text():
    """`/usage` as the CLI prints it for a login the service accepts: the windows' lines."""
    return ("Current session: 12% used · resets 3:45pm (UTC)\n"
            "Current week (all models): 31% used · resets Mon 12:00am (UTC)\n")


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
        notices = [item["payload"] for item in self.events("notified") if item["payload"].get("channel") is None]
        self.assertEqual([notice["event"] for notice in notices], ["login_refused"], "one notice, not one a wave")
        self.assertEqual(self.events("ticket_failed"), [], "a refused login fails nothing")
        self.assertEqual(self.events("ticket_needs_human"), [])
        self.assertEqual(self.events("stall"), [], "a wave whose only outcome was the refusal settled nothing")
        self.assertEqual(self.kinds(1), ["launch"], "nothing more is launched while the login is refused")
        self.assertEqual(self.kinds(2), [])
        view = replay.replay(self.events())
        self.assertEqual((view.tickets[1].steps, view.tickets[1].rung_floor), ([], None))
        self.assertEqual(self.statuses(), {1: "running", 2: "open"})
        said = driven.out.getvalue()
        self.assertIn("refused the login", said)

        self.fake.usage_text = usage_text()  # the owner signed in again: `/usage` reads the windows
        drive(driven)
        self.assertEqual([item["payload"] for item in self.events("unpaused")], [{}])
        self.assertEqual(self.kinds(1), ["launch", "launch"], "refused before its first turn: relaunched, never resumed")
        launches = [item["payload"] for item in self.events("ticket_launched") if item["payload"]["ticket"] == 1]
        self.assertEqual([(launch["attempt"], launch["rung"]) for launch in launches], [(1, launches[0]["rung"])] * 2,
                         "the relaunch is the same attempt, on the same rung")
        self.assertEqual(self.statuses(), {1: "done", 2: "done"})
        kept = self.project / "research" / "sessions" / "1" / "1" / "refused-1" / "stream.jsonl"
        self.assertIn("Invalid bearer token", kept.read_text(encoding="utf-8"), "the refused stream is kept beside its relaunch")

    def test_a_ticket_the_old_reading_walked_up_the_chain_is_rerun_at_its_first_rung(self):
        """Before this ticket a 401 read as a missing structured output: resumed, tiered up, then handed to a person.

        `wayline rerun` clears the steps the chain took (`ticket_rerun`), so the new attempt starts on the ticket's
        own rung, not the one the refused sessions climbed to.
        """
        self.add(1, difficulty=3)
        driven = self.conductor()
        driven.policy = dict(driven.policy, escalation={"resume": 1, "tier_up": 1, "then": ["tier_up", "needs_human"],
                                                        "raise_after_failures": 99}, stall={"waves": 99})
        for _ in range(4):  # launch, its resume, the tier up, its resume: no output from any of them
            self.fake.script(Envelope(session_id="s", is_error=True, subtype="success"), ticket=1)
        drive(driven)
        self.assertEqual(self.statuses(), {1: "needs_human"})
        climbed = [item["payload"]["rung"] for item in self.events("ticket_launched")]
        self.assertEqual(climbed[1], climbed[0] + 1, "the old reading tiered it up")

        control(self.project, "rerun", {"ticket": 1})
        self.script(1)
        drive(driven)
        launches = [item["payload"] for item in self.events("ticket_launched")]
        self.assertEqual((launches[-1]["attempt"], launches[-1]["rung"]), (3, climbed[0]), "rerun at its first rung")
        self.assertEqual(self.statuses(), {1: "done"})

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
        self.assertEqual(self.statuses(), {1: "done"}, "the ticket stays done, its verdict queued")
        self.assertEqual(len([call for call in self.fake.calls if call.request.role == "verifier"]), 1)

        self.fake.usage_text = usage_text()
        self.take(driven, 2)
        verifiers = [call for call in self.fake.calls if call.request.role == "verifier"]
        self.assertEqual([call.kind for call in verifiers], ["launch", "launch"], "launched again, never resumed")
        self.assertEqual(self.statuses(), {1: "accepted"})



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



# `/usage` as the CLI 2.1.339 printed it on 2026-12-08 for a `CLAUDE_CODE_OAUTH_TOKEN` the service refused (a made-up
# token, not the owner's): exit 0, `num_turns: 0`, and no window's line, since the service told it none.
REFUSED_USAGE = ("Estimated cost:        $0.0000\nTotal duration (API):  0s\nTotal duration (wall): 2s\n"
                 "Total code changes:    0 lines added, 0 lines removed\n"
                 "Usage:                 0 input, 0 output, 0 cache read, 0 cache write")


class TickTest(TickCase):
    """The tick asks the service with `/usage`, which takes no turn, and notices a login it refuses."""

    def setUp(self):
        super().setUp()
        self.fake.auth = LOGGED_IN  # `auth status` reads only what is stored, so it reports a refused token as a login
        self.ran()
        self.add_ticket(1)

    def test_the_tick_notices_a_refused_login_asks_the_owner_once_and_does_not_relaunch(self):
        self.fake.usage_text = REFUSED_USAGE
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

    def test_a_login_the_service_accepts_is_not_refused(self):
        self.fake.usage_text = tick_usage_text(10, 20)
        result = self.run_tick()
        self.assertFalse(result.login["refused"])
        self.assertEqual(self.login_tickets(), [])

    def test_usage_that_cannot_run_says_nothing_of_the_login(self):
        self.fake.usage_text = worker.LaunchError("the executable is not on PATH")
        self.assertFalse(self.run_tick().login["refused"])

    def test_a_run_paused_on_the_login_without_a_reading_is_not_relaunched(self):
        self.journal("paused", {"reason": "login"})
        result = self.run_tick()
        self.assertFalse(result.relaunched)
        self.assertIn("the service refused the login", result.why)

    def test_a_login_that_works_again_unpauses_the_run_and_relaunches_it(self):
        self.journal("paused", {"reason": "login"})
        self.fake.usage_text = tick_usage_text(10, 20)
        result = self.run_tick()
        self.assertEqual([event["payload"] for event in self.events("unpaused")], [{}])
        self.assertTrue(result.relaunched)

    def test_a_live_conductor_paused_on_the_login_is_told_of_and_not_unpaused_by_the_tick(self):
        """The conductor reads its own login: a unit started on the old token keeps it until it is restarted."""
        self.journal("paused", {"reason": "login"})
        self.fake.usage_text = tick_usage_text(10, 20)
        self.heartbeat = {"pid": 4242, "started_at": ts(NOW - 3600), "last_wave_at": ts(NOW - 30), "harness_tag": "v0.0.0"}
        self.holding = True
        result = self.run_tick()
        self.assertEqual((result.ended, self.events("unpaused")), (tick.CONDUCTOR_ALIVE, []))
        self.assertIn("wayline stop", result.why)


if __name__ == "__main__":
    unittest.main()
