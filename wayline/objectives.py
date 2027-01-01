"""Objectives: the questions the research answers, and the goals among them (Implementation Decision 17).

`research/objectives.json`, written only by code through the ledger and rendered as `research/OBJECTIVES.md`,
holds the project's objectives with ids O1 onward, never reused: an objective is never deleted, only
parked, answered, dropped, or reframed, so the next id is always one past the highest. An objective with a
measure is a goal, and it has at most one measure, because keep-if-better compares one number; a second
metric makes a second objective.

A measure stands once its `eval_command` printed the metric on a sample artifact. That check is the
one intake ran on `GOAL.json`, moved here (`run_on_sample`); since ticket 80 intake takes no goal at all.
A measure whose command is not ready records the objective without it, and `wayline objective add` says why.
A goal the owner states in words, with no sample yet (ticket 125), stands **unchecked**: its measure carries
`unchecked: true` until code runs the command on the first seed artifact a goal ticket of it produces
(`checked_on_artifact`), and a command that prints no number there takes the measure off and sends the goal
back to the owner as a decision ticket (`send_back`). `wayline objective goal <O>` gives an open objective its
goal, so a question and its number stay one objective; both verbs take the measure field by field
(`measure_from_fields`) or as a file.
The grill's first tier records the owner's word on each objective through this module too (`add_objective`
with `status` for one the position memo proposed, `change_objective` for one already recorded).

Every change is journaled as an `objective` event with `by` (`owner`, `decider`, or `code`), and
`OBJECTIVES.md` is rendered again in the same lock. This is the expand step over `GOAL.json`: every reader
of `GOAL.json` keeps reading it, and a project with both goes on behaving as it did on its goal. One thing
changes for a project that holds a `GOAL.json` alone: `wayline switch --autonomy autonomous` refuses until an
objective is open (`project.set_autonomy`), since setup cannot end without one.
"""

import argparse
import json
import math
import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from wayline import containment
from wayline.cli import parse_args
from wayline.gates import TIMEOUT_EXIT_CODE, run_shell
from wayline.jsonschema import ValidationError, load_schema, validate
from wayline.ledger import K_BY, K_ID, K_MEASURE, K_PROPOSAL, K_STATUS, K_TEXT, OBJECTIVE, PAYLOAD_ENUMS, Ledger
from wayline.project import ProjectError, find_project, policy_for
from wayline.worker import IMPORT_PATH_VAR

__all__ = [
    "OBJECTIVES_JSON", "OBJECTIVES_MD", "STATUSES", "BY", "ARTIFACT", "ObjectiveError", "MeasureCheck", "metric_value",
    "run_on_sample", "normalize_measure", "check_measure", "read_objectives", "open_objectives", "add_objective",
    "add_measure", "change_objective", "render_objectives", "describe_measure", "objective_command", "ticket_goal", "served",
    "OPEN", "is_open", "named", "check_named", "check_goal", "ObjectivesUnreadable", "reframe_objective", "following",
    "set_aside", "UNCHECKED_KEY", "ACCEPTED", "UNCHECKED", "is_unchecked", "measure_from_fields", "checked_on_artifact",
    "send_back", "send_back_origin", "sent_back_ticket", "NO_ARTIFACT", "EXITED", "KILLED", "NO_NUMBER", "FAILED_CHECK",
    "import_path", "move_commands",
]

OBJECTIVES_JSON = "objectives.json"
OBJECTIVES_MD = "OBJECTIVES.md"
STATUSES = PAYLOAD_ENUMS[(OBJECTIVE, K_STATUS)]
BY = PAYLOAD_ENUMS[(OBJECTIVE, K_BY)]
ARTIFACT = "{artifact}"
UNCHECKED_KEY = "unchecked"  # the key a measure carries, true, until an artifact showed its command prints the metric (ticket 125)
ACCEPTED, UNCHECKED = "accepted", "unchecked"  # a `MeasureCheck`'s kinds that record the measure
# Why a goal's command measured nothing on an artifact (`goal.GoalError.kind`).
NO_ARTIFACT, EXITED, KILLED, NO_NUMBER = "no_artifact", "exited", "killed", "no_number"
OPEN = "open"  # the status of an objective pursued now: the only one a claim, a ticket, or the pick order counts
MEASURE_OPTIONAL = ("target", "held_out_split", "baseline", "dataset_or_split", "min_seeds")

# The words that may carry the assignments in front of a measure's `eval_command` (ticket 133).
_ENV_WORDS = ("env", "/usr/bin/env", "/bin/env")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_ID = re.compile(r"^O([1-9][0-9]*)\Z")


class ObjectivesUnreadable(ValueError):
    """`research/objectives.json` is there and is not the record code writes: not JSON, or not in the `objectives` shape."""


class ObjectiveError(ValueError):
    """A change the record refuses: an unknown objective, a second measure, a status outside the set."""


# --- the measure and its check on a sample artifact -------------------------------------------------------


