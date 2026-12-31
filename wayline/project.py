"""A project: what `init` lays down, what `status` reads back, and where `switch` points.

Implementation Decisions 1 fixes three things this module owns. The project layout: `CLAUDE.md`
with a wayline block, `harness.json` with the pin and the defaults, the `research/` ledger, the
`.claude/` symlinks that make harness skills and workflow scripts visible from a worktree, the
`.gitignore` entries, and a git repository to branch worktrees from. The per-machine pointers:
`~/.wayline/projects.json` and `~/.wayline/active`, which live outside the harness repository
because mutable pointers would dirty a tagged checkout, and outside any project because they
name projects. And the two views that work without a dashboard: `status` and `switch`.

`init` is idempotent by construction: every step writes only what is absent or stale, so a
second run on the same path changes nothing in the project, and a run after an upgrade refreshes
the symlinks and nothing else. The harness home can be moved with `WAYLINE_HOME`, which is what
the tests set so they never touch the owner's `~/.wayline/`.
"""

import argparse
import contextlib
import contextvars
import json
import os
import shlex
import sys
import time
from pathlib import Path
from string import Template

from wayline import HARNESS_ROOT, POLICY_PATH, RESEARCH_VERSION, TAG, containment, git_command, replay, sections
from wayline.cli import parse_args
from wayline.jsonschema import ValidationError, check, load_schema, validate
from wayline.ledger import (
    ACCEPTANCE, CONTROL, DECISION, PAUSED, SWITCHED, TICKET_LAUNCHED, TICKET_NEEDS_HUMAN, TICKET_RESULT, UNPAUSED, VERDICT, Ledger, atomic_write,
    conductor_holder, now_ts,
)
from wayline.pacing import ALWAYS, ASK, AUTO, CONSENTS, FABLE, LOGIN, WAIT, ask_choice, ask_falls_back, ask_hours, epoch, family, is_blind, iso, launch_cap, launch_times, launch_wait, thresholds
from wayline.resources import (
    LIVE_JOB_STATUSES, ResourceError, render_resources, snapshot as resources_snapshot,
)
from wayline.schedule import awaits_owner, steps_down
from wayline.tickets import DECISION as DECISION_KIND
from wayline.tickets import (
    GRAPH, SATISFIED, answer_section, answered_graph, answers_applied, by_status, empty_graph, filename, frontier, open_decisions, read_graph,
    read_ticket, read_tickets, refresh_graph, tickets_dir, with_answer, write_ticket, relative_path,
)

__all__ = [
    "research_version", "old_project_message", "old_project_problem",
    "ProjectError", "HARNESS_JSON", "RESEARCH", "GITIGNORE_ENTRIES", "HAND_OVER", "write_gitignore", "RESEARCH_DIRS",
    "home", "projects_path", "active_path", "read_active", "set_active", "read_projects",
    "register", "default_harness", "detect_hermes", "detect_email", "ask_email", "read_harness", "find_project", "is_project", "policy_for",
    "check_policy", "policy_problems", "old_difficulty_levels", "rung_label", "rung_named", "launch_label", "merge_policy",
    "init_project", "refresh_symlinks", "status_view", "render_status", "switch_project", "read_jobs",
    "window_status", "stepping_down", "stopping_view", "init_command", "status_command", "switch_command",
    "NEEDS_HUMAN_NOTES", "needs_human_view",
    "commit_paths", "commit_harness", "commit_command", "write_harness", "uncommitted", "layout_paths", "commit_layout",
    "ensure_gitignore", "control", "answer", "journal_written_answers", "wait_for_conductor", "DRAIN_POLL_S", "AUTONOMY", "set_autonomy",
    "MODEL_FALLBACK", "UNSET_CONSENT", "fallback_consent", "consent_for", "falls_back_now", "ask_falls_back_at",
    "fable_hold", "fable_falls_back",
    "LADDER_CLASS", "LADDER_CHANGES", "LADDER_CONSENTS", "ladder_consent", "ladder_is_human_only",
    "human_only_classes_now", "set_ladder_changes", "OBJECTIVE_CLASS", "DEFAULT_HUMAN_ONLY", "human_only_class", "human_only_named",
    "set_model_fallback", "hold_status", "render_hold",
    "steer_ticket", "set_pacing", "pause_command", "resume_command", "stop_command", "cancel_command", "rerun_command", "answer_command",
]

HARNESS_JSON = "harness.json"
CLAUDE_MD = "CLAUDE.md"
RESEARCH = "research"
JOBS = "jobs"

# The block `init` appends to CLAUDE.md, marked so a second run can find and refresh it instead
# of appending a second copy, and so an owner's own CLAUDE.md is never overwritten.
BLOCK_BEGIN = "<!-- wayline:begin -->"
BLOCK_END = "<!-- wayline:end -->"

GITIGNORE_HEADER = "# wayline"
# The four entries of Implementation Decisions 1, plus the e-print sources: arXiv's terms of use
# forbid re-serving an e-print, so a pushed project never carries the ones its dossiers fetched.
# And `absorb --code`'s clones, repositories of their own a wave commit would record as empty gitlinks.
# And the conductor's heartbeat, which is rewritten every wave and means nothing in a commit.
# And a document's own files as given and their media (decision 17, ticket 84), and a reference's PDF dropped for
# the intake, which the absorb keeps as the reference's source: the owner's copies are never committed.
# And `.clones/`, where intake moves a project's own clone that lay inside the project once `code/` absorbed it (decision 17).
GITIGNORE_ENTRIES = (".worktrees/", "results/", "research/.cache/", "research/sessions/*/*/stream.jsonl", "research/refs/*/source/", "research/refs/*/code/",
                    "research/conductor.json", "research/documents/*/source/", "research/documents/*/media/", "research/intake/*.pdf", ".clones/",
                    # A project's packages (decision 17; ticket 82): the venv, the R library, and its own Octave Forge prefix.
                    ".venv/", ".wayline/packages/",
                    # A project's environment (decision 17; ticket 83): the conda prefix, the venv, the image, and their record.
                    ".wayline/env*",
                    # The dashboard's chat (decision 17; ticket 114): the owner's conversation and its sessions, never committed.
                    "research/chat/",
                    # Bytecode a check run leaves beside the project's code (ticket 127; ticket 69 kept it out of touch sets only),
                    # and `owner/`, where the owner hands over files during setup for the verbs that record them.
                    "__pycache__/", "*.pyc", "owner/")
# Where the owner hands files over during setup (ticket 127): gitignored, so a worktree has none of it, and a verb
# that records one by path records its absolute path, which a worker reads through its add-dir on the project.
HAND_OVER = "owner"

# The directories of the `research/` tree of Implementation Decisions 1.
RESEARCH_DIRS = ("tickets", "refs", "kb", "jobs", "sessions", "paper", "feedback", ".cache")
# The directories a project keeps outside the ledger; both are gitignored.
PROJECT_DIRS = (".worktrees", "results")
# The house style (Implementation Decisions 13): the harness default, copied once into the project,
# where the owner and the figure role edit it and a later `init` never overwrites it.
STYLE_DEFAULT = Path("figures") / "style.default.json"
STYLE_JSON = Path("figures") / "style.json"

JOURNAL = "journal.jsonl"
FINDINGS = "findings.jsonl"
MANIFEST = "manifest.json"

# The autonomy settings from the least autonomous to the most (BRIEF 6.2), one line each, so what
# the owner reads says what the setting does and not only its name.
AUTONOMY = {
    "interactive": "the owner answers every question the grill asks, approves the spec and the graph, answers every decision ticket, and is asked on every `needs_human` result.",
    "checkpoints": "the owner approves the spec and the graph and answers decision tickets; waves run alone.",
    "autonomous": "the decider resolves every open question, every decision ticket not in a human-only class, and every parked proposal, and never anything on the irreversible list.",
}

# The fallback consent (Implementation Decisions 15), one line each, as the switch and the intake say what it does.
MODEL_FALLBACK = {
    AUTO: "while Fable's weekly window is spent, Fable work falls back to Opus without asking.",
    ASK: "while Fable's weekly window is spent, Fable work waits for the owner's answer on falling back, asked once per spent window by a human-only decision ticket.",
    WAIT: "while Fable's weekly window is spent, Fable work waits for the reset and never falls back.",
}
# How the owner is shown a project that never recorded a consent, which behaves as `ask`.
UNSET_CONSENT = "ask (unset)"

# The ladder consent (Implementation Decisions 16), one line each, as the switch and the intake say what it does.
# `ladder` is the decision class a proposed change to the rung ladder (`tiers` or `difficulty`) opens under.
LADDER_CLASS = "ladder"
LADDER_CHANGES = {
    AUTO: "under `autonomous`, the decider may approve a proposed change to the rung ladder (`tiers` or `difficulty`) on its own.",
    ASK: "a proposed change to the rung ladder (`tiers` or `difficulty`) is a human-only decision ticket of class `ladder` under every autonomy.",
}
LADDER_CONSENTS = (AUTO, ASK)

# The human-only classes every project holds (decision 4): a change to an objective, which covers a goal, and to the
# data. Decision 17 renamed the first from `goal`; a `harness.json` that still names `goal` is read as `objective`.
OBJECTIVE_CLASS = "objective"
OLD_GOAL_CLASS = "goal"
DEFAULT_HUMAN_ONLY = (OBJECTIVE_CLASS, "data")

# `LIVE_JOB_STATUSES` (Implementation Decisions 6) is the job runner's, re-exported here because
# the views were reading it from this module before the runner existed.

_DETECT = object()
_HERMES_PYTHON = Path(".hermes/hermes-agent/venv/bin/python")


class ProjectError(ValueError):
    """A project the harness cannot use, or a pointer it cannot follow."""


# --- the per-machine pointers ------------------------------------------------------------------


def home():
    """`~/.wayline`, or `$WAYLINE_HOME` when it is set (the tests set it)."""
    override = os.environ.get("WAYLINE_HOME")
    return Path(override).expanduser() if override else Path.home() / ".wayline"


def projects_path():
    return home() / "projects.json"


def active_path():
    return home() / "active"


def read_active():
    """The active project's path, or None when no project is active."""
    try:
        text = active_path().read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return Path(text) if text else None


def set_active(project):
    """Point `~/.wayline/active` at a project."""
    target = home()
    target.mkdir(parents=True, exist_ok=True)
    atomic_write(active_path(), str(Path(project).resolve()) + "\n")


def read_projects():
    """Every project `init` has touched: a list of `{path, name, harness_tag, created}`."""
    try:
        value = json.loads(projects_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return value if isinstance(value, list) else []


def register(project, harness_tag):
    """Add or refresh a project's entry in `~/.wayline/projects.json`, keeping its `created`.

    Returns the entry written and whether the file changed.
    """
    project = Path(project).resolve()
    entries = read_projects()
    entry = {"path": str(project), "name": project.name, "harness_tag": harness_tag, "created": now_ts()}
    updated, replaced = [], False
    for existing in entries:
        if isinstance(existing, dict) and existing.get("path") == str(project):
            entry["created"] = existing.get("created", entry["created"])
            updated.append(entry)
            replaced = True
        else:
            updated.append(existing)
    if not replaced:
        updated.append(entry)
    text = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
    path = projects_path()
    changed = not path.exists() or path.read_text(encoding="utf-8") != text
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, text)
    return entry, changed


# --- harness.json ------------------------------------------------------------------------------


def _policy(harness_root=None):
    """The global defaults of a harness checkout: its own `policy.json`, else the shipped one."""
    if harness_root is not None:
        candidate = Path(harness_root) / "policy.json"
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    return json.loads(Path(POLICY_PATH).read_text(encoding="utf-8"))


def policy_for(project=None, harness_root=None):
    """The effective policy: the harness defaults under the project's `harness.json` overrides.

    The project's file is read tolerantly, because `wayline accept` runs inside a worktree from a
    worker session and must not fail over an override it cannot read: an unreadable or absent
    `harness.json` leaves the global defaults standing.
    """
    value = _policy(harness_root)
    if project is None:
        return value
    try:
        overrides = json.loads((Path(project) / HARNESS_JSON).read_text(encoding="utf-8")).get("policy")
    except (OSError, ValueError, AttributeError):
        overrides = None
    return _merge(value, overrides if isinstance(overrides, dict) else {})


def merge_policy(base, overrides):
    """The policy `base` under a project's `harness.json.policy` overrides (None or not a dict counts as none)."""
    return _merge(base, overrides if isinstance(overrides, dict) else {})


def _merge(base, overrides):
    """`overrides` wins key by key; two dicts under one key merge, so a project may override one number."""
    merged = dict(base)
    for key, value in overrides.items():
        merged[key] = _merge(merged[key], value) if isinstance(value, dict) and isinstance(merged.get(key), dict) else value
    return merged


# --- the rung ladder (Implementation Decisions 16) ---------------------------------------------

UPGRADE_HINT = "run wayline upgrade, which rewrites it to rungs"


def old_difficulty_levels(difficulty):
    """The levels a `difficulty` table maps to a model and an effort: the shape before the rung ladder, which `wayline upgrade` rewrites."""
    if not isinstance(difficulty, dict):
        return []
    return sorted((level for level, entry in difficulty.items() if isinstance(entry, dict)), key=str)


def policy_problems(policy):
    """Everything wrong with a policy, as `(path, keyword, message)` triples like the validator's; [] when it is valid.

    The schema first, unless `difficulty` is in the old shape, whose refusal names `wayline upgrade` instead of
    the schema's type errors. Then what the schema cannot say: a `difficulty` entry naming a rung `tiers` lacks.
    """
    if not isinstance(policy, dict):
        return [("$", "type", "the policy is not an object")]
    old = old_difficulty_levels(policy.get("difficulty"))
    if old:
        return [("$.difficulty", "policy", "policy.difficulty maps level%s %s to a model and an effort, the shape before the rung ladder; %s"
                 % ("" if len(old) == 1 else "s", ", ".join(map(str, old)), UPGRADE_HINT))]
    problems = validate(policy, load_schema("policy"))
    if problems:
        return problems
    rungs = policy.get("tiers") or []
    for level, rung in sorted((policy.get("difficulty") or {}).items(), key=lambda item: str(item[0])):
        if not 1 <= rung <= len(rungs):
            problems.append(("$.difficulty.%s" % level, "policy",
                             "policy.difficulty maps level %s to rung %s, which policy.tiers does not have; the rung ladder has %d rung(s), 1 to %d"
                             % (level, rung, len(rungs), len(rungs))))
    return problems


def check_policy(policy, name="policy.json"):
    """Raise ValidationError naming every problem `policy_problems` found, or return None when the policy is valid."""
    problems = policy_problems(policy)
    if problems:
        raise ValidationError(problems, name)
    return None


