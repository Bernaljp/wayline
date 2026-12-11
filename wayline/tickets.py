"""Ticket files and `graph.json` (Implementation Decisions 2).

A ticket is `research/tickets/NN-slug.md`: the frontmatter of BRIEF 8.2 in the flat YAML subset
the `frontmatter` module reads and writes, then a markdown body. `NN` is the ticket's id, so the
file name and the frontmatter cannot disagree.

`graph.json` is regenerated from `tickets/` by code and is the only thing the conductor schedules
from; it holds the scheduling fields of Implementation Decisions 2 and nothing else. An
`os.scandir` snapshot of `tickets/` is stored beside them, so a regeneration that would change
nothing is skipped and `graph.json` stays byte-identical between waves.

The graph's `difficulty` is the effective one: a `pinned_difficulty` set by the human wins over
the ticket's own difficulty, because the conductor picks the model from the graph and escalation
never changes a pin.
"""

import json
import os
import re
from pathlib import Path

from wayline.frontmatter import FrontmatterError, dump_document, load_document
from wayline.jsonschema import ValidationError, check, load_schema
from wayline.ledger import Ledger

__all__ = [
    "TicketError", "RESEARCH", "TICKETS", "GRAPH", "SCHEDULING_FIELDS", "STATUSES", "SATISFIED",
    "WRITING", "VERIFIER", "SCOPE_DOWN_ORIGIN", "is_scope_down",
    "DECISION", "DRAWING", "PLANNER", "DOSSIER", "HARNESS", "HARDEST", "RESULT_HEADING", "works_in_the_harness", "DOCS", "DOCS_BUILD", "machine_acceptance",
    "slug", "filename", "relative_path", "next_id", "parse_ticket", "read_ticket", "read_tickets", "write_ticket",
    "snapshot", "attempts_from_events", "build_graph", "read_graph", "refresh_graph", "answered_graph", "answers_applied",
    "answered_entry", "frontier", "holds", "open_decisions", "is_open_decision", "paused_by", "by_status", "empty_graph", "tickets_dir",
    "with_result", "with_result_note", "result_notes", "ANSWER_HEADING", "SUPERSEDED_ANSWER_HEADING", "section", "answer_section", "with_answer", "retire_answer",
    "touch_problem", "touches_problems", "keeps_code", "CODE_KIND", "CODE_DIR", "OUTSIDE_CODE", "STILL_TO_RUN", "move_paths",
    "code_tickets_outside",
]

RESEARCH = "research"
TICKETS = "tickets"
GRAPH = "graph.json"

# The scheduling fields of Implementation Decisions 2, in the spec's order.
SCHEDULING_FIELDS = (
    "id", "kind", "status", "difficulty", "blocked_by", "blocking", "human_only",
    "touches", "resources", "role", "skills", "attempt",
)

STATUSES = ("open", "running", "done", "accepted", "failed", "blocked", "needs_human", "parked")
# A blocker stops holding its dependents when it is done or accepted (the glossary's frontier).
SATISFIED = ("done", "accepted")
# The kind whose open tickets pause their subgraph, and the difficulty whose blockers need a verdict.
DECISION = "decision"
HARNESS = "harness"
# The kind code opens at a rest point, one ticket per changed result (decision 17; ticket 100): `wayline.drawings.KIND`.
DRAWING = "drawing"
# `proposed_by` of the planner's decision tickets and of the confirmation a cut of the graph opens; none of them holds a
# drawing ticket (ticket 136) or a scope-down (ticket 137).
PLANNER = "planner"
# What makes a ticket a run-end gate's scope-down (decision 17; ticket 103; `is_scope_down`), which the run's end waits on
# and no question of the planner's holds (ticket 137). Its kind: `wayline.sections.WRITING`.
WRITING = "writing"
# Its author: the verifier role, `wayline.gates.VERIFIER`, which files it on a failed gate.
VERIFIER = "verifier"
# Its origin's prefix: one of the general report's claims or its kill argument, `wayline.provenance.REPORT_PATH` and `#`.
SCOPE_DOWN_ORIGIN = "research/REPORT.md#"
# The kind the conductor runs as a promotion through absorb, with no worker session (decision 17; ticket 98).
DOSSIER = "dossier"
# The kind the surveyor runs, on its own tier, searching the literature (decision 17; ticket 99).
LIT = "lit"
HARDEST = 5
# The kind whose acceptance always includes the documentation site's machine checks (decision 13).
DOCS = "docs"
DOCS_BUILD = "wayline docs build"
# The kind whose touch set goes under `code/`, the folder the code repository is cut from (decision 17).
CODE_KIND = "code"
CODE_DIR = "code"
# The words a code ticket's touch-set refusal outside `code/` opens with, which the planner's cut reads back (ticket 132).
OUTSIDE_CODE = "is not under code/"
# The tickets a move of the project's code under `code/` rewrites, and the ones a refused touch set sends back to the
# planner: those that may still run (ticket 132). A done ticket is history; a parked one waits on a later cut.
STILL_TO_RUN = ("open", "blocked", "failed")
# A criterion that already runs the build, however it is spelled (`--offline`, after a `cd`), is not doubled.
_RUNS_DOCS_BUILD = re.compile(r"(?:^|[\s;&|(/])wayline\s+docs\s+build\b")