@dataclass
class MeasureCheck:
    """What running a measure's `eval_command` on the sample artifact showed.

    `kind` is `accepted`, `unchecked` (stated with no sample, so it stands until a ticket's artifact checks it,
    ticket 125), or why not: `missing`, `fails`, `no_number`, `invalid`.
    """

    kind: str
    reason: Optional[str]
    measure: Optional[dict]
    value: Optional[float] = None
    sample: Optional[str] = None

    @property
    def accepted(self):
        return self.kind == ACCEPTED

    @property
    def stands(self):
        """Whether the measure is recorded: checked on the sample, or unchecked for want of one."""
        return self.kind in (ACCEPTED, UNCHECKED)


def run_on_sample(command, metric, project, sample, timeout_s=None, label="wayline objective"):
    """Run `command` on the sample artifact and read `metric` from what it printed: `(kind, reason, value)`.

    The command runs from the project root with `{artifact}` replaced by the sample's quoted path, which
    is also exported as `WAYLINE_ARTIFACT`. It measures when it exits 0 and prints the metric: a JSON
    object carrying the metric's key, a `<metric>: <value>` line, or a bare number on the last line. Any
    other number in the output is not taken for the metric. `kind` is `accepted` with the value, or
    `missing`, `fails`, or `no_number` with the reason.
    """
    project = Path(project)
    shown = "`%s`" % command
    if sample is not None:
        try:
            sample = containment.plain(Path(sample).expanduser(), project)
        except containment.ContainmentError as failure:
            return "missing", "missing: %s" % failure, None
        if not sample.exists():
            return "missing", "missing: the sample artifact %s does not exist" % sample, None
    if sample is None:
        return ("missing", "missing: no sample artifact was given (--sample), so eval_command %s was not run on one "
                "and nothing shows it can measure an artifact a ticket produces" % shown, None)
    runnable = command.replace(ARTIFACT, shlex.quote(str(sample)))
    environment = dict(containment.environment(), WAYLINE_PROJECT=str(project.resolve()), WAYLINE_ARTIFACT=str(sample))
    if timeout_s is None:
        timeout_s = policy_for(project).get("acceptance_timeout_s", 600)
    result = run_shell(runnable, project, timeout_s, env=environment, label=label, project=project, readable=(sample,))
    tail = _last_lines(result["tail"])
    exit_code = result["exit_code"]
    on = " on the sample artifact %s" % sample
    if exit_code == 127:
        return "missing", "missing: eval_command %s exited 127, which is how the shell reports a command it cannot find: %s" % (shown, tail), None
    if exit_code == TIMEOUT_EXIT_CODE:
        return "fails", "fails: eval_command %s was killed after %s seconds%s" % (shown, timeout_s, on), None
    if exit_code != 0:
        return "fails", "fails: eval_command %s exited with exit %d%s: %s" % (shown, exit_code, on, tail or "no output"), None
    value = metric_value(result["tail"], metric)
    if value is None:
        return ("no_number", "no number: eval_command %s exited 0 and printed no number for `%s`; print a JSON object with a \"%s\" key, "
                "a line `%s: <value>`, or the number alone on the last line" % (shown, metric, metric, metric), None)
    return ACCEPTED, None, value


def metric_value(output, metric):
    """The metric's value in a command's output, or None; see `run_on_sample` for the three spellings."""
    lines = [line.strip() for line in str(output or "").splitlines() if line.strip()]
    for candidate in [str(output or "").strip()] + lines[::-1]:
        if not candidate.startswith("{"):
            continue
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict) and _finite(parsed.get(metric)):
            return float(parsed[metric])
    labelled = re.compile(r"^%s\s*[:=]\s*(%s)\s*$" % (re.escape(metric), _NUMBER), re.IGNORECASE)
    for line in lines[::-1]:
        found = labelled.match(line)
        if found and _finite(float(found.group(1))):
            return float(found.group(1))
    if lines and re.fullmatch(_NUMBER, lines[-1]) and _finite(float(lines[-1])):
        return float(lines[-1])
    return None


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _last_lines(text, count=3):
    lines = [line.rstrip() for line in str(text or "").splitlines() if line.strip()]
    return " | ".join(lines[-count:])


def normalize_measure(stated):
    """The measure with every key of the shape present (an unstated one null, never a guess), and the problems found."""
    value = dict(stated)
    for key in MEASURE_OPTIONAL:
        value.setdefault(key, None)
    if value["baseline"] is None:
        value["baseline"] = {"value": None, "source": None}
    elif isinstance(value["baseline"], dict):
        value["baseline"] = {"value": value["baseline"].get("value"), "source": value["baseline"].get("source"), **value["baseline"]}
    errors = validate(value, load_schema("objectives")["$defs"]["measure"])
    return value, ["%s: %s" % (error.path, error.message) for error in errors]


def is_unchecked(measure):
    """Whether a goal's measure is still unchecked: stated with no sample, and no artifact has run its command yet."""
    return bool((measure or {}).get(UNCHECKED_KEY))