def rung_label(rung, model, effort, ran=None):
    """The label of a launch as `status` and the dashboard show it: `r<index> <model> <effort>` (decision 16).

    A journal written before the rung ladder carries no `rung`, and its launches read `<model> <effort>`.
    `ran` is the model the session actually ran on when the result named another than the rung's, and the
    label says both: `r5 claude-opus-4-8 high, ran claude-opus-5`.
    """
    text = "%s %s" % (model or "?", effort or "?")
    label = "r%d %s" % (rung, text) if isinstance(rung, int) and not isinstance(rung, bool) else text
    return "%s, ran %s" % (label, ran) if ran else label


def rung_named(policy, model, effort):
    """The label of the rung of `policy.tiers` that names this model's family at this effort (decision 16).

    What `fallback_from` carries: the rung a launch or a verdict came from, `r7 fable high`. A tier
    no rung made (a verifier table's effort the ladder does not have, a policy without `tiers`) reads
    `<model> <effort>`, as `rung_label` writes a launch the journal carries no rung for.
    """
    for index, entry in enumerate((policy or {}).get("tiers") or [], 1):
        if isinstance(entry, dict) and entry.get("effort") == effort and family(entry.get("model")) == family(model):
            return rung_label(index, entry["model"], effort)
    return rung_label(None, model, effort)


def launch_label(attempt):
    """The label of a replayed attempt's launch (`replay.Attempt`), or None for one that never launched."""
    if attempt is None or not attempt.model:
        return None
    return rung_label(attempt.rung, attempt.model, attempt.effort, attempt.model_ran)


def detect_hermes():
    """The interpreter that runs `hermes_cli`, when this machine has one (Implementation Decisions 7)."""
    candidate = Path.home() / _HERMES_PYTHON
    return str(candidate) if candidate.exists() else None


def detect_email(project=None):
    """The address git is configured with, which is the one `init` offers the owner.

    The polite pools of Crossref, Unpaywall, and their kin want a real address, and the owner
    already gave git one; asking for it again is a question with an obvious answer.
    """
    where = Path(project) if project is not None else Path.home()
    try:
        done = _git(where, "config", "--get", "user.email", check_exit=False)
    except (OSError, ProjectError):
        return None
    address = done.stdout.strip()
    return address if "@" in address else None


def default_harness(harness_tag=TAG, policy=None, hermes_python=_DETECT, owner_email=None):
    """`harness.json` as `init` writes it: the pin and the defaults of Implementation Decisions 14."""
    policy = policy if policy is not None else _policy()
    reservations = policy.get("reservations", {})
    pacing = policy.get("pacing", {})
    dashboard = policy.get("dashboard", {})
    value = {
        "harness_tag": harness_tag,
        "research_version": RESEARCH_VERSION,
        "autonomy": "checkpoints",
        "radius": "moderate",
        "human_only": list(DEFAULT_HUMAN_ONLY),  # decision 4: objective and data changes wait for the owner (decision 17)
        "reservations": {
            "gpu": list(reservations.get("gpu", [])),
            "cores": reservations.get("cores", 8),
            "ram_gb": reservations.get("ram_gb", 64),
            "processes": list(reservations.get("processes", [])),
        },
        "pacing": {"stop_at": pacing.get("stop_at", 0.90), "cheap_at": pacing.get("cheap_at", 0.80)},
        "dashboard": {
            "port": dashboard.get("port", 8765),
            "bind": dashboard.get("bind", "127.0.0.1"),
            "poll_journal_s": dashboard.get("poll_journal_s", 2),
            "poll_views_s": dashboard.get("poll_views_s", 5),
        },
        "notify": {"hermes_python": detect_hermes() if hermes_python is _DETECT else hermes_python},
        "owner_email": owner_email or None,
        "policy": {},
    }
    check(value, load_schema("harness"), name=HARNESS_JSON)
    return value


def read_harness(project):
    """A project's `harness.json`, validated."""
    path = Path(project) / HARNESS_JSON
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ProjectError("%s is not a wayline project (no %s); run wayline init %s" % (project, HARNESS_JSON, project)) from None
    except ValueError as failure:
        raise ProjectError("%s is not readable JSON: %s" % (path, failure)) from None
    try:
        check(value, load_schema("harness"), name=str(path))
    except ValidationError as failure:
        raise ProjectError(str(failure)) from None
    return value


def is_project(path):
    return (Path(path) / HARNESS_JSON).is_file()


def research_version(harness):
    """How a project's `research/` is kept: `harness.json.research_version`, 1 when the key is absent (v1.0.x)."""
    return harness.get("research_version", 1)


def old_project_message(tag, version, current=RESEARCH_VERSION, release=TAG):
    """The one message a big upgrade and every writing verb give for a project at another `research_version`."""
    tag = tag or "an older tag"
    release = "this release" if release == TAG else release  # between tags the package's TAG names the last release
    return ("this project was made with %s, which keeps research/ at research_version %s; %s keeps it at %s and does not "
            "migrate a project. Two ways on: keep the old tag with wayline upgrade --to %s (it holds every project on the "
            "shared checkout), or start a new project on %s from this one's materials (wayline init <new path>, then hand "
            "it the old project's materials)" % (tag, version, release, current, tag, release))


def old_project_problem(project):
    """The refusal for a project whose `research_version` is lower than this release's, or None for a current one.

    Nothing of an old project is migrated (Implementation Decision 17): every verb that writes to it
    refuses with this message, and reading it (`status`, the dashboard's views) still works.
    """
    harness = read_harness(project)
    version = research_version(harness)
    if version >= RESEARCH_VERSION:  # a newer project is the pin check's to refuse (`evolve.pin_problem`)
        return None
    return old_project_message(harness.get("harness_tag"), version)


def find_project(explicit=None):
    """The project a verb acts on: `--project <path>` when given, else the active pointer."""
    if explicit:
        project = Path(explicit).expanduser().resolve()
        if not is_project(project):
            raise ProjectError("%s is not a wayline project (no %s)" % (project, HARNESS_JSON))
        return project
    active = read_active()
    if active is None:
        raise ProjectError("no active project; run wayline init <path> or wayline switch <path>")
    if not is_project(active):
        raise ProjectError("the active project %s has no %s; run wayline switch <path>" % (active, HARNESS_JSON))
    return active.resolve()


# --- init ---------------------------------------------------------------------------------------


def init_project(path, harness_root=None, harness_tag=TAG, git=True, hermes_python=_DETECT, owner_email=_DETECT):
    """Lay out a project at `path`, register it, and make it active. Returns a report.

    The report is `{"project", "changes", "created", "displaced", "notes"}`: `changes` names every
    file, directory, or symlink this run wrote, so a second run on the same path reports none.
    """
    harness_root = Path(harness_root or HARNESS_ROOT).resolve()
    project = Path(path).expanduser().resolve()
    claude_home = (Path.home() / ".claude").resolve()
    if project == claude_home or claude_home in project.parents:
        # Measured live (ticket 36): a headless session with Write allowed is refused every write under ~/.claude/.
        raise ProjectError("%s is under %s, where Claude Code refuses a worker's writes whatever its rules allow; "
                           "lay the project out somewhere else" % (project, claude_home))
    created = not project.exists()
    project.mkdir(parents=True, exist_ok=True)
    if not project.is_dir():
        raise ProjectError("%s is not a directory" % project)
    changes, notes = [], []

    def mark(relative):
        changes.append(str(relative))

    # harness.json: written once. `upgrade` moves the pin; `init` never rewrites an owner's file.
    harness_path = project / HARNESS_JSON
    if not harness_path.exists():
        address = detect_email(project) if owner_email is _DETECT else owner_email
        defaults = default_harness(harness_tag, policy=_policy(harness_root), hermes_python=hermes_python, owner_email=address)
        atomic_write(harness_path, json.dumps(defaults, ensure_ascii=False, indent=2) + "\n")
        mark(HARNESS_JSON)
        pinned_tag = harness_tag
        if not address:
            notes.append("no owner address; the scout's requests will carry no mailto, which the polite pools ask for (wayline init --email <address> on a fresh project, or add owner_email to harness.json)")
    else:
        pinned_tag = read_harness(project).get("harness_tag", harness_tag)

    # CLAUDE.md: the block is appended to whatever is there, and refreshed in place afterwards.
    changed, note = _write_claude_block(project, harness_root, pinned_tag)
    if changed:
        mark(CLAUDE_MD)
    if note:
        notes.append(note)

    # .gitignore: GITIGNORE_ENTRIES, each added once.
    if write_gitignore(project):
        mark(".gitignore")

    # The project directories that live outside the ledger.
    for name in PROJECT_DIRS:
        if not (project / name).exists():
            (project / name).mkdir(parents=True)
            mark(name + "/")

    # figures/style.json: the house style, copied from the harness default once and never again.
    style_default = harness_root / STYLE_DEFAULT
    if not (project / STYLE_JSON).exists():
        if style_default.is_file():
            (project / STYLE_JSON).parent.mkdir(parents=True, exist_ok=True)
            atomic_write(project / STYLE_JSON, style_default.read_text(encoding="utf-8"))
            mark(STYLE_JSON.as_posix())
        else:
            notes.append("the harness has no %s; the project has no house style until one is written" % STYLE_DEFAULT.as_posix())

    # The research/ tree, through the ledger: it is the only code that writes under research/.
    changes.extend(_write_research(project, harness_root, pinned_tag))

    # The .claude/ tree: symlinks to the harness skills and workflow scripts, refreshed when stale.
    symlink_changes, symlink_notes = refresh_symlinks(project, harness_root)
    changes.extend(symlink_changes)
    notes.extend(symlink_notes)

    # git: a repository to branch worktrees from, when the project root is not one already. A repository the owner
    # already had keeps its history as it was: what init wrote there is the owner's to commit, and `run` names it.
    if git and not _is_repository(project):
        enclosing = _enclosing_repository(project)
        if enclosing is not None:
            notes.append("%s lies inside the repository %s; the project gets its own" % (project.name, enclosing))
        _git_init(project)
        mark(".git/")

    entry, _ = register(project, pinned_tag)
    previous = read_active()
    displaced = str(previous) if previous is not None and previous.resolve() != project else None
    set_active(project)
    return {"project": str(project), "entry": entry, "changes": changes, "created": created, "displaced": displaced, "notes": notes}


def _template(harness_root, relative):
    return (harness_root / "templates" / "project" / relative).read_text(encoding="utf-8")


def _block(harness_root, harness_tag):
    body = Template(_template(harness_root, CLAUDE_MD)).safe_substitute(harness_tag=harness_tag)
    return "%s\n%s%s\n" % (BLOCK_BEGIN, body if body.endswith("\n") else body + "\n", BLOCK_END)


def _write_claude_block(project, harness_root, harness_tag):
    """Append the wayline block to CLAUDE.md, or refresh it in place; never overwrite the file.

    A begin marker with no end marker is a block a crash cut short: everything from it to the end
    of the file is that half-written block and is replaced, so one run repairs the file instead of
    appending a second copy next to the ruin. Returns whether the file changed, and a note when it
    repaired something.
    """
    path = project / CLAUDE_MD
    block = _block(harness_root, harness_tag)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    start = existing.find(BLOCK_BEGIN)
    end = existing.find(BLOCK_END, start + len(BLOCK_BEGIN)) if start != -1 else -1
    note = None
    if start != -1 and end > start:
        current = existing[start:end + len(BLOCK_END)] + "\n"
        if current == block:
            return False, None
        text = existing[:start] + block + existing[end + len(BLOCK_END):].lstrip("\n")
    elif start != -1:
        note = "%s carried a wayline block with no closing marker; it was rewritten" % CLAUDE_MD
        text = existing[:start] + block
    elif existing.strip():
        text = existing if existing.endswith("\n") else existing + "\n"
        text = text + "\n" + block
    else:
        text = block
    atomic_write(path, text)
    return True, note


def write_gitignore(project):
    """Add the missing entries of Implementation Decisions 1 under the `# wayline` header.

    An entry an owner deleted comes back under the header it belongs to, not at the end of the
    file under whatever section happens to be last.
    """
    path = project / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines()
    present = {line.strip() for line in lines}
    missing = [entry for entry in GITIGNORE_ENTRIES if entry not in present]
    if not missing:
        return False
    if GITIGNORE_HEADER in present:
        # Each missing entry goes back beside the one it follows in GITIGNORE_ENTRIES, else under the header.
        for entry in missing:
            stripped = [line.strip() for line in lines]
            earlier = GITIGNORE_ENTRIES[:GITIGNORE_ENTRIES.index(entry)]
            anchors = [stripped.index(item) for item in earlier if item in stripped]
            where = (max(anchors) if anchors else stripped.index(GITIGNORE_HEADER)) + 1
            lines.insert(where, entry)
        text = "".join(line + "\n" for line in lines)
    else:
        text = existing
        if text and not text.endswith("\n"):
            text += "\n"
        text += ("\n" if text else "") + GITIGNORE_HEADER + "\n"
        text += "".join(entry + "\n" for entry in missing)
    atomic_write(path, text)
    return True


def _write_research(project, harness_root, harness_tag):
    """The `research/` skeleton: the directories, the templates, and the empty ledger files."""
    ledger = Ledger(project)
    changes = []
    with ledger.lock():
        for name in RESEARCH_DIRS:
            directory = project / RESEARCH / name
            if not directory.exists():
                directory.mkdir(parents=True)
                changes.append("%s/%s/" % (RESEARCH, name))
        for relative in _template_files(harness_root):
            target = project / RESEARCH / relative
            if target.exists():
                continue
            ledger.write_markdown(str(relative), Template(_template(harness_root, Path(RESEARCH) / relative)).safe_substitute(harness_tag=harness_tag))
            changes.append("%s/%s" % (RESEARCH, relative))
        for name in (JOURNAL, FINDINGS):
            if not (project / RESEARCH / name).exists():
                ledger.touch(name)
                changes.append("%s/%s" % (RESEARCH, name))
        if not (project / RESEARCH / MANIFEST).exists():
            ledger.write_json(MANIFEST, {"entries": []}, schema="manifest")
            changes.append("%s/%s" % (RESEARCH, MANIFEST))
        if not (project / RESEARCH / GRAPH).exists():
            ledger.write_json(GRAPH, empty_graph())
            changes.append("%s/%s" % (RESEARCH, GRAPH))
        # The paper's five sections exist from the start, rendered by code from their passages (decision 17).
        missing = [name for name in sections.SECTIONS if not (project / RESEARCH / sections.section_path(name)).exists()]
        csl = not (project / RESEARCH / "references.json").exists()  # References' CSL-JSON, written with it (ticket 105)
        for name in missing:
            if (project / RESEARCH / sections.section_path(name)).exists() or sections.render_section(ledger, name, references=False):
                changes.append("%s/%s" % (RESEARCH, sections.section_path(name)))
        if csl and (project / RESEARCH / "references.json").exists():
            changes.append("%s/references.json" % RESEARCH)
        # And the outline of the paper, built by code from them and the objectives (ticket 104).
        from wayline import outline  # the outline reads every part of the ledger
        if not (project / RESEARCH / outline.OUTLINE_MD).exists() and outline.render_outline(ledger):
            changes.append("%s/%s" % (RESEARCH, outline.OUTLINE_MD))
    return changes