# The heading the ledger appends an attempt's result under (Implementation Decisions 2).
RESULT_HEADING = "## Result"
# The heading an answer to a decision ticket is written under, by a person or by `wayline answer`.
ANSWER_HEADING = "## Answer"
# What a rerun renames that heading to: the old answer stays in the file and stops being the answer.
SUPERSEDED_ANSWER_HEADING = "## Superseded answer"

_FILENAME_RE = re.compile(r"(\d+)-([a-z0-9][a-z0-9-]*)\.md\Z")
# The origin of a harness ticket filed for a global change record: it names the branch of the harness repository it works on.
_GLOBAL_CHANGE_RE = re.compile(r"^change [0-9]{3}-[a-z0-9-]+: evolve/[0-9]{3}-[a-z0-9-]+\Z")
_SLUG_MAX = 48


class TicketError(ValueError):
    """A ticket file the harness cannot use: bad frontmatter, a name that disagrees with the id, a cycle."""


# --- names -----------------------------------------------------------------------------------


def slug(title):
    """The file-name half of `NN-slug.md`: lowercase words joined by single dashes."""
    text = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if len(text) > _SLUG_MAX:
        text = text[:_SLUG_MAX].rstrip("-")
    if not text:
        raise TicketError("title %r has no characters a slug can be built from" % (title,))
    return text


def filename(ticket):
    """`NN-slug.md` for a ticket's frontmatter."""
    return "%02d-%s.md" % (ticket["id"], slug(ticket["title"]))


# --- reading ---------------------------------------------------------------------------------


def parse_ticket(text, source=None):
    """Parse one ticket file into `(frontmatter, body)`, validating the frontmatter."""
    where = str(source) if source else "ticket"
    try:
        fields, body = load_document(text)
    except FrontmatterError as failure:
        raise TicketError("%s: %s" % (where, failure)) from None
    try:
        check(fields, load_schema("ticket"), name=where)
    except ValidationError as failure:
        raise TicketError(str(failure)) from None
    return fields, body


def read_ticket(path):
    """Read one `tickets/NN-slug.md`; the leading number must be the ticket's id."""
    path = Path(path)
    fields, body = parse_ticket(path.read_text(encoding="utf-8"), source=path)
    match = _FILENAME_RE.match(path.name)
    if not match:
        raise TicketError("%s: a ticket file is named NN-slug.md (digits, a dash, a lowercase slug)" % path)
    if int(match.group(1)) != fields["id"]:
        raise TicketError("%s: the file name says ticket %d, the frontmatter says %d" % (path, int(match.group(1)), fields["id"]))
    return fields, body


def tickets_dir(project):
    """`<project>/research/tickets`."""
    return Path(project) / RESEARCH / TICKETS


def works_in_the_harness(ticket):
    """Whether a harness ticket works on a branch of the harness repository: a global change record's (ticket 45).

    Its origin names the branch, `change <id>: evolve/<id>`. Such a ticket closes `done` without an
    integration into the project and earns no verdict here, because the owner reads the branch before
    merging it; the conductor's restart and the tick both ask this, so neither counts it as work owed.
    """
    return (ticket or {}).get("kind") == HARNESS and bool(_GLOBAL_CHANGE_RE.match(str((ticket or {}).get("origin") or "")))


