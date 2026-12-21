"""The one place git is started (`wayline.git_command`): its timeout, its environment, and each caller's own error (ticket 145).

The slow git is a stand-in on `PATH` that behaves as git does on SIGTERM, holding `.git/index.lock` and
removing it when told to stop; one test asks the real git the same with a pre-commit hook that sleeps.
"""

import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.projects import ProjectTestCase
from wayline import (HARNESS_ROOT, account, code_dossier, conductor, docs, fixtures, git_command, methods, methods_inventory, numbers,
                     project as projects, provenance)
from wayline.tools import ToolOutput

GIT = shutil.which("git")

# Runs the real git, but for a commit, or the subcommand `STAND_IN_SLOW` names: that one takes `.git/index.lock` and sleeps.
# TERM_CLEANS removes the lock on SIGTERM, as git does; without it the stand-in ignores SIGTERM.
STAND_IN = """#!/bin/sh
case " $* " in
  *" $STAND_IN_SLOW "*)
    touch "$2/.git/index.lock"
    echo "$$" >> "$STAND_IN_PIDS"
    if [ "$STAND_IN_TERM" = ignored ]; then trap '' TERM; else trap 'rm -f "$2/.git/index.lock"; exit 143' TERM; fi
    sleep 60 & echo "$!" >> "$STAND_IN_PIDS"
    wait; wait
    ;;
esac
exec "%s" "$@"
"""


