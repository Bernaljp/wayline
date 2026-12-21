# 148 - The graph draws at a readable size

**What to build:** A ticket's circle in the graph view has the same size on screen at 13 tickets and at 200, and the panel scrolls when the graph is wider than it.

`redrawGraph` (`dashboard/app.js:831`) builds its svg with a `viewBox` and no width, and `dashboard/style.css:627` holds it to `max-width: 100%` with `height: auto`, so the browser scales the whole drawing to the panel: the audit measured a circle at 136 px across with 13 tickets and at 12 px with 200, where its number cannot be read. The panel's `overflow-x: auto` (line 626) never has anything to scroll.

- **A width of its own.** The drawing carries an explicit width and height, one CSS pixel per unit of its `viewBox`, set after `trimCanvas` (`dashboard/app.js:777`) has cut the canvas to the drawing, and the `max-width` rule goes. A circle is then 38 px across (`NODE.r` is 19) at any count, at phone width too. The server's own drawing, which stands when the page cannot redraw it, gets the same from `dag.svg`.
- **The pitch as data.** `gridOf` (`dashboard/app.js:816`) guesses the column pitch from the smallest gap between two nodes. `dag.layout` centers each row (`wayline/dag.py`, `x0`), so two rows of which one holds an even and one an odd number of tickets are half a column apart, the guess comes out at half the pitch, and every gap in the redrawn graph doubles. `dag.svg` writes the column and row pitch it laid out on as data attributes of the svg, and `gridOf` reads them.
- **An unknown status.** `color[status[node]]` (`wayline/dag.py:133`) raises `KeyError` on a status the table lacks, and the whole graph is lost for one ticket. Such a node gets a neutral fill with a rule of its own in `dashboard/style.css`, in light and dark.

**Blocked by:** None - can start immediately. It blocks 149, which edits `dashboard/app.js` too.

**Status:** ready-for-agent

**GitHub:** [#376](https://github.com/Bernaljp/wayline/issues/376) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decision 8 (the dashboard's graph); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] In the browser, a circle measures the same at 13 tickets and at 200, at desktop and phone width, and the panel scrolls sideways at 200 while the page does not.
- [ ] A graph with a row of two tickets over a row of three draws neighbours one column apart, as one with rows of equal parity does.
- [ ] `dag.svg` carries the column and row pitch, and `app.js` guesses neither.
- [ ] A ticket with a status `dag.STATUS_COLOR` lacks is drawn in the neutral fill, and the other tickets are drawn as before.
- [ ] The showcase's recorded graph follows, and the CI screenshots show it.
- [ ] `python -m unittest` passes.
