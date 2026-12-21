"""The header's sentence, toggle, and banner (ticket 149), in a real browser over HTTP: every project view opens with one
sentence about the run, the one toggle reads "pause" or "resume" by the owner's own pause and posts the action, the banner
names each of the three pauses and goes when it ends, a window's pause is never offered a resume, no page text names the
transport, and the header keeps to a phone's width in light and dark.
"""

import json
import unittest
from unittest import mock

from tests.test_dashboard_marks import TOKEN
from tests.test_routes_browser import CHROMIUM, BrowserCase
from tests.test_dashboard_views import DrawnProjectCase
from wayline import dashboard_views

SENTENCE = "document.getElementById('run-sentence').textContent"
TOGGLE = "document.getElementById('pause-toggle').textContent"
BANNER = "(() => { const b = document.getElementById('pause-banner'); return b.hidden ? null : b.innerText; })()"
VIEWS = ("research", "paper", "run", "marks")


@unittest.skipUnless(CHROMIUM, "no Chromium on this machine (set WAYLINE_CHROMIUM to one)")
class RunHeaderTest(BrowserCase, DrawnProjectCase):
    def serve(self, token=None):
        super().serve(token=TOKEN)

    def show(self, route="run"):
        self.page.goto("http://%s:%d/?token=%s%s" % (self.host, self.port, TOKEN, self.route(route)))
        self.page.wait_for("document.body.dataset.view === '%s' && %s" % (route, SENTENCE) + ".length > 0")

    def settled(self, condition):
        # The next poll of the projects (5 s) or the action's own refresh moves the header.
        self.page.wait_for(condition, timeout=30)

    def test_every_project_view_opens_with_the_sentence_and_the_projects_page_has_none(self):
        self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
        for view in VIEWS:
            with self.subTest(view=view):
                self.show(view)
                self.assertIn("no conductor holds the project", self.page.evaluate(SENTENCE))
                self.assertFalse(self.page.evaluate("document.getElementById('run-line').hidden"))
        self.page.click("document.querySelector('#views a[data-route=\"projects\"]')")
        self.page.wait_for("document.body.dataset.view === 'projects'")
        self.assertTrue(self.page.evaluate("document.getElementById('run-line').hidden"))

    def test_the_sentence_says_not_started_then_ended_in_words(self):
        self.show()
        self.assertEqual(self.page.evaluate(SENTENCE), "The run has not started.")
        self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
        self.ledger.append_event("run_ended", {"reason": "budget_spent"})
        self.settled("%s.includes('ended') && %s.includes('the budget is spent')" % (SENTENCE, SENTENCE))

    def test_the_sentence_and_the_projects_page_say_a_run_crashed_and_on_what(self):
        self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
        self.ledger.append_event("run_ended", {"reason": "crashed", "traceback": "Traceback (most recent call last):\nKeyError: 'rung'\n"})
        self.show()
        self.assertRegex(self.page.evaluate(SENTENCE), r"^The run crashed \d{4}-\d\d-\d\d \d\d:\d\d UTC: KeyError: 'rung'\.$")
        self.page.click("document.querySelector('#views a[data-route=\"projects\"]')")
        self.page.wait_for("document.body.dataset.view === 'projects'")
        shown = self.page.evaluate("document.getElementById('projects-body').innerText")
        self.assertIn("(KeyError: 'rung'); no conductor runs", shown)
        self.assertNotIn("unning since", shown)

    def test_the_toggle_pauses_then_resumes_and_the_banner_comes_and_goes(self):
        self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
        self.show()
        self.assertEqual(self.page.evaluate(TOGGLE), "pause")
        self.assertIsNone(self.page.evaluate(BANNER))
        self.page.click("document.getElementById('pause-toggle')")
        self.settled("%s === 'resume'" % TOGGLE)
        self.assertIn("Paused by you since", self.page.evaluate(BANNER))
        self.assertIn("Workers already running finish", self.page.evaluate(BANNER))
        self.page.click("document.getElementById('pause-toggle')")
        self.settled("%s === 'pause' && %s === null" % (TOGGLE, BANNER))

    def test_a_window_pause_and_a_login_pause_are_named_apart_and_the_toggle_never_offers_to_resume_them(self):
        self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
        self.ledger.append_event("paused", {"window": "five_hour", "resets_at": "2099-12-21T18:00:00Z", "utilization": 0.97})
        self.show()
        banner = self.page.evaluate(BANNER)
        self.assertIn("usage window", banner)
        self.assertIn("until 2099-12-21 18:00 UTC", banner)
        self.assertEqual(self.page.evaluate(TOGGLE), "pause")
        self.ledger.append_event("unpaused", {})
        self.ledger.append_event("paused", {"reason": "login"})
        self.settled("%s && %s.includes('refused login')" % (BANNER, BANNER))
        self.assertEqual(self.page.evaluate(TOGGLE), "pause")
        self.ledger.append_event("unpaused", {})
        self.settled("%s === null" % BANNER)

    def test_the_sentence_of_a_paused_run_names_the_pause_since_when_and_the_workers(self):
        self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
        self.ledger.append_event("control", {"command": "pause", "args": {}, "by": "owner"})
        self.ledger.append_event("ticket_launched", {"ticket": 1, "attempt": 1, "role": "coder", "model": "sonnet", "pid": 1}, ticket=1)
        when = r"\d{4}-\d\d-\d\d \d\d:\d\d UTC"
        with mock.patch.object(dashboard_views, "conductor_alive", lambda project: True):
            self.show()
            self.assertRegex(self.page.evaluate(SENTENCE), r"^The run is paused by you since %s; 1 worker is running\.$" % when)
            self.ledger.append_event("paused", {"window": "five_hour", "resets_at": "2099-12-21T18:00:00Z", "utilization": 0.97})
            self.settled("%s.includes('usage window')" % SENTENCE)
            self.assertRegex(self.page.evaluate(SENTENCE), r"^The run is paused by you since %s, and paused on the five-hour usage window "
                                                           r"since %s, until 2099-12-21 18:00 UTC; 1 worker is running\.$" % (when, when))

    def test_no_page_text_names_the_transport(self):
        for query in ("", "&transport=sse"):
            with self.subTest(query=query):
                self.page.goto("http://%s:%d/?token=%s%s%s" % (self.host, self.port, TOKEN, query, self.route("run")))
                self.page.wait_for("document.body.dataset.view === 'run'")
                self.assertNotIn("transport", self.page.evaluate("document.body.innerText").lower())

    def test_the_header_keeps_to_a_phones_width_in_light_and_dark_with_a_pause_standing(self):
        self.ledger.append_event("run_started", {"autonomy": "checkpoints"})
        self.ledger.append_event("control", {"command": "pause", "args": {}, "by": "owner"})
        self.ledger.append_event("paused", {"window": "seven_day", "resets_at": "2099-12-24T09:30:00Z", "utilization": 1.0})
        self.page.screen(390, 844, mobile=True)
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                self.show()
                self.page.evaluate("setTheme('%s'), true" % theme)
                self.page.wait_for("!document.getElementById('pause-banner').hidden")
                self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390, json.dumps(self.page.evaluate(BANNER)))


if __name__ == "__main__":
    unittest.main()
