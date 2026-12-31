"""The routed views (tickets 110, 111, and 112) in a real browser over HTTP: the hash routes, back and forward, item
links opening in the viewer, the strip's count in the title, Inherited only for a project with documents, every view at
phone width with no sideways scroll, and Marks saving per click with one item to a phone's screen.

What the routes promise is only observable where the page runs, so these tests start the real server over a project
built as a run builds it (`test_dashboard_views.DrawnProjectCase`) and load the page in a headless Chromium
(`tests/browser.py`). A machine without a Chromium skips them; `WAYLINE_CHROMIUM` names one explicitly.
"""

import json
import unittest

from tests.browser import Browser, find_chromium
from tests.test_dashboard_marks import TOKEN, MarksServedCase
from tests.test_dashboard_paper import MidwayServedCase
from tests.test_dashboard_views import DrawnProjectCase
from tests import reading_fixture
from tests.test_paper_reading import ReadingCase

CHROMIUM = find_chromium()
# A reload marks the page it leaves, and a wait after it starts with RELOADED: until the new document replaces the old,
# the old one still shows the view the wait looks for, and a query made then finds the page half gone.
RELOAD = "window.waylineBeforeReload = true; location.reload()"
RELOADED = "!window.waylineBeforeReload && "

# What the page shows: the route, the view, the viewer, and how wide the page is laid out.
SHOWN = """(() => ({
  hash: location.hash,
  view: document.body.dataset.view,
  open: document.getElementById('viewer').open,
  viewer: document.getElementById('viewer-doc').innerText,
  title: document.getElementById('viewer-title').textContent,
  width: document.documentElement.scrollWidth,
}))()"""


class BrowserCase:
    """A page in a headless Chromium over the served project, and the routes of its views."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.browser = Browser(CHROMIUM)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.page = self.browser.page()
        self.addCleanup(self.page.close)

    def open(self, route=""):
        self.page.goto("http://%s:%d/%s" % (self.host, self.port, route))

    def shown(self):
        return self.page.evaluate(SHOWN)

    def route(self, suffix):
        return "#/%s/%s" % (self.project_id, suffix)

    def fits_the_phone(self, views):
        """Each view, `(route, what shows it is drawn)`, keeps to a phone's 390 pixels with no sideways scroll."""
        self.page.screen(390, 844, mobile=True)
        for route, ready in views:
            with self.subTest(view=route or "projects"):
                self.open(self.route(route) if route else "#/")
                self.page.wait_for(ready)
                self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390, json.dumps(self.shown()))


@unittest.skipUnless(CHROMIUM, "no Chromium on this machine (set WAYLINE_CHROMIUM to one)")
class RoutesTestCase(BrowserCase, DrawnProjectCase):
    def setUp(self):
        super().setUp()
        from wayline.decisions import open_decision
        self.decision = open_decision(self.project, "Which split is held out?", options=["a", "b"], proposed_by="conductor")["ticket"]


class RoutingTest(RoutesTestCase):
    def test_the_page_lands_on_research_and_the_strip_count_is_in_the_title_and_on_the_tab(self):
        self.open()
        self.page.wait_for("document.querySelector('#objectives-body li.row[data-item=\"O1\"]')")
        self.assertEqual(self.shown()["hash"], self.route("research"))
        self.page.wait_for("document.title.startsWith('(1) ')")
        self.assertEqual(self.page.evaluate("document.getElementById('strip-count').textContent"), "1")
        self.page.wait_for("document.querySelector('button.tab .count') && document.querySelector('button.tab .count').textContent === '1'")
        self.assertIn("R1", self.page.evaluate("document.getElementById('beyond-body').innerText"))

    def test_back_and_forward_move_between_views_and_a_reload_keeps_the_view(self):
        self.open(self.route("research"))
        self.page.wait_for("document.body.dataset.view === 'research'")
        self.page.click("document.querySelector('#views a[data-route=\"run\"]')")
        self.page.wait_for("document.body.dataset.view === 'run' && location.hash.endsWith('/run')")
        self.page.evaluate("history.back()")
        self.page.wait_for("document.body.dataset.view === 'research' && location.hash.endsWith('/research')")
        self.page.evaluate("history.forward()")
        self.page.wait_for("document.body.dataset.view === 'run'")
        self.page.evaluate(RELOAD)
        self.page.wait_for(RELOADED + "document.readyState === 'complete' && document.body.dataset.view === 'run'")
        self.page.click("document.querySelector('#views a[data-route=\"projects\"]')")
        self.page.wait_for("document.body.dataset.view === 'projects' && document.querySelector('#projects-body li.project-row')")


