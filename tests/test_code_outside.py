"""A code repository for code that starts outside `code/` (ticket 132; Implementation Decision 17).

On the toy's live run the owner answered setup's seventh question "a package, under MIT, in a new private
repository" for a project whose package lay under `src/`: the remote was created at once, the cut code tickets
writing `src/toy/` were refused by the touch-set rule, and a stall's re-cut opened a human-only ask under
`autonomous`. Here a temporary project holds `src/toy/`, `tests/`, a measure naming them, and code tickets cut
before the answer; `git` runs for real and `gh` answers from the recordings, as in `test_code_repository`.
"""

import io
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout

from tests import test_plan
from tests.test_code_repository import CodeRepositoryCase, Runner, gh_record, git, recorded
from tests.test_plan import PlanCase, cut, decided, planned
from wayline import cli, code_repository, decider, decisions, intake, objectives, plan, tickets
from wayline import project as projects
from wayline.code_repository import CodeRepositoryError
from wayline.ledger import Ledger
from wayline.project import init_project, read_harness, write_harness
from wayline.tickets import read_tickets, write_ticket
from wayline.tools import ToolOutput
from wayline.worker import Envelope

MEASURE = "PYTHONPATH=src python3 -m toy.eval --summary {artifact}"
IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@t")


def code_ticket(identifier, touches, machine, status="open", kind="code"):
    return {"id": identifier, "title": "Ticket %d of the package" % identifier, "kind": kind, "difficulty": 2, "status": status,
            "blocked_by": [], "touches": list(touches), "role": "coder", "skills": [],
            "acceptance": {"machine": list(machine), "quality": []}, "context_pack": ["research/INTAKE.md", touches[0]],
            "origin": "research/SPEC.md#e1", "proposed_by": "planner", "demo": "the package does it"}


class OutsideCase(CodeRepositoryCase):
    def setUp(self):
        super().setUp()
        self.project = self.temp / "toy"
        self.project.mkdir()
        init_project(self.project)
        files = {"src/toy/__init__.py": "", "src/toy/eval.py": "print('auroc: 0.5')\n", "src/toy/train.py": "x = 1\n",
                 "tests/test_train.py": "import toy\n", "pyproject.toml": "[project]\nname = \"toy\"\n",
                 "materials/paper-a.tex": "\\section{A}\n", "README.md": "# toy\n"}
        for name, text in files.items():
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text(text)
        git(self.project, "add", "-A")
        git(self.project, *IDENTITY, "commit", "-q", "-m", "the owner's package")
        objectives.add_objective(self.project, "Do pairwise products raise held-out AUROC?",
                                 measure={"metric": "auroc", "direction": "up", "eval_command": MEASURE})
        ledger = Ledger(self.project)
        # Cut before the answer, as tickets 2, 3, and 5 were on the live run.
        write_ticket(ledger, code_ticket(2, ["src/toy/train.py", "tests/test_train.py"],
                                         ["python3 -m py_compile src/toy/train.py", "PYTHONPATH=src python3 -m pytest tests"]))
        write_ticket(ledger, code_ticket(3, ["src/toy/features.py"], ["test -f src/toy/features.py"]))
        write_ticket(ledger, code_ticket(4, ["reports/e1.md"], ["test -f reports/e1.md"], kind="analysis"))
        write_ticket(ledger, code_ticket(5, ["src/toy/old.py"], ["test -f src/toy/old.py"], status="done"))
        self.tools = gh_record(self.temp / "tools")
        self.run = Runner({("repo", "create"): recorded("gh-repo-create.txt"), ("repo", "edit"): ToolOutput(0, b"", b"")})
        self.remote = self.temp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)

    def switch(self, **flags):
        return code_repository.switch_answer(self.project, run=self.run, tools=self.tools,
                                             push_url=lambda remote: str(self.remote), **flags)

    def verb(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["switch", *argv, "--project", str(self.project)])
        return code, out.getvalue(), err.getvalue()

    def controls(self):
        return [event["payload"] for event in Ledger(self.project).read_events()[0] if event["event"] == "control"]

    def drop_the_package(self):
        git(self.project, "rm", "-q", "-r", "src", "tests", "pyproject.toml")
        git(self.project, *IDENTITY, "commit", "-q", "-m", "no package")