def is_scope_down(ticket):
    """Whether a ticket is a scope-down a run-end gate filed on the general report (decision 17; ticket 103): a `writing`
    ticket the verifier proposed, whose origin is one of the report's claims or its kill argument. `wayline.run_end`
    reads it as its own; a graph entry carries `scope_down` for it (ticket 137)."""
    ticket = ticket or {}
    return (ticket.get("kind") == WRITING and ticket.get("proposed_by") == VERIFIER
            and str(ticket.get("origin") or "").startswith(SCOPE_DOWN_ORIGIN))


def machine_acceptance(ticket):
    """The Type-A commands a ticket is accepted by: its own `acceptance.machine`, and for a `docs` ticket the site's checks.

    `wayline docs build` is appended to every `docs` ticket that does not already name it, so a site that
    fails a check returns the ticket with the list whatever criteria the planner wrote. The plan-time
    check that no criterion passes at the base commit reads the planner's own criteria, not this: the
    build of a site that already passes says nothing about the new work.
    """
    commands = list(((ticket or {}).get("acceptance") or {}).get("machine") or [])
    if (ticket or {}).get("kind") == DOCS and not any(_RUNS_DOCS_BUILD.search(str(command)) for command in commands):
        commands.append(DOCS_BUILD)
    return commands


def touch_problem(touch, project, kind=None):
    """Why a touch set entry is not a path under the project, or None when it is one.

    Absolute paths, `..`, and the whole project are refused, and so is anything under `research/`,
    which only code writes (decision 1): the touch-set hook denies it whatever the touch set says, so
    a ticket naming it could never be done. A `code` ticket's entries go under `code/`, which the code
    repository is cut from (decision 17), in a project that keeps one (`keeps_code`). The planner's
    tickets, a gate's scope-downs, and the tickets admitted from proposals are all checked by this one rule.
    """
    text = str(touch or "").strip()
    if not text:
        return "is empty"
    if text.startswith("/") or text.startswith("~"):
        return "is not a path under the project"
    parts = [part for part in text.replace("\\", "/").split("/") if part not in ("", ".")]
    if ".." in parts:
        return "leaves the project"
    if not parts:
        return "names the whole project"
    root = Path(project).resolve()
    if not (root / text).resolve().is_relative_to(root):
        return "resolves outside the project"
    if parts[0] == RESEARCH:
        return "is under research/, which the ledger alone writes"
    if kind == CODE_KIND and parts[0] != CODE_DIR and keeps_code(project):
        # Said so that the planner cuts within the rule (ticket 132): on the toy's live run a refused re-cut became a
        # human-only ask of how the project's code gets under code/, a question setup settles, never a run.
        return ("%s, where everything the code repository publishes lives: cut it as `%s/%s`; where the project's code "
                "lies was settled at setup, so it is not a question for a decision ticket" % (OUTSIDE_CODE, CODE_DIR, "/".join(parts)))
    return None