class ItemLinkTest(RoutesTestCase):
    def test_a_link_from_a_notice_opens_the_plot_over_research_and_closing_it_leaves_the_view(self):
        self.open(self.route("R1.1"))
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc img')")
        shown = self.shown()
        self.assertEqual(shown["view"], "research")
        self.assertIn("what it shows", shown["viewer"].lower(), "the plot's explanation is under it")
        self.page.press("Escape")
        self.page.wait_for("!document.getElementById('viewer').open")
        self.assertEqual(self.shown()["hash"], self.route("research"))

    def test_closing_an_item_lands_on_its_view_when_the_route_is_applied_again_while_it_is_open(self):
        # A second pass of the route (the projects' read, a poll, `go` to the hash shown) is no navigation of the owner's:
        # closing must still replace the item's entry with the view, never step back off the page (ticket 114's CI).
        self.open(self.route("R1.1"))
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc img')")
        self.page.evaluate("route(), loadProjects(), true")
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc img')")
        self.page.press("Escape")
        self.page.wait_for("!document.getElementById('viewer').open && location.hash.endsWith('/research')")
        self.assertEqual(self.shown()["hash"], self.route("research"))

    def test_the_view_is_in_the_address_as_soon_as_the_viewer_closes_not_only_at_its_close_event(self):
        # The `close` event is a task of its own, which a page busy with its polls runs late: whatever reads the address
        # between the close and that task (the owner's next tap, a test) must already find the view (ticket 114's CI).
        self.open(self.route("R1.1"))
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc img')")
        hash_now = self.page.evaluate("(async () => { document.getElementById('viewer').close(); await Promise.resolve(); return location.hash; })()")
        self.assertEqual(hash_now, self.route("research"))

    def test_a_result_opened_from_its_row_opens_its_report_and_back_closes_it(self):
        self.open(self.route("research"))
        link = "document.querySelector('#beyond-body li.row[data-item=\"R1\"] a.row-id')"
        self.page.wait_for(link)
        self.page.click(link)
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc .markdown')")
        self.assertEqual(self.shown()["hash"], self.route("R1"))
        self.page.evaluate("history.back()")
        self.page.wait_for("!document.getElementById('viewer').open && location.hash.endsWith('/research')")

    def test_a_decision_ticket_opens_over_run_and_an_unknown_id_shows_a_line(self):
        self.open(self.route(str(self.decision)))
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc .markdown')")
        self.assertEqual(self.shown()["view"], "run")
        self.open(self.route("R99"))
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc .state')")
        self.assertIn("not found", self.shown()["viewer"])


class PhoneWidthTest(RoutesTestCase):
    def test_every_view_keeps_to_the_phones_width(self):
        self.fits_the_phone((("research", "document.querySelector('#objectives-body li.row')"),
                             ("paper", "document.querySelector('#paper-sections-body li.row[data-item=\"results\"]')"),
                             ("run", "document.querySelector('#software-body h3') && document.querySelector('#overview-body .grid')"),
                             ("", "document.querySelector('#projects-body li.project-row')")))


