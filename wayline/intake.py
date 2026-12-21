"""Phase P0, intake: what the owner has, normalized; information only.

Implementation Decisions 10 and 17 and BRIEF 6.4. `wayline intake` takes whatever the owner hands
over (a paragraph, a reference list, PDFs, data pointers, a plan, a repository) and writes two
things: `research/INTAKE.md` with the sections of `SECTIONS`, and the `autonomy`, `radius`,
`model_fallback`, `ladder_changes`, `budgets`, and `human_only` classes in `harness.json` (the file
the conductor rereads).

The `wayline` skill's setup reference is the same phase with a person in the conversation: it settles the
answers with the owner and hands them to this verb as one JSON spec, because the ledger is the only
writer of `research/` (decision 2) and a model that wrote `INTAKE.md` itself would bypass it.

Intake takes no goal (decision 17; ticket 80). What the research sets out to answer is an objective,
and a goal is an objective with a measure: the conversation records each with `wayline objective add`
in `research/objectives.json`, where the measure is checked on a sample artifact (ticket 76). A spec
that still carries a `goal` is refused with that verb named, and `intake --goal` is gone.

The dashboard's intake drop zone (ticket 35) hands a file over one at a time: since ticket 84 code's
cautious guess sorts it first (`wayline.documents.drop_document`), and a file it takes for a
reference comes here, where `drop_material` keeps it under `research/intake/` and adds it to
`INTAKE.md` the way this verb reads a material, and every later `wayline intake` takes the files
kept there along with what it is given.
"""

import argparse
import gzip
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tarfile
import zlib
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from wayline import code_repository, git_command
from wayline.cli import is_json_argument, json_text, parse_args
from wayline.dossier import EPRINT_HEAD, PDF_HEAD
from wayline.jsonschema import ValidationError, check, load_schema
from wayline.ledger import Ledger
from wayline.pacing import ASK, CONSENTS
from wayline.project import (
    AUTONOMY, DEFAULT_HUMAN_ONLY as DEFAULT_CLASSES, HAND_OVER, HARNESS_JSON, LADDER_CHANGES, LADDER_CONSENTS, MODEL_FALLBACK,
    UNSET_CONSENT, ProjectError, commit_layout, find_project, human_only_class, read_harness, set_ladder_changes,
    set_model_fallback, write_harness,
)
from wayline.tickets import section
from wayline.tools import run_tool

__all__ = [
    "SECTIONS", "DEFAULT_HUMAN_ONLY", "IntakeError", "take_intake", "intake_command", "DROP_DIR", "DROP_MAX_BYTES", "dropped_materials", "check_drop", "plain_name", "drop_material",
    "Eprint", "eprint_source", "data_lines",
]

INTAKE_MD = "INTAKE.md"

# The sections of INTAKE.md, in order. The intake fixture of the wayline skill pins the same list. Decision 17 took
# the `Goal` section out: objectives and goals live in `research/objectives.json`, rendered as `OBJECTIVES.md`.
SECTIONS = ("Intent", "References", "Data", "Code", "Constraints", "Autonomy", "Radius", "Budgets",
            "Decisions that stay human-only")

# BRIEF 6.3.
RADIUS = {
    "strict": "the planner and the decider add only tickets that trace to a spec claim.",
    "moderate": "they may also add follow-ups that directly probe a claim's failure.",
    "exploratory": "they may also add new directions, capped per wave and gated on a novelty check.",
}

# Decision 4: objective and data changes wait for the owner, so these two are never removed. The class `objective`
# was `goal` before decision 17 and covers goals; a `harness.json` that names `goal` is read as `objective`.
DEFAULT_HUMAN_ONLY = dict(zip(DEFAULT_CLASSES, (
    "a decision that adds, reframes, or reopens an objective, or changes a goal's measure (its metric, target, splits, "
    "or the command that measures it).",
    "a decision that changes the data: what is used, what is held out, or what may leave the machine.",
)))

# The classes a harness decision names that setup may make human-only, each with what it covers (decision 17).
NAMED_CLASSES = {
    "concern": "a decision that sorts a concern after setup: ties it to an objective, keeps it for the paper order, or "
               "declines it with a reason.",
    "material": "a decision on material an inherited result's verification lacks after setup: provide it, rebuild it, or "
                "leave the result unverified.",
}

SPEC_FIELDS = ("intent", "plan", "references", "data", "code", "constraints", "materials", "autonomy", "radius",
               "model_fallback", "ladder_changes", "budgets", "human_only", "clone", "code_repository", "paper_order")
# The fields a goal came with before decision 17; a spec that carries one is told where the goal goes now.
GOAL_FIELDS = ("goal", "sample", "rationale")
GOAL_ELSEWHERE = ("intake takes information only, so it records no goal (Implementation Decision 17): a goal is an "
                  "objective with a measure, recorded with wayline objective add \"<question>\" --metric <m> --direction "
                  "up|down --eval-command \"<command>\" (or --measure <file>), or wayline objective goal <O> on one recorded")
LIST_FIELDS = ("references", "data", "code", "constraints", "materials", "human_only")
# The budgets code reads (decision 17; ticket 87): spending one ends the run. `usage_windows` went with GOAL.json.
BUDGET_FIELDS = ("gpu_hours", "wallclock_hours")

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ""}
TEXT_MAX_BYTES = 1_000_000
PDF_HEAD_BYTES = 4_000_000
PDFTOTEXT_TIMEOUT_S = 30
# Where a file the owner drops on the dashboard is kept, under `research/`, and the largest one the drop takes:
# data larger than that stays where it is, and `wayline intake <path>` on the workstation points at it.
DROP_DIR = "intake"
DROP_MAX_BYTES = 64 * 1024 * 1024
_DROP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+ -]{0,127}\Z")

