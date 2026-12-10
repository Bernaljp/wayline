"""Setup ends ready to run (ticket 127): what the harness writes outside `research/` it commits itself.

On the toy's live setup (ticket 122) the owner's yes reached `wayline run --detach`, which refused: the setup verbs
had left `harness.json` uncommitted, the owner's handed-over files sat in `owner/`, and the measure's check run had
left `__pycache__/` untracked. These tests run a setup made only of routed verbs over a temporary project and start
the run with no git command run by hand, and check each writer of `harness.json` and of `.gitignore`, a commit git
refuses, and the refusal's command.
"""

import io
import json
import os
import shlex
import shutil
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from tests.projects import git, git_repository, open_objective
from tests.test_code_repository import Runner, gh_record, recorded
from tests.test_conductor import ONE_TICKET, ConductorCase, run_verb
from wayline import cli, code_repository, conductor, dashboard, intake, project, stopping, tick
from wayline.tools import ToolOutput

IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def verb(*argv):
    """One routed verb, as a session runs it: `wayline <argv>`, its output captured."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class ReadyCase(ConductorCase):
    def setUp(self):
        super().setUp()
        context = tick.use_fake_systemd(self.temp / "machine")
        self.manager = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def outside_research(self, where=None):
        return conductor.dirty_outside_research(where or self.project)

    def assertClean(self, after, where=None):
        self.assertEqual(self.outside_research(where), [], "after %s, changes outside research/ are left uncommitted" % after)

    def routed(self, *argv, where=None):
        code, out, err = verb(*argv, "--project", str(where or self.project))
        self.assertEqual(code, 0, "wayline %s: %s%s" % (" ".join(argv), out, err))
        return out

    def owners(self, relative, text, where=None):
        """A file of the owner's own, committed as the owner commits."""
        root = where or self.project
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        git(root, "add", "--", relative)
        git(root, "commit", "-q", "-m", "the owner's %s" % relative)

    def started(self, where=None):
        code, _, err = run_verb(["--detach", "--project", str(where or self.project)])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.manager.commands("systemd-run")), 1)


class SetupEndsReadyTest(ReadyCase):
    def settle_with_recorded_gh(self):
        """`code_repository.settle` with `gh` answered from its recordings and the push sent to a local bare repository."""
        remote = self.temp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
        tools = gh_record(self.temp / "tools")
        runner = Runner({("repo", "create"): recorded("gh-repo-create.txt"), ("repo", "edit"): ToolOutput(0, b"", b"")})
        real = code_repository.settle

        def settle(where, answer, run=None, tools_=None, **_):
            return real(where, answer, run=runner, tools=tools, push_url=lambda named: str(remote))
        return mock.patch.object(code_repository, "settle", settle)

    def test_a_setup_of_routed_verbs_ends_with_a_run_that_starts(self):
        # The project's own code, with the module the measure's command runs, committed as the owner's.
        self.owners("src/toy/__init__.py", "")
        self.owners("src/toy/eval.py", "print('auroc: 0.85')\n")
        self.owners("code/README.md", "# toy\n")
        # What the owner hands over during setup goes under owner/, which init ignores.
        handed = self.project / "owner"
        handed.mkdir()
        (handed / "measure.json").write_text(json.dumps({
            "metric": "auroc", "direction": "up", "target": 0.82, "held_out_split": "held_out",
            "eval_command": "PYTHONPATH=src python3 -m toy.eval"}), encoding="utf-8")
        (handed / "sample-summary.json").write_text("{}\n", encoding="utf-8")
        (handed / "manuscript.md").write_text("# An earlier manuscript\n\nThe toy ranks pairs.\n", encoding="utf-8")
        (handed / "pairs.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        (handed / "intake.json").write_text(json.dumps({
            "intent": "Does the toy rank held-out pairs?", "data": [str(handed / "pairs.csv")], "autonomy": "autonomous",
            "code_repository": {"shape": "package", "license": "MIT", "move": True},
            "paper_order": {"decider": True, "venue": None}}), encoding="utf-8")

        self.routed("intake", "--intent", "Does the toy rank held-out pairs?", "--autonomy", "checkpoints",
                    "--radius", "moderate", "--model-fallback", "auto", "--ladder-changes", "ask")
        self.routed("document", "add", str(handed / "manuscript.md"), "--kind", "inherited")
        self.routed("absorb")
        self.routed("objective", "add", "Does the toy rank held-out pairs?")
        out = self.routed("objective", "add", "Do the flags raise the held-out AUROC?",
                          "--measure", str(handed / "measure.json"), "--sample", str(handed / "sample-summary.json"))
        self.assertIn("a goal", out)
        self.routed("switch", "--stop-when", "O1,O2")
        self.routed("switch", "--budget", "wallclock_hours=12")
        self.routed("switch", "--budget", "gpu_hours=4")
        self.routed("switch", "--fallback", "wait")
        self.routed("switch", "--ladder", "auto")
        self.routed("switch", "--stop-at", "0.85", "--cheap-at", "0.75")
        # The code repository and the paper order, through the intake spec the owner saved under owner/.
        with self.settle_with_recorded_gh():
            self.routed("intake", "--from", str(handed / "intake.json"))
        harness = project.read_harness(self.project)
        self.assertEqual((harness["code_repository"]["shape"], harness["paper_order"]), ("package", {"decider": True, "venue": None}))

        self.started()
        self.assertEqual(git(self.project, "status", "--porcelain", "--untracked-files=all", "--", "src"), "")  # no bytecode left

    def test_a_setup_over_the_owners_own_repository_ends_with_a_run_that_starts(self):
        # init leaves the owner's history alone; the intake commits what init wrote, by path, and nothing else.
        study = self.temp / "owners-study"
        shutil.copytree(ONE_TICKET, study)
        git_repository(study)
        head = git(study, "rev-parse", "HEAD")
        (study / "notes.txt").write_text("the owner's, unfinished\n", encoding="utf-8")
        project.init_project(study)
        self.assertEqual(git(study, "rev-parse", "HEAD"), head)
        self.routed("intake", "--intent", "Does the toy rank held-out pairs?", where=study)
        self.assertEqual(self.outside_research(study), ["notes.txt"])
        os.remove(study / "notes.txt")
        self.started(study)