def _template_files(harness_root):
    """The files under `templates/project/research/`, relative to it."""
    root = harness_root / "templates" / "project" / RESEARCH
    if not root.is_dir():
        return []
    return sorted(path.relative_to(root) for path in root.rglob("*") if path.is_file())


def refresh_symlinks(project, harness_root=None):
    """Relink every harness skill and workflow script into the project's `.claude/`.

    One refresher, used by `init` and later by `upgrade`: a symlink that points somewhere else (an
    upgrade moved the harness) is replaced; a symlink into this harness whose target is gone is
    removed; a real directory or file (a local skill, a local role override) is left alone and
    reported. Returns `(changes, notes)`, both relative to the project.
    """
    project = Path(project)
    harness_root = Path(harness_root or HARNESS_ROOT).resolve()
    changes, notes = [], []
    for name in ("skills", "workflows", "agents"):
        directory = project / ".claude" / name
        if not directory.exists():
            directory.mkdir(parents=True)
            changes.append(".claude/%s/" % name)
    for kind, sources in (("skills", _harness_skills(harness_root)), ("workflows", _harness_workflows(harness_root))):
        directory = project / ".claude" / kind
        wanted = {source.name: source for source in sources}
        for name, source in sorted(wanted.items()):
            link = directory / name
            if link.is_symlink():
                if os.readlink(link) == str(source):
                    continue
                link.unlink()
            elif link.exists():
                notes.append(".claude/%s/%s is not a symlink; left alone" % (kind, name))
                continue
            link.symlink_to(source)
            changes.append(".claude/%s/%s" % (kind, name))
        for link in sorted(directory.iterdir()) if directory.is_dir() else []:
            if link.name in wanted or not link.is_symlink():
                continue
            target = Path(os.readlink(link))
            if _under(target, harness_root) and not target.exists():
                link.unlink()
                changes.append("removed .claude/%s/%s" % (kind, link.name))
    return changes, notes


def repin(project, harness_tag, harness_root=None, rewrite=None):
    """Point a project at another harness tag: the pin, the CLAUDE.md block, the links, and a commit.

    What `upgrade` does to the project once the harness checkout is at the tag. The pin is set in
    the owner's own `harness.json` without reflowing the rest of it, and the files this changed are
    committed on the project's branch by path, so the next `run` is not refused for changes outside
    `research/` that the harness itself made. `rewrite`, when given, edits the `harness.json` value in
    place before it is written and returns whether it changed anything: the migration `upgrade` carries
    (decision 16), so that the pin commit takes it. Returns `(changes, notes)`.
    """
    project = Path(project).resolve()
    harness_root = Path(harness_root or HARNESS_ROOT).resolve()
    path = project / HARNESS_JSON
    value = read_harness(project)
    changes, notes = [], []
    moved = value["harness_tag"] != harness_tag
    if moved:
        value["harness_tag"] = harness_tag
    rewritten = rewrite is not None and rewrite(value)  # asked whether the tag moved or not
    if moved or rewritten:
        check(value, load_schema("harness"), name=HARNESS_JSON)
        atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        changes.append(HARNESS_JSON)
    changed, note = _write_claude_block(project, harness_root, harness_tag)
    if changed:
        changes.append(CLAUDE_MD)
    if note:
        notes.append(note)
    linked, link_notes = refresh_symlinks(project, harness_root)
    changes.extend(linked)
    notes.extend(link_notes)
    register(project, harness_tag)
    if _is_repository(project):
        _commit_changes(project, changes, "pin %s" % harness_tag)
    else:
        notes.append("%s is not a git repository, so nothing was committed" % project)
    return changes, notes


def _commit_changes(project, changes, message):
    """Commit the files a report's `changes` names (`removed <path>` for a link taken away), by path; raises when git refuses.

    Only the paths written: `.claude/skills/` also holds the project's own skills, whose unfinished edits
    are the owner's to commit. A created directory is no path to commit, and a removed link that was
    never tracked is none either. Returns the commit, or None.
    """
    paths = []
    for change in changes:
        relative = change[len("removed "):] if change.startswith("removed ") else change
        if relative.endswith("/"):
            continue
        if os.path.lexists(Path(project) / relative) or _git(project, "ls-files", "--", relative, check_exit=False).stdout.strip():
            paths.append(relative)
    return commit_paths(project, paths, message, strict=True)


# What `commit_paths` could not commit while a verb or a dashboard action ran: `cli.main` prints each line after the
# verb, and the dashboard adds them to the action's report, so a commit git refused is never passed over in silence.
_UNCOMMITTED = contextvars.ContextVar("wayline_uncommitted", default=None)


@contextlib.contextmanager
def uncommitted():
    """Collect, as lines, what `commit_paths` leaves uncommitted inside the block: the paths, git's reason, the command."""
    lines = []
    token = _UNCOMMITTED.set(lines)
    try:
        yield lines
    finally:
        _UNCOMMITTED.reset(token)


def commit_command(project, paths):
    """The one shell line that commits `paths` on the project's checkout, quoted for a shell.

    A path that is gone from both the disk and the index (the old side of a staged rename, a staged removal) is no
    path `git add` takes, so it is named only to `git commit`, which records its rename or removal.
    """
    project = Path(project)
    tracked = set(_git(project, "ls-files", "-z", "--", *paths, check_exit=False).stdout.split("\0")) if paths else set()
    added = [path for path in paths if os.path.lexists(project / path) or path in tracked]
    where = shlex.quote(str(project))
    commit = "git -C %s commit -m %s -- %s" % (where, shlex.quote("the owner's changes outside research/"),
                                                " ".join(shlex.quote(path) for path in paths))
    if not added:
        return commit
    return "git -C %s add -- %s && %s" % (where, " ".join(shlex.quote(path) for path in added), commit)


def commit_paths(project, paths, message, strict=False):
    """Commit `paths` on the project's checkout when they changed, by path, under the ledger's lock (ticket 127).

    What the harness writes outside `research/` on the project's own checkout it commits itself, the way `upgrade`
    commits its pin, so the next `run` is not refused for a change the owner never made: `harness.json` from every
    writer after `init` (`write_harness`), the files `init` wrote into a repository the owner already had, once the
    intake ends setup (`commit_layout`), the `.gitignore` entries a later verb adds (`ensure_gitignore`), the
    documentation site's starting files, a package lock in the project's `code/`, and the figure role's figures. The
    message is `wayline: <message>`. Only the paths named are committed; the owner's other changes, staged or not,
    stay the owner's, and a directory commits what git sees under it that it does not ignore.

    Returns the commit, or None when nothing changed or the project is no repository. A commit git refuses (a failing
    pre-commit hook, another process holding the index) raises with `strict`; otherwise the write stands, and a line
    naming the paths, git's reason, and the command that commits them goes to the verb's or the action's report
    (`uncommitted`), else to stderr.
    """
    project = Path(project)
    paths = [str(path) for path in paths if path]
    if not paths or not _is_repository(project):
        return None
    try:
        with Ledger(project).lock():  # a commit to `main`, like the conductor's own
            _git(project, "add", "-A", "--", *paths)
            staged = [line for line in _git(project, "diff", "--cached", "--name-only", "--", *paths).stdout.splitlines() if line]
            if not staged:
                return None
            identity = [] if _git(project, "config", "user.email", check_exit=False).stdout.strip() else \
                ["-c", "user.name=wayline", "-c", "user.email=wayline@localhost"]
            _git(project, *identity, "commit", "-q", "-m", "wayline: " + message, "--", *staged)
            return _git(project, "rev-parse", "HEAD").stdout.strip()
    except ProjectError as failure:
        if strict:
            raise
        line = "%s left uncommitted: %s; commit with: %s" % (", ".join(paths), failure, commit_command(project, paths))
        lines = _UNCOMMITTED.get()
        if lines is not None:
            lines.append(line)
        else:
            print("wayline: %s" % line, file=sys.stderr)
        return None


def commit_harness(project, what):
    """Commit `harness.json` after a verb or a dashboard action wrote it (ticket 127); `what` says what changed."""
    return commit_paths(project, [HARNESS_JSON], "harness.json, %s" % what)


def write_harness(project, harness, what, commit=True):
    """The one writer of a project's `harness.json` after `init`: checked against its schema, written, and committed.

    `what` names the change in the commit's message (ticket 127). Raises `ValidationError` for a value the schema
    refuses, before anything is written. `commit=False` is for a worktree's copy, which its ticket commits.
    """
    check(harness, load_schema("harness"), name=HARNESS_JSON)
    atomic_write(Path(project) / HARNESS_JSON, json.dumps(harness, ensure_ascii=False, indent=2) + "\n")
    return commit_harness(project, what) if commit else None


def layout_paths(project):
    """The files `init` lays out outside `research/`, as they stand: `harness.json`, `CLAUDE.md`, `.gitignore`, the
    house style, and the links into the harness under `.claude/` (the project's own skills are real directories)."""
    project = Path(project)
    paths = [name for name in (HARNESS_JSON, CLAUDE_MD, ".gitignore", STYLE_JSON.as_posix()) if (project / name).is_file()]
    for kind in ("skills", "workflows"):
        directory = project / ".claude" / kind
        if directory.is_dir():
            paths += sorted(link.relative_to(project).as_posix() for link in directory.iterdir() if link.is_symlink())
    return paths


def commit_layout(project):
    """Commit what `init` wrote outside `research/` and left uncommitted (ticket 127).

    `init` on a repository the owner already had leaves its history alone; the intake, which starts setup, commits
    these files by path, so the run that ends setup is not refused for them. Nothing else of the owner's is touched.
    """
    return commit_paths(project, layout_paths(project), "the project's layout, as init wrote it")


def ensure_gitignore(project, what):
    """`write_gitignore` for a verb after `init`, committing the `.gitignore` it changed; `what` names the verb."""
    if write_gitignore(Path(project)):
        commit_paths(project, [".gitignore"], ".gitignore, the entries %s needs" % what)
        return True
    return False


def _under(path, root):
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except (OSError, ValueError):  # pragma: no cover - a symlink loop
        return False


def _harness_skills(harness_root):
    directory = harness_root / "skills"
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.iterdir() if path.is_dir() and not path.name.startswith("."))


def _harness_workflows(harness_root):
    directory = harness_root / "workflows"
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.iterdir() if path.is_file() and not path.name.startswith("."))


# --- git -----------------------------------------------------------------------------------------


def _git(project, *args, check_exit=True):
    """One git command in the project; `check_exit=False` hands back the exit code, unless git never finished."""
    return git_command.run(project, *args, ok=(0,) if check_exit else None, fail=lambda done: ProjectError(
        "git %s failed in %s: %s" % (" ".join(args), project, git_command.said(done))))


def _toplevel(project):
    """The root of the work tree `project` lies in, or None when it lies in none."""
    done = _git(project, "rev-parse", "--show-toplevel", check_exit=False)
    if done.returncode != 0 or not done.stdout.strip():
        return None
    return Path(done.stdout.strip()).resolve()


def _is_repository(project):
    """Whether the project directory is itself the root of a work tree.

    A directory that merely lies inside someone else's repository is not one: the conductor's
    worktrees branch from the project's own `main`, so a nested project needs its own repository
    rather than the enclosing one's history.
    """
    return _toplevel(project) == Path(project).resolve()


def _enclosing_repository(project):
    """The repository `project` lies inside, when it is not its own; None otherwise."""
    top = _toplevel(project)
    return None if top is None or top == Path(project).resolve() else top


def _git_init(project):
    """A fresh repository on `main`, with one commit; worktrees branch from `main`."""
    done = _git(project, "init", "-b", "main", check_exit=False)
    if done.returncode != 0:
        _git(project, "init")
        _git(project, "symbolic-ref", "HEAD", "refs/heads/main")
    identity = []
    if not _git(project, "config", "user.email", check_exit=False).stdout.strip():
        identity = ["-c", "user.name=wayline", "-c", "user.email=wayline@localhost"]
    _git(project, "add", "-A")
    _git(project, *identity, "commit", "-m", "wayline: init")


# --- status ---------------------------------------------------------------------------------------


