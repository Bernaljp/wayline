"""A code repository for code that starts outside `code/` (ticket 132; Implementation Decision 17).

On the toy's live run the owner answered setup's seventh question "a package, under MIT, in a new private
repository" for a project whose package lay under `src/`: the remote was created at once, the cut code tickets
writing `src/toy/` were refused by the touch-set rule, and a stall's re-cut opened a human-only ask under
`autonomous`. Here a temporary project holds `src/toy/`, `tests/`, a measure naming them, and code tickets cut
before the answer; `git` runs for real and `gh` answers from the recordings, as in `test_code_repository`.
"""

import io
import json
import subprocess
from contextlib import redirect_stderr, redirect_stdout

from tests import test_plan
from tests.projects import ProjectTestCase
from tests.test_plan import PlanCase, cut, decided, planned
from tests.test_code_repository import Runner, gh_record, git, recorded
from wayline import cli, code_repository, decider, objectives, plan, tickets
from wayline.code_repository import CodeRepositoryError
from wayline.ledger import Ledger
from wayline import project as projects
from wayline.project import init_project, read_harness, write_harness
from wayline.tickets import read_tickets, write_ticket
from wayline.tools import ToolOutput

MEASURE = "PYTHONPATH=src python3 -m toy.eval --summary {artifact}"


def code_ticket(identifier, touches, machine, status="open", kind="code"):
    return {"id": identifier, "title": "Ticket %d of the package" % identifier, "kind": kind, "difficulty": 2, "status": status,
            "blocked_by": [], "touches": list(touches), "role": "coder", "skills": [],
            "acceptance": {"machine": list(machine), "quality": []}, "context_pack": ["research/INTAKE.md", touches[0]],
            "origin": "research/SPEC.md#e1", "proposed_by": "planner", "demo": "the package does it"}


class OutsideCase(ProjectTestCase):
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
        git(self.project, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "the owner's package")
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

    def switch(self, **flags):
        return code_repository.switch_answer(self.project, run=self.run, tools=self.tools, **flags)

    def verb(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["switch", *argv, "--project", str(self.project)])
        return code, out.getvalue(), err.getvalue()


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
        git(self.project, "rm", "-q", "-r", "src", "tests", "pyproject.toml")
        git(self.project, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "no package")
        self.assertEqual(code_repository.outside_code(self.project), [])
        code, out, err = self.verb("--code-question")
        self.assertEqual(code, 0, err)
        self.assertNotIn("--code-move", out)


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
        self.assertEqual(code_repository.tickets_outside(self.project), [])

    def test_the_move_is_journaled_with_the_answer(self):
        self.switch(shape="package", move=True)
        control, = [event["payload"] for event in Ledger(self.project).read_events()[0] if event["event"] == "control"]
        moved = control["args"]["moved"]
        self.assertEqual(moved["paths"], ["pyproject.toml", "src", "tests"])
        self.assertEqual((moved["objectives"], moved["tickets"]), (["O1"], [2, 3]))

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
        self.assertIn("moved", out)
        self.assertIn("nothing to re-cut", out)

    def test_a_name_code_already_holds_is_refused_before_anything_moves(self):
        (self.project / "code" / "src").mkdir(parents=True)
        (self.project / "code" / "src" / "x.py").write_text("x = 1\n")
        git(self.project, "add", "code")
        git(self.project, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "code/src")
        with self.assertRaises(CodeRepositoryError) as caught:
            self.switch(shape="package", move=True)
        self.assertIn("code/src", str(caught.exception))
        self.assertTrue((self.project / "src" / "toy" / "train.py").is_file())
        self.assertNotIn("code_repository", read_harness(self.project))


class ReCutIsCodesReadingTest(OutsideCase):
    """The rule on re-cutting after Setup 7 is code's: `keeps_code` and the cut tickets' touch sets."""

    def setUp(self):
        super().setUp()
        self.switch(shape="package", move=True)

    def test_a_code_ticket_cut_outside_code_is_named_with_the_way_on(self):
        write_ticket(Ledger(self.project), code_ticket(6, ["lib/helpers.py"], ["test -f lib/helpers.py"]))
        self.assertEqual(code_repository.tickets_outside(self.project), [6])
        code, out, err = self.verb("--code-license", "MIT")
        self.assertEqual(code, 0, err)
        self.assertIn("6", out)
        self.assertIn("wayline plan revise", out)