def measure_from_fields(metric=None, direction=None, target=None, split=None, eval_command=None, min_seeds=None):
    """The measure the owner stated field by field (`--metric`, `--direction`, ...), the keys not given left out.

    `split` is the held-out split. Nothing is guessed: a key left out is null once the measure is normalized, and a
    measure with no metric or direction is refused by its shape.
    """
    stated = {"metric": metric, "direction": direction, "target": target, "held_out_split": split,
              "eval_command": eval_command, "min_seeds": min_seeds}
    return {key: value for key, value in stated.items() if value is not None}


def check_measure(measure, project, sample=None, timeout_s=None):
    """Normalize a stated measure and run its `eval_command` on `sample`; returns a `MeasureCheck`.

    With no sample, a measure in the shape is `unchecked` and carries `unchecked: true` (ticket 125): code checks
    it on the first artifact a goal ticket of it produces.
    """
    if isinstance(measure, list):
        return MeasureCheck("invalid", "invalid: an objective has at most one measure, and %d were given; a second metric "
                            "makes a second objective" % len(measure), None)
    if not isinstance(measure, dict):
        return MeasureCheck("invalid", "invalid: the measure is not a JSON object", None)
    command = measure.get("eval_command")
    if not isinstance(command, str) or not command.strip():
        return MeasureCheck("missing", "missing: the measure names no eval_command, so nothing can measure it", None)
    normalized, problems = normalize_measure(measure)
    if problems:
        return MeasureCheck("invalid", "invalid: the measure is not in the objectives.json shape: %s" % "; ".join(problems), None)
    if sample is None:
        return MeasureCheck(UNCHECKED, None, dict(normalized, **{UNCHECKED_KEY: True}))
    normalized.pop(UNCHECKED_KEY, None)
    kind, reason, value = run_on_sample(command, normalized["metric"], project, sample, timeout_s=timeout_s)
    if kind != ACCEPTED:
        return MeasureCheck(kind, reason, None)
    return MeasureCheck(ACCEPTED, None, normalized, value=value, sample=str(Path(sample).expanduser().resolve()))


def describe_measure(measure):
    """One line a person reads: the metric, the direction, the target, the split, and the command."""
    if not isinstance(measure, dict):
        return "none"
    direction = "down" if measure.get("direction") == "down" else "up"
    target = measure.get("target")
    words = "`%s` %s" % (measure.get("metric"), direction)
    words += (" to %s" % _number(target)) if target is not None else ", with no target (keep improving)"
    if measure.get("held_out_split"):
        words += " on the held-out split `%s`" % measure["held_out_split"]
    elif measure.get("dataset_or_split"):
        words += " on `%s`" % measure["dataset_or_split"]
    baseline = measure.get("baseline") or {}
    if baseline.get("value") is not None:
        words += ", baseline %s (%s)" % (_number(baseline["value"]), baseline.get("source"))
    if measure.get("min_seeds") is not None:
        words += ", %d seed%s" % (measure["min_seeds"], "" if measure["min_seeds"] == 1 else "s")
    if measure.get("eval_command"):
        words += ", measured by `%s`" % measure["eval_command"]
    if is_unchecked(measure):
        words += "; unchecked: code runs the command on the first artifact a ticket of it produces"
    return words


def _number(value):
    return ("%g" % value) if _finite(value) else str(value)


# --- the record ---------------------------------------------------------------------------------------------


def read_objectives(project):
    """The objectives of `research/objectives.json` in id order; empty when the project has none yet.

    Raises `ObjectivesUnreadable` (a `ValueError`) when the file is not JSON or not in the schema's shape, so a
    reader can say so rather than act on a half-read record.
    """
    ledger = Ledger(project)
    if not ledger.path(OBJECTIVES_JSON).is_file():
        return []
    try:
        record = ledger.read_json(OBJECTIVES_JSON)
    except (OSError, ValueError) as failure:
        raise ObjectivesUnreadable("research/%s cannot be read: %s" % (OBJECTIVES_JSON, failure)) from None
    problems = validate(record, load_schema("objectives"))
    if problems:
        raise ObjectivesUnreadable("research/%s cannot be read: %s" % (
            OBJECTIVES_JSON, "; ".join("%s: %s" % (error.path, error.message) for error in problems[:3])))
    return list(record["objectives"])


def is_open(objective):
    """Whether an objective record is pursued now."""
    return (objective or {}).get("status") == OPEN


def open_objectives(project):
    """The objectives pursued now."""
    return [objective for objective in read_objectives(project) if is_open(objective)]


def import_path(project):
    """The project's import path: every `PYTHONPATH` entry its measures' `eval_command` assign in front, once each, in order.

    A measure is the project's own statement of how its code is run (`PYTHONPATH=src python3 -m toy.eval`), so the
    launcher puts these entries into a worker's environment and no command needs the assignment (ticket 133). Only
    the assignments ahead of the command count, after an optional `env`; an entry with a shell expansion in it is
    left out, since only a shell knows what it names. Every objective's measure counts, open or not; a project with
    no measure, or an objectives file that cannot be read, has none.
    """
    try:
        records = read_objectives(project)
    except ObjectivesUnreadable:
        return ()
    entries = []
    for objective in records:
        command = ((objective or {}).get("measure") or {}).get("eval_command")
        try:
            words = shlex.split(command) if isinstance(command, str) else []
        except ValueError:
            continue
        if words and words[0] in _ENV_WORDS:
            words = words[1:]
        for word in words:
            if not _ASSIGNMENT.match(word):
                break
            name, value = word.split("=", 1)
            if name != IMPORT_PATH_VAR:
                continue
            for entry in value.split(os.pathsep):
                if entry and "$" not in entry and "`" not in entry and entry not in entries:
                    entries.append(entry)
    return tuple(entries)