class SetupSevenOffersTheWaysOnTest(OutsideCase):
    """Code, not the session, says the code lies outside `code/` and offers the ways on in the one question."""

    def test_the_question_names_what_lies_outside_and_both_ways_on(self):
        code, out, err = self.verb("--code-question")
        self.assertEqual(code, 0, err)
        self.assertIn("src/", out)
        self.assertIn("tests/", out)
        self.assertIn("pyproject.toml", out)
        self.assertNotIn("materials/", out, "the owner's materials are not code")
        self.assertIn("--code-move", out)
        self.assertIn("O1", out, "the measure the move rewrites")
        self.assertIn("2, 3", out, "the cut tickets the move rewrites")
        self.assertIn("no code repository yet", out.lower())
        self.assertNotIn("code_repository", read_harness(self.project))

    def test_an_answer_without_the_move_is_refused_with_the_question_and_records_nothing(self):
        with self.assertRaises(code_repository.OutsideCode) as caught:
            self.switch(shape="package", license="MIT")
        self.assertEqual([entry["path"] for entry in caught.exception.outside], ["pyproject.toml", "src/", "tests/"])
        self.assertEqual((caught.exception.measures, caught.exception.tickets), (["O1"], [2, 3]))
        self.assertIn("--code-move", str(caught.exception))
        self.assertIn("no code repository yet", str(caught.exception).lower())
        self.assertNotIn("code_repository", read_harness(self.project))
        self.assertFalse(self.run.ran("repo", "create"))
        self.assertTrue((self.project / "src" / "toy" / "train.py").is_file())

    def test_the_verb_refuses_it_as_the_owners_answer_left_unsaid(self):
        code, out, err = self.verb("--code-shape", "package")
        self.assertEqual(code, 2)
        self.assertIn("--code-move", err)

    def test_a_project_with_nothing_outside_says_so(self):
        self.drop_the_package()
        self.assertEqual(code_repository.outside_code(self.project), [])
        code, out, err = self.verb("--code-question")
        self.assertEqual(code, 0, err)
        self.assertNotIn("--code-move", out)

    def test_a_later_flag_on_a_recorded_answer_is_not_refused_for_code_at_the_top(self):
        """Review of ticket 132: only an answer that records or changes the shape is gated by what lies outside `code/`."""
        self.drop_the_package()
        self.switch(shape="package")
        (self.project / "Makefile").write_text("all:\n\ttrue\n")
        git(self.project, "add", "Makefile")
        git(self.project, *IDENTITY, "commit", "-q", "-m", "a Makefile")
        self.assertEqual(self.switch(license="MIT")["license"], "MIT")
        with self.assertRaises(code_repository.OutsideCode):
            self.switch(shape="reproducibility")


