"""The dashboard's chat over HTTP (Implementation Decision 17; ticket 114), against a fixture ledger and the fake launcher.

The seam is the server: posting a message (`POST .../chat`, the token in its header), polling the conversation
(`GET .../chat`, which the panel reads every few seconds and which carries what a running session has said so far),
the queue, and a card's Confirm and Not now (`POST .../chat/<n>/card`), which runs the card's action through the
dashboard's `ACTIONS` whitelist. Nothing sleeps: a test waits on the server's own answer with a deadline.
"""

import http.client
import json
import time
from unittest import mock

from tests.projects import ProjectTestCase
from tests.test_dashboard_views import Answer, Serving
from wayline import chat, software, worker
from wayline.dashboard import ACTIONS, TOKEN_HEADER
from wayline.ledger import Ledger
from wayline.tickets import read_tickets
from wayline.tools import ToolsError
from wayline.worker import Envelope

TOKEN = "a-token-the-chat-acts-with"
DEADLINE_S = 10
# How often a test reads the server again while it waits: often enough to be quick, seldom enough to leave the CPU to
# the rest of a parallel suite (the browser tests share the runner).
POLL_S = 0.05


def reply(text="Here is where it stands.", card=None, session="s-1"):
    return Envelope(session_id=session, structured_output={"reply": text, "card": card}, answered=True)


