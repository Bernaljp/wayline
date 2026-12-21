"""A failed ticket's page and the addresses of tickets and logs (ticket 150), in a real browser over HTTP: the page opens
with why the ticket failed (by acceptance, by a verdict, by its worker), the output of a command is text and never
markup, no page prints a result's keys one to a row, `#/<project>/ticket/<id>` and `#/<project>/log/<kind>/<id>` open
on a fresh load, Back returns to the board and from a log to its ticket, and an id that names nothing says so.
"""

import base64
import json
import os
import unittest
from pathlib import Path

from tests.test_dashboard_marks import TOKEN
from tests.test_routes_browser import CHROMIUM, BrowserCase
from tests.test_dashboard_views import DrawnProjectCase

FAILURE = "document.querySelector('#ticket-body .failure.current')"
HASH = "location.hash"
EVIL = "<img src=x onerror=\"window.pwned = 1\">"


@unittest.skipUnless(CHROMIUM, "no Chromium on this machine (set WAYLINE_CHROMIUM to one)")
class TicketPagesTest(BrowserCase, DrawnProjectCase):
    def serve(self, token=None):
        super().serve(token=TOKEN)

    def setUp(self):
        super().setUp()
        self.shots = Path(os.environ["WAYLINE_SHOTS"]) if os.environ.get("WAYLINE_SHOTS") else None

    def fail(self, how):
        """Fail the drawing ticket the way `how` says, and write its session's result and log."""
        number = self.identifier
        self.close(number, "failed")
        launched = {"ticket": number, "attempt": 1, "role": "plotter", "model": "opus", "effort": "medium", "skills": [],
                    "worktree": ".worktrees/%d" % number, "pid": 1, "context_chars": 1, "prompt_sha256": "a" * 64, "difficulty": 3}
        self.ledger.append_event("ticket_launched", launched, ticket=number)
        if how == "acceptance":
            self.ledger.append_event("acceptance", {"ticket": number, "attempt": 1, "where": "worktree", "pass": False, "results": [
                {"cmd": "python check.py --strict", "exit_code": 3, "tail": "Traceback (most recent call last):\n  File \"check.py\", line 9\n"
                                                                              "AssertionError: 41 != 42 %s\n" % EVIL}]}, ticket=number)
            self.ledger.append_event("ticket_failed", {"ticket": number, "attempt": 1, "next": "resume",
                                                       "reason": "the machine acceptance failed in the worktree"}, ticket=number)
        elif how == "verdict":
            self.ledger.append_event("ticket_failed", {"ticket": number, "attempt": 1, "next": "tier_up",
                                                       "reason": "the Type-B verdict rejected the result: the plot omits the seeds that diverged"},
                                     ticket=number)
        else:
            self.ledger.append_event("ticket_failed", {"ticket": number, "attempt": 1, "next": "needs_human",
                                                       "reason": "the worker reported a failure: the results table is missing"}, ticket=number)
        session = self.project / "research" / "sessions" / str(number) / "1"
        session.mkdir(parents=True, exist_ok=True)
        (session / "result.json").write_text(json.dumps({
            "ticket_id": number, "status": "failed", "summary": "The seeds file could not be read.", "blocked_on": "material data: seeds.csv",
            "outputs_written": ["drawings/R1-1/auroc_box.png"], "commands_run": [{"cmd": "x"}] * 4, "checks": [], "cost": {"usd": 1}}),
            encoding="utf-8")
        (session / "stream.jsonl").write_text('{"type": "result"}\n', encoding="utf-8")
        return number

    def land(self, route):
        self.loads = getattr(self, "loads", 0) + 1  # a new query, so the page loads again and does not only move its hash
        self.page.goto("http://%s:%d/?token=%s&load=%d#/%s/%s" % (self.host, self.port, TOKEN, self.loads, self.project_id, route))
        self.page.wait_for("document.body.dataset.view")

    def shoot(self, name):
        if self.shots:
            self.shots.mkdir(parents=True, exist_ok=True)
            data = self.page.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})["data"]
            (self.shots / ("%s.png" % name)).write_bytes(base64.b64decode(data))

    def test_each_kind_of_failure_opens_the_page_with_its_reason_and_no_page_prints_the_result_key_by_key(self):
        for how, reason, command in (("acceptance", "the machine acceptance failed", True), ("verdict", "Type-B verdict rejected", False),
                                     ("worker", "the results table is missing", False)):
            with self.subTest(how=how):
                number = self.fail(how)
                self.land("ticket/%d" % number)
                self.page.wait_for(FAILURE)
                text = self.page.evaluate(FAILURE + ".innerText")
                self.assertIn(reason, text)
                self.assertEqual("python check.py --strict" in text and "exit code 3" in text, command)
                # The reason comes before the ticket's fields, and the fields hold no key of the result.
                self.assertTrue(self.page.evaluate("document.querySelector('#ticket-body dl.fields').compareDocumentPosition(%s) & 2" % FAILURE))
                keys = self.page.evaluate("[...document.querySelectorAll('#ticket-body dt')].map((node) => node.textContent)")
                self.assertFalse({"commands_run", "outputs_written", "ticket_id", "cost", "checks"} & set(keys), keys)
                body = self.page.evaluate("document.getElementById('ticket-body').innerText")
                self.assertIn("The seeds file could not be read.", body)
                self.assertIn("material data: seeds.csv", body)
                self.assertIn("drawings/R1-1/auroc_box.png", body)

    def test_a_command_output_is_text_and_never_markup(self):
        number = self.fail("acceptance")
        self.land("ticket/%d" % number)
        self.page.wait_for(FAILURE)
        self.assertIn(EVIL, self.page.evaluate(FAILURE + ".innerText"))
        self.assertEqual(self.page.evaluate("document.querySelectorAll('#ticket-body .failure img').length"), 0)
        self.assertIsNone(self.page.evaluate("window.pwned"))

    def test_the_routes_open_on_a_fresh_load_and_back_goes_from_a_log_to_its_ticket_and_from_a_ticket_to_the_board(self):
        number = self.fail("acceptance")
        self.land("log/session/%d/1" % number)
        self.page.wait_for("!document.getElementById('logs').hidden && document.getElementById('logs-tail').textContent.includes('result')")
        self.assertEqual(self.page.evaluate("document.getElementById('logs-note').textContent"), "session %d/1: 18 bytes" % number)
        self.page.click("document.getElementById('logs-back')")  # a log landed on has no history of its own: its ticket
        self.page.wait_for(FAILURE + " && location.hash.endsWith('/ticket/%d')" % number)
        self.assertTrue(self.page.evaluate("document.getElementById('graph').hidden"))
        self.land("run")
        self.page.wait_for("document.querySelector('#board-body button.card[data-id=\"%d\"]')" % number)
        self.page.click("document.querySelector('#board-body button.card[data-id=\"%d\"]')" % number)
        self.page.wait_for(FAILURE)
        self.assertTrue(self.page.evaluate(HASH + ".endsWith('/ticket/%d')" % number))
        self.page.click("[...document.querySelectorAll('#ticket-body li button.action')].find((node) => node.textContent.startsWith('attempt'))")
        self.page.wait_for("!document.getElementById('logs').hidden")
        self.assertTrue(self.page.evaluate(HASH + ".includes('/log/session/%d/1')" % number))
        self.page.evaluate("history.back()")
        self.page.wait_for(FAILURE + " && document.getElementById('logs').hidden")
        self.page.evaluate("history.back()")
        self.page.wait_for("!document.getElementById('graph').hidden && document.querySelector('#board-body button.card') && location.hash.endsWith('/run')")
        self.assertTrue(self.page.evaluate("document.getElementById('ticket').hidden"))
        self.page.evaluate("history.forward()")
        self.page.wait_for(FAILURE + " && location.hash.endsWith('/ticket/%d')" % number)
        self.page.click("document.getElementById('ticket-back')")
        self.page.wait_for("!document.getElementById('graph').hidden && location.hash.endsWith('/run')")

    def test_an_id_that_names_no_ticket_or_log_says_so_with_a_link_to_the_board(self):
        for route, pane in (("ticket/999", "ticket-body"), ("log/session/999/1", "logs-tail"), ("log/nonsense/1", "logs-tail")):
            with self.subTest(route=route):
                self.land(route)
                if pane == "ticket-body":
                    self.page.wait_for("document.querySelector('#ticket-body .state.error') && document.querySelector('#ticket-body a[href$=\"/run\"]')")
                elif route.startswith("log/nonsense"):
                    self.page.wait_for("document.getElementById('logs-missing')")
                    self.assertTrue(self.page.evaluate("document.querySelector('#logs-missing a').getAttribute('href').endsWith('/run')"))
                else:
                    # A session the project never had is no log with nothing in it.
                    self.page.wait_for("document.getElementById('logs-missing')")
                    self.assertIn("no such log", self.page.evaluate("document.getElementById('logs-note').textContent"))
                    self.assertNotIn("nothing has been written", self.page.evaluate("document.getElementById('logs-tail').textContent"))

    def test_a_dropped_connection_is_said_and_the_log_is_read_on(self):
        number = self.fail("acceptance")
        self.land("log/session/%d/1" % number)
        tail, note = "document.getElementById('logs-tail').textContent", "document.getElementById('logs-note').textContent"
        self.page.wait_for(tail + ".includes('result')")
        self.page.evaluate("window.asIs = window.fetch; window.fetch = (path, ...rest) => String(path).includes('/logs/')"
                           " ? Promise.reject(new TypeError('Failed to fetch')) : window.asIs(path, ...rest); void 0")
        self.page.wait_for(note + ".includes('Failed to fetch')")
        self.assertIn("result", self.page.evaluate(tail), "what was read stays")
        self.assertFalse(self.page.evaluate("Boolean(document.getElementById('logs-missing'))"))
        with (self.project / "research" / "sessions" / str(number) / "1" / "stream.jsonl").open("a") as stream:
            stream.write('{"type": "later"}\n')
        self.page.evaluate("window.fetch = window.asIs; void 0")
        self.page.wait_for(tail + ".includes('later') && " + note + ".includes('bytes')")

    def test_the_words_of_a_dropped_connection_go_when_the_log_is_read_again_though_nothing_was_added_to_it(self):
        number = self.fail("acceptance")
        self.land("log/session/%d/1" % number)
        note = "document.getElementById('logs-note').textContent"
        self.page.wait_for(note + ".includes('bytes') && Object.keys(state.tags).some((key) => key.startsWith('log:'))")
        self.page.evaluate("pollLog()")  # read to its end, so the next read is answered 304
        self.page.evaluate("window.asIs = window.fetch; window.fetch = () => Promise.reject(new TypeError('Failed to fetch')); void 0")
        self.page.wait_for(note + ".includes('Failed to fetch')")
        self.page.evaluate("window.fetch = window.asIs; void 0")
        self.page.wait_for(note + ".includes('bytes')")

    def test_a_ticket_that_has_launched_and_written_nothing_yet_keeps_the_words_of_an_empty_log(self):
        number = self.fail("worker")
        self.ledger.append_event("ticket_launched", {"ticket": number, "attempt": 2, "role": "plotter", "model": "opus", "effort": "medium",
                                                     "skills": [], "worktree": ".w", "pid": 1, "context_chars": 1, "prompt_sha256": "a" * 64,
                                                     "difficulty": 3}, ticket=number)
        self.land("log/session/%d/2" % number)
        self.page.wait_for("document.getElementById('logs-tail').textContent.includes('nothing has been written')")

    def test_an_address_opens_with_the_reason_on_the_first_screen_below_the_header_with_a_banner_or_without(self):
        number = self.fail("acceptance")
        for banner in (False, True):
            if banner:
                self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
                self.ledger.append_event("paused", {"window": "seven_day", "resets_at": "2099-12-24T09:30:00Z", "utilization": 1.0})
            for width, height, mobile in ((1400, 900, False), (390, 844, True)):
                for route in ("ticket/%d" % number, "log/session/%d/1" % number):
                    with self.subTest(banner=banner, width=width, route=route):
                        self.page.screen(width, height, mobile=mobile)
                        self.land(route)
                        target = FAILURE if route.startswith("ticket") else "document.querySelector('#logs .view-head')"
                        self.page.wait_for(target)
                        if banner:
                            self.page.wait_for("!document.getElementById('pause-banner').hidden")
                        self.page.wait_for("(() => { const r = %s.getBoundingClientRect(), h = document.querySelector('header').getBoundingClientRect();"
                                           " return r.top >= h.bottom - 1 && r.bottom <= innerHeight; })()" % target, timeout=10)
                        rect = self.page.evaluate("(() => { const r = %s.getBoundingClientRect(); return [r.top, r.bottom, innerHeight,"
                                                  " document.querySelector('header').getBoundingClientRect().bottom]; })()" % target)
                        self.assertLessEqual(rect[1], rect[2], rect)
                        self.assertGreaterEqual(rect[0], rect[3] - 1, rect)

    def test_back_from_a_ticket_finds_the_board_where_it_was_left(self):
        for width, height, mobile in ((1400, 900, False), (390, 844, True)):
            with self.subTest(width=width):
                number = self.fail("acceptance")
                self.page.screen(width, height, mobile=mobile)
                self.land("run")
                card = "document.querySelector('#board-body button.card[data-id=\"%d\"]')" % number
                self.page.wait_for(card)
                self.page.evaluate(card + ".scrollIntoView({block: 'center'}); void 0")
                before = self.page.evaluate("[scrollY, document.getElementById('board-body').scrollLeft]")
                self.assertGreater(before[0], 100)
                self.page.click(card)
                self.page.wait_for(FAILURE + " && scrollY !== %s" % before[0])
                # Where the page was when the card was clicked: the sections under the board settle as their reads return.
                self.page.evaluate("history.back()")
                self.page.wait_for("!document.getElementById('graph').hidden && history.state && history.state.spot")
                left = self.page.evaluate("history.state.spot.y")
                self.assertLess(abs(left - before[0]), 80)
                self.page.wait_for("Math.abs(scrollY - %s) <= 2" % left, timeout=20)
                self.assertEqual(self.page.evaluate("document.getElementById('board-body').scrollLeft"), before[1])

    def test_a_failed_tickets_page_keeps_to_the_screen_in_light_and_dark_at_a_desk_and_on_a_phone(self):
        """Every kind of failure, and one the ticket went on from (shown lower down as history), looked at in a screenshot."""
        number = self.fail("acceptance")
        for how in ("acceptance", "verdict", "worker", "history"):
            if how == "history":
                self.fail("worker")
                self.ledger.append_event("ticket_launched", {"ticket": number, "attempt": 2, "role": "plotter", "model": "opus", "effort": "high",
                                                             "skills": [], "worktree": ".w", "pid": 1, "context_chars": 1,
                                                             "prompt_sha256": "a" * 64, "difficulty": 3}, ticket=number)
                self.close(number, "done")
            elif how != "acceptance":
                self.fail(how)
            for width, height, mobile, screen in ((1400, 900, False, "desktop"), (390, 844, True, "phone")):
                for theme in ("light", "dark"):
                    with self.subTest(how=how, screen=screen, theme=theme):
                        self.page.screen(width, height, mobile=mobile)
                        self.land("ticket/%d" % number)
                        self.page.wait_for("document.querySelector('#ticket-body .failure')")
                        self.assertEqual(self.page.evaluate("Boolean(%s)" % FAILURE), how != "history")
                        self.page.evaluate("setTheme('%s'), true" % theme)
                        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)
                        self.shoot("%s-%s-%s" % (how, screen, theme))


if __name__ == "__main__":
    unittest.main()
