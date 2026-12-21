# 151 - The dashboard checks Host, and four chat verbs need a card

**What to build:** A web page the owner has open cannot read the dashboard, and text the chat reads cannot start work, install software, raise the autonomy, or change the harness without the owner's Confirm.

**The Host header.** On the loopback bind a view needs no token (`_authorized`, `wayline/dashboard.py`: `require_token` is false), and no code reads `Host`. A page on another site can point its own domain at 127.0.0.1 (DNS rebinding), and the browser then lets it read every view and every download as if they were its own. The actions are safe: they need the token in a header.

- While the bind is the loopback (`requires_token` is false), a request whose `Host` is not `127.0.0.1:<port>` or `localhost:<port>` is refused with 403 and a line that names the address to use. That covers every GET: the views, the logs, the downloads, the site, and the static files. A missing `Host` is refused too.
- With a wide bind (`serve --bind`, or the project's `dashboard.bind`) the token is required on every request, and `Host` is not checked.
- `<port>` is the server's own. The tunnel `serve` prints forwards the same port at both ends, so it passes; a tunnel from another local port is refused, and the refusal prints the line that works.

**The four verbs.** The chat's session runs whatever its routing table records without asking, and reads documents other people wrote. Four of those verbs do more than record: `ticket add` puts work in the graph, with acceptance commands the harness runs; `tools install` installs software; `switch --autonomy` hands decisions to the decider; `evolve --apply` files the harness ticket that changes the harness.

- In `skills/wayline/SKILL.md`'s routing table (rows at lines 125, 126, 128, and 131) the four move to rows whose rule is `confirm`, apart from the verbs they shared a row with. "Requests for work" leaves the "Record without asking" list, and "Confirm first" names the four. `chat.chat_commands` and `denied_tools` read the table, so the session loses the four with it, and `chat.refusal` answers each with the line that it is a card's.
- `chat.CARD_ACTIONS` and `CARD_FIELDS` (`wayline/chat.py`), the `chat_reply` schema, the chat's prompt, and the labels in `dashboard/app.js` gain the four. `dashboard.ACTIONS` has `autonomy` already and gains the other three, each calling the verb's own function, whose checks still stand. A ticket's card shows its title, its touch set, and its acceptance commands as they will run.
- The table is also what a conversation in a terminal follows. There a `confirm` row is the owner's yes in the conversation, as it is for `wayline run`. The steps of `setup.md` and `evolve.md` that run these verbs (the software question, the autonomy when the owner lets the decider take the rest of the grill, a change record's harness ticket) say where that yes comes from: an answer to the question setup just asked is one.
- `docs/guide/talking.md` says which requests come back as a card.

**Blocked by:** None - can start immediately.

**Status:** ready-for-agent

**GitHub:** [#379](https://github.com/Bernaljp/wayline/issues/379) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 8 (the dashboard's exposure), 17 (talking with the project; the chat and its cards; the software decision); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] Over HTTP on the loopback bind, a GET of a view, a download, and a static file answers for `127.0.0.1:<port>` and `localhost:<port>` and is refused with 403 for any other `Host` and for none; on a wide bind the token decides, as now.
- [ ] In the chat, `wayline ticket add`, `tools install`, `switch --autonomy`, and `evolve --apply` are refused as commands, with their flags in any order, and `tools needs`, `tools show`, `feedback`, `evolve`, and the other `switch` settings still run.
- [ ] Each of the four comes back as a card, runs on Confirm through `ACTIONS`, and does nothing on Not now; a card whose arguments the verb refuses says why.
- [ ] A test holds the chat's cards, the `chat_reply` schema, and the table's confirmed rows to each other.
- [ ] The skill's reference files and the user guide agree with the table.
- [ ] `python -m unittest` passes.