def named(objectives, identifier):
    """The record of the objective `identifier` among `objectives`, or None."""
    for objective in objectives or ():
        if identifier and objective.get("id") == identifier:
            return objective
    return None


def check_named(subject, identifiers, objectives, kind):
    """Why the objectives a claim or a ticket names are refused: one line each for an unknown and a closed one.

    `subject` names the claim or the ticket in the line ("claim C2", "T3 (ticket 3)"), and `kind` is what it is
    ("claim", "ticket"): a claim and a ticket name only open objectives (decision 17).
    """
    failures = []
    for identifier in identifiers or ():
        found = named(objectives, identifier)
        if found is None:
            failures.append("%s names the objective %s, which the project does not hold" % (subject, identifier))
        elif not is_open(found):
            failures.append("%s names the objective %s, which is %s; a %s names only open objectives"
                            % (subject, identifier, found.get("status"), kind))
    return failures


def check_goal(subject, identifier, objectives):
    """Why a ticket's `goal` is refused, or None: it names an open objective with a measure, which gives the metric and direction."""
    found = named(objectives, identifier)
    if found is None:
        return "%s's goal %s is no objective the project holds" % (subject, identifier)
    if not is_open(found):
        return "%s's goal %s is %s; a ticket's goal is an open objective" % (subject, identifier, found.get("status"))
    if not found.get("measure"):
        return ("%s's goal %s has no measure, so it is an objective and not a goal: name it among `objectives` and leave "
                "`goal` null" % (subject, identifier))
    return None


def ticket_goal(ticket, objectives):
    """The measure of the open goal a ticket's `goal` names (`goal: "O2"`), or None: no goal, no measure, or not open.

    The ticket carries the objective's id alone: the metric and the direction it reports are the measure's. A goal
    answered, parked, dropped, or reframed is pursued by nobody, so it gives nothing to measure.
    """
    found = named(objectives, (ticket or {}).get("goal"))
    return found.get("measure") if is_open(found) else None


def served(ticket):
    """The objectives a ticket serves: those it names, and the goal it reports."""
    named = [identifier for identifier in (ticket or {}).get("objectives") or () if identifier]
    goal = (ticket or {}).get("goal")
    return named + ([goal] if goal and goal not in named else [])


def _next_id(objectives):
    numbers = [int(match.group(1)) for match in (_ID.match(str(objective.get("id"))) for objective in objectives) if match]
    return "O%d" % (max(numbers, default=0) + 1)


def _write(ledger, objectives, objective, by, proposal=None):
    """Write the record, journal the change to `objective`, and render OBJECTIVES.md; the caller holds the lock.

    `proposal` is the objective proposal an approved change applies (ticket 91), absent on the owner's word.
    """
    if by not in BY:
        raise ObjectiveError("an objective is changed by one of %s, got %r" % (", ".join(BY), by))
    ledger.write_json(OBJECTIVES_JSON, {"objectives": objectives}, schema="objectives")
    measure = objective["measure"]
    payload = {K_ID: objective["id"], K_TEXT: objective["text"], K_STATUS: objective["status"],
               K_MEASURE: measure["metric"] if measure else None, K_BY: by}
    if proposal is not None:
        payload[K_PROPOSAL] = proposal
    ledger.append_event(OBJECTIVE, payload)
    ledger.write_markdown(OBJECTIVES_MD, render_objectives(objectives))
    from wayline import specify  # the specify module reads this one
    specify.render_set_aside(ledger.project)  # the claims set aside by any change, whoever made it (ticket 91)


