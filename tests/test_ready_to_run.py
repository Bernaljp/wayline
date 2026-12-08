"""Setup ends ready to run (ticket 127): what the harness writes outside `research/` it commits itself.

On the toy's live setup (ticket 122) the owner's yes reached `wayline run --detach`, which refused: the setup verbs
had left `harness.json` uncommitted, the owner's handed-over files sat in `owner/`, and the measure's check run had
left `__pycache__/` untracked. These tests run a setup made only of routed verbs over a temporary project and start
the run with no git command run by hand, and check each writer of `harness.json` and the figure role's outputs.
"""

import io
import json
import os
import shlex
import subprocess
from contextlib import redirect_stderr, redirect_stdout

from tests.test_conductor import ConductorCase, run_verb
from wayline import cli, conductor, project, stopping, tick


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

    def outside_research(self):
        return conductor.dirty_outside_research(self.project)

    def assertClean(self, after):
        self.assertEqual(self.outside_research(), [], "after %s, changes outside research/ are left uncommitted" % after)

    def routed(self, *argv):
        code, out, err = verb(*argv, "--project", str(self.project))
        self.assertEqual(code, 0, "wayline %s: %s%s" % (" ".join(argv), out, err))
        return out


class SetupEndsReadyTest(ReadyCase):
    def test_a_setup_of_routed_verbs_ends_with_a_run_that_starts(self):
        # The project's own code, with the module the measure's command runs, committed as the owner's.
        package = self.project / "src" / "toy"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "eval.py").write_text("print('auroc: 0.85')\n", encoding="utf-8")
        self.git("add", "--", "src")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "the owner's code")
        # What the owner hands over during setup goes under owner/, which init ignores.
        handed = self.project / "owner"
        handed.mkdir()
        (handed / "measure.json").write_text(json.dumps({
            "metric": "auroc", "direction": "up", "target": 0.82, "held_out_split": "held_out",
            "eval_command": "PYTHONPATH=src python3 -m toy.eval"}), encoding="utf-8")
        (handed / "sample-summary.json").write_text("{}\n", encoding="utf-8")

        self.routed("intake", "--intent", "Does the toy rank held-out pairs?", "--autonomy", "checkpoints",
                    "--radius", "moderate", "--model-fallback", "auto", "--ladder-changes", "ask")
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
        self.routed("switch", "--autonomy", "autonomous")

        code, out, err = run_verb(["--detach", "--project", str(self.project)])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.manager.commands("systemd-run")), 1)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all", "--", "src"), "")  # no bytecode left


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


class HarnessWritersCommitTest(ReadyCase):
    """Every verb and dashboard action that writes `harness.json` commits it; the dashboard calls the same functions."""

    def test_the_switches_commit_harness_json(self):
        from tests.projects import open_objective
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

    def test_docs_init_on_the_projects_checkout_commits_its_settings_and_skeleton(self):
        package = self.project / "src" / "toy"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text('"""The toy."""\n', encoding="utf-8")
        self.git("add", "--", "src")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "the owner's code")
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


class RefusalTest(ReadyCase):
    def test_the_refusal_names_each_path_and_the_one_command_that_commits_it(self):
        names = ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt", "f with space.txt"]
        for name in names:
            (self.project / name).write_text("mine\n", encoding="utf-8")
        [problem] = [line for line in conductor.refuse_to_start(self.project) if "outside research/" in line]
        for name in names:
            self.assertIn(name, problem)
        command = "git -C %s add -- %s && git -C %s commit -m" % (
            shlex.quote(str(self.project)), " ".join(shlex.quote(name) for name in names), shlex.quote(str(self.project)))
        self.assertIn(command, problem)
        line = problem[problem.index("git -C"):]
        identity = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        subprocess.run(line, shell=True, check=True, capture_output=True, env=dict(os.environ, **identity))
        self.assertEqual(self.outside_research(), [])