def status_view(project, refresh=True):
    """Everything `status` prints, as a structure the dashboard can render instead.

    A ledger that cannot be read never raises here: what failed lands in `problems`, and the rest
    of the view is still built, because a view that refuses to print is worse than a partial one.

    `refresh=False` computes the graph without writing it, which is what the dashboard passes: its
    views are polled every few seconds and are read-only in M1.
    """
    project = Path(project).resolve()
    harness = read_harness(project)
    ledger = Ledger(project)
    problems = []
    try:
        events, offset = ledger.read_events()
    except OSError as failure:
        events, offset = [], 0
        problems.append("journal: %s" % failure)

    tickets, graph, regenerated = {}, None, False
    try:
        tickets = {fields["id"]: fields for fields in read_tickets(project)}
    except (ValueError, OSError) as failure:
        problems.append("tickets: %s" % failure)
    view = replay.replay(events)
    try:
        # A decision ticket the journal answered is done in every line below, not only from the conductor's next wave (ticket 131).
        graph, regenerated = answered_graph(project, events, ledger=ledger, write=refresh)
    except (ValueError, OSError) as failure:
        # A ticket file a human broke must not blank the view: the last good graph still prints.
        problems.append("graph.json: %s" % failure)
        graph = answers_applied(read_graph(project) or empty_graph(), view.answers)

    jobs, job_problems = read_jobs(project)
    problems.extend(job_problems)
    live_jobs = [job for job in jobs if job["status"] in LIVE_JOB_STATUSES]
    resources, resource_problem = _resources_view(project, harness, live_jobs)
    if resource_problem:
        problems.append(resource_problem)
    active = read_active()
    from wayline.decisions import decider_ready, project_log  # the decisions module imports this one
    answering, decider = answering_autonomy(project, harness, view), decider_ready(project=project)
    decided, log_problems = project_log(project, events)
    problems.extend(log_problems)
    # The account (ticket 89): the decisions shown narrow to those made for the owner and not yet reviewed, and one
    # line counts them with what waits on the owner.
    from wayline import account  # the account reads every part of the ledger, this module included
    try:
        told = account.account_view(project, full=False, events=events)
    except (ValueError, OSError) as failure:
        told = None
        problems.append("account: %s" % failure)
    if told is not None:
        decided = [entry for entry in decided if entry.get("decision") in set(told["unreviewed"])]
    else:  # no review can be read: every standing decision made for the owner, rather than none
        decided = [entry for entry in decided if entry.get("decided_by") in account.REVIEWED_BY and not entry.get("superseded")]
    policy = policy_for(project)
    from wayline.position import position_view  # the position module imports this one
    try:
        position = position_view(project, harness, events)
    except (ValueError, OSError) as failure:
        position = None
        problems.append("position memo: %s" % failure)
    return {
        "project": str(project),
        "name": project.name,
        "active": active is not None and active.resolve() == project,
        "harness_tag": harness.get("harness_tag"),
        "autonomy": harness.get("autonomy"),
        "radius": harness.get("radius"),
        # The memo leads the view while it is the owner's to read (ticket 29); `first` says whether it does.
        "position": position,
        "frontier": [_ticket_line(entry, tickets, view) for entry in frontier(graph)],
        "running": [_ticket_line(entry, tickets, view) for entry in _with_status(graph, "running")],
        "jobs": live_jobs,
        # Who answers each: the owner, or under `autonomous` the decider unless it is human-only or none is installed (ticket 35).
        # The ask of decision 15 adds when it falls back unanswered, where its timeout applies (ticket 57).
        "decisions": [dict(_ticket_line(entry, tickets), awaits="owner" if awaits_owner(entry, answering, decider) else "decider",
                           falls_back_at=ask_falls_back_at(harness, view, entry["id"], answering, policy))
                      for entry in _open_decisions(graph)],
        # The decisions made for the owner and not yet reviewed, the decider's first (decision 10; ticket 89).
        "decided": decided,
        "account": {"decided": told["decided"], "waiting": told["waiting"], "path": told["path"],
                    "line": "Account: " + account.counts_line(told)} if told else None,
        # The tickets waiting for a person, each with the question and, for one the chain left on the ladder's
        # top rung, the note that says so (decision 16; ticket 61).
        "needs_human": needs_human_view(graph, tickets, events),
        "counts": {status: len(ids) for status, ids in by_status(graph).items()},
        "window": window_status(events, harness, view, policy),
        "hold": hold_status(project, events, harness, graph, tickets, view),
        # The objectives and their goals' best kept values, and the stopping rule and budgets (decision 17; ticket 87).
        "objectives": objectives_view(project, problems, events),
        "stopping": stopping_view(harness, events, jobs=_job_records(project)),
        "resources": resources,
        "events": events[-10:],
        "offset": offset,
        "graph_regenerated": regenerated,
        "problems": problems,
    }


def _resources_view(project, harness, live_jobs):
    """The machine's slots and reservation for `status`; a reading the box cannot produce is a problem, not a crash."""
    policy = policy_for(project).get("jobs", {})
    try:
        return resources_snapshot(
            harness, live_jobs,
            gpu_util_free_below=policy.get("gpu_util_free_below", 20),
            gpu_util_samples=policy.get("gpu_util_samples", 2),
        ), None
    except (ResourceError, OSError) as failure:
        return None, "resources: %s" % failure


def _with_status(graph, status):
    return [entry for entry in graph["tickets"] if entry["status"] == status]


def _open_decisions(graph):
    """The decision tickets `status` lists: the same ones the frontier is paused by (`tickets`)."""
    return open_decisions(graph)


# What `reason` on `ticket_needs_human` says in a line of `status`, the dashboard, and `REPORT.md` (decision 16).
NEEDS_HUMAN_NOTES = {"top_rung": "at the ladder's top rung"}


def needs_human_view(graph, tickets, events):
    """Every ticket that waits for a person, with the question it was handed over with and why.

    `note` is what the `reason` of its last `ticket_needs_human` reads as, "at the ladder's top rung" for a
    ticket the escalation chain left with nowhere to climb (decision 16), and None for a hand-off that named
    no reason. The journal is what carries the question and the reason; the ticket file carries the status.
    """
    asked = {}
    for record in events:
        if record.get("event") != TICKET_NEEDS_HUMAN:
            continue
        payload = record.get("payload") or {}
        asked[payload.get("ticket")] = payload
    lines = []
    for entry in graph["tickets"]:
        if entry["status"] != "needs_human":
            continue
        payload = asked.get(entry["id"]) or {}
        lines.append({
            "id": entry["id"],
            "title": (tickets.get(entry["id"]) or {}).get("title", ""),
            "question": payload.get("question"),
            "reason": payload.get("reason"),
            "note": NEEDS_HUMAN_NOTES.get(payload.get("reason")),
        })
    return lines


def _ticket_line(entry, tickets, view=None):
    """One ticket as `status` shows it: the scheduling fields, the title from the ticket file, and its latest launch's label.

    `launch` is `r<index> <model> <effort>` from the latest `ticket_launched` (decision 16), None for a ticket never launched.
    """
    fields = tickets.get(entry["id"], {})
    line = dict(entry)
    line["title"] = fields.get("title", "")
    line["demo"] = fields.get("demo")
    known = view.tickets.get(entry["id"]) if view is not None else None
    line["launch"] = launch_label(known.latest) if known is not None else None
    return line


def read_jobs(project):
    """Every `research/jobs/<id>.json`, validated; unreadable files become problems, not failures."""
    directory = Path(project) / RESEARCH / JOBS
    jobs, problems = [], []
    if not directory.is_dir():
        return jobs, problems
    schema = load_schema("job")
    for path in sorted(directory.glob("*.json")):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            check(value, schema, name=str(path))
        except (OSError, ValueError) as failure:
            problems.append("jobs: %s" % failure)
            continue
        jobs.append(value)
    return jobs, problems


def window_status(events, harness=None, view=None, policy=None):
    """The usage windows as the journal last saw them: the pacing reading and whether a run is paused.

    The fold is the conductor's own (`replay.View`), so `status` and a conductor never disagree
    about a pause: it lasts until `unpaused`, whatever restarts come in between. The thresholds are
    the ones the conductor paces by: `harness.json`'s, under what a `control pacing` event set.
    `fable_action` is the action a launch on a Fable rung runs under and `stepping_down` what the
    window line says while `cheap_at` is in force (decision 16), None while no launch steps down.
    """
    harness = harness or {}
    view = replay.replay(events) if view is None else view
    stop_at, cheap_at = thresholds(harness.get("pacing"), view.thresholds)
    pause = view.pause or {}
    cap = launch_cap(policy)
    used, until = launch_wait(launch_times(events), cap, time.time())
    return {
        "blind": is_blind(view.pacing),  # no five-hour or all-models window read by either surface (ticket 144)
        "launches": used,
        "launch_cap": cap,
        "launch_waits_until": None if until is None else iso(until),
        "action": view.pacing["action"],
        "fable_action": view.pacing["fable_action"],
        "stepping_down": stepping_down(view.pacing, policy),
        "five_hour": view.pacing["five_hour"],
        "seven_day": view.pacing["seven_day"],
        "fable": view.pacing["fable"],
        "paused": view.pause is not None,
        "resets_at": pause.get("resets_at"),
        "window": pause.get("window"),
        "utilization": pause.get("utilization"),
        "reason": pause.get("reason"),  # `login` while the service refuses the login (ticket 128), else None
        "stop_at": stop_at,
        "cheap_at": cheap_at,
    }


def stepping_down(reading, policy=None):
    """What the window line says while `cheap_at` steps launches one rung down (decision 16), or None.

    `stepping down one rung` while the windows every model draws on are at `cheap_at`, since every
    launch steps. While Fable's weekly window alone is, only a Fable launch steps, and the line names
    the rung it steps to (`stepping down to r6 fable low`), read from the ladder `policy` names; a
    caller with no policy to read says one rung, which is what the step is either way.
    """
    if steps_down(reading.get("action")):
        return "stepping down one rung"
    if not steps_down(reading.get("fable_action")):
        return None
    stepped = _fable_step(policy)
    return "stepping down to %s" % stepped if stepped else "stepping down one rung"


def _fable_step(policy):
    """The label of the rung a Fable launch steps down to (`r6 fable low`), or None when the ladder has no such step."""
    from wayline import conductor  # the conductor imports this module; the rung ladder is resolved there

    try:
        rungs = conductor.ladder(policy or {})
    except conductor.ConductorError:
        return None
    for index in range(len(rungs), 0, -1):
        if conductor.rung_family(policy, index) != FABLE:
            continue
        stepped = conductor.stepped_down(policy, index)
        if stepped != index:
            entry = rungs[stepped - 1]
            return rung_label(stepped, entry["model"], entry["effort"])
    return None


# The events a launch or a judgment made by fallback carries `fallback_from` on (decision 15), which the hold line counts.
FELL_BACK = (TICKET_LAUNCHED, VERDICT, DECISION)


def hold_status(project, events, harness=None, graph=None, fields=None, view=None):
    """The hold on Fable's weekly window as `status` shows it, or None while no hold stands (decision 15).

    `consent` is the fallback consent the conductor falls back or waits by, and `stated` whether anyone
    recorded it (`fallback_consent`). `waiting` counts the launches on Fable the hold holds
    (`_waiting_on_fable`). `fallen_back` counts the `ticket_launched`, `verdict`, and `decision` events
    carrying `fallback_from` since the `paused` that began the hold, an attempt's launches once: a
    fallback launch refused and launched again, or relaunched after a restart, is still one piece of
    Fable work on Opus. `line` is the hold line, which `status` prints under the window line and the
    dashboard's overview shows. `view` is the journal already replayed, when the caller has it.
    """
    view = replay.replay(events) if view is None else view
    if view.hold is None:
        return None
    consent, stated = fallback_consent(harness, view)
    began = None
    for index, event in enumerate(events):
        payload = event.get("payload") or {}
        if payload.get("model") != FABLE:
            continue
        if event.get("event") == UNPAUSED:
            began = None
        elif event.get("event") == PAUSED and began is None:
            began = index
    launches, fallen_back = set(), 0
    for event in events[began or 0:]:
        payload = event.get("payload") or {}
        if event.get("event") not in FELL_BACK or not payload.get("fallback_from"):
            continue
        if event.get("event") == TICKET_LAUNCHED:
            if (payload.get("ticket"), payload.get("attempt")) in launches:
                continue
            launches.add((payload.get("ticket"), payload.get("attempt")))
        fallen_back += 1
    hold = {
        "resets_at": view.hold.get("resets_at"),
        "consent": consent,
        "stated": stated,
        "waiting": _waiting_on_fable(project, events, view, graph or empty_graph(), fields or {}, falls_back_now(consent, view)),
        "fallen_back": fallen_back,
    }
    hold["line"] = render_hold(hold)
    return hold


def _waiting_on_fable(project, events, view, graph, fields, falls_back):
    """How many launches on Fable the hold holds, as the journal and the ticket files tell it.

    While the consent does not fall back: every frontier ticket whose tier is Fable, and every running
    ticket whose Fable session waits to start again: one a limit stopped (its result journaled as
    unusable) or one owed its acceptance resume (its result valid and the acceptance after it failed),
    with nothing started since, and every done ticket whose verdicts run on Fable and have not all
    passed, counted once, since they wait whole. Under `auto` nothing waits: the tickets and their
    verdicts alike are taken on Opus.
    """
    from wayline import gates  # the gates import this module; the hold line is the one view that needs them

    if falls_back:
        return 0
    from wayline import conductor  # the conductor imports this module; the rung ladder is resolved there

    policy = policy_for(project)

    def on_fable(difficulty):
        try:
            return conductor.tier_for(policy, difficulty).family == FABLE
        except conductor.ConductorError:
            return False

    waiting = sum(1 for entry in frontier(graph) if on_fable(entry.get("difficulty")))
    failed = set()
    for event in events:
        payload = event.get("payload") or {}
        key = (payload.get("ticket"), payload.get("attempt"))
        if event.get("event") == TICKET_RESULT:
            failed.discard(key)
        elif event.get("event") == ACCEPTANCE:
            (failed.discard if payload.get("pass") else failed.add)(key)
    for entry in _with_status(graph, "running"):
        known = view.tickets.get(entry["id"])
        attempt = known.latest if known is not None else None
        if (attempt is not None and family(attempt.model) == FABLE and attempt.owed == replay.RESULT
                and (not attempt.sessions[-1].result.get("valid") or (entry["id"], attempt.number) in failed)):
            waiting += 1
    for entry in _with_status(graph, "done"):
        known, ticket = view.tickets.get(entry["id"]), fields.get(entry["id"])
        attempt = known.latest if known is not None else None
        if attempt is None or ticket is None or not gates.verifies_on_fable(policy, attempt.model):
            continue
        asks = gates.ticket_asks(ticket, entry.get("difficulty"), attempt.model, relative_path(ticket),
                                 commit=view.integrated.get(entry["id"]), outputs=ticket.get("outputs") or [], rung=attempt.rung)
        if any(ask.verdict_type not in view.passed(entry["id"]) for ask in asks):
            waiting += 1
    return waiting


def stopping_view(harness, events, now=None, jobs=None):
    """The stopping rule and each budget, with what was used of it: what `status` shows in place of GOAL.json's stop (ticket 87).

    `jobs` are the job files by id (`stopping.job_records`), which the GPU hours read each attempt's end and share from."""
    from wayline import stopping  # the stopping module imports this one
    now = time.time() if now is None else now
    budgets = harness.get("budgets") or {}
    used = {"wallclock_hours": stopping.wallclock_hours(events, now), "gpu_hours": stopping.gpu_hours(events, now, jobs)}
    return {"rule": stopping.rule_of(harness), "line": stopping.describe_rule(stopping.rule_of(harness)),
            "budgets": {name: {"limit": budgets.get(name), "used": round(used[name], 2)} for name in stopping.BUDGETS},
            "spent": [name for name, _, _ in stopping.spent(harness, events, now, jobs)]}


def _job_records(project):
    from wayline import stopping  # the stopping module imports this one
    return stopping.job_records(project)