def keeps_code(project):
    """Whether the project keeps a code repository: `code/` exists, or `harness.json` records the setup question's answer.

    Intake's absorption makes `code/`, and setup's code repository question writes `code_repository`; a project whose
    owner answered "no code repository yet" keeps its own paths. An answer for a project whose code lay outside `code/`
    moved it there first (ticket 132), so a project keeping a code repository has its code under `code/`.
    """
    root = Path(project)
    if (root / CODE_DIR).is_dir():
        return True
    try:
        harness = json.loads((root / "harness.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(harness, dict) and bool(harness.get("code_repository"))


def move_paths(project, moved_path, moved_command, write=True):
    """Rewrite the tickets still to run (`STILL_TO_RUN`, decision tickets aside) to the paths a move of the project's code
    under `code/` gave them (ticket 132): each touch set entry and context pack entry through `moved_path(path)`, each
    machine criterion through `moved_command(command)`. Returns the ids it changed, sorted; `write=False` changes
    nothing and says which it would. The counterpart of `objectives.move_commands` in the same step."""
    ledger = Ledger(project)
    changed = []
    with ledger.lock():
        for fields in read_tickets(project):
            if fields.get("kind") == DECISION or fields.get("status") not in STILL_TO_RUN:
                continue
            moved = dict(fields)  # only the fields the ticket holds: an absent one is never added
            for key in ("touches", "context_pack"):
                if fields.get(key):
                    moved[key] = [moved_path(entry) for entry in fields[key]]
            if (fields.get("acceptance") or {}).get("machine"):
                moved["acceptance"] = dict(fields["acceptance"], machine=[moved_command(command) for command in fields["acceptance"]["machine"]])
            if moved == fields:
                continue
            changed.append(fields["id"])
            if write:
                write_ticket(ledger, moved, read_ticket(tickets_dir(project) / filename(fields))[1])
        if write and changed:
            refresh_graph(project, ledger=ledger, force=True)
    return sorted(changed)


def code_tickets_outside(project):
    """The code tickets still to run whose touch set the rule refuses now (writing outside `code/` in a project keeping a
    code repository): the cut graph goes back to the planner when this is not empty. Code's reading, never the
    session's (ticket 132)."""
    return sorted(fields["id"] for fields in read_tickets(project)
                  if fields.get("kind") == CODE_KIND and fields.get("status") in STILL_TO_RUN
                  and touches_problems(fields.get("touches"), project, CODE_KIND))


def touches_problems(touches, project, kind=None):
    """`["the touch set entry `x` <why>", ...]` for every entry of `touches` that `touch_problem` refuses."""
    return ["the touch set entry `%s` %s" % (touch, problem)
            for touch in touches or () for problem in [touch_problem(touch, project, kind)] if problem]


def relative_path(ticket):
    """`research/tickets/NN-slug.md`: where one ticket lives, relative to its project.

    The layout is this module's, so its spelling is too. A caller that needs the path to put in
    a prompt or a record should not have to rebuild it out of the pieces.
    """
    return "%s/%s/%s" % (RESEARCH, TICKETS, filename(ticket))


def read_tickets(project):
    """Every ticket of a project, by id; raises TicketError on a duplicate id or an unknown blocker."""
    directory = tickets_dir(project)
    tickets = {}
    if directory.is_dir():
        for path in sorted(directory.glob("*.md")):
            fields, _ = read_ticket(path)
            if fields["id"] in tickets:
                raise TicketError("ticket %d is defined twice under %s" % (fields["id"], directory))
            tickets[fields["id"]] = fields
    for ticket in tickets.values():
        for blocker in ticket["blocked_by"]:
            if blocker == ticket["id"]:
                raise TicketError("ticket %d blocks itself" % ticket["id"])
            if blocker not in tickets:
                raise TicketError("ticket %d is blocked by %d, which does not exist" % (ticket["id"], blocker))
    return [tickets[key] for key in sorted(tickets)]


def next_id(project):
    """The lowest free ticket id: one past the highest `NN` under `tickets/`, or 1 when there is none.

    The file names answer this rather than the frontmatters, because a ticket a planner left
    half-written still holds its number, and two tickets given one id is not recoverable.
    """
    highest = 0
    directory = tickets_dir(project)
    if directory.is_dir():
        for path in directory.glob("*.md"):
            match = _FILENAME_RE.match(path.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1


def result_notes(result):
    """The lines of a result the ticket body keeps beside its summary, one short sentence each, or an empty list.

    A worker may return proposals and goal progress before the tickets that act on them exist (37
    and 39). They are written into the ticket body and said aloud rather than dropped, because a
    proposal nobody ever sees is worse than one that waits. A decision request is written here too,
    though the conductor opens a decision ticket for it (ticket 35), so the body of the ticket that
    asked says what its attempt asked.
    """
    notes = []
    progress = result.get("goal_progress")
    if progress:
        notes.append("reported %s = %s" % (progress.get("metric"), progress.get("value")))
    proposals = result.get("proposals") or []
    if proposals:
        notes.append("proposed %s (admission decides what joins the graph)"
                     % ", ".join("%s (%s)" % (item.get("title"), item.get("kind")) for item in proposals))
    requests = result.get("decision_requests") or []
    if requests:
        notes.append("asked %s" % "; ".join(item.get("question", "") for item in requests))
    return notes


def with_result(body, attempt, result):
    """The ticket body with this attempt's `## Result` section appended (Implementation Decisions 2)."""
    lines = ["### Attempt %d" % attempt, "",
             (result.get("summary") or "").strip() or "(the result carried no summary)"]
    for key, label in (("outputs_written", "Wrote"), ("commands_run", "Ran"), ("jobs", "Jobs")):
        items = result.get(key) or []
        if items:
            lines.extend(["", "%s: %s" % (label, ", ".join("`%s`" % item for item in items))])
    # The passages it returned for the paper's sections (decision 17), which a verdict on a writing ticket reads here.
    passages = [item for item in result.get("passages") or [] if isinstance(item, dict)]
    if passages:
        lines.extend(["", "Passages:", ""])
        for item in passages:
            where = "%s, %s%s" % (item.get("section"), " ".join(str(item.get("heading") or "").split()),
                                  ", replacing %s" % item["replaces"] if item.get("replaces") else "")
            lines.append("- %s: %s" % (where, " ".join(str(item.get("text") or "").split())))
    # The rule from code to Methods (ticket 107): the reasons, with the values and defaults code filled, and what the
    # worker says is not a method, which the verdict on the ticket judges here.
    parameters = [item for item in result.get("parameters") or [] if isinstance(item, dict)]
    if parameters:
        lines.extend(["", "Parameters:", ""])
        for item in parameters:
            value = " = %s" % item["value"] if item.get("value") is not None else ""
            default = " (default %s)" % item["default"] if item.get("default") is not None else ""
            where = " at `%s:%s`" % (item["path"], item["line"]) if item.get("path") and item.get("line") else ""
            lines.append("- `%s` `%s`%s%s%s: %s" % (item.get("method"), item.get("name"), value, default, where,
                                                     " ".join(str(item.get("reason") or "").split())))
    not_methods = [item for item in result.get("not_methods") or [] if isinstance(item, dict)]
    if not_methods:
        lines.extend(["", "Not methods:", ""])
        lines.extend("- `%s`: %s" % (item.get("name"), " ".join(str(item.get("why") or "").split())) for item in not_methods)
    for note in result_notes(result):
        lines.extend(["", note[0].upper() + note[1:] + "."])
    return with_result_note(body, lines)


def with_result_note(body, lines):
    """The ticket body with `lines` appended under its `## Result` section, the heading added once.

    What a verdict has to say about an attempt belongs here and not only in the journal: this
    file is the human view of the ticket, and the prompt of the attempt that follows is
    assembled from it.
    """
    text = body.rstrip("\n")
    if "\n" + RESULT_HEADING + "\n" not in text + "\n":
        lines = [RESULT_HEADING, ""] + list(lines)
    return text + "\n\n" + "\n".join(lines) + "\n"


def section(body, heading):
    """The text under the first line of a ticket body that is `heading`, up to the next heading of level one or two; None without one."""
    lines = body.split("\n")
    for index, line in enumerate(lines):
        if line.strip() != heading:
            continue
        taken = []
        for rest in lines[index + 1:]:
            if rest.startswith("## ") or rest.startswith("# "):
                break
            taken.append(rest)
        return "\n".join(taken).strip() or None
    return None


def answer_section(body):
    """The text under a ticket body's `## Answer` heading, up to the next heading of its level; None without one."""
    return section(body, ANSWER_HEADING)


def with_answer(body, text):
    """The ticket body with `text` appended under an `## Answer` heading (decision 2)."""
    return body.rstrip("\n") + "\n\n" + ANSWER_HEADING + "\n\n" + text.strip() + "\n"


def retire_answer(body):
    """The ticket body with every `## Answer` heading renamed `## Superseded answer`, the text under it kept.

    A rerun of a decision ticket asks its question again, so the answer it was given stops being
    its answer without being deleted: the file keeps the history, and the next answer is the one
    written under a new `## Answer` heading.
    """
    return "\n".join(SUPERSEDED_ANSWER_HEADING if line.strip() == ANSWER_HEADING else line
                     for line in body.split("\n"))


def write_ticket(ledger, fields, body=""):
    """Write `tickets/NN-slug.md` through the ledger; returns the path written."""
    if not isinstance(ledger, Ledger):
        ledger = Ledger(ledger)
    check(fields, load_schema("ticket"), name="ticket %s" % fields.get("id"))
    if body and not body.startswith("\n"):
        body = "\n" + body
    return ledger.write_markdown(TICKETS + "/" + filename(fields), dump_document(fields, body))


# --- the graph -------------------------------------------------------------------------------


def snapshot(project):
    """An `os.scandir` snapshot of `tickets/`: file name to `[size, mtime_ns]`, in name order."""
    directory = tickets_dir(project)
    seen = {}
    try:
        entries = list(os.scandir(directory))
    except (FileNotFoundError, NotADirectoryError):
        return seen
    for entry in entries:
        if not entry.name.endswith(".md") or not entry.is_file():
            continue
        info = entry.stat()
        seen[entry.name] = [info.st_size, info.st_mtime_ns]
    return {name: seen[name] for name in sorted(seen)}


def attempts_from_events(events):
    """The attempt counter per ticket, from the `ticket_launched` events of the journal."""
    attempts = {}
    for event in events or ():
        if event.get("event") != "ticket_launched":
            continue
        payload = event.get("payload") or {}
        identifier, attempt = payload.get("ticket"), payload.get("attempt")
        if isinstance(identifier, int) and isinstance(attempt, int):
            attempts[identifier] = max(attempts.get(identifier, 0), attempt)
    return attempts


def _entry(ticket, attempt):
    pinned = ticket.get("pinned_difficulty")
    entry = {
        "id": ticket["id"],
        "kind": ticket["kind"],
        "status": ticket["status"],
        "difficulty": ticket["difficulty"] if pinned is None else pinned,
        "blocked_by": list(ticket["blocked_by"]),
        "blocking": ticket.get("blocking"),
        "human_only": bool(ticket.get("human_only", False)),
        "touches": list(ticket["touches"]),
        "resources": ticket.get("resources"),
        "role": ticket["role"],
        "skills": list(ticket.get("skills") or []),
        "attempt": attempt,
    }
    if ticket.get("software"):
        entry["software"] = list(ticket["software"])  # the tools it needs before it is launchable (decision 17; ticket 82)
    if ticket["kind"] == DECISION and ticket.get("proposed_by"):
        entry["proposed_by"] = ticket["proposed_by"]  # whose question it is: the planner's holds no drawing ticket (ticket 136)
    if is_scope_down(ticket):
        entry["scope_down"] = True  # the run-end gates', which the run's end waits on: no planner's question holds it (ticket 137)
    return entry


def empty_graph():
    """The graph of a project with no tickets; what `init` lays down."""
    return {"snapshot": {}, "tickets": []}


def build_graph(tickets, attempts=None, snap=None):
    """The graph for a list of ticket frontmatters; raises TicketError on a blocking cycle."""
    attempts = attempts or {}
    entries = [_entry(ticket, attempts.get(ticket["id"], 0)) for ticket in tickets]
    _check_acyclic(entries)
    return {"snapshot": dict(snap or {}), "tickets": entries}


def _check_acyclic(entries):
    """Depth-first over `blocked_by`; a cycle would starve the frontier without a word."""
    blockers = {entry["id"]: entry["blocked_by"] for entry in entries}
    OPEN, CLOSED = 1, 2
    state = {}
    for start in blockers:
        if state.get(start) == CLOSED:
            continue
        state[start] = OPEN
        stack = [(start, iter(blockers[start]))]
        while stack:
            node, children = stack[-1]
            descended = False
            for child in children:
                if child not in blockers or state.get(child) == CLOSED:
                    continue
                if state.get(child) == OPEN:
                    raise TicketError("the blocking edges form a cycle through ticket %d" % child)
                state[child] = OPEN
                stack.append((child, iter(blockers[child])))
                descended = True
                break
            if not descended:
                state[node] = CLOSED
                stack.pop()


# What every reader of a stored graph indexes without looking first; an entry missing one of
# these is not a graph entry, however well-formed the JSON around it is.
_REQUIRED_ENTRY_FIELDS = ("id", "kind", "status", "blocked_by")


def read_graph(project):
    """The stored `graph.json`, or None when it is missing, unreadable, or not a graph.

    A file a hand or a crash left half-written must not reach the frontier computation, which
    indexes these fields: None here means "regenerate", and every caller handles it.
    """
    try:
        graph = Ledger(project).read_json(GRAPH)
    except (OSError, ValueError):
        return None
    if not isinstance(graph, dict) or not isinstance(graph.get("tickets"), list):
        return None
    if not isinstance(graph.get("snapshot", {}), dict):
        return None
    for entry in graph["tickets"]:
        if not isinstance(entry, dict) or any(field not in entry for field in _REQUIRED_ENTRY_FIELDS):
            return None
        if not isinstance(entry["id"], int) or not isinstance(entry["blocked_by"], list):
            return None
    return graph


def refresh_graph(project, ledger=None, events=None, force=False, write=True):
    """Regenerate `graph.json` from `tickets/` when the snapshot or the attempts changed.

    Returns `(graph, regenerated)`. Nothing is written when the result would be what is already
    stored, so a status that changes nothing leaves the file byte-identical.

    `write=False` computes the same graph and writes nothing, which is how the dashboard reads a
    project: a view polled every few seconds must not take the ledger's lock to rewrite a file the
    conductor owns. `regenerated` then means the stored file is stale, not that it was rewritten.
    """
    ledger = ledger or Ledger(project)
    stored = read_graph(project)
    current = snapshot(project)
    attempts = attempts_from_events(events) if events is not None else None
    if stored is not None and not force:
        stored_attempts = {entry["id"]: entry.get("attempt", 0) for entry in stored["tickets"]}
        if stored.get("snapshot") == current and (attempts is None or attempts == _without_zeros(stored_attempts)):
            return stored, False
        if attempts is None:
            attempts = stored_attempts
    graph = build_graph(read_tickets(project), attempts or {}, current)
    if stored == graph:
        return stored, False
    if write:
        ledger.write_json(GRAPH, graph)
    return graph, True


def answered_graph(project, events, ledger=None, write=False):
    """`refresh_graph` with the journal's answers applied (`answers_applied`): the graph every view reads (ticket 131).

    `status` and the dashboard show the frontier and the open decision tickets from this (and `ACCOUNT.md` reads ticket
    files through `answered_entry`, the same rule), so a `decision` journaled with no conductor running makes its ticket
    done in each of them at once. What is written, with `write`, is the graph of the ticket files alone, as before:
    their statuses are the conductor's to change.
    """
    from wayline import replay  # replay reads pacing, which reads the schedule, which reads this module

    graph, regenerated = refresh_graph(project, ledger=ledger, events=events, write=write)
    return answers_applied(graph, replay.replay(events).answers), regenerated


def _without_zeros(attempts):
    """`attempts_from_events` omits a ticket never launched; a stored graph writes it as 0."""
    return {key: value for key, value in attempts.items() if value}


# --- views over the graph --------------------------------------------------------------------


def by_status(graph):
    """Ticket ids per status, in the status order of Implementation Decisions 2."""
    counts = {status: [] for status in STATUSES}
    for entry in graph["tickets"]:
        counts.setdefault(entry["status"], []).append(entry["id"])
    return counts


def frontier(graph):
    """Open tickets whose blockers are done or accepted (the glossary's frontier), by id.

    Wave step 7 of Implementation Decisions 5 states the two rules that narrow it further:

    - A difficulty-5 blocker counts only when it is `accepted`, not merely `done` (BRIEF 8.4: the
      hardest work is depended on only after a verifier has passed it, never on its own say-so).
      The difficulty read is the graph's effective one, so a `pinned_difficulty` of 5 counts too.
    - An open decision ticket pauses what it holds: with `blocking: subgraph` every ticket that
      waits on it, however far down the blocking edges; with `blocking: all` everything (`holds`)
      but, under the planner's, the drawing tickets (ticket 136). Both
      leave the decision tickets themselves in the frontier, because a paused project must still
      be able to answer the question that paused it (the owner answers one, or under autonomy
      `autonomous` the decider of ticket 31 answers one that is not human-only). A decision ticket
      is open until it is `done`, `accepted`, or `parked`; the conductor marks an answered one
      `done` at its next wave (ticket 35).
    """
    entries = graph["tickets"]
    by_id = {entry["id"]: entry for entry in entries}
    ready = [entry for entry in entries
             if entry["status"] == "open"
             and all(_blocker_satisfied(by_id.get(blocker)) for blocker in entry["blocked_by"])]
    pending = [entry for entry in entries if is_open_decision(entry)]
    everything = [entry for entry in pending if entry.get("blocking") == "all"]
    if everything:
        ready = [entry for entry in ready if not any(holds(decision, entry) for decision in everything)]
    else:
        paused = _paused_by(entries, [entry for entry in pending if entry.get("blocking") == "subgraph"])
        ready = [entry for entry in ready if entry["id"] not in paused or entry["kind"] == DECISION]
    return sorted(ready, key=lambda entry: entry["id"])


def holds(decision, entry):
    """Whether an open decision ticket with `blocking: all` holds this ticket out of the frontier.

    It holds every ticket but the decision tickets, which stay so the question can be answered; and a decision the
    planner wrote, or the confirmation a cut of the graph opened (`proposed_by: planner`), does not hold a drawing
    ticket either: the drawing tickets code opened at a rest point are code's, and the paper order waits on them (ticket 136).
    Nor does it hold a run-end gate's scope-down, which the run's end waits on (ticket 137). Every other decision, the
    owner's or code's own asks, holds both too.
    """
    if entry["kind"] == DECISION:
        return False
    spared = entry["kind"] == DRAWING or bool(entry.get("scope_down"))
    return not (spared and decision.get("proposed_by") == PLANNER)


def _blocker_satisfied(blocker):
    """Whether a blocker holds its dependents no longer; an unknown id holds them (read_tickets refuses one)."""
    if blocker is None:
        return False
    if blocker.get("difficulty") == HARDEST:
        return blocker["status"] == "accepted"
    return blocker["status"] in SATISFIED


def open_decisions(graph):
    """The decision tickets still waiting for an answer, by id: the ones that pause the frontier.

    Open is every status but `done`, `accepted`, and `parked`: a decision whose decider failed or
    that is waiting on a person holds its subgraph exactly as an untouched one does, and a view
    that left it out would be a view that cannot say why a project stopped.
    """
    return sorted((entry for entry in graph["tickets"] if is_open_decision(entry)),
                  key=lambda entry: entry["id"])


def is_open_decision(entry):
    """Whether this graph entry is a decision ticket still waiting for an answer."""
    return entry["kind"] == DECISION and entry["status"] not in SATISFIED + ("parked",)


def answered_entry(entry, answers):
    """This ticket as the journal has it: `done` when it is an open decision ticket the journal answered (ticket 131).

    `entry` is a graph entry or a ticket's frontmatter, and `answers` replay's `answers`, by ticket id. The `decision`
    is the record that a decision ticket is done; the conductor marks it `done` in its file at its next wave (ticket 35). A view reads it done from the answer rather than waiting for that wave, so an answer given before a run
    or while it is stopped leaves no gap. The entry is not changed; a copy is returned when its status is.
    """
    if is_open_decision(entry) and entry["id"] in answers:
        return dict(entry, status="done")
    return entry


def answers_applied(graph, answers):
    """The graph with `answered_entry` applied to every ticket: what the conductor's next wave will write."""
    return dict(graph, tickets=[answered_entry(entry, answers) for entry in graph["tickets"]])


def paused_by(graph, identifiers):
    """The ids of the graph that wait on any of these tickets, down the blocking edges, transitively.

    For a decision ticket with `blocking: subgraph` this is what it pauses while it is open.
    """
    return _paused_by(graph["tickets"], [{"id": identifier} for identifier in identifiers])


def _paused_by(entries, decisions):
    """The ids that wait on any of these decision tickets, down the blocking edges, transitively."""
    dependents = {}
    for entry in entries:
        for blocker in entry["blocked_by"]:
            dependents.setdefault(blocker, []).append(entry["id"])
    paused, stack = set(), [entry["id"] for entry in decisions]
    while stack:
        for identifier in dependents.get(stack.pop(), ()):
            if identifier not in paused:
                paused.add(identifier)
                stack.append(identifier)
    return paused