_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>,;)\]]+)", re.IGNORECASE)  # as the scout reads one
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(\S.*)$")
_IDENTIFIER = re.compile(r"\b10\.\d{4,9}/|arxiv|https?://", re.IGNORECASE)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_SLUG = re.compile(r"^[a-z][a-z0-9_-]*\Z")
_URI = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_PDF_DOI = re.compile(r"(?:prism:doi>|dc:identifier>\s*(?:doi:)?|/DOI\s*\()\s*(10\.\d{4,9}/[^\s<>()]+)", re.IGNORECASE)
_PDF_ARXIV = re.compile(r"arXiv:\s?(\d{4}\.\d{4,5}(?:v\d+)?)")
# An e-print (ticket 139): a paper's LaTeX source as arXiv serves it, a tarball or one gzipped `.tex`, looked into no
# further than its first EPRINT_MAX_BYTES; arXiv's own name for one carries the identifier (`arXiv-1706.03762v7.tar.gz`).
EPRINT_MAX_BYTES = 64 * 1024 * 1024
EPRINT_TEX_BYTES = 1_000_000
_EPRINT_NAME = re.compile(r"(?:^|[^\d.])(\d{4}\.\d{4,5}(?:v\d+)?)(?:\.tar(?:\.[a-z0-9]+)?|\.tgz|\.gz)?$", re.IGNORECASE)
_TEX_TITLE = re.compile(r"\\title\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.S)


class IntakeError(ValueError):
    """An intake nobody can write: a spec field intake does not know, a path that is not there, no intent."""


# --- the materials --------------------------------------------------------------------------------


@dataclass
class Gathered:
    intent: list
    plans: list
    references: list
    reference_notes: list
    data: list
    code: list
    constraints: list
    # The project's own clone the spec names, absorbed into `code/` by `take_intake` (decision 17); its line follows it.
    clone: Optional[Path] = None


def gather(spec, project, base):
    """Turn the spec's fields and loose materials into the lines of each section."""
    project = Path(project).resolve()
    gathered = Gathered(intent=[], plans=[], references=[], reference_notes=[], data=[], code=[], constraints=[])
    if spec.get("intent"):
        gathered.intent.append(spec["intent"].strip())
    if spec.get("plan"):
        _take_plan(gathered, _existing(spec["plan"], base, "plan"), project)
    for material in spec.get("materials", []):
        _take_material(gathered, material, project, base)
    for reference in spec.get("references", []):
        identifier, note = reference["identifier"].strip(), reference.get("note")
        path = _as_path(identifier, base)
        if path is not None and path.is_file() and path.suffix.lower() == ".pdf":
            _take_pdf(gathered, path, project, note=note)
        elif path is not None and (eprint := eprint_source(path)) is not None:
            _take_eprint(gathered, path, project, eprint, note=note)
        elif path is not None and path.exists():
            raise IntakeError("%s is a file, not a reference: give it as a material, or give the reference's DOI or title" % identifier)
        elif identifier.lower().endswith(".pdf") and _looks_like_path(identifier):
            raise IntakeError("%s does not exist; a path is never looked up as a title" % identifier)
        elif identifier:
            gathered.references.append(_item(identifier, note))
    for pointer in spec.get("data", []):
        path = _as_path(pointer, base)
        if path is not None and (eprint := eprint_source(path)) is not None:
            _take_eprint(gathered, path, project, eprint)  # another work's source, never data the study reads
            continue
        gathered.data.append(_data_line(pointer, project, base))
    for repository in spec.get("code", []):
        gathered.code.append(_code_line(_existing(repository, base, "repository"), project))
    if spec.get("clone"):
        gathered.clone = _the_clone(spec["clone"], project, base)
    gathered.constraints.extend(line.strip() for line in spec.get("constraints", []) if line.strip())
    return gathered


def _take_material(gathered, material, project, base):
    """A loose argument: a repository, a PDF or a directory of them, a reference list, a plan, data, or the intent."""
    path = _as_path(material, base)
    if path is None or not path.exists():
        if _IDENTIFIER.match(material.strip()) and " " not in material.strip():
            gathered.references.append(_item(material.strip()))
        elif _looks_like_path(material):
            raise IntakeError("%s does not exist; an intake does not read a path that is not there as the intent" % material)
        else:
            gathered.intent.append(material.strip())
        return
    if path.is_dir():
        if (path / ".git").exists():
            gathered.code.append(_code_line(path, project))
            return
        files = [child for child in sorted(path.iterdir()) if child.is_file() and not child.name.startswith(".")]
        if files and all(child.suffix.lower() == ".pdf" for child in files):
            for child in files:
                _take_pdf(gathered, child, project)
            return
        gathered.data.append(_data_line(str(path), project, base))
        return
    if path.suffix.lower() == ".pdf":
        _take_pdf(gathered, path, project)
        return
    if path.suffix.lower() in TEXT_SUFFIXES and path.stat().st_size <= TEXT_MAX_BYTES:
        text = path.read_text(encoding="utf-8", errors="replace")
        listed = reference_list(text)
        if listed is not None:
            gathered.references.extend(_item(line) for line in listed)
            gathered.reference_notes.append("Read from `%s` as a reference list." % _shown(path, project))
        else:
            _take_plan(gathered, path, project)
        return
    eprint = eprint_source(path)
    if eprint is not None:
        _take_eprint(gathered, path, project, eprint)
        return
    gathered.data.append(_data_line(str(path), project, base))


def reference_list(text):
    """The references in a text that is nothing but a reference list, or None when it is prose or a plan.

    Every line that is not blank or a heading has to be a list item or carry an identifier, and at
    least one has to carry a DOI, an arXiv id, or a URL; a numbered plan whose steps name no paper
    is therefore a plan.
    """
    lines = [line for line in text.splitlines() if line.strip() and not _HEADING.match(line)]
    if not lines or not any(_IDENTIFIER.search(line) for line in lines):
        return None
    references = []
    for line in lines:
        item = _LIST_ITEM.match(line)
        if item is None and not _IDENTIFIER.search(line):
            return None
        if item is None and len(line.split()) > 1 and not _IDENTIFIER.match(line.strip()):
            return None
        references.append((item.group(1) if item else line).strip())
    return references


def _take_plan(gathered, path, project):
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    gathered.plans.append((_shown(path, project), text))


def _item(identifier, note=None, pdf=None, eprint=None):
    """One reference as intake records it (decision 17): what names it, the owner's note, the PDF that is its source, and
    the e-print that stands for it when nothing names it (ticket 139)."""
    return {"identifier": identifier, "note": note, "pdf": pdf, "eprint": eprint}


def _take_pdf(gathered, path, project, note=None):
    """A PDF reference: its DOI or arXiv id when one can be read, else the PDF alone; the PDF is the reference's source either way.

    A PDF with no identifier is listed as `PDF: <path>`, which absorb never sends to a service: a
    path is not a title, and the owner hands over a DOI or a title for it later.
    """
    shown = _shown(path, project)
    notes = [note] if note else []
    try:
        with open(path, "rb") as handle:
            head = handle.read(PDF_HEAD_BYTES)
    except OSError as failure:
        gathered.references.append(_item(None, _joined(notes + ["`%s` could not be read (%s)." % (shown, failure.strerror)]), shown))
        return
    if not head.startswith(b"%PDF-"):
        gathered.references.append(_item(None, _joined(notes + ["`%s` does not start with `%%PDF-`, so it was not read as a PDF." % shown]), shown))
        return
    raw = head.decode("latin-1")
    found = _PDF_DOI.search(raw)
    if found is not None:
        gathered.references.append(_item(found.group(1).rstrip(".,;"), note, shown))
        return
    found = _PDF_ARXIV.search(raw)
    text = None if found else _first_pages(path)
    if found is None and text:
        doi = _DOI.search(text)
        if doi is not None:
            gathered.references.append(_item(doi.group(1).rstrip(".,;"), _joined(notes + [
                "The DOI was read off the PDF's first page; a paper cites DOIs too, so check it."]), shown))
            return
        found = _PDF_ARXIV.search(text)
    if found is not None:
        gathered.references.append(_item("arXiv:%s" % found.group(1), note, shown))
        return
    gathered.references.append(_item(None, _joined(notes + ["No DOI or arXiv id could be read from it; hand over its DOI or its title."]), shown))


Eprint = namedtuple("Eprint", "title")
"""An e-print as intake reads one: the LaTeX title of its document, or None when it states none."""


class _Bounded(io.RawIOBase):
    """A file read no further than `limit` bytes: past them it ends, so a large tarball is looked into, never read whole."""

    def __init__(self, handle, limit):
        self.handle, self.left = handle, limit

    def readable(self):
        return True

    def readinto(self, buffer):
        data = self.handle.read(min(len(buffer), max(self.left, 0)))
        self.left -= len(data)
        buffer[:len(data)] = data
        return len(data)


def eprint_source(path):
    """`Eprint(title)` when the file at `path` is an e-print, the LaTeX source of a paper as arXiv serves it, else None.

    arXiv serves a tarball, gzipped or not, or for a single-file submission one gzipped `.tex`; either is an e-print when
    a `.tex` in it declares a `\\documentclass`. Only the first `EPRINT_MAX_BYTES` of the file are read, as a stream: an
    e-print whose document lies past them, or a tarball of data that large, is not taken for one.
    """
    try:
        with open(path, "rb") as handle:
            try:
                with tarfile.open(fileobj=io.BufferedReader(_Bounded(handle, EPRINT_MAX_BYTES)), mode="r|*") as archive:
                    for member in archive:
                        if member.isfile() and member.name.lower().endswith(".tex") and member.size <= EPRINT_TEX_BYTES:
                            found = _document(archive.extractfile(member).read())
                            if found is not None:
                                return found
                return None
            except (tarfile.TarError, EOFError, zlib.error):
                pass  # no tarball, or one cut off at the bound: a gzipped `.tex` is read next
            handle.seek(0)
            if handle.read(2) != b"\x1f\x8b":
                return None
            handle.seek(0)
            with gzip.GzipFile(fileobj=io.BufferedReader(_Bounded(handle, EPRINT_MAX_BYTES))) as unzipped:
                return _document(unzipped.read(EPRINT_TEX_BYTES))
    except (OSError, EOFError, zlib.error):
        return None


def _document(data):
    """`Eprint(title)` for the bytes of a `.tex` declaring a `\\documentclass`, else None."""
    text = data.decode("utf-8", errors="replace")
    if "\\documentclass" not in text:
        return None
    found = _TEX_TITLE.search(text)
    return Eprint(_plain_tex(found.group(1)) if found else None)


def _plain_tex(text):
    """A LaTeX title as words: line breaks, commands, and braces taken out."""
    text = re.sub(r"\\\\(?:\[[^\]]*\])?|\\(?:thanks|footnote)\s*\{[^{}]*\}", " ", text)
    text = re.sub(r"\\[A-Za-z]+\*?\s*", "", text).replace("{", "").replace("}", "").replace("~", " ")
    return " ".join(text.split()) or None


def _take_eprint(gathered, path, project, eprint, note=None):
    """An e-print: another work's LaTeX source, so a reference, never a Data line (ticket 139).

    It is named by the arXiv id in its file name when arXiv's name for it carries one, else by its LaTeX title, which
    absorb looks up as a title; with neither it is listed as `E-print: <path>`, a file nothing is ever asked about.
    """
    shown = _shown(path, project)
    said = _joined([note, "The e-print `%s`, another work's LaTeX source: a reference, never data the study reads." % shown])
    found = _EPRINT_NAME.search(path.name)
    identifier = "arXiv:%s" % found.group(1) if found else eprint.title
    gathered.references.append(_item(identifier, said, eprint=None if identifier else shown))


def _joined(notes):
    return " ".join(note for note in notes if note) or None


def _first_pages(path):
    """The text of a PDF's first page through poppler's `pdftotext`, or None without it."""
    try:
        done = subprocess.run(["pdftotext", "-l", "1", "-q", str(path), "-"], capture_output=True, text=True,
                              errors="replace", timeout=PDFTOTEXT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _data_line(pointer, project, base):
    path = _as_path(pointer, base)
    if path is not None and path.exists():
        # A file handed over under owner/ is outside git, so no worktree has it: its absolute path, which a worker reads
        # through its add-dir on the project, is what the line records (ticket 127).
        handed = path.resolve().is_relative_to(Path(project).resolve() / HAND_OVER)
        shown = str(path.resolve()) if handed else _shown(path, project)
        if path.is_dir():
            count = sum(1 for child in path.rglob("*") if child.is_file())
            return "`%s` (a directory, %d file%s%s)" % (shown, count, "" if count == 1 else "s", _HANDED if handed else "")
        return "`%s` (a file, %s%s)" % (shown, _size(path.stat().st_size), _HANDED if handed else "")
    return pointer.strip()


_HANDED = "; handed over under owner/, kept out of git: read it at this path"


def _the_clone(text, project, base):
    """The project's own clone the spec names: where it is, or, once intake moved a nested one under `.clones/`, where it went."""
    path = _as_path(text, base)
    if path is not None and not path.exists():
        moved = code_repository.absorbed_clone(project, path)
        if moved is not None:
            return Path(moved["clone"])
    return _existing(text, base, "clone")


def _absorb_clone(project, gathered, run):
    """Absorb the project's own clone into `code/` (decision 17) and list it first under Code; the `upstream` record or None.

    Only the clone the spec names as the project's own is absorbed: a repository the work builds on, given as
    `code` or as a loose material, is listed and pinned, never poured into `code/` and pushed as this project's.
    The clone already absorbed is not absorbed again, whatever it did since; its line says where `code/` began.
    """
    if gathered.clone is None:
        return None
    try:
        upstream = code_repository.absorb_clone(project, gathered.clone, run=run)
    except code_repository.CodeRepositoryError as failure:
        raise IntakeError(str(failure)) from None
    gathered.code.insert(0, _code_line(Path(upstream["clone"]), project, upstream))
    return upstream


def _code_line(path, project, upstream=None):
    """One repository as INTAKE.md lists it: its commit, branch, and remote, and, absorbed, what `code/` took of it."""
    shown = _shown(path, project)

    def git(*args):
        done = git_command.run(path, *args, ok=None, fail=lambda done: IntakeError(
            "git %s in %s: %s" % (args[0], path, git_command.said(done))))
        return done.stdout.strip() if done.returncode == 0 else None

    head = git("rev-parse", "HEAD")
    if head is None:
        return "`%s` (not a git repository with a commit, so no commit pins it)" % shown
    branch = git("rev-parse", "--abbrev-ref", "HEAD") or "a detached HEAD"
    line = "`%s` at `%s` on `%s`" % (shown, head, branch)
    remote = git("remote", "get-url", "origin")
    if remote:
        line += ", remote `%s`" % remote
    moved_on = upstream is not None and upstream.get("commit") not in (None, head)
    if upstream is not None:
        line += "; absorbed into `code/` with its history"
        if moved_on:
            line += " (absorbed at `%s`, where `code/` began; the clone has moved on since, and the work goes on in `code/`)" % (
                upstream["commit"][:12])
    dirty = git("status", "--porcelain")
    if dirty:
        count = len(dirty.splitlines())
        plural = "" if count == 1 else "s"
        if moved_on:
            line += "; %d uncommitted change%s, which `code/` does not hold" % (count, plural)
        elif upstream is None:
            line += "; %d uncommitted change%s, which the commit does not hold" % (count, plural)
        elif upstream.get("uncommitted"):
            line += "; %d uncommitted change%s, absorbed as the next commit `%s`" % (count, plural, upstream["uncommitted"][:12])
        else:
            line += "; %d uncommitted change%s, none of which changed what `code/` holds" % (count, plural)
    if upstream is not None and upstream.get("license"):
        spdx = upstream["license"].get("spdx")
        line += "; it came with `%s`%s" % (upstream["license"]["file"], " (%s)" % spdx if spdx else ", a license no SPDX id names")
    return line


def _as_path(text, base):
    text = str(text or "").strip()
    if not text or "\n" in text or _URI.match(text):
        return None
    return (Path(base) / Path(text).expanduser()).resolve() if not Path(text).expanduser().is_absolute() else Path(text).expanduser().resolve()


def _existing(text, base, what):
    path = _as_path(text, base)
    if path is None or not path.exists():
        raise IntakeError("the %s %s does not exist" % (what, text))
    return path


def _looks_like_path(text):
    text = text.strip()
    return bool(text) and not any(character.isspace() for character in text) and (
        "/" in text or re.search(r"\.[A-Za-z0-9]{1,5}\Z", text) is not None)


def _shown(path, project):
    path = Path(path).resolve()
    return str(path.relative_to(project)) if path.is_relative_to(project) else str(path)


def _size(size):
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return ("%d %s" % (size, unit)) if unit == "bytes" else ("%.1f %s" % (size, unit))
        size /= 1000.0


# --- the spec ---------------------------------------------------------------------------------------


def normalize_spec(raw):
    """A spec with every field checked for its type; unknown fields are refused, not ignored."""
    if not isinstance(raw, dict):
        raise IntakeError("an intake spec is a JSON object")
    stale = [key for key in GOAL_FIELDS if key in raw]
    if stale:
        raise IntakeError("the spec carries %s; %s" % (", ".join(stale), GOAL_ELSEWHERE))
    unknown = sorted(set(raw) - set(SPEC_FIELDS))
    if set(unknown) & set(BUDGET_FIELDS):
        # A spec drafted with the budgets at its top level (ticket 126): they are setup's fifth question, each its own switch.
        raise IntakeError("the spec carries %s: the budgets are setup's fifth question, each recorded with wayline switch "
                          "--budget <name>=<hours>|none (or the spec's budgets object)" % ", ".join(sorted(set(unknown) & set(BUDGET_FIELDS))))
    if unknown:
        raise IntakeError("intake does not know the field(s) %s; it takes %s" % (", ".join(unknown), ", ".join(SPEC_FIELDS)))
    spec = {}
    for key, value in raw.items():
        if value is None:
            continue
        if key == "references":
            value = _reference_specs(value)
        elif key in LIST_FIELDS:
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise IntakeError("%s is a list of strings" % key)
        elif key in ("intent", "plan", "autonomy", "radius", "model_fallback", "ladder_changes", "clone"):
            if not isinstance(value, str):
                raise IntakeError("%s is a string" % key)
        elif key == "budgets":
            if not isinstance(value, dict) or set(value) - set(BUDGET_FIELDS):
                raise IntakeError("budgets is an object with %s" % ", ".join(BUDGET_FIELDS))
        elif key == "code_repository":
            try:
                value = code_repository.check_answer(value)
            except code_repository.CodeRepositoryError as failure:
                raise IntakeError(str(failure)) from None
        elif key == "paper_order":
            # Setup question 8, under `autonomous` (ticket 120): whether the decider judges the paper order, for which venue.
            from wayline import paper_judge
            try:
                value = paper_judge.check_answer(value)
            except paper_judge.PaperJudgeError as failure:
                raise IntakeError(str(failure)) from None
        spec[key] = value
    if spec.get("autonomy") is not None and spec["autonomy"] not in AUTONOMY:
        raise IntakeError("autonomy is one of %s, got %r" % (", ".join(AUTONOMY), spec["autonomy"]))
    if spec.get("radius") is not None and spec["radius"] not in RADIUS:
        raise IntakeError("radius is one of %s, got %r" % (", ".join(RADIUS), spec["radius"]))
    if spec.get("model_fallback") is not None and spec["model_fallback"] not in CONSENTS:
        raise IntakeError("model_fallback is one of %s, got %r" % (", ".join(CONSENTS), spec["model_fallback"]))
    if spec.get("ladder_changes") is not None and spec["ladder_changes"] not in LADDER_CONSENTS:
        raise IntakeError("ladder_changes is one of %s, got %r" % (", ".join(LADDER_CONSENTS), spec["ladder_changes"]))
    return spec


def _reference_specs(value):
    """The spec's references, each a string or `{identifier, note}` (decision 17), as `{identifier, note}` objects."""
    if isinstance(value, (str, dict)):
        value = [value]
    if not isinstance(value, list):
        raise IntakeError("references is a list of strings or {identifier, note} objects")
    specs = []
    for item in value:
        if isinstance(item, str):
            item = {"identifier": item}
        if (not isinstance(item, dict) or set(item) - {"identifier", "note"} or not isinstance(item.get("identifier"), str)
                or not isinstance(item.get("note"), (str, type(None)))):
            raise IntakeError("a reference is a string or {identifier, note} with both strings, got %r" % (item,))
        specs.append({"identifier": item["identifier"], "note": (item.get("note") or "").strip() or None})
    return specs


def human_only_classes(entries):
    """`slug` or `slug: what it covers`, as the owner named them; objective and data are always first.

    `goal`, the class's name before decision 17, is read as `objective`.
    """
    classes = dict(DEFAULT_HUMAN_ONLY)
    for entry in entries:
        slug, _, description = entry.partition(":")
        slug = human_only_class(slug.strip().lower().replace(" ", "-"))
        if not _SLUG.match(slug):
            raise IntakeError("a human-only class is a lower-case name like `baselines`, got %r" % entry)
        if slug not in DEFAULT_HUMAN_ONLY or description.strip():
            classes[slug] = description.strip() or classes.get(slug) or NAMED_CLASSES.get(slug) or "named by the owner at intake."
    return classes


# --- the intake -------------------------------------------------------------------------------------


def take_intake(project, spec, base=None, run=run_tool, tools=None, push_url=None):
    """Write INTAKE.md and the settings in harness.json; returns a report.

    `spec` carries the fields of `SPEC_FIELDS`; relative paths in it resolve against `base` (the
    caller's working directory). The report is `{intake, harness, code_repository, counts}`, `code_repository` the answer's lines. A goal is not intake's:
    `wayline objective add` records it (decision 17).

    The project's own clone, the spec's `clone`, is absorbed into `code/` with its history
    (decision 17); a repository given as `code` or as a loose material is one the work builds on,
    and is only listed, pinned to its commit. The setup answer on the code repository
    (`code_repository`: its shape, remote, visibility, and license) is settled last, once the rest
    is written, since it may move the project's code under `code/` (its `move`; ticket 132). `run`, `tools`, and `push_url` are
    the tool runner's, which tests record.
    """
    project = Path(project).resolve()
    base = Path(base or os.getcwd())
    spec = _with_dropped(normalize_spec(spec), project, base)
    gathered = gather(spec, project, base)
    if not gathered.intent and not gathered.plans:
        raise IntakeError("an intake needs the intent: a paragraph (--intent, or text as an argument) or a plan (--plan)")
    harness = read_harness(project)
    # The classes already in harness.json stay: an intake that does not name them never shrinks what waits for the owner.
    classes = human_only_classes(list(harness.get("human_only", [])) + spec.get("human_only", []))
    updated = dict(harness)
    updated["autonomy"] = spec.get("autonomy") or harness["autonomy"]
    updated["radius"] = spec.get("radius") or harness["radius"]
    if spec.get("model_fallback"):
        # Only a consent the owner stated is written: a project without the key behaves as `ask` and stays told apart from one.
        updated["model_fallback"] = spec["model_fallback"]
    if spec.get("ladder_changes"):
        updated["ladder_changes"] = spec["ladder_changes"]  # the ladder consent of decision 16, written the same way
    if spec.get("paper_order"):
        updated["paper_order"] = spec["paper_order"]  # the setup's answer on the paper order under `autonomous` (ticket 120)
    updated["human_only"] = list(classes)
    budgets = {key: harness.get("budgets", {}).get(key) for key in BUDGET_FIELDS}
    budgets.update({key: value for key, value in spec.get("budgets", {}).items() if value is not None})
    updated["budgets"] = budgets
    if os.environ.get("WAYLINE_CHAT") and budgets != {key: harness.get("budgets", {}).get(key) for key in BUDGET_FIELDS}:
        # A budget is on the irreversible list once set: in the dashboard's chat it is a card (ticket 114), whatever carried it.
        raise IntakeError("a budget is set in the dashboard's chat by a card the owner confirms, never by a chat session's intake")
    settings = list(AUTONOMY)  # from the one that asks the owner most to the one that asks least
    if os.environ.get("WAYLINE_CHAT") and settings.index(updated["autonomy"]) > settings.index(harness["autonomy"]):
        # Raising it hands decisions to the decider, which in the dashboard's chat is a card too (ticket 151).
        raise IntakeError("the autonomy is raised in the dashboard's chat by a card the owner confirms (`autonomy`), never by a chat "
                          "session's intake; leave it out of the intake")
    schema = load_schema("harness")
    order = list(schema["properties"])  # the schema's order, so the new keys sit beside autonomy and radius
    updated = {key: updated[key] for key in sorted(updated, key=lambda key: order.index(key) if key in order else len(order))}
    try:
        check(updated, schema, name=HARNESS_JSON)
    except ValidationError as failure:
        raise IntakeError(str(failure)) from None

    if _absorb_clone(project, gathered, run) is not None:
        updated["code_repository"] = code_repository.record(project)
    ledger = Ledger(project)
    with ledger.lock():
        write_harness(project, updated, "the intake's settings")
        ledger.write_markdown(INTAKE_MD, render(gathered, updated, classes))
        # On a repository the owner already had, init left its files uncommitted: the intake, which starts setup, commits
        # them by path, so the run that ends it is not refused for them (ticket 127).
        commit_layout(project)
    if spec.get("model_fallback"):
        # `harness.json` says it already; a run still open that heard another consent is told as the switch tells it.
        set_model_fallback(project, spec["model_fallback"])
    if spec.get("ladder_changes"):
        set_ladder_changes(project, spec["ladder_changes"])
    code_lines = []
    if spec.get("code_repository"):
        # Last, since it may move the code under `code/` (ticket 132): one setup question (decision 17), recorded and journaled
        # as `wayline switch --code-*` records it, and its lines (what moved, whether the graph goes back) said the same way.
        publisher = code_repository.Publisher(run, tools, push_url or code_repository._push_url)
        try:
            settled, moved = code_repository.answer_question(project, spec["code_repository"], publisher=publisher)
        except code_repository.CodeRepositoryError as failure:
            raise IntakeError("the intake is written, but the code repository is not: %s" % failure) from None
        updated = dict(updated, code_repository=settled)
        code_lines = code_repository.answer_lines(project, settled, moved)
    return {
        "intake": str(ledger.path(INTAKE_MD)),
        "harness": updated,
        "code_repository": code_lines,
        "counts": {"references": len(gathered.references), "data": len(gathered.data), "code": len(gathered.code),
                   "constraints": len(gathered.constraints)},
    }


# --- INTAKE.md ------------------------------------------------------------------------------------------


def render(gathered, harness, classes):
    """INTAKE.md: every section of `SECTIONS`, in order, none of them empty."""
    parts = ["# Intake", "",
             "What the owner handed over, normalized by `wayline intake`. `harness.json` holds the same "
             "autonomy, radius, fallback consent, budgets, and human-only classes, and is the copy the conductor reads.",
             "",
             "What the research sets out to answer is not here: each objective, and each goal (an objective with a "
             "measure), is recorded with `wayline objective add` and listed in `research/OBJECTIVES.md`."]

    intent = list(gathered.intent)
    for shown, text in gathered.plans:
        intent.append(_plan_text(shown, text))
    sections = {
        "Intent": "\n\n".join(intent),
        "References": _bullets(_reference_lines(gathered.references), "None.") + _prose(gathered.reference_notes),
        "Data": _bullets(gathered.data, "Not stated."),
        "Code": _bullets(gathered.code, "None."),
        "Constraints": _bullets(gathered.constraints, "None stated."),
        "Autonomy": "`%s`: %s\n\n%s\n\n%s" % (harness["autonomy"], AUTONOMY[harness["autonomy"]], _consent(harness), _ladder(harness)),
        "Radius": "`%s`: %s" % (harness["radius"], RADIUS[harness["radius"]]),
        "Budgets": _budgets(harness.get("budgets") or {}),
        "Decisions that stay human-only": "The decider never resolves these; they wait for the owner.\n\n"
                                          + _bullets(["`%s`: %s" % (slug, text) for slug, text in classes.items()], ""),
    }
    for name in SECTIONS:
        parts += ["", "## " + name, "", sections[name].strip()]
    return "\n".join(parts) + "\n"


def _plan_text(shown, text):
    """A plan quoted whole under the intent, with where it came from."""
    quoted = "\n".join(("> " + line) if line.strip() else ">" for line in text.splitlines())
    return "The owner's plan, from `%s`:\n\n%s" % (shown, quoted)


def _consent(harness):
    """The fallback consent, said beside the autonomy (decision 15), or that nobody stated one."""
    consent = harness.get("model_fallback")
    if consent in MODEL_FALLBACK:
        return "Fallback consent `%s`: %s" % (consent, MODEL_FALLBACK[consent])
    return "Fallback consent not stated, so the project behaves as under `%s`: %s" % (ASK, MODEL_FALLBACK[ASK])


def _ladder(harness):
    """The ladder consent, said beside the autonomy and the fallback consent (decision 16), or that nobody stated one."""
    consent = harness.get("ladder_changes")
    if consent in LADDER_CHANGES:
        return "Ladder consent `%s`: %s" % (consent, LADDER_CHANGES[consent])
    return "Ladder consent not stated, so the project behaves as under `%s`: %s" % (ASK, LADDER_CHANGES[ASK])


def _reference_lines(items):
    """Each reference as a top-level item, its PDF and its note nested under it, so absorb looks up only the item.

    The item text is what `- ` opens; the nested lines follow it on lines of their own.
    """
    lines = []
    for item in items:
        nested = []
        if item.get("identifier"):
            head = item["identifier"]
            if item.get("pdf"):
                nested.append(PDF_HEAD % item["pdf"])
        elif item.get("pdf"):
            head = PDF_HEAD % item["pdf"]
        else:
            head = EPRINT_HEAD % item["eprint"]
        if item.get("note"):
            nested.append(item["note"])
        lines.append("\n".join([head] + ["  - " + line for line in nested]))
    return lines


def _bullets(lines, empty):
    return "\n".join("- " + line for line in lines) if lines else empty


def _prose(notes):
    return ("\n\n" + "\n".join(notes)) if notes else ""


def _number(value):
    finite = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return ("%g" % value) if finite else str(value)


def _budgets(budgets):
    def stated(value, unit=""):
        return "not stated" if value is None else "%s%s" % (_number(value), unit)

    return "\n".join([
        "- GPU hours: %s" % stated(budgets.get("gpu_hours")),
        "- Wall clock: %s" % stated(budgets.get("wallclock_hours"), " hours"),
    ])


def replace_section(text, heading, body):
    """`text` with the body under `## <heading>` replaced, or the section appended when there is none."""
    lines = text.rstrip("\n").split("\n")
    start = next((index for index, line in enumerate(lines) if line.strip() == "## " + heading), None)
    if start is None:
        return "\n".join(lines) + "\n\n## %s\n\n%s\n" % (heading, body.strip())
    end = next((index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")), len(lines))
    replaced = lines[:start + 1] + ["", body.strip()] + ([""] + lines[end:] if end < len(lines) else [])
    return "\n".join(replaced) + "\n"


# --- the dashboard's drop ---------------------------------------------------------------------------------


def data_lines(project):
    """`[(line, path)]`: each Data bullet of `research/INTAKE.md` as the intake wrote it, with the file or directory it
    names (its backquoted path, resolved against the project), or None for a pointer in words. A bullet naming an
    e-print source is left out: another work's source is a reference, never data (ticket 139)."""
    project = Path(project)
    try:
        text = Ledger(project).path(INTAKE_MD).read_text(encoding="utf-8")
    except OSError:
        return []
    body = section(text, "## Data") or ""
    found = []
    for row in body.splitlines():
        line = row.strip()[2:].strip() if row.startswith("- ") else ""
        if not line or line.lower() == "not stated.":
            continue
        named = re.match(r"^`([^`]+)`", line)
        path = (project / named.group(1)).resolve() if named else None
        if path is not None and eprint_source(path) is not None:
            continue
        found.append((line, path))
    return found


def dropped_materials(project):
    """The files the owner dropped on the dashboard, kept under `research/intake/`, in name order."""
    directory = Ledger(project).path(DROP_DIR)
    if not directory.is_dir():
        return []
    return sorted(child for child in directory.iterdir() if child.is_file() and not child.name.startswith("."))


def _with_dropped(spec, project, base):
    """The spec with every dropped file it does not name already added to its materials, so an intake keeps what was dropped."""
    named = set()
    for key in ("materials", "references", "data", "code", "plan"):
        items = spec.get(key) or []
        for item in [items] if isinstance(items, str) else items:
            path = _as_path(item, base)
            if path is not None:
                named.add(path)
    extra = [str(path) for path in dropped_materials(project) if path.resolve() not in named]
    return dict(spec, materials=list(spec.get("materials", [])) + extra) if extra else spec


def check_drop(name, data, verb="wayline intake <path>"):
    """`(name, bytes)` of a file dropped on the dashboard, or `IntakeError` saying why the drop takes nothing.

    A name that is not a plain file name is refused, and so is an empty file or one over
    `DROP_MAX_BYTES`, which `verb` takes on the workstation instead.
    """
    name = str(name or "").strip()
    if not _DROP_NAME.match(name) or Path(name).name != name:
        raise IntakeError("a dropped file needs a plain file name (letters, digits, and . _ + - or spaces, not starting with a dot), got %r" % name)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise IntakeError("%s is empty, so nothing was kept" % name)
    if len(data) > DROP_MAX_BYTES:
        raise IntakeError("%s is %s, over the %s the drop takes; run %s on the workstation for a file this large"
                          % (name, _size(len(data)), _size(DROP_MAX_BYTES), verb))
    return name, bytes(data)


def plain_name(name):
    """A file name the drop takes, made from any: each character it refuses becomes `-`."""
    plain = re.sub(r"[^A-Za-z0-9._+ -]+", "-", Path(str(name)).name).lstrip(".- ")[:128]
    return plain if _DROP_NAME.match(plain) else "file" + Path(str(name)).suffix[:16]


def drop_material(project, name, data):
    """Keep one file the owner dropped on the dashboard under `research/intake/`, and take it into `INTAKE.md`.

    The dashboard's intake action calls this with the file's name and its bytes. The file is written
    through the ledger, since `research/` is the ledger's. A name that is not a plain file name is
    refused, and so is an empty file or one over `DROP_MAX_BYTES`. A name another file already holds
    gets a numbered name beside it; the same bytes dropped twice are kept once.

    When `INTAKE.md` exists the file is added to it as `wayline intake` reads a material: a PDF, a
    reference list, or an e-print source under the references, a plan under the intent, anything else under the data,
    and every other line of the file kept as it was. Without one the file waits, and the next
    `wayline intake` takes it. Returns `{path, size, sha256, already, taken}`: `already` when those
    bytes were kept before, and `taken` the `INTAKE.md` sections the file was added to, which is
    None when there is no `INTAKE.md` yet.
    """
    project = Path(project).resolve()
    name, data = check_drop(name, data)
    ledger = Ledger(project)
    with ledger.lock():
        relative, already = _drop_path(ledger, name, data)
        if not already:
            ledger.write_bytes(relative, data)
    # Read outside the lock: a PDF's first page goes through `pdftotext`, which may run to its timeout, and every other
    # writer of the ledger would wait on it. `INTAKE.md` is read again under the lock, so a write in between is kept.
    gathered = gather({"materials": [str(ledger.path(relative))]}, project, project)
    with ledger.lock():
        taken = _take_dropped(ledger, gathered)
    return {"path": "research/" + relative, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "already": already, "taken": taken}


def _drop_path(ledger, name, data):
    """Where under `research/` a dropped file is kept, and whether those very bytes are already kept there."""
    stem, suffix = os.path.splitext(name)
    for number in range(1, 1000):
        relative = "%s/%s" % (DROP_DIR, name if number == 1 else "%s-%d%s" % (stem, number, suffix))
        target = ledger.path(relative)
        if not target.exists():
            return relative, False
        if target.is_file() and target.read_bytes() == data:
            return relative, True
    raise IntakeError("a thousand different files named %s have been dropped; rename this one" % name)


def _take_dropped(ledger, gathered):
    """Add one kept file, as `gather` read it, to `INTAKE.md`; the sections it was added to, or None without an `INTAKE.md`."""
    try:
        text = ledger.path(INTAKE_MD).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    updated, taken = text, []
    for heading, lines, notes, empty in (("References", _reference_lines(gathered.references), gathered.reference_notes, "None."),
                                         ("Data", gathered.data, [], "Not stated."), ("Code", gathered.code, [], "None.")):
        if lines:
            changed = _with_bullets(updated, heading, lines, notes, empty)
            if changed != updated:
                updated, taken = changed, taken + [heading]
    for shown, plan in gathered.plans:
        intent = section(updated, "## Intent") or ""
        addition = _plan_text(shown, plan)
        if addition not in intent:
            updated = replace_section(updated, "Intent", "\n\n".join(part for part in (intent, addition) if part))
            taken.append("Intent")
    if updated != text:
        ledger.write_markdown(INTAKE_MD, updated)
    return taken


def _with_bullets(text, heading, lines, notes, empty):
    """`text` with `lines` added at the end of the list that opens `## heading`, the lines listed already left out, and `notes` after it."""
    body = section(text, "## " + heading) or ""
    rows = [] if body.strip() == empty else body.split("\n")
    end = 0
    while end < len(rows) and (rows[end].startswith("- ") or (end and rows[end].startswith("  ") and rows[end].strip())):
        end += 1
    listed = {row[2:].strip() for row in rows[:end] if row.startswith("- ")}
    new = ["- " + line for line in lines if line.split("\n", 1)[0] not in listed]
    if not new:
        return text
    rest = "\n".join(rows[end:]).strip()
    parts = ["\n".join(rows[:end] + new), rest, "\n".join(note for note in notes if note not in rest)]
    return replace_section(text, heading, "\n\n".join(part for part in parts if part))


# --- the verb -------------------------------------------------------------------------------------------


def intake_command(args, stdin=None):
    parser = argparse.ArgumentParser(
        prog="wayline intake",
        description="phase P0: write research/INTAKE.md and the settings in harness.json from what the owner has. "
                    "Information only: an objective, or a goal with its measure, is recorded with wayline objective add.")
    parser.add_argument("materials", nargs="*", help="what the owner has: the intent as text, a reference list, PDFs, a plan, data, a repository")
    parser.add_argument("--intent", help="the intent, in the owner's words")
    parser.add_argument("--plan", help="a plan file, quoted whole under the intent")
    parser.add_argument("--reference", action="append", default=[], help="one reference: a DOI, an arXiv id, a URL, a title, or a PDF")
    parser.add_argument("--data", action="append", default=[], help="one data pointer: a path, or words saying where the data is")
    parser.add_argument("--repo", action="append", default=[], help="a repository the work builds on, listed pinned to its commit")
    parser.add_argument("--clone", help="the project's own clone, absorbed into code/ with its history")
    parser.add_argument("--constraint", action="append", default=[], help="one constraint")
    parser.add_argument("--autonomy", choices=sorted(AUTONOMY))
    parser.add_argument("--radius", choices=sorted(RADIUS))
    parser.add_argument("--model-fallback", choices=list(CONSENTS),
                        help="the fallback consent: whether Fable work falls back to Opus while Fable's weekly window is spent")
    parser.add_argument("--ladder-changes", choices=list(LADDER_CONSENTS),
                        help="the ladder consent (`ask` recommended): whether an autonomous run may change the rung ladder on its own")
    parser.add_argument("--gpu-hours", type=float, help="the GPU-hour budget: each job's hours times the GPUs it held; spent, it ends the run")
    parser.add_argument("--wallclock-hours", type=float, help="the wall-clock budget, counted from the end of setup; spent, it ends the run")
    parser.add_argument("--human-only", action="append", default=[], metavar="CLASS[: WHAT IT COVERS]",
                        help="a decision class the decider never resolves; objective and data always are")
    parser.add_argument("--from", dest="spec", metavar="FILE", help="the whole intake as one JSON spec: the object itself, a file, or - for stdin")
    parser.add_argument("--project", help="the project; the active one by default")
    options, code = parse_args(parser, args)
    if options is None:
        return code
    stdin = stdin if stdin is not None else sys.stdin
    try:
        project = find_project(options.project)
        spec = normalize_spec(_load_json(options.spec, stdin, "--from")) if options.spec else {}
        flags = _flag_fields(options)
        for key, value in flags.items():
            if key in LIST_FIELDS:
                spec[key] = list(spec.get(key, [])) + value
            elif key == "budgets":
                spec[key] = dict(spec.get(key, {}), **value)
            else:
                spec[key] = value
    except IntakeError as failure:
        return _refuse(str(failure))
    except (ProjectError, OSError) as failure:
        print("wayline intake: %s" % failure, file=sys.stderr)
        return 1

    try:
        report = take_intake(project, spec)
    except IntakeError as failure:
        return _refuse(str(failure))
    except (ProjectError, OSError, ValidationError) as failure:
        print("wayline intake: %s" % failure, file=sys.stderr)
        return 1
    counts, harness = report["counts"], report["harness"]
    print("intake  %s" % report["intake"])
    print("  references %d   data %d   code %d   constraints %d" % (counts["references"], counts["data"], counts["code"], counts["constraints"]))
    print("  autonomy %s   radius %s   fallback %s   ladder %s   human-only %s" % (harness["autonomy"], harness["radius"],
          harness.get("model_fallback") or UNSET_CONSENT, harness.get("ladder_changes") or UNSET_CONSENT,
          ", ".join(harness["human_only"])))
    for line in report.get("code_repository") or ():
        print("  " + line)
    print("  objectives and goals: wayline objective add \"<question>\" [--metric <m> --direction up|down --eval-command "
          "\"<command>\"], wayline objective goal <O> ...")
    return 0


def _flag_fields(options):
    fields = {}
    if options.materials:
        fields["materials"] = list(options.materials)
    for key, value in (("intent", options.intent), ("plan", options.plan), ("autonomy", options.autonomy), ("radius", options.radius),
                       ("model_fallback", options.model_fallback), ("ladder_changes", options.ladder_changes), ("clone", options.clone)):
        if value:
            fields[key] = value
    for key, value in (("references", options.reference), ("data", options.data), ("code", options.repo),
                       ("constraints", options.constraint), ("human_only", options.human_only)):
        if value:
            fields[key] = list(value)
    budgets = {key: value for key, value in (("gpu_hours", options.gpu_hours), ("wallclock_hours", options.wallclock_hours))
               if value is not None}
    if budgets:
        fields["budgets"] = {key: (int(value) if isinstance(value, float) and value.is_integer() else value) for key, value in budgets.items()}
    return fields


def _load_json(source, stdin, flag):
    try:
        text = json_text(source, stdin)
    except OSError as failure:
        raise IntakeError("%s %s cannot be read: %s" % (flag, source, failure.strerror)) from None
    try:
        return json.loads(text)
    except ValueError as failure:
        shown = "the spec given" if is_json_argument(source) else source
        raise IntakeError("%s %s is not JSON: %s" % (flag, shown, failure)) from None


def _refuse(message):
    print("wayline intake: %s" % message, file=sys.stderr)
    return 2
