"""The graph's size on screen (ticket 148), measured in a browser: a circle is as wide at 13 tickets as at 200, at a
desktop's width and a phone's, the panel scrolls sideways when the graph is wider than it and the page does not, and a
row of two over a row of three keeps its neighbours one column apart.
"""

import json
import unittest

from tests.test_routes_browser import CHROMIUM, RoutesTestCase
from wayline import dag

# A graph of `count` tickets in layers of 7, 6, 7, 6, ...: rows of alternating parity, each ticket under one above it.
def wide_graph(count):
    rows, nodes = [], list(range(count))
    index = 0
    while index < count:
        size = 7 if len(rows) % 2 == 0 else 6
        rows.append(nodes[index:index + size])
        index += size
    edges = [(above[min(i, len(above) - 1)], below[i]) for above, below in zip(rows, rows[1:]) for i in range(len(below))]
    return nodes, edges


def draw(nodes, edges):
    return dag.svg(nodes, edges, {node: "open" for node in nodes}, link="#ticket/%s")


# Draws the given server drawing as the page would and measures it, in one evaluation so a poll cannot replace it.
MEASURE = """((source) => {
  state.graphSource = source;
  showGraph();
  setTicketView('graph');
  const panel = document.getElementById('graph-body');
  const circles = [...panel.querySelectorAll('circle.ring')].map((circle) => circle.getBoundingClientRect());
  const centers = circles.map((box) => [Math.round(box.x + box.width / 2), Math.round(box.y + box.height / 2)]);
  return {
    diameter: circles.length ? circles[0].width : null,
    count: circles.length,
    panelScrolls: panel.scrollWidth > panel.clientWidth,
    pageWidth: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
    centers,
  };
})(%s)"""


@unittest.skipUnless(CHROMIUM, "no Chromium on this machine (set WAYLINE_CHROMIUM to one)")
class GraphSizeTest(RoutesTestCase):
    def measure(self, nodes, edges):
        self.open(self.route("run"))
        self.page.wait_for("document.body.dataset.view === 'run' && document.getElementById('graph-body').getClientRects().length > 0 || (document.body.dataset.view === 'run' && (setTicketView('graph'), true))")
        return self.page.evaluate(MEASURE % json.dumps(draw(nodes, edges)))

    def test_a_circle_is_as_wide_at_13_tickets_as_at_200_at_desktop_and_phone_width(self):
        for name, width, mobile in (("desktop", 1280, False), ("phone", 390, True)):
            self.page.screen(width, 844, mobile=mobile)
            with self.subTest(width=name):
                small = self.measure(*wide_graph(13))
                large = self.measure(*wide_graph(200))
                self.assertEqual(small["count"], 13)
                self.assertEqual(large["count"], 200)
                self.assertAlmostEqual(small["diameter"], 38, delta=1.5)
                self.assertAlmostEqual(large["diameter"], small["diameter"], delta=0.5)

    def test_the_panel_scrolls_sideways_at_200_tickets_and_the_page_does_not(self):
        self.page.screen(390, 844, mobile=True)
        large = self.measure(*wide_graph(200))
        self.assertTrue(large["panelScrolls"], json.dumps(large)[:300])
        self.assertLessEqual(large["pageWidth"], large["viewport"])

    def test_a_row_of_two_over_a_row_of_three_keeps_its_neighbours_one_column_apart(self):
        self.page.screen(1280, 844)
        nodes, edges = [0, 1, 2, 3, 4], [(0, 2), (1, 3), (1, 4)]
        # Layer 0 holds two, layer 1 holds three: centered, the two rows are half a column apart.
        gap = lambda row: [b[0] - a[0] for a, b in zip(row, row[1:])]
        centers = sorted(self.measure(nodes, edges)["centers"], key=lambda c: (c[1], c[0]))
        top, bottom = centers[:2], centers[2:]
        self.assertEqual(set(gap(top) + gap(bottom)), {44 + 40}, "one column of the redrawn graph")


if __name__ == "__main__":
    unittest.main()