def objectives_view(project, problems=None, events=()):
    """Each objective's id, question, status, and its goal's metric, target, and best kept value (None for an objective without a measure).

    What `status` shows in place of GOAL.json's latest reading (decision 17): an objective's status is the record's,
    which code alone writes, and a goal's best kept value is recomputed from its own `progress` events (ticket 87).
    An unreadable record is a problem, never a crash.
    """
    from wayline import goal as goals  # the goal module imports the objectives module, which imports this one
    from wayline.objectives import read_objectives
    try:
        objectives = read_objectives(project)
    except (OSError, ValueError) as failure:
        if problems is not None:
            problems.append("objectives.json: %s" % failure)
        return []
    progress = goals.progress_payloads(events)
    view = []
    for objective in objectives:
        measure = objective.get("measure") if isinstance(objective.get("measure"), dict) else None
        view.append({"id": objective.get("id"), "text": objective.get("text"), "status": objective.get("status"),
                     "metric": measure.get("metric") if measure else None, "direction": measure.get("direction") if measure else None,
                     "target": measure.get("target") if measure else None, "answer": objective.get("answer"),
                     "best": goals.best_kept(progress, objective, baseline=False) if measure else None,
                     "reached": goals.reached(progress, objective) if measure else None})
    return view


# --- rendering --------------------------------------------------------------------------------------


def render_status(view):
    """The text `wayline status` prints."""
    lines = []
    head = "project  %s  (%s)" % (view["name"], view["project"])
    lines.append(head + ("  [active]" if view["active"] else ""))
    lines.append("harness  %s   autonomy %s   radius %s" % (view["harness_tag"], view["autonomy"], view["radius"]))
    lines.append("")
    if (view.get("position") or {}).get("first"):
        from wayline.position import render_view  # the position module imports this one
        lines.extend(render_view(view["position"]))
        lines.append("")
    lines.extend(_render_tickets("frontier", view["frontier"]))
    lines.extend(_render_tickets("running tickets", view["running"]))
    lines.extend(_render_jobs(view["jobs"]))
    lines.extend(_render_decisions(view["decisions"]))
    lines.extend(_render_needs_human(view.get("needs_human") or []))
    lines.extend(_render_decided(view.get("decided") or []))
    if view.get("account"):
        lines.append(view["account"]["line"])
    lines.append(_render_window(view["window"]))
    if view.get("hold"):
        lines.append(view["hold"]["line"])
    if view.get("objectives"):
        lines.extend(_render_objectives(view["objectives"]))
    else:
        lines.append("objectives  none recorded (wayline objective add)")
    if view.get("stopping"):
        lines.append(_render_stopping(view["stopping"]))
    if view.get("resources") is not None:
        lines.extend(render_resources(view["resources"]))
    lines.append("")
    counts = "   ".join("%s %d" % (status, count) for status, count in view["counts"].items() if count)
    lines.append("tickets  " + (counts or "none"))
    lines.append("")
    lines.append(_events_heading(len(view["events"])))
    for event in view["events"]:
        lines.append("  " + _render_event(event))
    if view["problems"]:
        lines.append("")
        lines.append("problems (%d)" % len(view["problems"]))
        for problem in view["problems"]:
            lines.append("  " + problem)
    # The column padding above is how the eye finds a field; it must not survive to the end of a
    # line, where it is only invisible noise in a terminal, a diff, and a copied paste.
    return "\n".join(line.rstrip() for line in lines)


def _events_heading(count):
    if not count:
        return "last events  none"
    return "last %d event%s" % (count, "" if count == 1 else "s")


def _render_tickets(heading, entries):
    lines = ["%s (%d)" % (heading, len(entries))]
    for entry in entries:
        note = "  attempt %d" % entry["attempt"] if entry.get("attempt") else ""
        if entry.get("launch"):
            note += "  " + entry["launch"]  # `r5 opus high`, the rung the attempt ran on (decision 16)
        lines.append("  #%-3d %-10s d%d  %-14s %s%s" % (entry["id"], entry["kind"], entry["difficulty"], entry["role"], entry["title"], note))
    lines.append("")
    return lines


def _render_jobs(jobs):
    lines = ["running jobs (%d)" % len(jobs)]
    for job in jobs:
        lines.append("  %-12s ticket %-4d %-8s %s" % (job["id"], job["ticket"], job["status"], job.get("unit") or job["backend"]))
    lines.append("")
    return lines


def _render_decisions(decisions):
    lines = ["open decision tickets (%d)" % len(decisions)]
    for entry in decisions:
        marks = [mark for mark in ("human_only" if entry.get("human_only") else "", "blocking %s" % entry["blocking"] if entry.get("blocking") else "") if mark]
        timeout = "  falls back at %s unless answered" % entry["falls_back_at"] if entry.get("falls_back_at") else ""
        lines.append("  #%-3d %s%s%s" % (entry["id"], entry["title"], ("  (%s)" % ", ".join(marks)) if marks else "", timeout))
    lines.append("")
    return lines


def _render_needs_human(entries):
    """The tickets waiting for a person, each with why: a ticket the chain left on the top rung says so (decision 16)."""
    lines = ["tickets needing a person (%d)" % len(entries)]
    for entry in entries:
        note = "  (%s)" % entry["note"] if entry.get("note") else ""
        lines.append("  #%-3d %s%s" % (entry["id"], entry["title"], note))
        if entry.get("question"):
            lines.append("       %s" % _short_question(entry["question"]))
    lines.append("")
    return lines


def _short_question(question):
    """A question's first line, cut to what a terminal line holds."""
    first = question.split("\n")[0].strip()
    return first if len(first) <= 100 else first[:97] + "..."


def _render_decided(decided):
    """The decisions made for the owner and not yet reviewed, the decider's first, each with its rationale under it.

    `status_view` has already narrowed them (ticket 89): the owner's own answers, the superseded ones, and the
    reviewed ones are in `DECISIONS.md`, the dashboard's log, and the account, not here.
    """
    shown = [entry for entry in decided if not entry.get("superseded")]
    if not shown:
        return []
    lines = ["decided for you, not yet reviewed (%d)" % len(shown)]
    for entry in shown:
        subject = ("ticket %d" % entry["ticket"] if entry.get("ticket") is not None
                   else entry.get("id") or "intake")
        confidence = "  (confidence %s)" % _number(entry["confidence"]) if entry.get("confidence") is not None else ""
        lines.append("  %-4s %-8s %s: %s%s" % (entry.get("decision") or "", entry.get("decided_by") or "unknown", subject,
                                              _one_line(entry.get("answer")), confidence))
        if entry.get("decided_by") == "decider" and entry.get("rationale"):
            lines.append("                rationale: %s" % _one_line(entry["rationale"]))
    lines.append("")
    return lines


def _one_line(text, limit=100):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _render_window(window):
    """The pacing action, the pause with its reset time when there is one, the utilizations with Fable's weekly window last, and the step down.

    The step down of decision 16 closes the line (`stepping down one rung`), so the owner reads
    beside the utilizations what they are costing each launch; the hold line of decision 15 follows.
    """
    parts = ["window   %s" % window["action"]]
    if window["paused"] and window.get("reason") == LOGIN:
        parts.append("paused: the service refused the login")
    elif window["paused"]:
        parts.append("paused on %s until %s" % (window["window"] or "unknown", window["resets_at"] or "unknown"))
    for key in ("five_hour", "seven_day", "fable"):
        parts.append("%s %s" % (key, "unknown" if window[key] is None else _number(window[key])))
    if window.get("stepping_down"):
        parts.append(window["stepping_down"])
    if window.get("blind"):
        parts.append("blind: no window read, cheap_only until one is")
    if window.get("launch_cap") is not None:
        parts.append("launches %d of %d in five hours" % (window["launches"], window["launch_cap"]))
        if window.get("launch_waits_until"):
            parts.append("the next launch waits until %s" % window["launch_waits_until"])
    return "   ".join(parts)


def render_hold(hold):
    """The hold line of decision 15: `fable    held until <reset>   consent <consent>   waiting <n>   fallen back <m>`."""
    return "fable    held until %s   consent %s   waiting %d   fallen back %d" % (
        hold["resets_at"] or "unknown", hold["consent"] if hold["stated"] else UNSET_CONSENT, hold["waiting"], hold["fallen_back"])


def _render_objectives(objectives):
    opened = sum(1 for objective in objectives if objective["status"] == "open")
    lines = ["objectives  %d open of %d" % (opened, len(objectives))]
    width = max(len(str(objective["status"])) for objective in objectives)
    for objective in objectives:
        line = "  %s  %-*s  %s" % (objective["id"], width, objective["status"], _one_line(objective["text"]))
        if objective["metric"] is not None:
            target = "with no target" if objective["target"] is None else "to %s" % _number(objective["target"])
            best = "" if objective.get("best") is None else ", best kept %s%s" % (_number(objective["best"]), ", reached" if objective.get("reached") else "")
            line += "  (goal: `%s` %s %s%s)" % (objective["metric"], "down" if objective["direction"] == "down" else "up", target, best)
        lines.append(line)
    return lines


def _render_stopping(stopping):
    def budget(name, words):
        found = stopping["budgets"][name]
        if found["limit"] is None:
            return "%s no limit (%s used)" % (words, _number(found["used"]))
        return "%s %s of %s%s" % (words, _number(found["used"]), _number(found["limit"]), " SPENT" if name in stopping["spent"] else "")
    return "stopping  %s; budgets: %s, %s (hours)" % (stopping["line"], budget("wallclock_hours", "wall clock"),
                                                     budget("gpu_hours", "GPU"))


def _number(value):
    if isinstance(value, float):
        return ("%.4f" % value).rstrip("0").rstrip(".")
    return str(value)


def _render_event(event):
    payload = event.get("payload") or {}
    ticket = "#%s" % event["ticket"] if event.get("ticket") is not None else ""
    interesting = [(key, value) for key, value in payload.items() if key != "ticket" and value not in (None, [], {}, "")]
    detail = " ".join("%s=%s" % (key, _short(value)) for key, value in interesting[:3])
    return "%-24s %-16s %-5s %s" % (event.get("ts", ""), event.get("event", ""), ticket, detail)


def _short(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value[:3]) + ("..." if len(value) > 3 else "")
    if isinstance(value, dict):
        return "{%d keys}" % len(value)
    text = str(value)
    return text if len(text) <= 40 else text[:37] + "..."


# --- switch -------------------------------------------------------------------------------------------


def switch_project(path, by="cli", wait=None):
    """Point the machine at another project, journalling `switched` in both (decision 1).

    A conductor running on the project being left is asked to drain first: `control stop` with
    `drain` and the project switched to. It launches nothing new, waits for its running workers,
    and ends with `run_ended switched`, leaving its jobs to finish on their own. `wait(project)`
    blocks until it has ended (`wait_for_conductor` by default), and only then is `switched`
    journaled and the pointer moved, so one project never has a conductor draining while the next
    one's starts. `drained` in the report is that conductor's heartbeat, or None when none was
    running. `by` is who asked: `cli`, or `dashboard` for its switch action.
    """
    target = Path(path).expanduser().resolve()
    if not is_project(target):
        raise ProjectError("%s is not a wayline project (no %s); run wayline init %s" % (target, HARNESS_JSON, target))
    previous = read_active()
    previous = previous.resolve() if previous is not None else None
    if previous == target:
        return {"from": None if previous is None else str(previous), "to": str(target), "moved": False, "drained": None}
    payload = {"from": str(previous) if previous else None, "to": str(target)}
    drained = None
    if previous is not None and is_project(previous):
        drained = conductor_holder(previous)
        if drained is not None:
            control(previous, "stop", {"drain": True, "switch_to": str(target)}, by=by)
            (wait or wait_for_conductor)(previous)
        Ledger(previous).append_event(SWITCHED, payload)
    Ledger(target).append_event(SWITCHED, payload)
    register(target, read_harness(target).get("harness_tag", TAG))
    set_active(target)
    return {"from": payload["from"], "to": payload["to"], "moved": True, "drained": drained}


# How often `switch` looks whether the conductor it asked to drain has ended, in seconds.
DRAIN_POLL_S = 2


def wait_for_conductor(project):
    """Block until no conductor holds `project`'s heartbeat, which is when the drained run has ended.

    The drain lasts as long as the conductor's running workers do. A conductor that is killed lets
    go of its lock as it dies, so this never waits on a dead one.
    """
    while conductor_holder(project) is not None:
        time.sleep(DRAIN_POLL_S)


# --- autonomy ---------------------------------------------------------------------------------------------


def set_autonomy(project, autonomy, by="cli"):
    """`wayline switch --autonomy`: write the setting to `harness.json` and journal `control autonomy`.

    Raising is allowed at any moment, from the command line, the grill, or the dashboard: a running
    conductor applies the event at its next wave, and `harness.json` is what the next run starts
    from. Lowering is allowed only while no conductor holds the project, because an autonomous run
    is not to be lowered by a passing remark in the middle of it (BRIEF 6.2); with one running it is
    refused and nothing is written. `harness.json` is written before the event is journaled, so a
    crash between the two leaves a run that starts from the new setting rather than a journal the
    next `run_started` contradicts. `by` is `cli`, or `dashboard` for its autonomy action. A raise to
    `autonomous` is refused while no objective is open (decision 17), because an autonomous run asks the
    owner nothing after its setup, and setup cannot end without something to answer.

    While a conductor runs, the autonomy it holds is the journal's (`run_started` and the `control`
    events after it), which a hand edit of `harness.json` does not change. A change is measured
    against both, so an edited file cannot pass a lowering off as a raise, and a run the file already
    names the new setting for is still raised.

    Returns `{from, to, changed, conductor}`, `conductor` being the running conductor's heartbeat.
    """
    project = Path(project).resolve()
    levels = list(AUTONOMY)
    if autonomy not in levels:
        raise ProjectError("autonomy is one of %s, got %r" % (", ".join(levels), autonomy))
    ledger = Ledger(project)
    with ledger.lock():
        harness = read_harness(project)
        written = harness["autonomy"]
        holder = conductor_holder(project)
        held = [written]
        if holder is not None:
            events, _ = ledger.read_events()
            running = replay.replay(events).autonomy
            if running in levels:
                held.append(running)
        report = {"from": held[-1], "to": autonomy, "changed": any(level != autonomy for level in held), "conductor": holder}
        if not report["changed"]:
            return report
        if autonomy == "autonomous":
            from wayline.objectives import open_objectives  # the objectives module imports this one
            if not open_objectives(project):
                # Setup cannot end without an objective (decision 17): an autonomous run asks nothing after it.
                raise ProjectError(
                    "autonomy is raised to autonomous only once an objective is open, and no objective is open on %s; "
                    "record what the project should answer first with wayline objective add \"<question>\"" % project)
        if holder is not None and any(levels.index(autonomy) < levels.index(level) for level in held):
            raise ProjectError(
                "autonomy is lowered only while no conductor is running, and the conductor (pid %s) is running on %s at %s; "
                "wayline stop --project %s, then wayline switch --autonomy %s once it has ended"
                % (holder.get("pid", "?"), project, max(held, key=levels.index), project, autonomy))
        if written != autonomy:
            updated = dict(harness, autonomy=autonomy)
            write_harness(project, updated, "autonomy %s" % autonomy)
        control(project, "autonomy", {"autonomy": autonomy}, by=by)
    return report