class ThePackageAnswerMovesTheCodeTest(OutsideCase):
    """Criterion 1: the package answer moves the code under `code/` by a verb, the measure and the cut tickets with it."""

    def test_the_code_moves_under_code_with_its_history(self):
        self.switch(shape="package", license="MIT", move=True)
        for name in ("code/src/toy/train.py", "code/tests/test_train.py", "code/pyproject.toml"):
            self.assertTrue((self.project / name).is_file(), name)
        self.assertFalse((self.project / "src").exists())
        self.assertTrue((self.project / "materials" / "paper-a.tex").is_file(), "materials stay where they are")
        self.assertTrue((self.project / "README.md").is_file())
        self.assertEqual(git(self.project, "status", "--porcelain", "--", "code", "src", "tests"), "")
        self.assertIn("src/toy/train.py", git(self.project, "log", "--follow", "--name-only", "--format=", "--", "code/src/toy/train.py"))
        self.assertEqual(code_repository.outside_code(self.project), [])

    def test_the_measures_command_is_rewritten(self):
        self.switch(shape="package", move=True)
        measure = objectives.read_objectives(self.project)[0]["measure"]
        self.assertEqual(measure["eval_command"], "PYTHONPATH=code/src python3 -m toy.eval --summary {artifact}")
        self.assertEqual(objectives.import_path(self.project), ("code/src",))
        by = [event["payload"]["by"] for event in Ledger(self.project).read_events()[0] if event["event"] == "objective"]
        self.assertEqual(by[-1], "owner", "the owner's answer at setup covers the change")

    def test_every_cut_code_ticket_is_accepted_by_the_touch_set_check(self):
        self.switch(shape="package", move=True)
        held = {fields["id"]: fields for fields in read_tickets(self.project)}
        self.assertTrue(tickets.keeps_code(self.project))
        for identifier in (2, 3):
            self.assertEqual(tickets.touches_problems(held[identifier]["touches"], self.project, "code"), [], identifier)
        self.assertEqual(held[2]["touches"], ["code/src/toy/train.py", "code/tests/test_train.py"])
        self.assertEqual(held[2]["acceptance"]["machine"],
                         ["python3 -m py_compile code/src/toy/train.py", "PYTHONPATH=code/src python3 -m pytest code/tests"])
        self.assertEqual(held[2]["context_pack"], ["research/INTAKE.md", "code/src/toy/train.py"])
        self.assertEqual(held[4]["touches"], ["reports/e1.md"], "a path that did not move stays")
        self.assertEqual(held[5]["touches"], ["src/toy/old.py"], "a done ticket is history and stays as it was")
        self.assertFalse([failure for failure in plan.check_graph(self.project, base=False) if "touch set" in failure])
        self.assertEqual(tickets.code_tickets_outside(self.project), [])

    def test_the_move_is_journaled_with_the_answer(self):
        self.switch(shape="package", move=True)
        control, = self.controls()
        moved = control["args"]["moved"]
        self.assertEqual(moved["paths"], ["pyproject.toml", "src", "tests"])
        self.assertEqual((moved["objectives"], moved["tickets"]), (["O1"], [2, 3]))

    def test_a_ticket_with_no_context_pack_gains_none_and_is_counted_only_for_a_moved_path(self):
        """Review of ticket 132: `tickets.move_paths` adds no field a ticket lacks, and counts only a changed path."""
        bare = {"id": 6, "title": "A ticket with no context pack", "kind": "analysis", "difficulty": 2, "status": "open",
                "blocked_by": [], "touches": ["reports/e2.md"], "role": "analyst", "acceptance": {"machine": ["test -f reports/e2.md"]},
                "proposed_by": "planner"}
        moving = dict(bare, id=7, title="A code ticket with no context pack", kind="code", role="coder", touches=["src/toy/new.py"],
                      acceptance={"machine": ["test -f src/toy/new.py"]})
        write_ticket(Ledger(self.project), bare)
        write_ticket(Ledger(self.project), moving)
        with self.assertRaises(code_repository.OutsideCode) as caught:
            self.switch(shape="package")
        self.assertEqual(caught.exception.tickets, [2, 3, 7])
        self.switch(shape="package", move=True)
        control, = self.controls()
        self.assertEqual(control["args"]["moved"]["tickets"], [2, 3, 7])
        held = {fields["id"]: fields for fields in read_tickets(self.project)}
        self.assertNotIn("context_pack", held[6])
        self.assertNotIn("context_pack", held[7])
        self.assertEqual(held[7]["touches"], ["code/src/toy/new.py"])

    def test_a_move_with_nothing_outside_journals_no_move(self):
        self.drop_the_package()
        self.switch(shape="package", move=True)
        control, = self.controls()
        self.assertNotIn("moved", control["args"])

    def test_uncommitted_changes_move_with_the_code_in_a_commit_of_their_own(self):
        (self.project / "src" / "toy" / "train.py").write_text("x = 2\n")
        (self.project / "src" / "toy" / "draft.py").write_text("y = 1\n")
        self.switch(shape="package", move=True)
        self.assertEqual((self.project / "code" / "src" / "toy" / "train.py").read_text(), "x = 2\n")
        self.assertEqual(git(self.project, "show", "main:code/src/toy/draft.py"), "y = 1")
        self.assertIn("uncommitted", git(self.project, "log", "--format=%s", "main"))

    def test_the_verb_moves_it_and_says_the_plan_needs_no_re_cut(self):
        code, out, err = self.verb("--code-shape", "package", "--code-move")
        self.assertEqual(code, 0, err)
        self.assertIn("moved pyproject.toml, src, tests under code/", out)
        self.assertIn("nothing to re-cut", out)

    def test_a_name_code_already_holds_is_refused_before_anything_moves(self):
        (self.project / "code" / "src").mkdir(parents=True)
        (self.project / "code" / "src" / "x.py").write_text("x = 1\n")
        git(self.project, "add", "code")
        git(self.project, *IDENTITY, "commit", "-q", "-m", "code/src")
        with self.assertRaises(CodeRepositoryError) as caught:
            self.switch(shape="package", move=True)
        self.assertIn("code/src", str(caught.exception))
        self.assertTrue((self.project / "src" / "toy" / "train.py").is_file())
        self.assertNotIn("code_repository", read_harness(self.project))

    def test_the_owners_own_remote_refused_moves_nothing_and_rewrites_nothing(self):
        """Review of ticket 132: the owner's own repository is checked before the move, so a refusal leaves everything."""
        stray = self.temp / "stray"
        subprocess.run(["git", "init", "-q", "-b", "master", str(stray)], check=True)
        (stray / "x.txt").write_text("not this project's history\n")
        git(stray, "add", "x.txt")
        git(stray, *IDENTITY, "commit", "-q", "-m", "other history")
        git(stray, "push", "-q", str(self.remote), "master")
        self.run.gh[("repo", "view")] = recorded("gh-repo-view-own-private.json")
        before = git(self.project, "rev-parse", "main")
        with self.assertRaises(CodeRepositoryError) as caught:
            self.switch(shape="package", remote="jpbernal/phaselock", move=True)
        self.assertIn("master", str(caught.exception))
        self.assertEqual(git(self.project, "rev-parse", "main"), before, "nothing moved")
        self.assertTrue((self.project / "src" / "toy" / "train.py").is_file())
        self.assertEqual(objectives.read_objectives(self.project)[0]["measure"]["eval_command"], MEASURE)
        self.assertEqual({fields["id"]: fields["touches"] for fields in read_tickets(self.project)}[3], ["src/toy/features.py"])
        self.assertNotIn("code_repository", read_harness(self.project))
        self.assertEqual(self.controls(), [])

    def test_the_intake_answer_takes_the_same_path_as_the_switch(self):
        """Review of ticket 132: the intake's `code_repository` journals what moved and says whether to re-cut."""
        report = intake.take_intake(self.project, {"intent": "Do pairwise products help?",
                                                   "code_repository": {"shape": "package", "move": True}},
                                    base=self.temp, run=self.run, tools=self.tools, push_url=lambda remote: str(self.remote))
        control, = self.controls()
        self.assertEqual(control["args"]["moved"]["paths"], ["pyproject.toml", "src", "tests"])
        self.assertTrue(any("nothing to re-cut" in line for line in report["code_repository"]), report["code_repository"])
        self.assertTrue((self.project / "code" / "src" / "toy" / "train.py").is_file())


