# 149 - The header says what the run is doing

**What to build:** The owner reads in the first line of any view whether the project's run is running, paused, or ended, and can pause or resume it from there.

Today that takes a visit to the Run view: the pause shows as one value among the overview's fields (`dashboard/app.js:556`), pausing and resuming are two buttons side by side in the controls (`dashboard/index.html:279`), both live whatever the state, and whether a run is live shows only on the projects page. What every view does show is a line about the page itself: "transport: polling, 2 s for the tail and 5 s for the views. Add ?transport=sse to compare." (`dashboard/index.html:44`, written at `dashboard/app.js:1608`).

- **One sentence.** Every view of a project opens, in the header, with one sentence from what the server knows: running, paused, ended, or not started; since when; how many workers are running; and for an end, its reason in words. The state exists already as `run_state` in `dashboard_views.project_summary` (`wayline/dashboard_views.py:967`), and the projects page already puts it in words (`runStateLine`, `dashboard/app.js`); a run the journal has open with no conductor holding the project is said as that, not as running. The projects page keeps a line per project.
- **Three pauses, named apart.** The owner's own pause; a usage window's, with when it resets; and a refused login's. The replay keeps no time for the owner's pause (`paused_by_owner` is a boolean), so the view reads it from the `control` event.
- **One toggle.** One button, reading "pause" while the owner has not paused and "resume" while they have, replaces the two in the controls and stands beside the sentence. `resume` lifts the owner's pause only, so the button never offers to lift a window's or a login's.
- **The banner.** While any pause stands, a banner under the header says which one, since when, until when if that is known, and what still goes on (running workers finish, jobs run).
- **The transport line goes.** `?transport=sse` works as before and says nothing on the page.

It reads at phone width without a sideways scroll, in light and dark, and a screen reader hears a change of state once.

**Blocked by:** 148 - The graph draws at a readable size (both edit `dashboard/app.js`). It blocks 150.

**Status:** ready-for-agent

**GitHub:** [#377](https://github.com/Bernaljp/wayline/issues/377) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 5 (the pause, `control` events), 8 (the dashboard's views and actions), 17 (the dashboard's five routed views); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] Over HTTP against fixture ledgers, the view's data gives the state, since when, and the running workers for a run that is running, paused by the owner, paused on a window, paused on the login, ended, never started, and open with no conductor.
- [ ] In the browser, each project view opens with the sentence; the toggle reads "pause" or "resume" by the owner's pause, posts the action, and changes on the next poll.
- [ ] The banner shows for each of the three pauses and goes when it ends; under a window's pause the toggle does not offer to resume.
- [ ] No page text names the transport.
- [ ] The user guide's `docs/guide/run.md` and the spec's dashboard decision describe the header; the showcase follows.
- [ ] `python -m unittest` passes.