class InitIgnoresTest(ReadyCase):
    def test_init_keeps_bytecode_and_the_owners_hand_overs_out_of_the_tree(self):
        ignored = (self.project / ".gitignore").read_text(encoding="utf-8").splitlines()
        for entry in ("__pycache__/", "*.pyc", "owner/"):
            self.assertIn(entry, ignored)
        (self.project / "src" / "toy" / "__pycache__").mkdir(parents=True)
        (self.project / "src" / "toy" / "__pycache__" / "eval.cpython-312.pyc").write_bytes(b"\0")
        (self.project / "src" / "toy" / "stray.pyc").write_bytes(b"\0")
        (self.project / "owner").mkdir()
        (self.project / "owner" / "intake.json").write_text("{}\n", encoding="utf-8")
        self.assertClean("bytecode and a hand-over")

    def test_data_handed_over_under_owner_is_recorded_by_its_absolute_path(self):
        # owner/ is outside git, so a worktree has none of it: a worker reads it at its absolute path, through its add-dir.
        handed = self.project / "owner" / "pairs.csv"
        handed.parent.mkdir()
        handed.write_text("a,b\n1,2\n", encoding="utf-8")
        self.routed("intake", "--intent", "Does the toy rank held-out pairs?", "--data", str(handed))
        [(line, path)] = intake.data_lines(self.project)
        self.assertEqual(path, handed.resolve())
        self.assertIn("`%s`" % handed.resolve(), line)
        self.assertIn("kept out of git", line)

    def drop_an_entry(self, entry):
        """A project laid out before `entry` existed: its `.gitignore` without it, committed."""
        path = self.project / ".gitignore"
        path.write_text("".join(line + "\n" for line in path.read_text(encoding="utf-8").splitlines() if line != entry), encoding="utf-8")
        git(self.project, "commit", "-q", "-m", "an older layout", "--", ".gitignore")

    def test_document_add_commits_the_gitignore_entries_it_adds(self):
        self.drop_an_entry("research/documents/*/source/")
        handed = self.project / "owner" / "manuscript.md"
        handed.parent.mkdir()
        handed.write_text("# An earlier manuscript\n\nThe toy ranks pairs.\n", encoding="utf-8")
        self.routed("document", "add", str(handed), "--kind", "inherited")
        self.assertIn("research/documents/*/source/", (self.project / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertClean("document add")

    def test_absorb_code_commits_the_gitignore_entries_it_adds(self):
        self.drop_an_entry("research/refs/*/code/")
        upstream = self.temp / "upstream"
        upstream.mkdir()
        (upstream / "model.py").write_text("print('the model')\n", encoding="utf-8")
        git_repository(upstream)
        sha = git(upstream, "rev-parse", "HEAD").strip()
        code, out, err = verb("absorb", "--code", "vaswani2017", "%s@%s" % (upstream, sha), "--project", str(self.project))
        self.assertIn("code dossier", out, err)  # exit 1 says only that its recipe found no tests to verify it by
        self.assertIn("research/refs/*/code/", (self.project / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertClean("absorb --code")


class HarnessWritersCommitTest(ReadyCase):
    """Every verb and dashboard action that writes `harness.json` commits it; the dashboard calls the same functions.

    `tests.test_plotting` and `tests.test_environment` check the plotting library's and the environment's switches.
    """

    def test_the_switches_commit_harness_json(self):
        open_objective(self.project)
        self.assertClean("the objective")
        for label, write in (
                ("autonomy", lambda: project.set_autonomy(self.project, "autonomous", by="dashboard")),
                ("fallback", lambda: project.set_model_fallback(self.project, "auto", by="dashboard")),
                ("ladder", lambda: project.set_ladder_changes(self.project, "auto", by="dashboard")),
                ("pacing", lambda: project.set_pacing(self.project, stop_at=0.8, cheap_at=0.7, by="dashboard")),
                ("stopping rule", lambda: stopping.set_stop_when(self.project, "frontier", by="dashboard")),
                ("budget", lambda: stopping.set_budget(self.project, "wallclock_hours", 18, by="dashboard")),
                ("budget raised", lambda: stopping.set_budget(self.project, "wallclock_hours", 24, by="dashboard"))):
            write()
            self.assertClean(label)
        self.assertIn("wayline: harness.json", self.log()[0])

    def test_docs_init_on_the_projects_checkout_commits_its_settings_and_starting_files(self):
        self.owners("src/toy/__init__.py", '"""The toy."""\n')
        self.routed("docs", "init", "--root", str(self.project))
        self.assertTrue((self.project / "docs" / "conf.py").is_file())
        self.assertClean("docs init")

    def test_the_intake_commits_its_settings(self):
        self.routed("intake", "--intent", "Does the toy rank held-out pairs?", "--autonomy", "checkpoints", "--wallclock-hours", "6")
        self.assertClean("the intake")

    def test_an_owners_other_edits_are_left_to_the_owner(self):
        (self.project / "notes.txt").write_text("mine\n", encoding="utf-8")
        stopping.set_budget(self.project, "gpu_hours", 8)
        self.assertEqual(self.outside_research(), ["notes.txt"])

    def test_a_project_with_no_repository_is_written_and_nothing_committed(self):
        bare = self.temp / "bare"
        project.init_project(bare, git=False)
        report = stopping.set_budget(bare, "gpu_hours", 8)
        self.assertTrue(report["changed"])
        self.assertEqual(json.loads((bare / "harness.json").read_text(encoding="utf-8"))["budgets"]["gpu_hours"], 8)


class RefusedCommitTest(ReadyCase):
    """A commit git refuses keeps the write, and the verb's output and the action's report say so (ticket 127)."""

    def setUp(self):
        super().setUp()
        hook = self.project / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\necho 'the hook refuses every commit' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)

    def test_the_verb_says_what_it_left_uncommitted_and_the_command(self):
        code, out, err = verb("switch", "--budget", "gpu_hours=8", "--project", str(self.project))
        self.assertEqual(code, 0, err)
        self.assertEqual(project.read_harness(self.project)["budgets"]["gpu_hours"], 8)  # the write stands
        self.assertIn("harness.json left uncommitted", out)
        self.assertIn("the hook refuses every commit", out)
        self.assertIn("git -C %s add -- harness.json && git -C" % shlex.quote(str(self.project)), out)

    def test_the_dashboards_report_says_it(self):
        status, report = dashboard.run_action("model_fallback", self.project, json.dumps({"model_fallback": "auto"}).encode())
        self.assertEqual(project.read_harness(self.project)["model_fallback"], "auto")
        [line] = report["uncommitted"]
        self.assertIn("harness.json left uncommitted", line)
        self.assertIn("the hook refuses every commit", line)
        self.assertIn("add -- harness.json", line)


class RefusalTest(ReadyCase):
    def run_the_command(self, problem):
        line = problem[problem.index("git -C"):]
        subprocess.run(line, shell=True, check=True, capture_output=True, env=dict(os.environ, **IDENTITY))

    def problem(self):
        [problem] = [line for line in conductor.refuse_to_start(self.project) if "outside research/" in line]
        return problem

    def test_the_refusal_names_each_path_and_the_one_command_that_commits_it(self):
        names = ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt", "f with space.txt"]
        for name in names:
            (self.project / name).write_text("mine\n", encoding="utf-8")
        problem = self.problem()
        for name in names:
            self.assertIn(name, problem)
        command = "git -C %s add -- %s && git -C %s commit -m" % (
            shlex.quote(str(self.project)), " ".join(shlex.quote(name) for name in names), shlex.quote(str(self.project)))
        self.assertIn(command, problem)
        self.run_the_command(problem)
        self.assertEqual(self.outside_research(), [])

    def test_the_command_commits_a_staged_rename(self):
        self.owners("a.txt", "mine\n")
        git(self.project, "mv", "a.txt", "b.txt")
        problem = self.problem()
        self.assertIn("a.txt", problem)
        self.assertIn("b.txt", problem)
        self.run_the_command(problem)
        self.assertEqual(self.outside_research(), [])
        self.assertEqual(git(self.project, "ls-files", "--", "a.txt", "b.txt").split(), ["b.txt"])

    def test_the_command_commits_a_staged_removal_and_one_left_unstaged(self):
        self.owners("c.txt", "mine\n")
        self.owners("e.txt", "mine\n")
        git(self.project, "rm", "-q", "c.txt")
        os.remove(self.project / "e.txt")
        problem = self.problem()
        self.run_the_command(problem)
        self.assertEqual(self.outside_research(), [])
        self.assertEqual(git(self.project, "ls-files", "--", "c.txt", "e.txt"), "")