class PaperRouteTest(RoutesTestCase):
    """Paper for a start from zero (ticket 111), and no Inherited view: the project has no documents."""

    def test_paper_lists_the_sections_and_a_section_opens_in_the_viewer_over_it(self):
        self.open(self.route("paper"))
        link = "document.querySelector('#paper-sections-body li.row[data-item=\"results\"] a.row-id')"
        self.page.wait_for(link)
        self.assertTrue(self.page.evaluate("document.querySelector('#views a[data-route=\"inherited\"]').hidden"))
        self.page.click(link)
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc .markdown')")
        self.assertEqual((self.shown()["view"], self.shown()["hash"]), ("paper", self.route("results")))

    def test_inherited_without_documents_lands_on_research(self):
        self.open(self.route("inherited"))
        self.page.wait_for("document.body.dataset.view === 'research' && location.hash.endsWith('/research')")


@unittest.skipUnless(CHROMIUM, "no Chromium on this machine (set WAYLINE_CHROMIUM to one)")
class InheritedRouteTest(BrowserCase, MidwayServedCase):
    """Inherited and Paper for a start midway (ticket 111), in the browser."""

    def test_inherited_lists_every_record_and_a_pair_opens_side_by_side(self):
        self.open(self.route("inherited"))
        for body, item in (("documents", "D1"), ("concerns", "K1"), ("claims", "P5"), ("pairs", "P5+P11"), ("pairs", "P1+P14"),
                           ("material", "M1")):
            self.page.wait_for("document.querySelector('#inherited-%s-body li.row[data-item=\"%s\"]')" % (body, item))
        self.assertFalse(self.page.evaluate("document.querySelector('#views a[data-route=\"inherited\"]').hidden"))
        self.page.click("document.querySelector('#inherited-pairs-body li.row[data-item=\"P5+P11\"] a.row-id')")
        self.page.wait_for("document.getElementById('viewer').open && document.querySelectorAll('#viewer-doc .side').length === 2")
        self.assertIn("lowest against peaks at dusk", self.shown()["viewer"])
        self.assertEqual(self.shown()["view"], "inherited")

    def test_a_concern_from_a_notice_opens_over_inherited(self):
        self.open(self.route("K1"))
        self.page.wait_for("document.getElementById('viewer').open && document.querySelector('#viewer-doc .markdown')")
        self.assertEqual(self.shown()["view"], "inherited")

    def test_paper_and_inherited_keep_to_the_phones_width(self):
        self.fits_the_phone((("paper", "document.querySelector('#paper-references-body li.row')"),
                             ("inherited", "document.querySelector('#inherited-material-body li.row')")))


@unittest.skipUnless(CHROMIUM, "no Chromium on this machine (set WAYLINE_CHROMIUM to one)")
class MarksRouteTest(BrowserCase, MarksServedCase):
    """Marks (ticket 112), in the browser: a click saves, a second changes, and a phone shows one item at a time."""

    def open(self, route=""):
        self.page.goto("http://%s:%d/?token=%s%s" % (self.host, self.port, TOKEN, route))

    def item(self, key):
        return "document.querySelector('#marks-body li.mark-item[data-item=\"%s\"]')" % key

    def button(self, key, name):
        return "[...%s.querySelectorAll('button.mark')].find((button) => button.textContent === '%s')" % (self.item(key), name)

    def drawn(self, key):
        """Wait until the item stands with every plot of the view loaded: a plot takes no height until then, and one that
        loads between a click's measure and its press pushes the buttons under it out of the way."""
        self.page.wait_for("%s && [...document.querySelectorAll('#marks-body .mark-plot img')].every((plot) => plot.complete)" % self.item(key))

    def test_a_click_saves_the_mark_and_a_second_click_changes_it(self):
        plots = self.plots["id"]
        self.open(self.route("marks"))
        self.page.wait_for(self.item("%s.1" % plots) + " && " + self.item("%s.1" % plots) + ".querySelector('.mark-plot img')")
        self.drawn("%s.1" % plots)
        self.page.click(self.button("%s.1" % plots, "keep"))
        self.page.wait_for(self.button("%s.1" % plots, "keep") + ".getAttribute('aria-pressed') === 'true'")
        self.assertEqual(self.on_disk(plots)["items"][0]["mark"], "keep")
        self.drawn("%s.1" % plots)  # the mark drew the view again, its plots with it
        self.page.click(self.button("%s.1" % plots, "drop"))
        self.page.wait_for(self.button("%s.1" % plots, "drop") + ".getAttribute('aria-pressed') === 'true'")
        self.assertEqual((self.on_disk(plots)["items"][0]["mark"], self.on_disk(plots)["items"][0]["via"]), ("drop", "dashboard"))

    def test_a_batch_link_opens_marks_at_it(self):
        self.open(self.route(self.review["id"]))
        self.page.wait_for("document.body.dataset.view === 'marks' && " + self.item("%s.1" % self.review["id"]))
        self.assertFalse(self.shown()["open"], "a batch opens in Marks, not the viewer")

    def test_a_phone_shows_one_item_at_a_time_with_previous_and_next(self):
        self.page.screen(390, 844, mobile=True)
        self.open(self.route("marks"))
        first = "%s.1" % self.plots["id"]
        self.page.wait_for(self.item(first) + " && " + self.item(first) + ".classList.contains('current')")
        shown = "[...document.querySelectorAll('#marks-body li.mark-item')].filter((item) => item.offsetParent !== null).map((item) => item.dataset.item)"
        self.assertEqual(self.page.evaluate(shown), [first])
        self.drawn(first)
        self.page.click("[...document.querySelectorAll('#marks-body .pager button')].find((button) => button.textContent === 'next')")
        self.page.wait_for("%s.length === 1 && %s[0] === '%s.2'" % (shown, shown, self.plots["id"]))
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390, json.dumps(self.shown()))