class ReCutIsCodesReadingTest(OutsideCase):
    """The rule on re-cutting after Setup 7 is code's: `keeps_code` and the cut tickets' touch sets."""

    def setUp(self):
        super().setUp()
        self.switch(shape="package", move=True)

    def test_a_code_ticket_cut_outside_code_is_named_with_the_way_on(self):
        write_ticket(Ledger(self.project), code_ticket(6, ["lib/helpers.py"], ["test -f lib/helpers.py"]))
        self.assertEqual(tickets.code_tickets_outside(self.project), [6])
        code, out, err = self.verb("--code-license", "MIT")
        self.assertEqual(code, 0, err)
        self.assertIn("tickets 6 write code outside code/", out)
        self.assertIn("wayline plan revise", out)


class TheRemoteWaitsForTheFirstPublishTest(OutsideCase):
    """Criterion 2: recording a code repository creates no remote; the first publish does."""

    def test_recording_creates_nothing(self):
        record = self.switch(shape="package", license="MIT", move=True)
        self.assertFalse(self.run.ran("repo", "create"))
        self.assertFalse(self.run.ran("push"))
        self.assertIsNone(record.get("remote"))
        self.assertEqual(record["pending"], {"how": "new", "name": "toy"})

    def test_the_first_publish_creates_the_private_repository_and_pushes(self):
        self.switch(shape="package", move=True)
        record = self.publish()
        create, = self.run.ran("repo", "create")
        self.assertIn("--private", create)
        self.assertEqual(record["remote"]["repository"], "jpbernal/lantern")
        self.assertNotIn("pending", record)
        self.assertEqual(git(self.remote, "rev-parse", "main"), code_repository.last_push(self.project)["commit"])
        self.publish()
        self.assertEqual(len(self.run.ran("repo", "create")), 1, "created once")

    def test_nothing_to_publish_creates_nothing(self):
        self.drop_the_package()
        self.switch(shape="reproducibility")
        self.publish()
        self.assertFalse(self.run.ran("repo", "create"))

    def test_gh_failing_at_the_first_publish_keeps_the_answer_for_the_next(self):
        self.switch(shape="package", move=True)
        self.run.gh[("repo", "create")] = ToolOutput(1, b"", b"GraphQL: Name already exists on this account (createRepository)")
        with self.assertRaises(CodeRepositoryError):
            self.publish()
        self.assertEqual(read_harness(self.project)["code_repository"]["pending"], {"how": "new", "name": "toy"})

    def test_public_said_at_setup_is_done_after_the_first_push(self):
        self.switch(shape="package", visibility="public", move=True)
        self.assertFalse(self.run.ran("repo", "edit"))
        self.assertEqual(read_harness(self.project)["code_repository"]["visibility"], "private")
        record = self.publish()
        create, = self.run.ran("repo", "create")
        edit, = self.run.ran("repo", "edit")
        push, = self.run.ran("push")
        self.assertLess(self.run.calls.index(create), self.run.calls.index(push))
        self.assertLess(self.run.calls.index(push), self.run.calls.index(edit))
        self.assertEqual(record["visibility"], "public")
        self.assertNotIn("pending", record)

    def test_a_public_step_that_failed_is_tried_again_at_the_next_wave_without_a_change_to_code(self):
        """Review of ticket 132: the owed public step does not wait for `code/` to change again."""
        self.switch(shape="package", visibility="public", move=True)
        self.run.gh[("repo", "edit")] = ToolOutput(1, b"", b"HTTP 502")
        with self.assertRaises(CodeRepositoryError):
            self.publish()
        self.assertTrue(read_harness(self.project)["code_repository"]["pending"]["public"], "still owed")
        self.run.gh[("repo", "edit")] = ToolOutput(0, b"", b"")
        record = self.publish()
        self.assertEqual(len(self.run.ran("push")), 1, "code/ did not change, so nothing more was pushed")
        self.assertEqual(len(self.run.ran("repo", "edit")), 2)
        self.assertEqual(record["visibility"], "public")
        self.assertNotIn("pending", record)

    def test_a_later_private_cancels_a_public_step_still_owed_after_the_remote_exists(self):
        """Review of ticket 132: the owner's latest word wins, so private drops an owed public once the remote exists too."""
        self.switch(shape="package", visibility="public", move=True)
        self.run.gh[("repo", "edit")] = ToolOutput(1, b"", b"HTTP 502")
        with self.assertRaises(CodeRepositoryError):
            self.publish()
        self.assertTrue(read_harness(self.project)["code_repository"]["remote"])
        record = self.switch(visibility="private")
        self.assertNotIn("pending", record)
        self.run.gh[("repo", "edit")] = ToolOutput(0, b"", b"")
        record = self.publish()
        self.assertEqual(len(self.run.ran("repo", "edit")), 1, "the failed attempt alone; nothing more was made public")
        self.assertEqual(record["visibility"], "private")

    def test_a_later_flag_keeps_the_owners_public_word_on_a_pending_remote(self):
        """Review of ticket 132: a license alone neither drops `pending.public` nor renames the repository to come."""
        self.switch(shape="package", visibility="public", move=True)
        record = self.switch(license="MIT")
        self.assertEqual(record["pending"], {"how": "new", "name": "toy", "public": True})
        record = self.switch(visibility="private")
        self.assertEqual(record["pending"], {"how": "new", "name": "toy"})