def alive(pid):
    """Whether a process this test started still runs; one that ended and waits to be reaped does not."""
    try:
        return Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class SlowGit:
    """Mixed into a project's test case: puts the stand-in first on `PATH`, under a timeout and a grace of a fraction of a second."""

    def slow_git(self, term="cleans", slow="commit"):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        (base / "git").write_text(STAND_IN % GIT, encoding="utf-8")
        (base / "git").chmod(0o755)
        self.pids = base / "pids"
        self.pids.touch()
        for patcher in (mock.patch.dict(os.environ, PATH="%s%s%s" % (base, os.pathsep, os.environ["PATH"]),
                                        STAND_IN_TERM=term, STAND_IN_SLOW=slow, STAND_IN_PIDS=str(self.pids)),
                        mock.patch.object(git_command, "TIMEOUT_S", 1), mock.patch.object(git_command, "GRACE_S", 1)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def started(self):
        """The pids the stand-in wrote: itself and its `sleep`."""
        return [int(line) for line in self.pids.read_text().split()]


class GitTestCase(SlowGit, ProjectTestCase):
    """A project `init` laid out, with its one commit on `main`."""

    def setUp(self):
        super().setUp()
        self.project = self.temp / "study"
        projects.init_project(self.project, harness_root=self.fake_harness())


class GitCommandTests(GitTestCase):

    def test_a_command_is_run_in_its_directory_under_the_identity_given(self):
        done = git_command.run(self.project, "config", "user.name", identity=("-c", "user.name=someone"))
        self.assertEqual((done.returncode, done.stdout), (0, "someone\n"))

    def test_an_exit_code_outside_the_accepted_ones_raises_the_callers_error_in_its_words(self):
        words = lambda done: projects.ProjectError("no such branch: %s" % git_command.said(done))
        with self.assertRaisesRegex(projects.ProjectError, "no such branch: fatal: Needed a single revision"):
            git_command.run(self.project, "rev-parse", "--verify", "nowhere", fail=words)
        self.assertEqual(git_command.run(self.project, "rev-parse", "--verify", "nowhere", ok=None, fail=words).returncode, 128)
        self.assertEqual(git_command.run(self.project, "rev-parse", "--verify", "nowhere").returncode, 128, "without `fail` nothing is raised")

    def test_no_command_can_ask_at_a_terminal(self):
        shown = git_command.run(self.project, "-c", "alias.ask=!echo prompt=$GIT_TERMINAL_PROMPT; cat; tty; exit 0", "ask")
        self.assertEqual(shown.stdout.splitlines(), ["prompt=0", "not a tty"])

    def test_an_injected_runner_gets_the_timeout_and_the_environment(self):
        calls = []

        def runner(argv, cwd=None, timeout=None, env=None):
            calls.append((argv, timeout, env))
            return ToolOutput(124, b"", b"git did not finish in 600 s")
        with self.assertRaises(projects.ProjectError):
            git_command.run("/p", "push", "url", ok=None, timeout=600, env={"A": "1"}, runner=runner, fail=lambda done: projects.ProjectError("late"))
        self.assertEqual(calls, [(["git", "-C", "/p", "push", "url"], 600, {"A": "1", "GIT_TERMINAL_PROMPT": "0"})])

    def test_a_missing_git_is_a_failed_command(self):
        with mock.patch.dict(os.environ, PATH="/nonexistent"):
            done = git_command.run(self.project, "status")
        self.assertFalse(git_command.finished(done))
        self.assertIn("No such file", git_command.said(done))

    def test_a_command_past_its_timeout_is_stopped_with_what_it_started_and_leaves_no_index_lock(self):
        self.slow_git()
        started = time.monotonic()
        done = git_command.run(self.project, "commit", "-m", "never")
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(done.returncode, git_command.TIMED_OUT)
        self.assertIn("did not finish in 1 s", done.stderr)
        self.assertFalse((self.project / ".git" / "index.lock").exists())
        self.assertEqual([pid for pid in self.started() if alive(pid)], [])

    def test_a_command_that_ignores_sigterm_is_killed_after_the_grace_period(self):
        self.slow_git(term="ignored")
        done = git_command.run(self.project, "commit", "-m", "never")
        self.assertEqual(done.returncode, git_command.TIMED_OUT)
        self.assertEqual([pid for pid in self.started() if alive(pid)], [])

    def test_the_real_git_leaves_no_index_lock_when_a_hook_hangs(self):
        hook = self.project / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nsleep 60\n", encoding="utf-8")
        hook.chmod(0o755)
        (self.project / "notes.md").write_text("a change\n", encoding="utf-8")
        git_command.run(self.project, "add", "notes.md")
        done = git_command.run(self.project, "commit", "-m", "never", identity=("-c", "user.name=t", "-c", "user.email=t@t"), timeout=1)
        self.assertEqual(done.returncode, git_command.TIMED_OUT)
        self.assertFalse((self.project / ".git" / "index.lock").exists())

    def test_a_process_a_hook_leaves_behind_keeps_no_one_waiting(self):
        started = time.monotonic()
        done = git_command.run(self.project, "-c", "alias.leaves=!sleep 5 & echo done", "leaves")
        self.assertEqual((done.returncode, done.stdout), (0, "done\n"))
        self.assertLess(time.monotonic() - started, 4)


class LedgerCommitTests(GitTestCase):
    """A git command that hangs while the ledger lock is held: the caller's own error, and the lock let go."""

    def lock_is_free(self):
        """Whether another process can take the ledger lock now."""
        done = subprocess.run([sys.executable, "-c", "import fcntl, sys; fcntl.flock(open(sys.argv[1], 'a'), fcntl.LOCK_EX | fcntl.LOCK_NB)",
                               str(self.project / "research" / ".lock")], capture_output=True)
        return done.returncode == 0

    def test_a_ledger_commit_that_hangs_raises_the_conductors_error_and_lets_the_lock_go(self):
        self.slow_git()
        (self.project / "research" / "note.md").write_text("a wave wrote this\n", encoding="utf-8")
        run = conductor.Conductor(self.project)
        with self.assertRaisesRegex(conductor.ConductorError, r"git commit failed in .* \(exit 124\): .*did not finish in 1 s"):
            run._commit_ledger()
        self.assertFalse((self.project / ".git" / "index.lock").exists())
        self.assertTrue(self.lock_is_free())

    def test_a_commit_of_a_harness_file_that_hangs_is_left_uncommitted_and_said(self):
        self.slow_git()
        (self.project / "notes.md").write_text("a change\n", encoding="utf-8")
        with projects.uncommitted() as lines:
            self.assertIsNone(projects.commit_paths(self.project, ["notes.md"], "a note"))
        self.assertIn("did not finish in 1 s", lines[0])
        self.assertTrue(self.lock_is_free())


class NoAnswerTests(GitTestCase):
    """A git that never finished gave no answer: its caller raises, and never takes the exit code for one git gives."""

    IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@t")
    SILENT = "did not finish in 1 s"

    def commit(self, files, message="a change"):
        for name, text in files.items():
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text(text, encoding="utf-8")
        git_command.run(self.project, "add", "-f", "--", *files)
        git_command.run(self.project, "commit", "-q", "-m", message, identity=self.IDENTITY)

    def head(self):
        return git_command.run(self.project, "rev-parse", "HEAD").stdout.strip()

    def test_a_file_whose_ignore_rule_could_not_be_read_is_not_taken_for_one_main_will_hold(self):
        (self.project / "results").mkdir(exist_ok=True)
        (self.project / "results" / "sweep.json").write_text("{}", encoding="utf-8")
        finding = {"id": "f1", "text": "The sweep ran {res:t1-a1/results/sweep.json#auroc}.", "provenance": []}
        lint = lambda: provenance.lint_result(self.project, {"findings": [finding]}, {}, code_root=self.project, run_id="t1-a1")
        self.assertFalse(lint().passed, "results/ is git-ignored, so the manifest will never hold it")
        self.slow_git(slow="check-ignore")
        with self.assertRaisesRegex(provenance.ProvenanceError, self.SILENT):
            lint()

    def test_a_main_that_could_not_be_looked_up_is_not_taken_for_a_project_without_one(self):
        self.slow_git(slow="rev-parse")
        with self.assertRaisesRegex(provenance.ProvenanceError, self.SILENT):
            provenance.main_reader(self.project)
        with self.assertRaisesRegex(methods.MethodsError, self.SILENT):
            methods_inventory._calls(self.project, ["auc"])

    def test_a_search_of_the_code_that_never_finished_finds_no_method_missing(self):
        self.slow_git(slow="grep")
        with self.assertRaisesRegex(methods.MethodsError, self.SILENT):
            methods_inventory._calls(self.project, ["auc"])

    def pinned(self):
        """`note.md` registered by run t1-a1 and changed since: only git holds that run's bytes."""
        self.commit({"note.md": "first\n"})
        provenance.register_artifact(self.project, "note.md", None, "t1-a1", 1)
        self.commit({"note.md": "second\n"})

    def test_bytes_git_could_not_show_are_not_bytes_it_does_not_hold(self):
        self.pinned()
        self.assertEqual(provenance.run_bytes(self.project, "t1-a1", "note.md"), b"first\n")
        self.slow_git(slow="cat-file")
        with self.assertRaisesRegex(provenance.ProvenanceError, self.SILENT):
            provenance.run_bytes(self.project, "t1-a1", "note.md")

    def test_a_sentence_whose_pinned_bytes_could_not_be_read_is_listed_and_not_failed(self):
        self.pinned()
        sentence = numbers.Sentence(1, "It is 0.7 {res:t1-a1/note.md#x}.", ["0.7"], ["0.7"], ["note.md#x"])
        self.slow_git(slow="cat-file")
        judged = numbers.judge(self.project, numbers.NumbersCheck([sentence]), ticket=1, author_model="sonnet")
        [(_, passed, why)] = judged.judged
        self.assertIsNone(passed)
        self.assertIn(self.SILENT, why)

    def test_an_earlier_runs_entry_is_kept_when_its_history_could_not_be_read(self):
        self.pinned()
        manifest = provenance.read_manifest(self.project)
        for entry in manifest["entries"]:
            entry.pop("commit", None)  # as entries were registered before they recorded their commit
        provenance.Ledger(self.project).write_json("manifest.json", manifest)
        self.slow_git(slow="log")
        provenance.register_artifact(self.project, "note.md", None, "t2-a1", 2)
        self.assertEqual([entry["run_id"] for entry in provenance.read_manifest(self.project)["entries"]], ["t1-a1", "t2-a1"])

    def test_an_artifact_is_registered_without_its_commit_when_head_could_not_be_read(self):
        self.commit({"note.md": "first\n"})
        self.slow_git(slow="rev-parse")
        entry = provenance.register_artifact(self.project, "note.md", None, "t1-a1", 1)
        self.assertNotIn("commit", entry)
        self.assertEqual(provenance.read_manifest(self.project)["entries"], [entry])

    def edited_account(self):
        account.render_account(self.project)
        path = self.project / "research" / "ACCOUNT.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nthe owner's line\n", encoding="utf-8")
        return path

    def test_an_edit_is_never_committed_under_another_identity_because_the_owners_could_not_be_read(self):
        path, before = self.edited_account(), self.head()
        self.slow_git(slow="config")
        with self.assertRaisesRegex(account.AccountError, self.SILENT):
            account.render_account(self.project)
        self.assertIn("the owner's line", path.read_text(encoding="utf-8"))
        self.assertEqual(self.head(), before)

    def test_an_edit_whose_commit_never_finished_is_not_rendered_over(self):
        path = self.edited_account()
        self.slow_git()
        with self.assertRaisesRegex(account.AccountError, self.SILENT):
            account.render_account(self.project)
        self.assertIn("the owner's line", path.read_text(encoding="utf-8"))

    def test_a_commits_metadata_that_could_not_be_read_is_not_recorded_as_missing(self):
        self.slow_git(slow="submodule")
        with self.assertRaisesRegex(code_dossier.CodeDossierError, self.SILENT):
            code_dossier.git_metadata(self.project, "url")
        self.slow_git(slow="log")
        with self.assertRaisesRegex(code_dossier.CodeDossierError, self.SILENT):
            code_dossier.git_metadata(self.project, "url")

    def test_a_partial_clone_that_never_finished_falls_back_to_the_one_commit(self):
        self.commit({"note.md": "first\n"})
        self.slow_git(slow="clone")
        with mock.patch.object(git_command, "LONG_TIMEOUT_S", 1):
            dest = code_dossier.clone_at_sha(str(self.project), self.head(), self.temp / "clone")
        self.assertEqual((dest / "note.md").read_text(encoding="utf-8"), "first\n")

    def test_the_docs_verb_never_takes_the_active_project_because_the_worktrees_could_not_be_read(self):
        self.slow_git(slow="rev-parse")
        with mock.patch.dict(os.environ), self.assertRaisesRegex(docs.DocsError, self.SILENT):
            os.environ.pop("WAYLINE_PROJECT", None)
            docs._project_of(None)

    def test_a_fixtures_repository_that_could_not_be_made_fails_the_fixture(self):
        self.slow_git(slow="init")
        with self.assertRaisesRegex(fixtures.FixtureError, self.SILENT):
            fixtures._git_init(self.temp)