# --- the fallback consent -------------------------------------------------------------------------------------


def fallback_consent(harness, view=None):
    """`(consent, stated)`: the fallback consent a project holds, and whether anyone stated it (decision 15).

    A `control model_fallback` journaled during the run a replayed `view` is folding wins while that run
    is open, because the switch and the dashboard's action journal it after writing `harness.json`, and a
    hand edit of the file does not change what the run was told; once the run ends, and when a new run
    starts, `harness.json` says it again. A project whose
    `harness.json` has no `model_fallback` behaves as `ask`, and `stated` False is how it stays
    distinguishable from an explicit `ask`.
    """
    if view is not None and view.model_fallback in CONSENTS:
        return view.model_fallback, True
    value = (harness or {}).get("model_fallback")
    return (value, True) if value in CONSENTS else (ASK, False)


def falls_back_now(consent, view):
    """Whether Fable work falls back to Opus under `consent` while Fable's weekly window is spent (decision 15).

    `auto` falls back and `wait` waits. Under `ask`, which a project that never recorded a consent behaves as, it is
    the answer to the ask about the window the hold in `view` waits for: `fall back` or `always fall back`, given by
    the owner or by the conductor at the ask's timeout. Before an answer, after any other, and with no hold to ask
    about, it waits.
    """
    if consent == AUTO:
        return True
    if consent != ASK or view is None or view.hold is None:
        return False
    ticket = view.ask_for(view.hold.get("resets_at"))
    answered = view.answers.get(ticket) if ticket is not None else None
    return answered is not None and ask_falls_back(answered.get("answer"))


def ask_falls_back_at(harness, view, ticket, autonomy, policy=None):
    """When the ask on `ticket` falls back unanswered, as the journal writes a time; None when no timeout applies to it.

    Only a project that never recorded a consent (`fallback_consent`), under autonomy `autonomous`, times out, once
    `policy.model_fallback.ask_timeout_hours` have passed since the ask was opened (decision 15). An explicit `ask`
    never does, the other autonomies wait for an answer or the reset, and an ask answered already, or closed by the
    conductor, has no timeout left.
    """
    ask = view.asks.get(ticket)
    if ask is None or ticket in view.answers or autonomy != "autonomous":
        return None
    if fallback_consent(harness, view)[1]:
        return None
    opened = epoch(ask.get("opened"))
    return None if opened is None else iso(opened + ask_hours(policy)[1] * 3600)


def consent_for(project, view=None):
    """The project's fallback consent as `(consent, stated)`: its `harness.json` under what the run in `view` heard.

    One reader for the conductor (once a wave), the tick (before it relaunches one), and every launch outside
    the conductor (`fable_hold`), so the three never disagree about the consent. A `harness.json` that cannot
    be read is a consent nobody stated, which waits as `ask` does.
    """
    try:
        harness = read_harness(project)
    except (ProjectError, ValueError, OSError):
        harness = {}
    return fallback_consent(harness, view)


def fable_hold(project, now=None):
    """The hold on Fable's weekly window a session launched outside the conductor meets now, or None (decision 15).

    `{"resets_at", "consent", "stated", "falls_back"}` while the journal's hold stands and its reset is still ahead of
    `now` (no conductor may be running to journal the `unpaused`), with the fallback consent (`consent_for`) and
    whether it falls back under that consent and the answer to the ask about the window (`falls_back_now`). The report's writer and the gates outside the conductor ask this; the conductor asks
    the view it keeps between waves instead. A journal that cannot be read is no hold.
    """
    try:
        events, _ = Ledger(Path(project)).read_events()
    except (ProjectError, ValueError, OSError):
        return None
    view = replay.replay(events)
    if view.hold is None:
        return None
    resets = epoch(view.hold.get("resets_at"))
    if resets is not None and resets <= (time.time() if now is None else now):
        return None
    consent, stated = consent_for(project, view)
    return {"resets_at": view.hold.get("resets_at"), "consent": consent, "stated": stated, "falls_back": falls_back_now(consent, view)}


def fable_falls_back(project, now=None):
    """Whether a launch on Fable made outside the conductor falls back to Opus now: a hold stands (`fable_hold`) and it falls back."""
    hold = fable_hold(project, now)
    return hold is not None and hold["falls_back"]


def set_model_fallback(project, consent, by="cli"):
    """`wayline switch --fallback`: write the consent to `harness.json`, then journal `control model_fallback`.

    Any consent is accepted at any time, with a conductor running or not, since none of the three takes an
    irreversible step. A running conductor applies the event at its next wave, and `harness.json` is what the
    next run starts from; it is written first, so a crash between the two leaves a run that starts from the
    new consent. `by` is `cli`, or `dashboard` for its `model_fallback` action.

    A change is measured against `harness.json` and against the consent a run still open in the journal
    holds, so neither a hand edit of the file nor an intake that wrote it can pass a change off as none. An explicit `ask` on a
    project without the key is a change: it records that the owner answered.

    Returns `{from, to, changed, conductor}`, `from` None for a project that never recorded a consent.
    """
    project = Path(project).resolve()
    if consent not in CONSENTS:
        raise ProjectError("the fallback consent is one of %s, got %r" % (", ".join(CONSENTS), consent))
    ledger = Ledger(project)
    with ledger.lock():
        harness = read_harness(project)
        written = harness.get("model_fallback")
        holder = conductor_holder(project)
        held = [written]
        events, _ = ledger.read_events()
        running = replay.replay(events).model_fallback
        if running in CONSENTS:
            held.append(running)
        report = {"from": held[-1], "to": consent, "changed": any(value != consent for value in held), "conductor": holder}
        if not report["changed"]:
            return report
        if written != consent:
            updated = {}
            for key, value in harness.items():
                if key != "model_fallback":
                    updated[key] = value
                if key == "radius":
                    updated["model_fallback"] = consent  # beside autonomy and radius, where the intake writes it
            updated.setdefault("model_fallback", consent)
            write_harness(project, updated, "fallback consent %s" % consent)
        control(project, "model_fallback", {"model_fallback": consent}, by=by)
    return report


def set_plotting(project, library, by="cli", **options):
    """`wayline switch --plotting`, and the dashboard's select (ticket 121): `wayline.plotting.set_plotting` (ticket 102)."""
    from wayline import plotting
    return plotting.set_plotting(project, library, by=by, **options)


# --- the ladder consent ---------------------------------------------------------------------------------------


def ladder_consent(harness, view=None):
    """`(consent, stated)`: the ladder consent a project holds, and whether anyone stated it (decision 16).

    Read exactly as `fallback_consent` reads the fallback consent: a `control ladder_changes` journaled during
    the run a replayed `view` is folding wins while that run is open, because the switch and the dashboard's
    action journal it after writing `harness.json`; once the run ends, and when a new run starts,
    `harness.json` says it again. A project whose `harness.json` has no `ladder_changes` behaves as `ask`, and
    `stated` False is how it stays distinguishable from an explicit `ask`.
    """
    if view is not None and getattr(view, "ladder_changes", None) in LADDER_CONSENTS:
        return view.ladder_changes, True
    value = (harness or {}).get("ladder_changes")
    return (value, True) if value in LADDER_CONSENTS else (ASK, False)


def ladder_is_human_only(harness, view=None):
    """Whether a decision of class `ladder` opens `human_only` (decision 16).

    It does under `ask`, which a project that never recorded a consent behaves as, and it does not under
    `auto`, where the decider may answer it. Under `interactive` and `checkpoints` the consent changes
    nothing that the owner sees, because every decision ticket waits for the owner there anyway
    (`schedule.awaits_owner`).
    """
    return ladder_consent(harness, view)[0] != AUTO


def human_only_class(name):
    """The class a `human_only` entry names: `goal` is read as `objective`, which covers goals (decision 17)."""
    return OBJECTIVE_CLASS if name == OLD_GOAL_CLASS else name


def human_only_named(names):
    """`harness.json`'s `human_only` entries as the classes they name, in order, each once, `goal` read as `objective`."""
    return list(dict.fromkeys(human_only_class(name) for name in names or () if isinstance(name, str)))


def human_only_classes_now(harness, view=None):
    """The decision classes the decider never resolves right now: `harness.json`'s, plus `ladder` while the consent is not `auto`.

    One reader for the decider's prompt and for whoever opens a decision, so the prompt and the ticket never
    disagree about the class (decision 16). An old `goal` entry is read as `objective` (decision 17).
    """
    classes = human_only_named((harness or {}).get("human_only"))
    if ladder_is_human_only(harness, view) and LADDER_CLASS not in classes:
        classes.append(LADDER_CLASS)
    return classes


def set_ladder_changes(project, consent, by="cli"):
    """`wayline switch --ladder`: write the consent to `harness.json`, then journal `control ladder_changes`.

    Built the way `set_model_fallback` is built, and for the same reasons. Either consent is accepted at any
    time, with a conductor running or not, since neither takes an irreversible step. A running conductor
    applies the event at its next wave, and `harness.json` is what the next run starts from; it is written
    first, so a crash between the two leaves a run that starts from the new consent. `by` is `cli`, or
    `dashboard` for its `ladder_changes` action.

    A change is measured against `harness.json` and against the consent a run still open in the journal holds,
    so neither a hand edit of the file nor an intake that wrote it can pass a change off as none. An explicit
    `ask` on a project without the key is a change: it records that the owner answered.

    Returns `{from, to, changed, conductor}`, `from` None for a project that never recorded a consent.
    """
    project = Path(project).resolve()
    if consent not in LADDER_CONSENTS:
        raise ProjectError("the ladder consent is one of %s, got %r" % (", ".join(LADDER_CONSENTS), consent))
    ledger = Ledger(project)
    with ledger.lock():
        harness = read_harness(project)
        written = harness.get("ladder_changes")
        holder = conductor_holder(project)
        held = [written]
        events, _ = ledger.read_events()
        running = replay.replay(events).ladder_changes
        if running in LADDER_CONSENTS:
            held.append(running)
        report = {"from": held[-1], "to": consent, "changed": any(value != consent for value in held), "conductor": holder}
        if not report["changed"]:
            return report
        if written != consent:
            # Beside the fallback consent, where the intake writes it, and beside radius on a project that never stated one.
            after = "model_fallback" if "model_fallback" in harness else "radius"
            updated = {}
            for key, value in harness.items():
                if key != "ladder_changes":
                    updated[key] = value
                if key == after:
                    updated["ladder_changes"] = consent
            updated.setdefault("ladder_changes", consent)
            write_harness(project, updated, "ladder consent %s" % consent)
        control(project, "ladder_changes", {"ladder_changes": consent}, by=by)
    return report


# --- the pacing thresholds -------------------------------------------------------------------------------


def pacing_thresholds(project, harness=None, view=None, harness_root=None):
    """`(stop_at, cheap_at)` as the conductor paces by them: `policy.pacing`, under `harness.json`'s, under a `control pacing` event's."""
    harness = read_harness(project) if harness is None else harness
    view = replay.replay(Ledger(Path(project)).read_events()[0]) if view is None else view
    return thresholds(policy_for(project, harness_root).get("pacing"), harness.get("pacing"), view.thresholds)


def answering_autonomy(project, harness, view):
    """The autonomy decision tickets are answered under now (ticket 35).

    While a conductor holds the project it is the one that run holds, from the journal (`run_started`, then
    `control autonomy`), which a hand edit of `harness.json` does not change; otherwise `harness.json`'s, which is
    what the next run starts from.
    """
    if view.autonomy in AUTONOMY and conductor_holder(project) is not None:
        return view.autonomy
    return harness.get("autonomy")


def set_pacing(project, stop_at=None, cheap_at=None, by="cli"):
    """`wayline switch --stop-at/--cheap-at`: write the pacing thresholds to `harness.json`, then journal `control pacing`.

    The thresholds are fractions of a usage window (decision 5): at `stop_at` nothing that needs a model
    launches, and at `cheap_at` every launch runs one rung down the rung ladder (decision 16). Either may be given alone, and the other keeps
    what the project holds; a `cheap_at` above the `stop_at` it would pair with is refused. Allowed at any
    time, as the fallback consent is: a running conductor applies the event at its next wave, and
    `harness.json` is what the next run starts from, written first so a crash between the two leaves a run
    that starts from the new thresholds. The change is measured against what the conductor paces by, which
    is `policy.pacing` under `harness.json`'s under those a `control pacing` set, and against the first two alone.
    `by` is `cli`, or `dashboard` for its pacing action.

    Returns `{from, to, changed, conductor}`, each threshold pair as `{stop_at, cheap_at}`.
    """
    given = {key: value for key, value in (("stop_at", stop_at), ("cheap_at", cheap_at)) if value is not None}
    if not given:
        raise ProjectError("give stop_at, cheap_at, or both")
    for key, value in given.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
            raise ProjectError("%s is a fraction from 0 to 1, got %r" % (key, value))
    project = Path(project).resolve()
    ledger = Ledger(project)
    with ledger.lock():
        harness = read_harness(project)
        events, _ = ledger.read_events()
        base = policy_for(project).get("pacing")
        held = dict(zip(("stop_at", "cheap_at"), thresholds(base, harness.get("pacing"), replay.replay(events).thresholds)))
        written = dict(zip(("stop_at", "cheap_at"), thresholds(base, harness.get("pacing"))))
        target = dict(held, **given)
        if target["cheap_at"] > target["stop_at"]:
            raise ProjectError("cheap_at %g is above stop_at %g: the step down one rung is what a window costs before the stop, not after it"
                               % (target["cheap_at"], target["stop_at"]))
        holder = conductor_holder(project)
        report = {"from": held, "to": target, "changed": held != target or written != target, "conductor": holder}
        if not report["changed"]:
            return report
        if written != target:
            updated = dict(harness, pacing=dict(harness.get("pacing") or {}, **target))
            write_harness(project, updated, "pacing stop_at %g, cheap_at %g" % (target["stop_at"], target["cheap_at"]))
        if held != target:
            control(project, "pacing", dict(target), by=by)
    return report


# --- steering a running conductor ------------------------------------------------------------------------