class ChatServedCase(Serving, ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.project = self.ledger_fixture()
        self.fake = self.enterContext(worker.use_fake())
        self.serve(token=TOKEN)
        self.addCleanup(self.drain)

    def drain(self):
        """Let a chat thread this test started end before the fake is reset under it."""
        self.fake.release()
        deadline = time.monotonic() + DEADLINE_S
        while chat.busy(self.project) and time.monotonic() < deadline:
            time.sleep(POLL_S)

    def post(self, path, body, token=TOKEN):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers[TOKEN_HEADER] = token
        try:
            connection.request("POST", "/api/projects/%s%s" % (self.project_id, path), body=json.dumps(body).encode("utf-8"), headers=headers)
            return Answer(connection.getresponse())
        finally:
            connection.close()

    def send(self, text, **fields):
        answer = self.post("/chat", dict(fields, text=text))
        self.assertEqual(answer.status, 202, answer.body)
        return answer.json["message"]

    def thread(self):
        answer = self.api("/chat")
        self.assertEqual(answer.status, 200, answer.body)
        return answer.json

    def until(self, check, what):
        deadline = time.monotonic() + DEADLINE_S
        while time.monotonic() < deadline:
            view = self.thread()
            if check(view):
                return view
            time.sleep(POLL_S)
        self.fail("the chat never showed %s: %s" % (what, self.thread()))

    def held(self):
        """Wait until the fake holds a session open, so a release ends it rather than arriving before it."""
        deadline = time.monotonic() + DEADLINE_S
        while self.fake.live() < 1:
            if time.monotonic() > deadline:
                self.fail("no session was held")
            time.sleep(POLL_S)

    def answered(self, number):
        view = self.until(lambda view: any(message["id"] == number and message["status"] not in ("queued", "running")
                                           for message in view["messages"]), "message %d answered" % number)
        return next(message for message in view["messages"] if message["id"] == number)


class PostAndPollTest(ChatServedCase):
    def test_a_message_posted_is_answered_and_its_reply_is_read_by_polling(self):
        self.fake.script(reply("Two decisions wait on you."), role=chat.ROLE)
        sent = self.send("How does it stand?")
        self.assertEqual((sent["text"], sent["status"]), ("How does it stand?", "queued"))
        message = self.answered(sent["id"])
        self.assertEqual((message["status"], message["reply"]), ("answered", "Two decisions wait on you."))
        self.assertEqual(self.thread()["rung"], "opus high")

    def test_the_reply_streams_while_the_session_runs(self):
        self.fake.script(reply("Done."), role=chat.ROLE, delay=DEADLINE_S)
        sent = self.send("How does it stand?")
        view = self.until(lambda view: view["messages"][0]["status"] == "running" and view["messages"][0].get("partial"),
                          "a running message with what it said so far")
        self.assertEqual(view["messages"][0]["partial"], ["Working on it."])
        self.assertTrue(view["busy"])
        self.held()
        self.fake.release()
        self.assertEqual(self.answered(sent["id"])["reply"], "Done.")
        self.assertFalse(self.thread()["busy"])

    def test_a_second_message_queues_behind_the_first_and_is_answered_after_it(self):
        self.fake.script(reply("To the first."), role=chat.ROLE, delay=DEADLINE_S)
        self.fake.script(reply("To the second."), role=chat.ROLE)
        first = self.send("First.")
        self.until(lambda view: view["messages"][0]["status"] == "running", "the first running")
        second = self.send("Second.")
        self.assertEqual([message["status"] for message in self.thread()["messages"]], ["running", "queued"])
        self.held()
        self.fake.release()
        self.assertEqual(self.answered(second["id"])["reply"], "To the second.")
        self.assertEqual(self.answered(first["id"])["reply"], "To the first.")
        self.assertEqual(self.fake.peak, 1)

    def test_the_hidden_view_travels_into_the_session_and_not_into_the_text_shown(self):
        self.fake.script(reply("Dropped it."), role=chat.ROLE)
        sent = self.send("drop this one", view="research", item="R1.2")
        message = self.answered(sent["id"])
        self.assertEqual(message["text"], "drop this one")
        [call] = self.fake.calls
        self.assertIn("the Research view, with R1.2 open", call.request.prompt)

    def test_a_queue_left_by_a_dashboard_that_stopped_is_taken_up_by_the_next_poll(self):
        self.fake.script(reply("Answered after the restart."), role=chat.ROLE)
        left = chat.post(self.project, "Sent before the restart.")
        orphan = chat.post(self.project, "Running when it stopped.")
        record = chat.read_message(self.project, orphan["id"])
        record.update(status="running", pid=999999)
        (self.project / "research" / "chat" / ("%d.json" % orphan["id"])).write_text(json.dumps(record), encoding="utf-8")
        self.fake.alive[999999] = False
        self.assertEqual(self.answered(orphan["id"])["status"], "failed", "a session that ended with no reply is said to have")
        self.assertEqual(self.answered(left["id"])["reply"], "Answered after the restart.")

    def test_an_unchanged_conversation_answers_304(self):
        first = self.api("/chat")
        self.assertEqual(self.api("/chat", {"If-None-Match": first.etag}).status, 304)
        harness = json.loads((self.project / "harness.json").read_text(encoding="utf-8"))
        (self.project / "harness.json").write_text(json.dumps(dict(harness, chat={"model": "sonnet", "effort": "medium"})), encoding="utf-8")
        moved = self.api("/chat", {"If-None-Match": first.etag})
        self.assertEqual((moved.status, moved.json["rung"]), (200, "sonnet medium"), "a changed rung is shown")

    def test_posting_needs_the_token_and_records_nothing_without_it(self):
        answer = self.post("/chat", {"text": "How does it stand?"}, token=None)
        self.assertEqual(answer.status, 403)
        self.assertEqual(self.thread()["messages"], [])

    def test_a_body_the_chat_cannot_take_is_refused_saying_why(self):
        for body in ({}, {"text": "hi", "view": "settings"}, {"text": "hi", "colour": "red"}):
            with self.subTest(body=body):
                answer = self.post("/chat", body)
                self.assertEqual(answer.status, 400, answer.body)
                self.assertFalse(answer.json["ok"])


class CardTest(ChatServedCase):
    CARD = {"action": "stop_when", "args": {"stop_when": "frontier"}, "what": "End the run when no work is left.",
            "cost": "The run may go on longer than the objectives need."}

    def card(self):
        self.fake.script(reply("That is yours to confirm.", card=self.CARD), role=chat.ROLE)
        sent = self.send("stop when the frontier is empty")
        message = self.answered(sent["id"])
        self.assertEqual(message["card"]["state"], "open")
        return message["id"]

    def harness(self):
        return json.loads((self.project / "harness.json").read_text(encoding="utf-8"))

    def test_the_cards_actions_are_dashboard_actions(self):
        for action in chat.CARD_ACTIONS:
            self.assertIn(action, ACTIONS)

    def test_confirm_without_the_token_is_refused_and_runs_nothing(self):
        number = self.card()
        answer = self.post("/chat/%d/card" % number, {"choice": "confirm"}, token=None)
        self.assertEqual(answer.status, 403)
        self.assertNotIn("stop_when", self.harness())
        self.assertEqual(self.thread()["messages"][0]["card"]["state"], "open")

    def test_confirm_with_the_token_runs_the_cards_action_from_the_dashboard(self):
        number = self.card()
        answer = self.post("/chat/%d/card" % number, {"choice": "confirm"})
        self.assertEqual(answer.status, 200, answer.body)
        self.assertEqual(self.harness()["stop_when"], "frontier")
        self.assertEqual(answer.json["message"]["card"]["state"], "confirmed")
        self.assertEqual(answer.json["outcome"]["report"]["to"], "frontier")
        again = self.post("/chat/%d/card" % number, {"choice": "confirm"})
        self.assertEqual(again.status, 400, "a card is confirmed once")

    def test_not_now_sets_the_card_aside_and_runs_nothing(self):
        number = self.card()
        answer = self.post("/chat/%d/card" % number, {"choice": "not now"})
        self.assertEqual(answer.status, 200, answer.body)
        self.assertEqual(answer.json["message"]["card"]["state"], "not now")
        self.assertNotIn("stop_when", self.harness())

    def test_a_consolidation_that_refuses_at_once_says_so_and_leaves_the_card_open(self):
        self.fake.script(reply("Yours to confirm.", card={"action": "consolidate", "args": {"section": "discussion"},
                                                          "what": "Rewrite Discussion's passages into fewer.", "cost": "One writer session."}),
                         role=chat.ROLE)
        sent = self.send("compile the discussion")
        self.answered(sent["id"])
        answer = self.post("/chat/%d/card" % sent["id"], {"choice": "confirm"})
        self.assertEqual(answer.status, 400, answer.body)
        self.assertIn("nothing to consolidate", answer.json["error"])
        card = self.thread()["messages"][0]["card"]
        self.assertEqual(card["state"], "open")
        self.assertIn("nothing to consolidate", card["error"])

    def test_a_message_with_no_card_has_nothing_to_confirm(self):
        self.fake.script(reply("Recorded O3."), role=chat.ROLE)
        sent = self.send("add an objective")
        self.answered(sent["id"])
        self.assertEqual(self.post("/chat/%d/card" % sent["id"], {"choice": "confirm"}).status, 400)


class FourVerbsCardTest(ChatServedCase):
    """The four verbs that do more than record (ticket 151): each comes back as a card, runs on Confirm through `ACTIONS` as
    its verb would, does nothing on Not now, and says on the card what its verb refused."""

    CHANGE = {"id": "001-smaller-tickets", "title": "Tell the planner to cut smaller tickets", "feedback": None,
              "observed": {"text": "The tickets were too big.", "journal_events": []}, "desired": "Tickets one session can finish.",
              "mechanism": "prompt", "scope_kind": "global", "risk": "medium", "target": "prompts/roles/planner.md", "keys": [],
              "fixture": "role/planner-small-tickets", "status": "proposed", "ticket": None, "decision": None, "branch": None,
              "worktree": None, "difficulty": 2, "acceptance": ["grep -qi smaller prompts/roles/planner.md"]}

    def setUp(self):
        super().setUp()
        self.ledger = Ledger(self.project)
        self.ledger.write_json("changes/001-smaller-tickets.json", self.CHANGE, schema="change")

    def draft(self, **changed):
        return dict({"title": "Add the CSV export", "kind": "code", "difficulty": 2, "blocked_by": [], "touches": ["src/export.py"],
                     "acceptance": {"machine": ["test -f src/export.py"]}, "objectives": [], "context_pack": ["research/OBJECTIVES.md"],
                     "origin": "the owner asked for a CSV", "demo": "src/export.py writes results.csv"}, **changed)

    def offered(self, action, args):
        self.fake.script(reply("Yours to confirm.", card={"action": action, "args": args, "what": "x", "cost": "none"}), role=chat.ROLE)
        message = self.answered(self.send("do it")["id"])
        self.assertIsNotNone(message["card"], message["reply"])
        self.assertEqual(message["card"]["state"], "open")
        return message["id"]

    def settle(self, number, choice):
        return self.post("/chat/%d/card" % number, {"choice": choice})

    def confirmed(self, action, args):
        answer = self.settle(self.offered(action, args), "confirm")
        self.assertEqual(answer.status, 200, answer.body)
        self.assertEqual(answer.json["message"]["card"]["state"], "confirmed")
        return answer.json["outcome"]["report"]

    def held(self):
        """What any of the four would change: the settings, the tickets, the change record, and the journal but for the
        account a chat session reads first."""
        events = [event for event in self.ledger.read_events()[0] if event["event"] != "report_rendered"]
        return (self.harness(), [ticket["id"] for ticket in read_tickets(self.project)], self.change()["status"], len(events))

    def harness(self):
        return json.loads((self.project / "harness.json").read_text(encoding="utf-8"))

    def change(self):
        return json.loads((self.project / "research" / "changes" / "001-smaller-tickets.json").read_text(encoding="utf-8"))

    def installing(self, **options):
        return self.enterContext(mock.patch.object(software, "install_project_tool", **options))

    def test_not_now_does_nothing_and_neither_does_offering_the_card(self):
        install = self.installing()
        for action, args in (("ticket_add", {"ticket": self.draft()}), ("tools_install", {"name": "octave"}),
                             ("autonomy", {"autonomy": "interactive"}), ("evolve_apply", {"change": self.CHANGE["id"]})):
            with self.subTest(action=action):
                held = self.held()
                number = self.offered(action, args)
                self.assertEqual(self.held(), held)
                answer = self.settle(number, "not now")
                self.assertEqual((answer.status, answer.json["message"]["card"]["state"]), (200, "not now"))
                self.assertEqual(self.settle(number, "confirm").status, 400, "set aside is settled")
                self.assertEqual(self.held(), held)
        install.assert_not_called()

    def test_confirming_a_ticket_places_it_in_the_graph(self):
        report = self.confirmed("ticket_add", {"ticket": self.draft()})
        [ticket] = [ticket for ticket in read_tickets(self.project) if ticket["id"] == report["ticket"]]
        self.assertEqual((ticket["title"], ticket["acceptance"]["machine"], ticket["proposed_by"]),
                         ("Add the CSV export", ["test -f src/export.py"], "human"))

    def test_confirming_an_install_installs_that_tool_and_journals_it(self):
        install = self.installing(return_value={"executable": "/x/octave", "version": "9.2"})
        with mock.patch("wayline.real_backend"):
            self.assertEqual(self.confirmed("tools_install", {"name": "octave"})["version"], "9.2")
        self.assertEqual(install.call_args.args, ("octave",))
        self.assertFalse(install.call_args.kwargs["change"], "a card never changes an installed tool")
        [event] = [event for event in self.ledger.read_events()[0] if event["event"] == "tool_installed"]
        self.assertEqual((event["payload"]["name"], event["payload"]["outcome"]), ("octave", "installed"))

    def test_confirming_the_autonomy_sets_it(self):
        self.confirmed("autonomy", {"autonomy": "interactive"})
        self.assertEqual(self.harness()["autonomy"], "interactive")

    def test_confirming_a_change_files_its_harness_ticket(self):
        report = self.confirmed("evolve_apply", {"change": self.CHANGE["id"]})
        self.assertEqual((self.change()["status"], self.change()["ticket"]), ("open", report["ticket"]))
        [ticket] = [ticket for ticket in read_tickets(self.project) if ticket["id"] == report["ticket"]]
        self.assertEqual(ticket["kind"], "harness")

    def test_what_a_verb_refuses_stays_on_the_open_card_saying_why(self):
        self.installing(side_effect=ToolsError("conda-forge did not answer"))
        self.enterContext(mock.patch("wayline.real_backend"))
        apply = self.offered("evolve_apply", {"change": self.CHANGE["id"]})
        self.ledger.write_json("changes/001-smaller-tickets.json", dict(self.CHANGE, status="applied"), schema="change")
        for number, why in (
                (self.offered("ticket_add", {"ticket": self.draft(touches=["research/OBJECTIVES.md"])}), "research/"),
                (self.offered("ticket_add", {"ticket": self.draft(acceptance={"machine": ["true"]})}), "passes at the base commit"),
                (self.offered("tools_install", {"name": "octave"}), "conda-forge did not answer"),
                (self.offered("autonomy", {"autonomy": "autonomous"}), "no objective is open"),
                (apply, "not proposed")):
            with self.subTest(why=why):
                if why == "no objective is open":
                    self.enterContext(mock.patch("wayline.objectives.open_objectives", return_value=[]))
                answer = self.settle(number, "confirm")
                self.assertEqual(answer.status, 400, answer.body)
                self.assertIn(why, answer.json["error"])
                [card] = [message["card"] for message in self.thread()["messages"] if message["id"] == number]
                self.assertEqual(card["state"], "open")
                self.assertIn(why, card["error"])

    def test_the_three_new_actions_need_the_token_and_refuse_a_body_they_do_not_take(self):
        install = self.installing()
        held = self.held()
        for action, args in (("ticket_add", {"ticket": self.draft()}), ("tools_install", {"name": "octave"}),
                             ("evolve_apply", {"change": self.CHANGE["id"]})):
            with self.subTest(action=action):
                self.assertEqual(self.post("/actions/" + action, args, token=None).status, 403)
                self.assertEqual(self.post("/actions/" + action, dict(args, yes=True)).status, 400)
                self.assertEqual(self.post("/actions/" + action, {}).status, 400)
        self.assertEqual(self.post("/actions/tools_install", {"name": "curl"}).status, 400)
        self.assertEqual(self.post("/actions/tools_install", {"name": "matlab", "at": "matlab"}).status, 400)
        self.assertEqual(self.held(), held)
        install.assert_not_called()