class OnePlaceTests(unittest.TestCase):
    """No git command is run outside the shared helper, and none's silence is read as an answer."""

    def unanswered(self, tree):
        """The calls of the helper whose result is read though they pass no `fail`: exit 124 would be read as git's answer."""
        unread = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "git_command.run" and id(node) not in unread:
                given = {keyword.arg: keyword.value for keyword in node.keywords}.get("fail")
                if given is None or (isinstance(given, ast.Constant) and given.value is None):
                    yield node.lineno

    def test_every_caller_that_reads_what_git_said_names_the_error_of_a_git_that_said_nothing(self):
        found = {}
        for path in sorted((HARNESS_ROOT / "wayline").rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("from wayline.git_command import", source, "%s would hide its calls from this test" % path.name)
            lines = list(self.unanswered(ast.parse(source)))
            if lines:
                found[path.name] = lines
        self.assertEqual(found, {})

    def test_the_check_sees_a_call_that_names_none(self):
        self.assertEqual(list(self.unanswered(ast.parse(
            "git_command.run(p, 'prune')\ndone = git_command.run(p, 'log')\ngit_command.run(p, 'log', fail=None).stdout\n"
            "git_command.run(p, 'log', fail=words).stdout"))), [2, 3])

    def git_commands(self, path):
        """Where a module writes a command line that starts with git: a list or a tuple, or a shell line handed to a process."""
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
                first = node.elts[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str) and Path(first.value).name == "git":
                    yield node.lineno
            if isinstance(node, ast.Call):
                for argument in node.args[:1]:
                    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                    if name in ("run", "Popen", "system", "which", "check_output", "check_call", "call", "popen", "run_tool") \
                            and isinstance(argument, ast.Constant) and str(argument.value).split()[:1] == ["git"]:
                        yield node.lineno

    def test_no_module_of_the_package_runs_git_but_the_helper(self):
        found = {}
        for path in sorted((HARNESS_ROOT / "wayline").rglob("*.py")):
            lines = list(self.git_commands(path))
            if lines:
                found[path.relative_to(HARNESS_ROOT).as_posix()] = lines
        self.assertEqual(sorted(found), ["wayline/git_command.py"], found)
        self.assertEqual(len(found["wayline/git_command.py"]), 1)


if __name__ == "__main__":
    unittest.main()