def control(project, command, args=None, by="cli"):
    """Journal one `control` event for the conductor to apply at its next wave (decision 1).

    The verbs `pause`, `resume`, `stop [--drain]`, `cancel <id>`, and `rerun <id>` are this, and so
    is `switch` asking a running conductor to drain: the journal is the bus, and the conductor is the
    one process that acts on what it carries. `by` is `cli`, or `dashboard` for its actions.
    """
    args = dict(args or {})
    ticket = args.get("ticket")
    return Ledger(Path(project).resolve()).append_event(
        CONTROL, {"command": command, "args": args, "by": by},
        ticket=ticket if isinstance(ticket, int) and not isinstance(ticket, bool) else None)


def steer_ticket(project, command, identifier, by="cli", fresh=False):
    """`wayline cancel <id>` and `wayline rerun <id> [--fresh]`: journal the control event for a ticket the project has.

    The conductor ends the ticket's running worker at its next wave, then parks the ticket (`cancel`) or
    opens it for a new attempt (`rerun`). A rerun `fresh` also drops what the ticket's failures raised: they leave
    the run's count, and it launches at its own difficulty level (ticket 128). A ticket id the project does not have
    is refused, and nothing is journaled. `by` is `cli`, or `dashboard` for its cancel and rerun actions.
    """
    if command not in ("cancel", "rerun"):
        raise ProjectError("a ticket is steered with cancel or rerun, got %r" % (command,))
    if isinstance(identifier, bool) or not isinstance(identifier, int):
        raise ProjectError("a ticket id is a whole number, got %r" % (identifier,))
    project = Path(project).resolve()
    if identifier not in {ticket["id"] for ticket in read_tickets(project)}:
        raise ProjectError("%s has no ticket %d" % (project, identifier))
    if fresh and command != "rerun":
        raise ProjectError("only a rerun is fresh")
    return control(project, command, dict({"ticket": identifier}, **({"fresh": True} if fresh else {})), by=by)


def answer(project, identifier, text, rationale=None, confidence=None, by="cli"):
    """Answer a decision ticket: `## Answer` in its file, and `decision` with `decided_by: human` (decision 5).

    The command line, the dashboard's answer form, and a session running `wayline answer` all answer
    through this. `rationale` and `confidence` are the owner's own reasons and certainty when they gave
    them, which a session carries over from the conversation; they are journaled, and the file keeps the
    answer alone, because the text under `## Answer` is what the file says the answer is.

    The conductor closes the ticket at its next wave. A ticket that is not an open decision ticket
    is refused, and so is one already answered, or closed by the conductor; `wayline rerun` asks a decision
    ticket's question again. The checks and both writes hold the ledger's lock, so two answers given at once
    are never both taken. An answer to the ask of decision 15 that reads `always fall back` or `always wait`
    also sets the fallback consent to `auto` or `wait` (`set_model_fallback`, told `by`), under the same lock and
    before the answer is written, so a consent that cannot be set is refused with no answer journaled; an answer
    whose write fails after it leaves an ask the next wave closes as superseded under the consent it set.
    """
    if isinstance(identifier, bool) or not isinstance(identifier, int):
        raise ProjectError("a ticket id is a whole number, got %r" % (identifier,))
    text = str(text).strip()
    if not text:
        raise ProjectError("an answer needs some text")
    rationale = (str(rationale).strip() or None) if rationale is not None else None
    if confidence is not None and (isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1):
        raise ProjectError("confidence is a number from 0 to 1, got %r" % (confidence,))
    project = Path(project).resolve()
    ledger = Ledger(project)
    with ledger.lock():
        found = {ticket["id"]: ticket for ticket in read_tickets(project)}.get(identifier)
        if found is None:
            raise ProjectError("%s has no ticket %s" % (project, identifier))
        if found["kind"] != DECISION_KIND:
            raise ProjectError("ticket %d is a %s ticket, and only a decision ticket takes an answer" % (identifier, found["kind"]))
        events, _ = ledger.read_events()
        view = replay.replay(events)
        closed = view.answers.get(identifier) or {}
        if closed.get("decided_by") == "conductor":
            raise ProjectError("ticket %d was closed by the conductor (%s: %s) and takes no answer now; wayline switch --fallback "
                               "auto|ask|wait sets what Fable work does while Fable's weekly window is spent"
                               % (identifier, closed.get("answer"), closed.get("rationale") or "no reason given"))
        if found["status"] in SATISFIED + ("parked",):
            raise ProjectError("ticket %d is %s; wayline rerun %d asks its question again" % (identifier, found["status"], identifier))
        fields, body = read_ticket(tickets_dir(project) / filename(found))
        if identifier in view.answers or answer_section(body):
            raise ProjectError("ticket %d is answered already; the conductor closes it at its next wave" % identifier)
        _set_consent_by_answer(project, view, identifier, text, by)
        write_ticket(ledger, fields, with_answer(body, text))
        event = ledger.append_event(DECISION, {"ticket": identifier, "answer": text, "decided_by": "human",
                                               "rationale": rationale, "confidence": confidence}, ticket=identifier)
        graph_answered(project, ledger, fields, text)
        return event


def _set_consent_by_answer(project, view, identifier, text, by):
    """`always fall back` or `always wait` on the ask of decision 15 also journals `control model_fallback` with `auto` or `wait`."""
    consent = ALWAYS.get(ask_choice(text)) if identifier in view.asks else None
    if consent is not None:
        set_model_fallback(project, consent, by=by)


def graph_answered(project, ledger, fields, text):
    """An answer to the graph's confirmation (ticket 34) that asks for a change parks the graph's open tickets at once.

    The conductor closes an answered decision ticket at its next wave whatever the answer says, and a
    `blocking: all` ticket that is closed holds nothing; so every path an answer takes (`answer`, the file,
    the decider) calls this under the ledger's lock, and a graph the owner sent back runs nothing before
    `wayline plan` cuts it again. Any other ticket's answer is left alone. Returns the ids parked.

    The same holds for the ladder decision of a change record (ticket 45): an answer that does not approve the
    change to the rung ladder parks its harness ticket here, before the closed decision can release it. And for an
    amendment's confirmation (ticket 92): an answer that asks for a change parks the tickets cut for the amendment, which
    the confirmation alone paused.
    """
    from wayline import changes, plan, specify  # the three modules import this one

    return (list(plan.graph_sent_back(project, ledger, fields, text) or []) + changes.ladder_answered(project, fields, text, ledger=ledger)
            + specify.amendment_answered(project, ledger, fields, text))


def journal_written_answers(project, ledger):
    """Journal as the owner's every answer written into a decision ticket's `## Answer` section that the journal does not hold.

    The file is where a person answers (decision 2), so an answer written there wins over the one the
    journal held. The conductor calls this at every wave, and the tick before it decides on a relaunch,
    since either may be the first to see the edit (decision 5). Returns the payloads journaled, by ticket id. A ticket the
    conductor closed (the ask of decision 15, superseded or answered at its timeout) takes no answer from its file, as it
    takes none from `answer`; an `always` answer to the ask sets the consent, told `by: file`.

    The files and the journal are read under the ledger's lock. `answer` writes the file and then journals
    under that same lock, so an answer it is in the middle of giving is never journaled a second time from
    the file, without the rationale the owner gave.
    """
    journaled = {}
    with ledger.lock():
        written, fields = {}, {}
        for ticket in read_tickets(project):
            if ticket["kind"] == DECISION_KIND:
                text = answer_section(read_ticket(tickets_dir(project) / filename(ticket))[1])
                if text is not None:
                    written[ticket["id"]] = text
                    fields[ticket["id"]] = ticket
        if not written:
            return journaled
        events, _ = ledger.read_events()
        view = replay.replay(events)
        for identifier, text in sorted(written.items()):
            known = view.answers.get(identifier)
            if known is not None and known.get("decided_by") == "conductor":
                continue
            if known is None or str(known.get("answer") or "").strip() != text:
                _set_consent_by_answer(project, view, identifier, text, "file")
                journaled[identifier] = ledger.append_event(DECISION, {
                    "ticket": identifier, "answer": text, "decided_by": "human", "rationale": None, "confidence": None,
                }, ticket=identifier)["payload"]
                graph_answered(project, ledger, fields[identifier], text)
    return journaled


# --- the verbs ------------------------------------------------------------------------------------------





def ask_email(given, path, stream=None):
    """The address `init` stores: the flag, else the owner's answer at a terminal, else git's.

    Away from a terminal (the suite, the tick, a script) nothing is asked and git's address
    stands, so `init` stays the non-interactive command every other caller relies on.
    """
    if given:
        return given
    suggestion = detect_email(path if Path(path).is_dir() else None)
    stream = stream if stream is not None else sys.stdin
    if not (hasattr(stream, "isatty") and stream.isatty()):
        return suggestion
    print("owner address for the polite pools (Crossref, Unpaywall)%s: " % (" [%s]" % suggestion if suggestion else ""), end="", flush=True)
    try:
        answer = (stream.readline() or "").strip()
    except (OSError, ValueError, KeyboardInterrupt):
        answer = ""
    return answer or suggestion


def init_command(args):
    parser = argparse.ArgumentParser(prog="wayline init", description="lay out a project, register it, make it active, and install the user units")
    parser.add_argument("path", nargs="?", help="the project directory; it is created when it does not exist")
    parser.add_argument("--no-git", action="store_true", help="do not run git init even when the directory is not a repository")
    parser.add_argument("--email", help="the owner address the scout sends to the polite pools; git's is offered when this is omitted")
    parser.add_argument("--uninstall-units", action="store_true",
                        help="disable and remove the tick timer, the tick service, the unit that tells of a failed tick, and the dashboard service, and nothing else")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    from wayline import tick  # it imports this module
    if options.uninstall_units:
        if options.path:
            print("wayline init: --uninstall-units takes no path; the units belong to the machine, not to a project", file=sys.stderr)
            return 2
        return _uninstall_units(tick)
    if not options.path:
        print("wayline init: a path is needed (wayline init <path>), or --uninstall-units", file=sys.stderr)
        return 2
    try:
        report = init_project(options.path, git=not options.no_git, owner_email=ask_email(options.email, options.path))
    except (ProjectError, ValidationError, OSError) as failure:
        print("wayline init: %s" % failure, file=sys.stderr)
        return 1
    print("project  %s" % report["project"])
    if report["changes"]:
        for change in report["changes"]:
            print("  wrote %s" % change)
    else:
        print("  nothing to do; the project is already laid out")
    for note in report["notes"]:
        print("  note  %s" % note)
    uncontained = containment.problem()
    if uncontained:
        print("  note  %s" % uncontained)
    if report["displaced"]:
        print("  active project moved from %s; wayline switch %s goes back" % (report["displaced"], report["displaced"]))
    try:
        from wayline.notify import _hermes_python
        units = tick.install_units(hermes_python=_hermes_python(Path(report["project"])))
    except tick.UnitsRefused as refusal:
        print("units    not installed: %s" % refusal)
        return 0
    except (tick.UnitError, OSError) as failure:
        print("wayline init: the user units: %s" % failure, file=sys.stderr)
        return 1
    if units["skipped"]:
        print("units    skipped (%s)" % units["skipped"])
        return 0
    print("units    %s" % units["directory"])
    for name in units["written"]:
        print("  wrote %s" % name)
    if units["enabled"]:
        print("  enabled %s" % " ".join(units["enabled"]))
    for problem in units["problems"]:
        print("  problem  %s" % problem)
    note = tick.offer_env_file()
    if note:
        print("  note  %s" % note)
    return 0


def _uninstall_units(tick):
    try:
        report = tick.uninstall_units()
    except (tick.UnitError, OSError) as failure:
        print("wayline init: --uninstall-units: %s" % failure, file=sys.stderr)
        return 1
    if report["skipped"]:
        print("wayline init: --uninstall-units does nothing with %s" % report["skipped"], file=sys.stderr)
        return 2
    print("units    %s" % report["directory"])
    for name in report["removed"]:
        print("  removed %s" % name)
    if not report["removed"]:
        print("  no wayline unit was installed")
    for note in report["notes"]:
        print("  note  %s" % note)
    return 0


def status_command(args):
    parser = argparse.ArgumentParser(prog="wayline status", description="print the frontier, the running work, the window, the goal, and the last events")
    parser.add_argument("--project", help="the project to read; the active one by default")
    parser.add_argument("--json", action="store_true", help="print the view as JSON instead of text")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    try:
        view = status_view(find_project(options.project))
    except (ProjectError, ValidationError, OSError) as failure:
        print("wayline status: %s" % failure, file=sys.stderr)
        return 1
    print(json.dumps(view, ensure_ascii=False, indent=2) if options.json else render_status(view))
    return 1 if view["problems"] else 0