class ACopysNameIsKeptTest(CodeRepositoryCase):
    """Review of ticket 132: a later flag keeps the name a pending copy of a taken-over repository was given."""

    def test_the_copys_name_survives_a_license(self):
        git(self.clone, "remote", "add", "origin", "https://github.com/ines-varga/phaselock.git")
        self.absorb()
        self.tools = gh_record(self.temp / "tools")
        self.run.gh[("repo", "view")] = recorded("gh-repo-view-theirs.json")
        code_repository.switch_answer(self.project, shape="package", remote="ines-varga/phaselock", run=self.run, tools=self.tools)
        record = code_repository.switch_answer(self.project, license="MIT", run=self.run, tools=self.tools)
        self.assertEqual(record["pending"], {"how": "copy", "name": "phaselock"})


class AReCutUnderAutonomousAsksNobodyTest(PlanCase):
    """Criterion 3, by replay: the live run's stall re-cut, its refused code tickets, and the planner's human-only ask.

    The graph is cut and confirmed, the project switched to `autonomous` with a code repository recorded, and a stall
    journaled. The fake planner returns what the live one did: code tickets outside `code/`, which the plan-time check
    refuses, then the tickets under `code/` with a human-only decision ticket asking how the project's code gets there;
    the fake decider then takes that ticket, as the conductor's step 5 launches it.
    """

    def setUp(self):
        super().setUp()
        self.script(planned(cut()))
        self.plan()
        projects.answer(self.project, 10, "confirm")
        self.plan()
        self.set_status(1, "done")
        self.set_status(3, "failed")
        projects.set_autonomy(self.project, "autonomous")
        harness = read_harness(self.project)
        harness["code_repository"] = {"shape": "package", "visibility": "private", "license": "MIT", "remote": None,
                                      "pending": {"how": "new", "name": "toy"}}
        write_harness(self.project, harness, "the code repository")
        self.ledger.append_event("stall", {"waves": 2, "action": "replan"})
        self.fake.reset()

    def recut(self, where, ask=None):
        value = test_plan.ReplanTest.recut()
        value["tickets"].append({
            "key": "T3", "title": "Add the products to the toy package", "kind": "code", "difficulty": 2, "blocked_by": [],
            "touches": ["%s/features.py" % where], "acceptance": {"machine": ["test -f %s/features.py" % where], "quality": []},
            "objectives": ["O2"], "context_pack": ["research/SPEC.md#e1-claims-c1"], "origin": "research/SPEC.md#e1-claims-c1",
            "demo": "`%s/features.py` adds the pairwise products." % where})
        value["tickets"][0]["blocked_by"] = ["#1", "#3", "T3"]
        if ask:
            value["decisions"] = [dict({"recommended": None, "evidence": ["the touch-set check"], "blocking": "subgraph",
                                        "human_only": True, "pauses": ["T3"], "origin": "the touch-set check"}, **ask)]
        return value

    LAYOUT = {"question": "How does the project's code get under code/?", "options": ["move toy/ under code/", "keep the old layout"],
              "recommended": "move toy/ under code/"}

    def replan(self, *plans):
        self.script(*(planned(value) for value in plans))
        self.fake.script(decided("confirm"), role=decider.DECIDER)  # the graph's confirmation, under autonomous
        report = plan.replan(self.project, notify=self.notify, pre_check=False)
        self.assertIsNone(report["stopped"], report)
        return report

    def asked(self, report):
        found, = [fields for fields in read_tickets(self.project)
                  if fields["kind"] == "decision" and fields["title"] != plan.TITLE and fields["id"] in report["written"]["decisions"]]
        return found

    def test_the_refused_touch_set_says_how_to_cut_within_the_rules(self):
        self.replan(self.recut("toy"), self.recut("code/toy"))
        returned = self.second_message()
        self.assertIn("`toy/features.py` is not under code/", returned)
        self.assertIn("code/toy/features.py", returned, "the path to cut it at")
        self.assertIn("not a question", returned)

    def test_the_code_layout_ask_ends_with_the_decider_and_no_human_only_ticket(self):
        report = self.replan(self.recut("toy"), self.recut("code/toy", ask=self.LAYOUT))
        asked = self.asked(report)
        self.assertFalse(asked["human_only"], "under autonomous, after setup, the code layout is not the owner's to answer")
        self.assertTrue(decisions.is_code_layout(asked["origin"]), asked["origin"])
        # The conductor's step 5 hands it to the decider; a session that reads it as human-only still answers within its radius.
        taken = [(fields, body, record) for fields, body, record in decisions.for_the_decider(self.project) if fields["id"] == asked["id"]]
        self.assertEqual(len(taken), 1, "the decider is offered the ticket")
        self.fake.script(Envelope(structured_output={
            "question": "as asked", "options": self.LAYOUT["options"], "answer": "move toy/ under code/", "confidence": 0.8,
            "decided_by": "decider", "rationale": "The touch-set rule puts code tickets under code/.", "reversible": True,
            "human_only": True, "timestamp": None}, num_turns=3, duration_ms=1000), role=decider.DECIDER)
        outcome = decider.decide_ticket(self.project, *taken[0])
        self.assertEqual(outcome.status, "decided", outcome.why)
        prompt = [call for call in self.fake.calls if call.request.role == decider.DECIDER][-1].request.prompt
        self.assertIn(decider.CODE_LAYOUT_LINE, prompt)
        self.assertFalse([fields for fields in read_tickets(self.project) if fields["kind"] == "decision" and fields["human_only"]],
                         "no human-only decision ticket, opened by the planner or by the decider's hand-back")

    def test_another_human_only_ask_of_the_same_cut_stays_the_owners(self):
        """Review of ticket 132: only the code-layout ask loses `human_only`; the data stays the owner's."""
        data = {"question": "Should E1 switch to the second synthetic dataset?", "options": ["yes", "no"], "evidence": ["E1's risk"]}
        report = self.replan(self.recut("toy"), self.recut("code/toy", ask=data))
        asked = self.asked(report)
        self.assertTrue(asked["human_only"])
        self.assertFalse(decisions.is_code_layout(asked["origin"]))

    def test_a_data_ask_that_mentions_code_stays_the_owners(self):
        """Review of ticket 132: the code-layout ask is known by what it decides, never by `code/` in its evidence."""
        data = {"question": "Should E1 switch to the second synthetic dataset?", "options": ["yes", "no"],
                "evidence": ["code/toy/features.py reads the first dataset"]}
        report = self.replan(self.recut("toy"), self.recut("code/toy", ask=data))
        asked = self.asked(report)
        self.assertTrue(asked["human_only"])
        self.assertFalse(decisions.is_code_layout(asked["origin"]))

    def test_a_layout_ask_that_also_decides_the_data_stays_the_owners(self):
        ask = dict(self.LAYOUT, options=["move toy/ under code/ and switch to a new dataset", "keep the old layout"])
        report = self.replan(self.recut("toy"), self.recut("code/toy", ask=ask))
        self.assertTrue(self.asked(report)["human_only"])

    def test_the_deciders_skip_holds_only_for_a_subject_no_class_check_finds(self):
        """Even a ticket carrying the code-layout origin is refused on the session's human-only reading when the
        question, the evidence, or the answer falls in a held class."""
        returned = {"answer": "yes", "human_only": True, "reversible": True, "rationale": "the data is the owner's"}
        held = decider.Subject(kind="ticket", key="9", question="Should E1 switch to the second synthetic dataset?",
                               evidence=["code/toy/features.py reads the first dataset"], within_radius=True)
        self.assertIsNotNone(decider.refusal(held, returned))
        clean = decider.Subject(kind="ticket", key="9", question=self.LAYOUT["question"], options=self.LAYOUT["options"],
                                evidence=["the touch-set check"], within_radius=True)
        self.assertIsNone(decider.refusal(clean, dict(returned, answer="move toy/ under code/")))
        self.assertIsNotNone(decider.refusal(clean, dict(returned, answer="move toy/ under code/ and drop the held-out split")))

    def test_the_code_layout_ask_stays_the_owners_under_checkpoints(self):
        projects.set_autonomy(self.project, "checkpoints")
        self.script(planned(self.recut("toy")), planned(self.recut("code/toy", ask=self.LAYOUT)))
        report = plan.replan(self.project, notify=self.notify, pre_check=False)
        self.assertIsNone(report["stopped"], report)
        self.assertTrue(self.asked(report)["human_only"])


if __name__ == "__main__":
    unittest.main()
