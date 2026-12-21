# 150 - A failed ticket says why, and tickets have addresses

**What to build:** The page of a ticket that failed opens with why it failed, and every ticket and log has a link that can be sent, reloaded, and left with Back.

`renderTicket` (`dashboard/app.js:1156`) opens with the frontmatter's fields and then the whole ticket body. The reason of a failure is in the journal (`ticket_failed`: `reason` and `next`) and the command that failed is in the `acceptance` event's `results`, and `dashboard.ticket_view` (`wayline/dashboard.py:631`) sends neither; it sends a reason only for a ticket that is `needs_human`. In its place the page prints the attempt's `result.json` from the session directory, all twenty keys of it cut to a row each (`resultFields`, `dashboard/app.js:1210`). `openTicket` and `openLog` change the page and not the address, so Back leaves the project's Run view altogether, a reload loses the ticket, and there is nothing to link to.

- **Why it failed, first.** `ticket_view` gives the last failure: the attempt, the reason, what the escalation did next, and, when an acceptance check failed, the command, its exit code, and the end of its output. The page shows it above everything else while the ticket's latest attempt is the one that failed. A ticket that failed earlier and went on shows it lower down, as history.
- **The raw dump goes.** The latest result is the worker's `summary`, its `blocked_on` when set, and the files it wrote, in words. The session logs stay as links to their own pages.
- **Addresses.** `#/<project>/ticket/<id>` is the ticket's page and `#/<project>/log/<kind>/<id>` a log's, a session's id keeping its slashes (`3/1/resume-1`). `parseRoute` (`dashboard/app.js:2216`) reads both, as it reads `paper/read` since ticket 141; today the first one looks up an item named `ticket` and finds none. Every way of opening a ticket or a log goes through its route, so Back returns to the board or the graph as it was left, and from a log to its ticket. The item link `#/<project>/3`, which a notice carries, still opens the ticket in the viewer. The tick's log is no project's and keeps its button.

**Blocked by:** 149 - The header says what the run is doing (both edit `dashboard/app.js`).

**Status:** ready-for-agent

**GitHub:** [#378](https://github.com/Bernaljp/wayline/issues/378) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 2 (the `ticket_failed` and `acceptance` events), 8 (the ticket pages and the log tail), 17 (the dashboard's routes and item links); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] `GET /api/projects/<id>/tickets/<id>` gives the last failure with its reason, its next step, and the failed command with its exit code and output's end, for a ticket failed by acceptance, by a verdict, and by its worker; and none for a ticket that never failed.
- [ ] In the browser, a failed ticket's page shows the reason and the command above the fields, and no page prints a key-by-key `result.json`.
- [ ] `#/<project>/ticket/3` and `#/<project>/log/session/3/1/resume-1` open their pages on a fresh load; Back from a ticket opened on the board returns to the board, and Back from a log returns to its ticket.
- [ ] An id that names no ticket or log says so, with a link to the board.
- [ ] The showcase serves the new routes, and its `COVERAGE` names them.
- [ ] `python -m unittest` passes.