def switch_command(args):
    parser = argparse.ArgumentParser(
        prog="wayline switch",
        description="make another project the active one; with --autonomy instead, raise the project's autonomy, "
                    "or lower it while no conductor is running; with --fallback, set its fallback consent at any time; "
                    "with --ladder, set its ladder consent at any time; "
                    "with --environment, move its environment at any time once the new one is built and checked; "
                    "with --plotting, set the library its results are drawn in at any time; "
                    "with --stop-at or --cheap-at, set its pacing thresholds at any time; "
                    "with --stop-when, set its stopping rule; with --budget, set one of its budgets "
                    "(after setup, a changed rule or a raised budget is the owner's word alone); "
                    "with --code-shape, --code-license, --code-remote, --code-visibility, or --code-move, settle its code "
                    "repository, and with --code-question print that question as code words it; "
                    "with --paper-decider or --paper-venue, set who orders its paper under autonomous and for which venue")
    parser.add_argument("path", nargs="?", help="the project to switch to")
    parser.add_argument("--autonomy", choices=list(AUTONOMY), help="the autonomy to set on the project, instead of switching")
    parser.add_argument("--fallback", choices=list(CONSENTS),
                        help="the fallback consent to set on the project, instead of switching: whether Fable work falls back to "
                             "Opus while Fable's weekly window is spent")
    parser.add_argument("--ladder", choices=list(LADDER_CONSENTS),
                        help="the ladder consent to set on the project, instead of switching: whether an autonomous run may change "
                             "the rung ladder on its own")
    parser.add_argument("--stop-at", type=float, metavar="FRACTION",
                        help="the pacing threshold at which nothing that needs a model launches, from 0 to 1, instead of switching")
    parser.add_argument("--cheap-at", type=float, metavar="FRACTION",
                        help="the pacing threshold at which every launch runs one rung down, from 0 to 1, instead of switching")
    parser.add_argument("--environment", choices=["shared", "conda", "venv", "container"],
                        help="move the project's environment, instead of switching: built from the locks, every tool checked inside "
                             "it, and only then set; the owner's word alone (ticket 83)")
    parser.add_argument("--plotting", choices=["matplotlib", "altair", "ggplot2"],
                        help="the plotting library each result's next drawing is drawn in, instead of switching: matplotlib with "
                             "seaborn, Altair, or R with ggplot2; what it needs is installed first, on the owner's word (ticket 102)")
    parser.add_argument("--stop-when", metavar="RULE",
                        help="the stopping rule to set on the project, instead of switching: objectives (no objective open), "
                             "frontier (no work left), or objective ids separated by commas (those closed)")
    parser.add_argument("--budget", metavar="NAME=HOURS",
                        help="one budget to set on the project, instead of switching: wallclock_hours=<hours> or "
                             "gpu_hours=<hours>, or =none for no limit")
    # Setup's seventh and eighth answers, each part a flag of its own, so neither sends the intake's spec again (ticket 126).
    parser.add_argument("--code-shape", choices=["package", "reproducibility"],
                        help="the code repository's shape, instead of switching: the setup's answer; its private GitHub "
                             "repository is created when code/ first has something to publish")
    parser.add_argument("--code-license", metavar="SPDX", help="the code repository's license, the inherited one by default")
    parser.add_argument("--code-remote", metavar="OWNER/NAME",
                        help="the owner's own GitHub repository for wayline to take over, instead of a new private one")
    parser.add_argument("--code-visibility", choices=["private", "public"],
                        help="public makes the code repository public: on the irreversible list, the owner's word only")
    parser.add_argument("--confirm-public", action="store_true",
                        help="with --code-remote, the owner's one confirmation that their own public repository may be taken over")
    parser.add_argument("--code-move", action="store_true",
                        help="with the code repository's answer, move the project's own code under code/ first, with every "
                             "measure's command and the cut tickets' paths rewritten in the same step (ticket 132)")
    parser.add_argument("--code-question", action="store_true",
                        help="print setup's seventh question as code words it: what of the project's code lies outside code/ "
                             "and the ways on; nothing is written")
    parser.add_argument("--paper-decider", choices=["yes", "no"],
                        help="under autonomous, whether the decider judges the paper order when the run's rule ends, instead of switching")
    parser.add_argument("--paper-venue", metavar="SLUG",
                        help="the venue the decider's paper order is for, a slug of the harness's guidelines/, or none")
    parser.add_argument("--project",
                        help="with --autonomy, --fallback, --ladder, --environment, --plotting, --stop-at, --cheap-at, --stop-when, "
                             "--budget, a --code- or a --paper- flag, the project to set; the active one by default")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    code_flags = (options.code_shape, options.code_license, options.code_remote, options.code_visibility, options.confirm_public or None,
                  options.code_move or None, options.code_question or None)
    paper_flags = (options.paper_decider, options.paper_venue)
    if any(value is not None for value in code_flags + paper_flags):
        others = (options.path, options.autonomy, options.fallback, options.ladder, options.environment, options.plotting,
                  options.stop_at, options.cheap_at, options.stop_when, options.budget)
        both = any(value is not None for value in code_flags) and any(value is not None for value in paper_flags)
        if both or any(value is not None for value in others):
            print("wayline switch: give the code repository's flags (--code-...) or the paper order's (--paper-...) on their own, "
                  "not with a project to switch to or another setting (--project names the project they set)", file=sys.stderr)
            return 2
        if any(value is not None for value in code_flags):
            from wayline import code_repository
            return code_repository.switch_command(options)
        from wayline import paper_judge
        return paper_judge.switch_command(options)
    if options.stop_when is not None or options.budget is not None:
        others = (options.path, options.autonomy, options.fallback, options.ladder, options.environment, options.plotting,
                  options.stop_at, options.cheap_at)
        if any(value is not None for value in others) or (options.stop_when is not None and options.budget is not None):
            print("wayline switch: give --stop-when or --budget on its own, not with a project to switch to or another "
                  "setting (--project names the project it sets)", file=sys.stderr)
            return 2
        from wayline import stopping  # the stopping module imports this one
        return stopping.switch_command(options)
    if options.plotting is not None:
        if (options.path is not None or options.autonomy is not None or options.fallback is not None or options.ladder is not None
                or options.environment is not None or options.stop_at is not None or options.cheap_at is not None):
            print("wayline switch: give --plotting on its own, not with a project to switch to or another setting "
                  "(--project names the project it sets)", file=sys.stderr)
            return 2
        from wayline import plotting
        return plotting.switch_command(options)
    if options.environment is not None:
        if (options.path is not None or options.autonomy is not None or options.fallback is not None or options.ladder is not None
                or options.stop_at is not None or options.cheap_at is not None):
            print("wayline switch: give --environment on its own, not with a project to switch to, --autonomy, --fallback, --ladder, "
                  "--stop-at, or --cheap-at (--project names the project it moves)", file=sys.stderr)
            return 2
        from wayline import environment
        return environment.switch_command(options)
    if options.stop_at is not None or options.cheap_at is not None:
        if options.path is not None or options.autonomy is not None or options.fallback is not None or options.ladder is not None:
            print("wayline switch: give --stop-at and --cheap-at on their own, not with a project to switch to, --autonomy, --fallback, "
                  "or --ladder (--project names the project they set)", file=sys.stderr)
            return 2
        return _switch_pacing(options)
    if options.fallback is not None:
        if options.path is not None or options.autonomy is not None or options.ladder is not None:
            print("wayline switch: give --fallback on its own, not with a project to switch to, --autonomy, or --ladder "
                  "(--project names the project it sets)", file=sys.stderr)
            return 2
        return _switch_fallback(options)
    if options.ladder is not None:
        if options.path is not None or options.autonomy is not None:
            print("wayline switch: give --ladder on its own, not with a project to switch to or --autonomy "
                  "(--project names the project it sets)", file=sys.stderr)
            return 2
        return _switch_ladder(options)
    if options.autonomy is not None:
        if options.path is not None:
            print("wayline switch: give a project to switch to or --autonomy, not both (--project names the project --autonomy sets)",
                  file=sys.stderr)
            return 2
        return _switch_autonomy(options)
    if options.path is None or options.project is not None:
        parser.print_usage(sys.stderr)
        print("wayline switch: give the project to switch to, or --autonomy <level>, --fallback <consent>, --ladder <consent>, "
              "or --stop-at/--cheap-at <fraction> "
              "(with --project for another project)",
              file=sys.stderr)
        return 2
    try:
        previous = read_active()
        if previous is not None and is_project(previous) and previous.resolve() != Path(options.path).expanduser().resolve():
            holder = conductor_holder(previous)
            if holder is not None:
                print("draining the conductor (pid %s) on %s: it launches nothing new and ends once its running workers return"
                      % (holder.get("pid", "?"), previous.resolve()), flush=True)
        moved = switch_project(options.path)
    except (ProjectError, ValidationError, OSError) as failure:
        print("wayline switch: %s" % failure, file=sys.stderr)
        return 1
    if not moved["moved"]:
        print("already active: %s" % moved["to"])
    else:
        print("active project  %s" % moved["to"])
        if moved["from"]:
            print("  was  %s" % moved["from"])
        if moved["drained"] is not None:
            print("  its conductor (pid %s) drained and ended" % moved["drained"].get("pid", "?"))
    return 0


def _switch_autonomy(options):
    try:
        project = find_project(options.project)
        report = set_autonomy(project, options.autonomy)
    except (ProjectError, ValidationError, OSError) as failure:
        print("wayline switch: %s" % failure, file=sys.stderr)
        return 1
    if not report["changed"]:
        print("autonomy is already %s on %s" % (report["to"], project))
        return 0
    levels = list(AUTONOMY)
    direction = "raised" if levels.index(report["to"]) > levels.index(report["from"]) else "lowered"
    print("autonomy %s from %s to %s on %s" % (direction, report["from"], report["to"], project))
    print("  %s: %s" % (report["to"], AUTONOMY[report["to"]]))
    if report["conductor"] is not None:
        print("  journaled for the conductor (pid %s) to apply at its next wave" % report["conductor"].get("pid", "?"))
    else:
        print("  no conductor is running; the next run starts %s" % report["to"])
    return 0


def _switch_ladder(options):
    try:
        project = find_project(options.project)
        report = set_ladder_changes(project, options.ladder)
    except (ProjectError, ValidationError, OSError) as failure:
        print("wayline switch: %s" % failure, file=sys.stderr)
        return 1
    if not report["changed"]:
        print("the ladder consent is already %s on %s" % (report["to"], project))
        return 0
    print("ladder consent from %s to %s on %s" % (report["from"] or UNSET_CONSENT, report["to"], project))
    print("  %s: %s" % (report["to"], LADDER_CHANGES[report["to"]]))
    if report["conductor"] is not None:
        print("  journaled for the conductor (pid %s) to apply at its next wave" % report["conductor"].get("pid", "?"))
    else:
        print("  no conductor is running; the next run starts under %s" % report["to"])
    return 0


def _switch_fallback(options):
    try:
        project = find_project(options.project)
        report = set_model_fallback(project, options.fallback)
    except (ProjectError, ValidationError, OSError) as failure:
        print("wayline switch: %s" % failure, file=sys.stderr)
        return 1
    if not report["changed"]:
        print("the fallback consent is already %s on %s" % (report["to"], project))
        return 0
    print("fallback consent from %s to %s on %s" % (report["from"] or UNSET_CONSENT, report["to"], project))
    print("  %s: %s" % (report["to"], MODEL_FALLBACK[report["to"]]))
    if report["conductor"] is not None:
        print("  journaled for the conductor (pid %s) to apply at its next wave" % report["conductor"].get("pid", "?"))
    else:
        print("  no conductor is running; the next run starts under %s" % report["to"])
    return 0


def _switch_pacing(options):
    try:
        project = find_project(options.project)
        report = set_pacing(project, stop_at=options.stop_at, cheap_at=options.cheap_at)
    except (ProjectError, ValidationError, OSError) as failure:
        print("wayline switch: %s" % failure, file=sys.stderr)
        return 1
    after = "stop_at %g, cheap_at %g" % (report["to"]["stop_at"], report["to"]["cheap_at"])
    if not report["changed"]:
        print("the pacing thresholds are already %s on %s" % (after, project))
        return 0
    print("pacing thresholds from stop_at %g, cheap_at %g to %s on %s" % (report["from"]["stop_at"], report["from"]["cheap_at"], after, project))
    if report["conductor"] is not None:
        print("  journaled for the conductor (pid %s) to apply at its next wave" % report["conductor"].get("pid", "?"))
    else:
        print("  no conductor is running; the next run paces by them")
    return 0


def _verb_parser(verb, description):
    parser = argparse.ArgumentParser(prog="wayline %s" % verb, description=description)
    parser.add_argument("--project", help="the project to steer; the active one by default")
    return parser


def _project_for(verb, options):
    """The project a verb steers, or None after saying why there is none."""
    try:
        return find_project(options.project)
    except (ProjectError, OSError) as failure:
        print("wayline %s: %s" % (verb, failure), file=sys.stderr)
        return None


def pause_command(args):
    """`wayline pause`: nothing that needs a model launches until `wayline resume`."""
    return _steer("pause", args, "pause the run: nothing that needs a model launches until wayline resume")


def resume_command(args):
    """`wayline resume`: the paused run launches again."""
    return _steer("resume", args, "resume a paused run")


def _steer(command, args, description):
    options, code = parse_args(_verb_parser(command, description), args)
    if options is None:
        return code
    project = _project_for(command, options)
    if project is None:
        return 1
    control(project, command)
    running = conductor_holder(project) is not None
    print("%s journaled for %s%s" % (command, project, "" if running else "; no conductor is running, and the next run takes it in"))
    return 0


def stop_command(args):
    """`wayline stop [--drain]`: the running conductor ends at its next wave, or with --drain once its workers return."""
    parser = _verb_parser("stop", "end the run at its next wave, leaving its running workers to finish; "
                                  "with --drain, launch nothing new and end once they have returned")
    parser.add_argument("--drain", action="store_true", help="launch nothing new and end once the running workers return")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    project = _project_for("stop", options)
    if project is None:
        return 1
    control(project, "stop", {"drain": bool(options.drain)})
    holder = conductor_holder(project)
    if holder is None:
        print("stop journaled for %s; no conductor is running, and a run started later is not stopped by it" % project)
    elif options.drain:
        print("asked the conductor (pid %s) on %s to stop once its running workers return" % (holder.get("pid", "?"), project))
    else:
        print("asked the conductor (pid %s) on %s to stop at its next wave; its running workers finish on their own "
              "and the next run re-adopts them" % (holder.get("pid", "?"), project))
    return 0


def cancel_command(args):
    """`wayline cancel <id>`: the ticket's worker is ended and the ticket is parked."""
    return _ticket_verb("cancel", args, "cancel a ticket: its worker is ended and the ticket is parked")


def rerun_command(args):
    """`wayline rerun <id> [--fresh]`: the ticket's worker is ended and the ticket opens for a new attempt."""
    return _ticket_verb("rerun", args, "rerun a ticket: its worker is ended and the ticket opens for a new attempt")


def _ticket_verb(command, args, description):
    parser = _verb_parser(command, description)
    parser.add_argument("id", type=int, help="the ticket")
    if command == "rerun":
        parser.add_argument("--fresh", action="store_true",
                            help="also drop what its failures raised: it launches at its own difficulty level (ticket 128)")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    project = _project_for(command, options)
    if project is None:
        return 1
    try:
        steer_ticket(project, command, options.id, fresh=getattr(options, "fresh", False))
    except (ProjectError, ValueError, OSError) as failure:
        print("wayline %s: %s" % (command, failure), file=sys.stderr)
        return 1
    print("%s of ticket %d journaled for %s" % (command, options.id, project))
    return 0


def answer_command(args):
    """`wayline answer <id> "<text>"`."""
    parser = _verb_parser("answer", "answer a decision ticket; a session answering for the owner passes what they said as --rationale")
    parser.add_argument("id", type=int, help="the decision ticket")
    parser.add_argument("text", help="the answer")
    parser.add_argument("--rationale", help="why, in the owner's words; journaled with the answer")
    parser.add_argument("--confidence", type=float, help="how sure the owner is, from 0 to 1; journaled with the answer")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    project = _project_for("answer", options)
    if project is None:
        return 1
    try:
        answer(project, options.id, options.text, rationale=options.rationale, confidence=options.confidence)
    except (ProjectError, ValueError, OSError) as failure:
        print("wayline answer: %s" % failure, file=sys.stderr)
        return 1
    print("ticket %d answered; the conductor closes it at its next wave" % options.id)
    return 0