def add_objective(project, text, measure=None, sample=None, by="owner", timeout_s=None, status=OPEN, answer=None, proposal=None):
    """`wayline objective add`: record an open objective, a goal when its measure printed the metric on the sample.

    Returns `(objective, check)`: `check` is None without a measure, else the `MeasureCheck`. A measure given with
    no sample is recorded unchecked (ticket 125). A measure whose
    command is not ready (missing, failing, or printing no number) leaves the objective recorded without one,
    and `check.reason` says why; a measure not in the shape (two of them, a bad direction) is refused with
    `ObjectiveError` and nothing is recorded. The command runs before
    the lock is taken, since it may take as long as the acceptance timeout.

    `status` is `open`, or `parked` for an objective the owner takes up only later (the grill's first tier,
    ticket 80), with `answer` saying why; one `objective` event records it either way. `proposal` is the objective
    proposal an approved `add` applies (ticket 91).
    """
    text = " ".join(str(text or "").split())
    if not text:
        raise ObjectiveError("an objective is a question, and none was given")
    if status not in (OPEN, "parked"):
        raise ObjectiveError("an objective is recorded open or parked, got %r" % (status,))
    check = check_measure(measure, project, sample=sample, timeout_s=timeout_s) if measure is not None else None
    if check is not None and check.kind == "invalid":
        raise ObjectiveError("the measure is refused and nothing was recorded: %s" % check.reason)
    ledger = Ledger(project)
    with ledger.lock():
        objectives = read_objectives(project)
        objective = {"id": _next_id(objectives), "text": text, "measure": check.measure if check and check.stands else None,
                     "status": status, "answer": None if status == OPEN else answer, "evidence": [], "reframed_as": None}
        objectives.append(objective)
        _write(ledger, objectives, objective, by, proposal)
    return objective, check


def _find(objectives, identifier):
    for objective in objectives:
        if objective.get("id") == identifier:
            return objective
    known = ", ".join(objective.get("id") for objective in objectives) or "none yet"
    raise ObjectiveError("no objective %s (the objectives are %s)" % (identifier, known))


def add_measure(project, identifier, measure, sample=None, by="owner", timeout_s=None):
    """`wayline objective goal`: give an open objective without a measure the one it lacked, making it a goal; returns `(objective, check)`.

    A second measure on one objective is refused before anything runs: a second metric makes a second
    objective; so is a goal for an objective not open, which nobody pursues. With no sample the measure is
    recorded unchecked (ticket 125); a measure the check did not accept changes nothing.
    """
    found = _find(read_objectives(project), identifier)
    if found.get("measure") is not None:
        raise ObjectiveError("%s already has a measure, and an objective has at most one; a second metric makes a second "
                             "objective (wayline objective add)" % identifier)
    if not is_open(found):
        raise ObjectiveError("%s is %s; a goal is given to an open objective (wayline objective reopen %s first)"
                             % (identifier, found.get("status"), identifier))
    check = check_measure(measure, project, sample=sample, timeout_s=timeout_s)
    if check.kind == "invalid":
        raise ObjectiveError("the measure is refused: %s" % check.reason)
    ledger = Ledger(project)
    with ledger.lock():
        objectives = read_objectives(project)
        objective = _find(objectives, identifier)
        if not check.stands:
            return objective, check
        if objective.get("measure") is not None:
            raise ObjectiveError("%s gained a measure while this one was checked; an objective has at most one" % identifier)
        objective["measure"] = check.measure
        _write(ledger, objectives, objective, by)
    return objective, check


def move_commands(project, rewrite, by="owner"):
    """Rewrite every measure's `eval_command` with `rewrite(command)`; returns the ids of the objectives it changed.

    The move of the project's own code under `code/` (ticket 132) calls this in the same step as the move: the measure
    stays the one the owner stated, its paths where the code now lies, so the change is journaled as an `objective`
    event `by` whoever answered (the owner at setup). An objective whose command `rewrite` leaves as it is is untouched.
    """
    ledger = Ledger(project)
    changed = []
    with ledger.lock():
        records = read_objectives(project)
        for objective in records:
            measure = objective.get("measure")
            command = (measure or {}).get("eval_command")
            moved = rewrite(command) if isinstance(command, str) else command
            if moved != command:
                measure["eval_command"] = moved
                _write(ledger, records, objective, by)
                changed.append(objective["id"])
    return changed


def checked_on_artifact(project, identifier):
    """An unchecked goal whose command printed its metric on a ticket's first seed artifact: it stands checked now.

    Code drops `unchecked` from the measure and journals the change `by: code`. A goal checked already is left as it is.
    """
    ledger = Ledger(project)
    with ledger.lock():
        objectives = read_objectives(project)
        objective = _find(objectives, identifier)
        if is_unchecked(objective.get("measure")):
            objective["measure"] = {key: value for key, value in objective["measure"].items() if key != UNCHECKED_KEY}
            _write(ledger, objectives, objective, "code")


_SEND_BACK = re.compile(r"^objective (O[1-9][0-9]*): unchecked goal, ticket ([1-9][0-9]*) attempt [1-9][0-9]*\Z")
# What an unchecked goal's command did on the artifact, as the decision ticket says it (`goal.GoalError.kind`).
FAILED_CHECK = {
    EXITED: "the command exited non-zero there, which a broken artifact or a broken command does alike",
    KILLED: "the command was killed at the acceptance timeout there, before it printed anything code reads",
    NO_NUMBER: "the command exited 0 there and printed no number for the metric, so the measure prints nothing code can read",
}


def send_back_origin(identifier, ticket, attempt):
    """The origin of the decision ticket an unchecked goal's failed check opens: one per goal, ticket, and attempt."""
    return "objective %s: unchecked goal, ticket %d attempt %d" % (identifier, ticket, attempt)


def sent_back_ticket(origin):
    """The ticket held under the decision ticket whose origin this is (`send_back_origin`), or None for any other origin."""
    found = _SEND_BACK.match(str(origin or ""))
    return int(found.group(2)) if found else None


