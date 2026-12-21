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
from wayline import HARNESS_ROOT, conductor, git_command, project as projects
from wayline.tools import ToolOutput

GIT = shutil.which("git")

# Runs the real git, but for a commit: that one takes `.git/index.lock` and sleeps. TERM_CLEANS removes the lock on
# SIGTERM, as git does; without it the stand-in ignores SIGTERM.
STAND_IN = """#!/bin/sh
case " $* " in
  *" commit "*)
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

    def slow_git(self, term="cleans"):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        (base / "git").write_text(STAND_IN % GIT, encoding="utf-8")
        (base / "git").chmod(0o755)
        self.pids = base / "pids"
        self.pids.touch()
        for patcher in (mock.patch.dict(os.environ, PATH="%s%s%s" % (base, os.pathsep, os.environ["PATH"]),
                                        STAND_IN_TERM=term, STAND_IN_PIDS=str(self.pids)),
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


class OnePlaceTests(unittest.TestCase):
    """No git command is run outside the shared helper."""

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