# The chat's POST, caught in the page before it leaves: what a Comment would send, with no session started.
CATCH_CHAT = """(() => {
  window.chatSent = [];
  const real = window.fetch;
  window.fetch = (url, options) => {
    if (String(url).endsWith('/chat') && options && options.method === 'POST') {
      window.chatSent.push(JSON.parse(options.body));
      return Promise.resolve(new Response(JSON.stringify({ ok: true, message: { id: 1 } }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    return real(url, options);
  };
})()"""
SENTENCE = "document.querySelector('#reading-article [data-item=\"%s\"]')"


@unittest.skipUnless(CHROMIUM, "no Chromium on this machine (set WAYLINE_CHROMIUM to one)")
class ReadingRouteTest(BrowserCase, ReadingCase):
    """The paper's reading view (ticket 141), in the browser: prose with math and no tags, the lenses and their legend,
    the panel a click opens, and Comment and This is wrong handing the sentence's id to the chat."""

    token = "a-token-the-reading-view-comments-with"

    def open(self, route=""):
        self.page.goto("http://%s:%d/?token=%s%s" % (self.host, self.port, self.token, route))

    def drawn(self, after_reload=False):
        self.page.wait_for((RELOADED if after_reload else "") + "document.body.dataset.view === 'reading' && " + SENTENCE % "results.s1")

    def test_the_main_text_reads_as_prose_with_its_math_and_no_tags(self):
        self.open(self.route("paper/read"))
        self.drawn()
        text = self.page.evaluate("document.getElementById('reading-article').innerText")
        self.assertNotIn("{res:", text)
        self.assertNotIn("{#O1}", text)
        self.assertIn("a mean paired gain of 0.0872.", text)
        self.assertTrue(self.page.evaluate("Boolean(document.querySelector('#reading-article .paper-title .katex, #reading-article .katex'))"))
        self.assertEqual(self.page.evaluate("[...document.querySelectorAll('#reading-article .quiet-id')].map((id) => id.textContent).slice(0, 3)"),
                         ["O1", "R1", "R2"])
        self.assertEqual(self.page.evaluate("document.querySelector('#views a[data-route=\"paper\"]').getAttribute('aria-current')"), "true")

    def test_the_lens_retints_every_sentence_its_legend_follows_and_the_choice_is_kept(self):
        self.open(self.route("paper/read"))
        self.drawn()
        tint = "getComputedStyle(%s).textDecorationStyle" % (SENTENCE % "results.s1")
        self.assertEqual(self.page.evaluate(tint), "solid")
        self.assertIn("this project's results (res)", self.page.evaluate("document.getElementById('reading-legend').innerText"))
        self.page.click("document.querySelector('#reading-lens button[data-choice=\"check\"]')")
        self.page.wait_for("document.getElementById('reading-article').dataset.lens === 'check'")
        self.assertEqual(self.page.evaluate("getComputedStyle(%s).textDecorationStyle" % (SENTENCE % "results.s2")), "wavy", "a failed check")
        self.assertIn("a check failed it", self.page.evaluate("document.getElementById('reading-legend').innerText"))
        self.page.evaluate(RELOAD)
        self.drawn(after_reload=True)
        self.assertEqual(self.page.evaluate("document.getElementById('reading-article').dataset.lens"), "check")

    def test_paper_links_to_the_reading_view_and_back_returns_to_paper(self):
        self.open(self.route("paper"))
        self.page.wait_for("document.querySelector('#paper-parts-body a.action[href$=\"/paper/read\"]')")
        self.page.click("document.querySelector('#paper-parts-body a.action[href$=\"/paper/read\"]')")
        self.drawn()
        self.page.evaluate("history.back()")
        self.page.wait_for("document.body.dataset.view === 'paper' && location.hash.endsWith('/paper')")

    def test_a_click_opens_the_panel_with_the_value_its_tag_holds_and_comment_sends_the_id(self):
        self.open(self.route("paper/read"))
        self.drawn()
        pinned = self.page.evaluate("[...document.querySelectorAll('#reading-article .sentence')].find((node) => "
                                    "node.textContent.includes('smoke run')).dataset.item")
        self.page.click(SENTENCE % pinned)
        self.page.wait_for("!document.getElementById('reading-panel').hidden")
        panel = self.page.evaluate("document.getElementById('reading-panel-body').innerText")
        self.assertIn("BASE_AUROC = %s" % reading_fixture.BASE_AUROC, panel)
        self.assertIn("t3-a1-f1", panel)
        self.page.evaluate(CATCH_CHAT)
        self.page.click("document.getElementById('reading-comment')")
        self.page.wait_for("document.getElementById('chat-text').value.startsWith('Comment on %s: ')" % pinned)
        self.page.evaluate("document.getElementById('chat-text').value += 'is this the CPU value?'")
        self.page.evaluate("document.getElementById('chat-form').requestSubmit()")
        self.page.wait_for("window.chatSent.length === 1")
        sent = self.page.evaluate("window.chatSent[0]")
        self.assertEqual((sent["item"], sent["view"]), (pinned, "paper"), "the reading view is Paper's, which the chat knows")

    def test_this_is_wrong_names_the_figure_and_an_item_link_lands_on_its_panel(self):
        self.open(self.route("F1"))
        self.page.wait_for("document.body.dataset.view === 'reading' && !document.getElementById('reading-panel').hidden")
        self.assertTrue(self.page.evaluate("location.hash.endsWith('/paper/read')"))
        panel = self.page.evaluate("document.getElementById('reading-panel-body').innerText")
        self.assertIn(reading_fixture.HONESTY_FINDING, panel)
        self.assertIn("paired lines", panel)
        self.page.click("document.getElementById('reading-wrong')")
        self.page.wait_for("document.getElementById('chat-text').value.startsWith('This is wrong (F1): ')")

    def test_the_view_keeps_to_the_phones_width_with_the_panel_as_a_bottom_sheet(self):
        self.page.screen(390, 844, mobile=True)
        self.open(self.route("paper/read"))
        self.drawn()
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390, json.dumps(self.shown()))
        self.page.click(SENTENCE % "results.s1")
        self.page.wait_for("!document.getElementById('reading-panel').hidden")
        box = self.page.evaluate("(() => { const box = document.getElementById('reading-panel').getBoundingClientRect(); "
                                 "return [Math.round(box.bottom), Math.round(box.width), innerHeight]; })()")
        self.assertEqual((box[0], box[1]), (box[2], 390), "a bottom sheet the width of the screen")
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390)