def send_back(project, identifier, ticket, attempt, kind, artifact, tail, reason, notify=None):
    """An unchecked goal whose command measured nothing on a ticket's first artifact goes back to the owner (ticket 125).

    `kind` is what the command did there (`EXITED`, `KILLED`, or `NO_NUMBER`), `artifact` the artifact it ran on, `tail`
    the end of what it printed, and `reason` the whole line: the three are treated alike, as `wayline objective add`
    refuses a sample, but the owner is told which, so a broken ticket can be told from a broken measure. One human-only
    decision ticket asks for a measure that prints the metric, pausing the goal's other tickets; the conductor holds
    `ticket` under it. Then code takes the measure off, journaled `by: code`, so the objective stays open without one.
    The decision ticket is opened first and keyed by its origin, so a crash between the two finishes the ask without a
    second one. Returns the `open_decision` report.
    """
    from wayline import decisions, tickets  # both read this module
    measure = _find(read_objectives(project), identifier)["measure"]
    pauses = sorted(record["id"] for record in tickets.read_tickets(project)
                    if record.get("goal") == identifier and record["id"] != ticket)
    question = ("%s's goal could not be checked on the first artifact ticket %d produced: %s. Is the artifact wrong, so "
                "the goal stands and the ticket is judged again, or the measure, and what command prints `%s` for %s?"
                % (identifier, ticket, FAILED_CHECK[kind], measure["metric"], identifier))
    evidence = ["the goal: %s" % describe_measure(measure), "the artifact: %s" % artifact,
                "what happened: %s" % reason, "the command's output ended: %s" % (tail or "nothing"),
                "ticket %d attempt %d is held under this ticket, not integrated; answered, it runs again and is judged by "
                "keep-if-better when %s has a measure, or integrated as any other ticket when it has none" % (ticket, attempt, identifier),
                "the measure is taken off %s until the owner gives it again" % identifier]
    options = ["give the goal again with a command that prints the metric (wayline objective goal %s --metric <m> "
               "--direction up|down --eval-command \"<command>\"), then answer" % identifier,
               "keep %s an objective without a measure" % identifier]
    report = decisions.open_decision(
        project, question, options=options, recommended=options[0], evidence=evidence, blocking="subgraph",
        human_only=True, reversible=True, pauses=pauses, proposed_by="conductor",
        origin=send_back_origin(identifier, ticket, attempt), title="%s's goal could not be checked" % identifier,
        notify=notify, decision_class="objective")
    ledger = Ledger(project)
    with ledger.lock():
        objectives = read_objectives(project)
        objective = _find(objectives, identifier)
        objective["measure"] = None
        _write(ledger, objectives, objective, "code")
    return report


def change_objective(project, identifier, status, by, answer=None, evidence=None, reframed_as=None, proposal=None):
    """Move an objective to `status` (with its answer, evidence, and successor), journal it, and render; returns it.

    Nothing is deleted: a dropped objective keeps its id, so no later objective takes it, and an answered or dropped
    objective reopened keeps its old answer under `superseded` (ticket 91). `proposal` is the objective proposal an
    approved change applies, absent on the owner's word.
    """
    if status not in STATUSES:
        raise ObjectiveError("an objective's status is one of %s, got %r" % (", ".join(STATUSES), status))
    ledger = Ledger(project)
    with ledger.lock():
        objectives = read_objectives(project)
        objective = _find(objectives, identifier)
        if status == "reframed":
            if reframed_as is None:
                raise ObjectiveError("a reframed objective names the objective that replaced it")
            if reframed_as == identifier:
                raise ObjectiveError("%s cannot be reframed as itself" % identifier)
            _find(objectives, reframed_as)
        if status == OPEN and objective.get("status") in ("answered", "dropped"):
            objective["superseded"] = list(objective.get("superseded") or []) + [
                {"status": objective["status"], "answer": objective.get("answer"), "evidence": list(objective.get("evidence") or [])}]
            objective["evidence"] = []
        objective.update(status=status, answer=None if status == OPEN else answer, reframed_as=reframed_as if status == "reframed" else None)
        if evidence is not None:
            objective["evidence"] = list(evidence)
        _write(ledger, objectives, objective, by, proposal)
    return objective


def reframe_objective(project, identifier, question, by, reason=None, proposal=None):
    """Reframe an open objective as a successor question; returns `(old, successor)`, both journaled.

    The successor is a new objective, open, with the next id and the measure the old one had (a reframe asks the
    question again, and changing a goal's measure is the owner's alone, decision 4); the old one is `reframed` with
    `reframed_as` naming it and `reason` as its answer.
    """
    question = " ".join(str(question or "").split())
    if not question:
        raise ObjectiveError("a reframe names the question that replaces the objective, and none was given")
    ledger = Ledger(project)
    with ledger.lock():
        objectives = read_objectives(project)
        old = _find(objectives, identifier)
        if not is_open(old):
            raise ObjectiveError("%s is %s; only an open objective is reframed" % (identifier, old.get("status")))
        successor = {"id": _next_id(objectives), "text": question, "measure": old.get("measure"), "status": OPEN,
                     "answer": None, "evidence": [], "reframed_as": None}
        objectives.append(successor)
        _write(ledger, objectives, successor, by, proposal)
        old.update(status="reframed", answer=reason or "reframed as %s" % successor["id"], reframed_as=successor["id"])
        _write(ledger, objectives, old, by, proposal)
    return old, successor