class TheRemoteWaitsForTheFirstPublishTest(OutsideCase):
    """Criterion 2: recording a code repository creates no remote; the first publish does."""

    def setUp(self):
        super().setUp()
        self.remote = self.temp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)

    def publish(self):
        return code_repository.push_if_changed(self.project, code_repository.last_push(self.project), run=self.run,
                                               tools=self.tools, push_url=lambda remote: str(self.remote))

    def test_recording_creates_nothing(self):
        record = self.switch(shape="package", license="MIT", move=True)
        self.assertFalse(self.run.ran("repo", "create"))
        self.assertFalse(self.run.ran("push"))
        self.assertIsNone(record.get("remote"))
        self.assertEqual(record["pending"], {"how": "new", "name": "toy"})

    def test_the_first_publish_creates_the_private_repository_and_pushes(self):
        self.switch(shape="package", move=True)
        pushed = self.publish()
        create, = self.run.ran("repo", "create")
        self.assertIn("--private", create)
        record = read_harness(self.project)["code_repository"]
        self.assertEqual(record["remote"]["repository"], "jpbernal/lantern")
        self.assertNotIn("pending", record)
        self.assertEqual(git(self.remote, "rev-parse", "main"), pushed)
        self.publish()
        self.assertEqual(len(self.run.ran("repo", "create")), 1, "created once")

    def test_nothing_to_publish_creates_nothing(self):
        git(self.project, "rm", "-q", "-r", "src", "tests", "pyproject.toml")
        git(self.project, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "no package")
        self.switch(shape="reproducibility")
        self.assertIsNone(self.publish())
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
        self.publish()
        create, = self.run.ran("repo", "create")
        edit, = self.run.ran("repo", "edit")
        push, = self.run.ran("push")
        self.assertLess(self.run.calls.index(create), self.run.calls.index(push))
        self.assertLess(self.run.calls.index(push), self.run.calls.index(edit))
        record = read_harness(self.project)["code_repository"]
        self.assertEqual(record["visibility"], "public")
        self.assertNotIn("pending", record)


class AReCutUnderAutonomousAsksNobodyTest(PlanCase):
    """Criterion 3, by replay: the live run's stall re-cut, its refused code tickets, and the planner's human-only ask.

    The graph is cut and confirmed, the project switched to `autonomous` with a code repository recorded, and a stall
    journaled. The fake planner returns what the live one did: code tickets outside `code/`, which the plan-time check
    refuses, then the tickets under `code/` with a human-only decision ticket asking how the project's code gets there.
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

    def recut(self, where, ask=False):
        value = test_plan.ReplanTest.recut()
        value["tickets"].append({
            "key": "T3", "title": "Add the products to the toy package", "kind": "code", "difficulty": 2, "blocked_by": [],
            "touches": ["%s/features.py" % where], "acceptance": {"machine": ["test -f %s/features.py" % where], "quality": []},
            "objectives": ["O2"], "context_pack": ["research/SPEC.md#e1-claims-c1"], "origin": "research/SPEC.md#e1-claims-c1",
            "demo": "`%s/features.py` adds the pairwise products." % where})
        value["tickets"][0]["blocked_by"] = ["#1", "#3", "T3"]
        if ask:
            value["decisions"] = [{"question": "How does the project's code get under code/?", "options": ["move toy/ under code/",
                                   "keep the old layout"], "recommended": "move toy/ under code/", "evidence": ["the touch-set check"],
                                   "blocking": "subgraph", "human_only": True, "pauses": ["T3"], "origin": "the touch-set check"}]
        return value

    def test_the_refused_touch_set_says_how_to_cut_within_the_rules(self):
        self.script(planned(self.recut("toy")), planned(self.recut("code/toy")))
        self.script_decider()
        report = plan.replan(self.project, notify=self.notify, pre_check=False)
        self.assertIsNone(report["stopped"], report)
        returned = self.second_message()
        self.assertIn("`toy/features.py` is not under code/", returned)
        self.assertIn("code/toy/features.py", returned, "the path to cut it at")
        self.assertIn("not a question", returned)

    def test_the_planners_human_only_ask_goes_to_the_decider(self):
        self.script(planned(self.recut("toy")), planned(self.recut("code/toy", ask=True)))
        self.script_decider()
        report = plan.replan(self.project, notify=self.notify, pre_check=False)
        self.assertIsNone(report["stopped"], report)
        asked, = [found for found in read_tickets(self.project)
                  if found["kind"] == "decision" and found["title"] != plan.TITLE and found["id"] in report["written"]["decisions"]]
        self.assertFalse(asked["human_only"], "under autonomous, after setup, nothing is the owner's to answer on the planner's say")
        self.assertFalse([found for found in read_tickets(self.project) if found["kind"] == "decision" and found["human_only"]
                          and found["status"] == "open"])

    def script_decider(self):
        self.fake.script(decided("confirm"), role=decider.DECIDER)


if __name__ == "__main__":
    import unittest
    unittest.main()