def following(identifier, objectives):
    """The objective that asks `identifier`'s question now: itself, or its successor through every reframe."""
    held = {objective.get("id"): objective for objective in objectives or ()}
    seen = set()
    while identifier in held and held[identifier].get("status") == "reframed" and held[identifier].get("reframed_as") \
            and identifier not in seen:
        seen.add(identifier)
        identifier = held[identifier]["reframed_as"]
    return identifier


def set_aside(claims, objectives):
    """`{claim id: the objectives it is tied to}` for every claim set aside: tied to objectives, each closed (decision 17).

    A claim follows its objectives through their reframes, so a reframed objective's successor answers it still. A claim
    no objective asked for is never set aside; one tied to an objective that reopens comes back.
    """
    held = {objective.get("id"): objective for objective in objectives or ()}
    aside = {}
    for claim in claims or ():
        tied = [following(identifier, objectives) for identifier in claim.get("objectives") or []]
        if tied and all(identifier in held and not is_open(held[identifier]) for identifier in tied):
            aside[claim["id"]] = list(dict.fromkeys(tied))
    return aside


def render_objectives(objectives):
    """OBJECTIVES.md: every objective in id order with its status, measure, answer, and evidence."""
    def order(objective):
        match = _ID.match(str(objective.get("id")))
        return int(match.group(1)) if match else 0

    lines = ["# Objectives", "",
             "Rendered by code from `research/objectives.json`; `wayline objective add` records one. An objective with a "
             "measure is a goal.", ""]
    if not objectives:
        lines += ["No objective is recorded yet.", ""]
    for objective in sorted(objectives, key=order):
        lines += ["## %s %s" % (objective["id"], objective["text"]), "",
                  "- Status: %s" % objective["status"],
                  "- Measure: %s" % (describe_measure(objective["measure"]) if objective.get("measure") else "none (an objective, not a goal)"),
                  "- Answer: %s" % (objective.get("answer") or "none yet"),
                  "- Evidence: %s" % (", ".join("`%s`" % locator for locator in objective.get("evidence") or []) or "none")]
        if objective.get("reframed_as"):
            lines.append("- Reframed as: %s" % objective["reframed_as"])
        for earlier in objective.get("superseded") or []:
            lines.append("- Superseded answer (%s before it was reopened): %s" % (earlier["status"], earlier.get("answer") or "none"))
        lines.append("")
    return "\n".join(lines)


# --- the verb -----------------------------------------------------------------------------------------------


def objective_command(args):
    parser = argparse.ArgumentParser(
        prog="wayline objective",
        description="record an objective, a question the research answers; with a measure, a goal, checked on the sample "
                    "artifact when one is given and otherwise unchecked until code runs its eval_command on the first "
                    "artifact a ticket of it produces; give an open objective its goal; or change one on the owner's word: "
                    "answer, park, drop, reframe, or reopen it, with no proposal and no verdict (decision 17; ticket 125)")
    subparsers = parser.add_subparsers(dest="action", required=True)
    add = subparsers.add_parser("add", help="record an open objective, a goal with a measure")
    add.add_argument("question", help="the question, in the owner's words")
    goal = subparsers.add_parser("goal", help="give an open objective without a measure its goal")
    goal.add_argument("objective", help="the objective, O1 onward")
    for verb in (add, goal):
        verb.add_argument("--measure", metavar="FILE", help="the measure as JSON: metric, direction, target (null for none), "
                                                            "held_out_split, eval_command, baseline, dataset_or_split, min_seeds")
        verb.add_argument("--metric", help="the measure's metric: the name its eval command prints the value under")
        verb.add_argument("--direction", choices=("up", "down"), help="up when a larger value is better")
        verb.add_argument("--target", type=float, help="the value that reaches the goal; left out, keep improving")
        verb.add_argument("--split", help="the held-out split a kept change must improve on")
        verb.add_argument("--eval-command", dest="eval_command",
                          help="the shell command, run from the project root, that prints the metric; {artifact} is the artifact")
        verb.add_argument("--min-seeds", dest="min_seeds", type=int, help="the seeds keep-if-better needs, down to 1")
        verb.add_argument("--sample", help="the artifact the measure's eval_command is run on now; left out, the goal is "
                                           "unchecked until a ticket of it produces one")
        verb.add_argument("--project", help="the project; the active one by default")
    for action, words in (("answer", "answer an open objective"), ("park", "park an open objective for later"),
                          ("drop", "drop an open objective"), ("reframe", "reframe an open objective as a successor question"),
                          ("reopen", "reopen a parked, answered, or dropped objective")):
        verb = subparsers.add_parser(action, help=words)
        verb.add_argument("objective", help="the objective, O1 onward")
        if action == "answer":
            verb.add_argument("answer", help="the answer, in the owner's words")
        if action == "reframe":
            verb.add_argument("successor", help="the question that replaces it")
        verb.add_argument("--reason", help="why, kept as the objective's answer for a park or a drop")
        verb.add_argument("--project", help="the project; the active one by default")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    if options.action not in ("add", "goal"):
        return _owners_word(options)
    fields = measure_from_fields(options.metric, options.direction, options.target, options.split, options.eval_command,
                                 options.min_seeds)
    if options.measure and fields:
        print("wayline objective: the measure is given as a file (--measure) or field by field (--metric, --direction, "
              "--target, --split, --eval-command, --min-seeds), not both", file=sys.stderr)
        return 2
    if options.sample and not (options.measure or fields):
        print("wayline objective: --sample is the artifact a measure is checked on; give the measure with it", file=sys.stderr)
        return 2
    if options.action == "goal" and not (options.measure or fields):
        print("wayline objective: a goal needs its measure, as a file (--measure) or field by field (--metric, --direction, "
              "--eval-command)", file=sys.stderr)
        return 2
    try:
        project = find_project(options.project)
        measure = _load_measure(options.measure) if options.measure else (fields or None)
        if options.action == "goal":
            objective, check = add_measure(project, options.objective, measure, sample=options.sample)
        else:
            objective, check = add_objective(project, options.question, measure=measure, sample=options.sample)
    except ObjectiveError as failure:
        print("wayline objective: %s" % failure, file=sys.stderr)
        return 2
    except (ProjectError, OSError, ValidationError, ObjectivesUnreadable) as failure:
        print("wayline objective: %s" % failure, file=sys.stderr)
        return 1
    if options.action == "goal" and not check.stands:
        print("wayline objective: %s keeps no measure, because the measure's command is not ready: %s"
              % (options.objective, check.reason), file=sys.stderr)
        return 2
    print("%s  %s  %s" % (objective["id"], objective["status"], objective["text"]))
    print("  %s" % _what_was_recorded(objective, check))
    from wayline import specify  # the specify module reads this one
    if options.action == "add" and specify.spec_state(project)["state"] == "confirmed":
        # Past setup the spec is confirmed, so the new objective gets a spec amendment (decision 17; ticket 92).
        print("  the spec is confirmed, so %s gets a spec amendment: wayline specify --amend %s" % (objective["id"], objective["id"]))
    return 0


def _what_was_recorded(objective, check):
    """The line read back after `add` or `goal`: an objective, a goal checked on its sample, or a goal unchecked."""
    if check is None:
        return "recorded as an objective without a measure"
    if check.accepted:
        return "a goal: %s (printed %s on %s)" % (describe_measure(objective["measure"]), _number(check.value), check.sample)
    if check.kind == UNCHECKED:
        return "a goal, unchecked: %s" % describe_measure(objective["measure"])
    return "recorded as an objective without a measure, because the measure's command is not ready: %s" % check.reason


def _owners_word(options):
    """`wayline objective answer|park|drop|reframe|reopen`: the owner's word, applied with all that follows (ticket 91)."""
    from wayline import objective_changes  # the objective changes module reads this one

    change = {"kind": options.action, "objective": options.objective, "reason": options.reason,
              "successor": getattr(options, "successor", None), "answer": getattr(options, "answer", None),
              "feasibility": None}
    try:
        project = find_project(options.project)
        problem = objective_changes.check_proposal(change, read_objectives(project), owners_word=True)
        if problem is not None:
            raise ObjectiveError(problem)
        report = objective_changes.apply_change(project, change, "owner")
    except (ObjectiveError, objective_changes.ProposalError) as failure:
        print("wayline objective: %s" % failure, file=sys.stderr)
        return 2
    except (ProjectError, OSError, ValidationError, ObjectivesUnreadable) as failure:
        print("wayline objective: %s" % failure, file=sys.stderr)
        return 1
    found = named(read_objectives(project), report["objective"])
    print("%s  %s  %s" % (found["id"], found["status"], found["text"]))
    if report["successor"]:
        print("  reframed as %s" % report["successor"])
    if report["cancelled"]:
        print("  ticket(s) %s parked: they served only closed objectives" % ", ".join(str(number) for number in report["cancelled"]))
    if report["reopened"]:
        print("  ticket(s) %s open again" % ", ".join(str(number) for number in report["reopened"]))
    if report["passage"]:
        print("  written in the Discussion as %s" % report["passage"])
    return 0


def _load_measure(source):
    try:
        text = Path(source).expanduser().read_text(encoding="utf-8")
    except OSError as failure:
        raise ObjectiveError("--measure %s cannot be read: %s" % (source, failure.strerror)) from None
    try:
        return json.loads(text)
    except ValueError as failure:
        raise ObjectiveError("--measure %s is not JSON: %s" % (source, failure)) from None
