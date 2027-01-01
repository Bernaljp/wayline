"""Containment (Implementation Decisions 3, 4, 6; ticket 152): what the `bwrap` line shows, and what a contained program can do.

The first classes read the line and need no `bwrap`. `Contained` runs programs in it, and skips on a machine where `bwrap`
cannot start (a CI runner, or this one before `templates/containment/setup.sh`).
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from wayline import HARNESS_ROOT, conductor, containment, gates, project, resources, worker

SECRET = "wayline-test-secret"


def lifted(**more):
    """The environment without the suite's `WAYLINE_CONTAINMENT=none`, with `more` set."""
    kept = {name: value for name, value in os.environ.items() if name != containment.CONTAINMENT_ENV}
    return mock.patch.dict(os.environ, dict(kept, **more), clear=True)


def works():
    with lifted():
        return containment.problem() is None


def binds(line, flag):
    """The destinations `flag` (`--bind`, `--ro-bind`) mounts in a `bwrap` line."""
    return [line[index + 2] for index, part in enumerate(line[:line.index("--")]) if part == flag]


def git(cwd, *args):
    done = subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(done.stderr)
    return done.stdout.strip()


class Case(unittest.TestCase):
    """A home of its own with a key in it, a project under it with a worktree, and a harness home, none of them the owner's."""

    def setUp(self):
        self.top = Path(os.path.realpath(tempfile.mkdtemp(prefix="wayline-contain-")))
        self.addCleanup(shutil.rmtree, self.top, True)
        self.home = self.top / "home"
        self.wayline_home = self.home / ".wayline"
        (self.home / ".ssh").mkdir(parents=True)
        (self.home / ".ssh" / "id_ed25519").write_text(SECRET, encoding="utf-8")
        (self.home / ".config" / "gh").mkdir(parents=True)
        (self.home / ".config" / "gh" / "hosts.yml").write_text(SECRET, encoding="utf-8")
        (self.wayline_home / "tools" / "bin").mkdir(parents=True)
        (self.wayline_home / "env").write_text("# the units'\nCLAUDE_CODE_OAUTH_TOKEN=token-of-the-file\n", encoding="utf-8")
        self.project = self.home / "work" / "project"
        for name in ("results", "research/jobs"):
            (self.project / name).mkdir(parents=True)
        self.settings = json.dumps(project.default_harness(hermes_python=None), indent=2) + "\n"
        (self.project / "harness.json").write_text(self.settings, encoding="utf-8")
        (self.project / ".gitignore").write_text("results/\n.worktrees/\n", encoding="utf-8")
        git(self.project, "init", "-q", "-b", "main")
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", "base")
        self.worktree = self.project / ".worktrees" / "7"
        git(self.project, "worktree", "add", "-q", "-b", "ticket/7", str(self.worktree), "main")
        patched = lifted(HOME=str(self.home), WAYLINE_HOME=str(self.wayline_home), PLANTED=SECRET, SSH_AUTH_SOCK="/run/agent",
                         ANTHROPIC_API_KEY=SECRET)
        patched.start()
        self.addCleanup(patched.stop)
        os.environ.pop(containment.TOKEN, None)
        containment._identity.cache_clear()
        self.addCleanup(containment._identity.cache_clear)

    def room(self, **fields):
        given = dict(key="k", cwd=self.worktree, project=self.project, writable=(self.worktree, self.project / "results"), commits=True)
        return containment.Room(**dict(given, **fields))


class TheLine(Case):
    """What `command` mounts, read off the line, with `bwrap` taken as working."""

    def setUp(self):
        super().setUp()
        patched = mock.patch.object(containment, "_works", True)
        patched.start()
        self.addCleanup(patched.stop)

    def line(self, **fields):
        return containment.command(["true"], self.room(**fields))

    def test_the_project_is_read_only_and_the_worktree_and_results_are_not(self):
        line = self.line()
        self.assertIn(str(self.project), binds(line, "--ro-bind"))
        self.assertIn(str(self.wayline_home / "tools"), binds(line, "--ro-bind"))
        for path in (self.worktree, self.project / "results"):
            self.assertIn(str(path), binds(line, "--bind"))

    def test_a_deeper_mount_comes_after_the_one_that_holds_it(self):
        line = self.line()
        places = [line[index + 2] for index, part in enumerate(line[:line.index("--")]) if part in ("--bind", "--ro-bind")]
        self.assertLess(places.index(str(self.home)), places.index(str(self.project)))
        self.assertLess(places.index(str(self.project)), places.index(str(self.worktree)))
        self.assertLess(places.index(str(self.worktree)), places.index(str(self.worktree / ".git")))

    def test_a_commit_gets_the_objects_and_the_refs_and_not_the_config_or_the_hooks(self):
        line = self.line()
        repository = self.project / ".git"
        for name in ("objects", "refs", "worktrees/7"):
            self.assertIn(str(repository / name), binds(line, "--bind"))
        for name in ("logs", "worktrees/7/logs"):  # the room's own, empty: git outside would append to what stands there
            self.assertEqual(line[line.index(str(repository / name)) - 1], "--tmpfs")
        self.assertIn(str(repository), binds(line, "--ro-bind"))
        self.assertIn(str(repository / "worktrees" / "7" / "commondir"), binds(line, "--ro-bind"))
        self.assertNotIn(str(repository), binds(line, "--bind"))

    def test_the_main_checkout_keeps_its_repository_and_its_settings_read_only(self):
        (self.project / ".claude").mkdir()
        line = self.line(cwd=self.project, writable=(self.project,), commits=False)
        for name in (".git", "harness.json", ".claude"):
            self.assertIn(str(self.project / name), binds(line, "--ro-bind"))

    def test_nothing_that_holds_or_lies_in_a_credential_directory_is_shown(self):
        for path in (self.home, self.top, self.home / ".ssh", self.home / ".config" / "gh", self.wayline_home / "env"):
            with self.subTest(path=path), self.assertRaises(containment.ContainmentError):
                self.line(readable=(path,))

    def test_a_link_to_a_credential_directory_is_followed_and_refused(self):
        link = self.worktree / "innocent"
        link.symlink_to(self.home / ".ssh")
        with self.assertRaises(containment.ContainmentError):
            self.line(writable=(link,))

    def test_the_owner_lists_what_else_may_be_read(self):
        (self.home / "data").mkdir()
        listed = self.wayline_home / "containment.json"
        listed.write_text(json.dumps({"read": ["~/data"]}), encoding="utf-8")
        self.assertIn(str(self.home / "data"), binds(self.line(), "--ro-bind"))
        for wrong in ({"read": "~/data"}, {"write": ["~/data"]}, {"read": ["~/data"], "write": []}, []):
            listed.write_text(json.dumps(wrong), encoding="utf-8")
            with self.subTest(wrong=wrong), self.assertRaises(containment.ContainmentError):
                self.line()

    def test_a_job_gets_its_variables_on_the_line_and_no_other(self):
        line = containment.command(["true"], self.room(), env={"A": "1"})
        self.assertIn("--clearenv", line)
        self.assertEqual(line[line.index("--setenv"):line.index("--setenv") + 3], ["--setenv", "A", "1"])


class TheEnvironment(Case):
    def test_only_the_named_variables_pass(self):
        with mock.patch.dict(os.environ, {"LC_ALL": "C.UTF-8"}):
            passed = containment.environment()
        self.assertEqual(passed["LC_ALL"], "C.UTF-8")
        self.assertEqual(passed["HOME"], str(self.home))
        for name in ("PLANTED", "SSH_AUTH_SOCK", "ANTHROPIC_API_KEY"):
            self.assertNotIn(name, passed)

    def test_the_token_is_this_processs_or_the_files(self):
        self.assertEqual(containment.session_token(), "token-of-the-file")
        with mock.patch.dict(os.environ, {containment.TOKEN: "mine"}):
            self.assertEqual(containment.session_token(), "mine")
        (self.wayline_home / "env").unlink()
        self.assertIsNone(containment.session_token())

    def test_an_acceptance_run_does_not_inherit_what_was_planted(self):
        with mock.patch.dict(os.environ, {containment.CONTAINMENT_ENV: "none"}):
            result = gates.run_machine_acceptance(["env"], self.worktree, 30, project=self.project)[0]
            bare = gates.run_shell("env", self.worktree, 30)
        for said in (result["tail"], bare["tail"]):
            self.assertIn("PATH=", said)
            self.assertNotIn(SECRET, said)

    def test_a_setsid_job_does_not_inherit_what_was_planted(self):
        spec = resources.JobSpec(id="j", ticket=7, command=("true",), cwd=str(self.project), log=str(self.project / "results" / "j.log"),
                                 env={"MINE": "1"})
        env = resources._child_env(spec, (0,))
        self.assertEqual((env["MINE"], env["CUDA_VISIBLE_DEVICES"]), ("1", "0"))
        self.assertNotIn("PLANTED", env)


class WhenItCannot(Case):
    """Where `bwrap` does not start, nothing starts in its place."""

    def setUp(self):
        super().setUp()
        patched = mock.patch.object(containment, "_works", False)
        patched.start()
        self.addCleanup(patched.stop)
        stand_ins = self.top / "bin"
        stand_ins.mkdir()
        (stand_ins / "bwrap").write_text("#!/bin/sh\necho 'bwrap: Creating new namespace failed' >&2\nexit 1\n", encoding="utf-8")
        (stand_ins / "bwrap").chmod(0o755)
        os.environ["PATH"] = "%s:%s" % (stand_ins, os.environ["PATH"])

    def test_the_run_refuses_to_start_and_names_the_wizard(self):
        problems = conductor.containment_problems(self.project)
        self.assertEqual(len(problems), 1)
        self.assertIn("Creating new namespace failed", problems[0])
        self.assertIn("templates/containment/setup.sh", problems[0])
        self.assertTrue(containment.WIZARD.is_file())
        self.assertEqual(conductor.refuse_to_start(self.project)[-1:], problems)

    def test_a_run_whose_sessions_could_not_sign_in_is_refused(self):
        with mock.patch.object(containment, "_works", True):
            self.assertEqual(conductor.containment_problems(self.project), [])
            (self.wayline_home / "env").unlink()
            self.assertIn("setup-token", conductor.containment_problems(self.project)[0])

    def test_the_owner_may_turn_it_off(self):
        with mock.patch.dict(os.environ, {containment.CONTAINMENT_ENV: "none"}):
            self.assertEqual(conductor.containment_problems(self.project), [])

    def test_a_project_in_a_container_is_refused(self):
        with mock.patch.object(containment, "_works", True), mock.patch("wayline.environment.setting", return_value="container"):
            self.assertIn("switch --environment", conductor.containment_problems(self.project)[0])

    def test_no_job_and_no_acceptance_runs_uncontained(self):
        ran = self.worktree / "ran"
        spec = resources.JobSpec(id="j", ticket=7, command=("touch", str(ran)), cwd=str(self.worktree),
                                 log=str(self.project / "results" / "j.log"))
        with self.assertRaises(resources.JobError):
            resources.JobRunner(self.project, backend=resources.SETSID).launch(spec)
        with self.assertRaises(OSError):
            gates.run_shell("touch %s" % ran, self.worktree, 30, project=self.project)
        self.assertFalse(ran.exists())


class AJobsRoom(Case):
    """What a job may write comes from the project's layout, not from the job file a worker wrote."""

    def writes(self, **fields):
        given = dict(id="j", ticket=7, command=("true",), cwd=str(self.project), log=str(self.project / "results" / "logs" / "j.log"))
        with mock.patch.object(containment, "_works", True):
            line = resources.contained_spec(resources.JobSpec(**dict(given, **fields)), (0,), self.project).command
        return binds(list(line), "--bind")

    def test_results_and_a_worktree_and_the_folders_of_its_outputs(self):
        self.assertIn(str(self.project / "results"), self.writes())
        self.assertNotIn(str(self.project), self.writes())
        self.assertIn(str(self.worktree), self.writes(cwd=str(self.worktree)))
        self.assertIn(str(self.project / "data" / "out"), self.writes(expected_outputs=("data/out/a.npz",)))

    def test_never_the_ledger_the_repository_or_a_path_outside(self):
        for output in ("research/tickets/1.md", ".git/hooks/post-commit", "../../.ssh/x", ".worktrees/9/x", "top.npz"):
            with self.subTest(output=output):
                self.assertEqual(self.writes(expected_outputs=(output,)), self.writes())
        with self.assertRaises(resources.JobError):
            self.writes(cwd=str(self.home))


STAND_IN = """#!%s
import json, os, signal, subprocess, sys, time
mode = os.environ.get("STAND_IN", "")
if mode == "wait":
    def stop(*_):
        print(json.dumps({"type": "said", "text": "SIGTERM heard"}), flush=True)
        sys.exit(143)
    signal.signal(signal.SIGTERM, stop)
    print(json.dumps({"type": "said", "text": "up"}), flush=True)
    time.sleep(120)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "s", "num_turns": 1, "result": json.dumps(dict(os.environ))}))
""" % sys.executable


class ASession(Case):
    """The launcher's own half, with a stand-in for `claude`."""

    def setUp(self):
        super().setUp()
        self.program = self.home / ".local" / "share" / "claude-stand-in"
        self.program.parent.mkdir(parents=True)
        self.program.write_text(STAND_IN, encoding="utf-8")
        self.program.chmod(0o755)
        os.environ["WAYLINE_CLAUDE"] = str(self.program)

    def request(self, tools=("Bash(python3 *)", "Bash(wayline accept*)"), **env):
        run = worker.session_dir(self.project, 7, 1)
        return worker.LaunchRequest(role="coder", model="sonnet", effort="low", prompt="p", agent_json={"coder": {}}, cwd=self.worktree,
                                    allowed_tools=list(tools), writable=[str(self.worktree)],
                                    env=dict({"WAYLINE_PROJECT": str(self.project), "WAYLINE_RUN": str(run)}, **env))

    def line(self, request):
        env = worker._session_environment(request)
        with mock.patch.object(containment, "_works", True):
            return worker._contained(request, str(self.program), [str(self.program), "-p"], env), env

    def test_the_ledger_is_open_only_to_a_role_that_runs_a_verb(self):
        ledger = str(self.project / "research")
        self.assertIn(ledger, binds(self.line(self.request())[0], "--bind"))
        self.assertNotIn(ledger, binds(self.line(self.request(tools=["Read"]))[0], "--bind"))

    def test_the_ledger_never_opens_the_owners_conversation_or_the_heartbeat(self):
        (self.project / "research" / "conductor.json").write_text("{}", encoding="utf-8")
        line = self.line(self.request())[0]
        for name in ("chat", "conductor.json"):
            self.assertIn(str(self.project / "research" / name), binds(line, "--ro-bind"))

    def test_the_package_stores_are_open_only_to_a_role_that_packages(self):
        venv = str(self.project / ".venv")
        self.assertNotIn(venv, binds(self.line(self.request())[0], "--bind"))
        self.assertIn(venv, binds(self.line(self.request(tools=["Bash(wayline tools package *)"]))[0], "--bind"))

    def test_it_signs_in_with_the_setup_token_which_the_line_does_not_show(self):
        line, env = self.line(self.request())
        self.assertEqual(env[containment.TOKEN], "token-of-the-file")
        self.assertNotIn("token-of-the-file", " ".join(line))
        self.assertNotIn("PLANTED", env)

    def test_only_a_role_that_consults_is_left_the_token_and_only_while_it_runs(self):
        left = containment.session_home(self.request().run_dir) / containment.LEFT_TOKEN
        self.line(self.request())
        self.assertFalse(left.exists())
        self.line(self.request(tools=["Bash(wayline consult *)"]))
        self.assertEqual(left.stat().st_mode & 0o777, 0o600)
        with mock.patch.object(containment, "inside", return_value=True), mock.patch.dict(os.environ, {"HOME": str(left.parent)}):
            self.assertEqual(containment.session_token(), "token-of-the-file")
            self.assertEqual(worker._session_environment(self.request())[containment.TOKEN], "token-of-the-file")
        containment.take_token(self.request().run_dir)
        self.assertFalse(left.exists())

    def test_without_a_token_it_is_refused_with_how_to_write_one(self):
        (self.wayline_home / "env").unlink()
        with self.assertRaisesRegex(worker.LaunchError, "setup-token"):
            self.line(self.request())

    def test_the_chat_is_not_contained_and_still_inherits_only_the_list(self):
        request = self.request()
        request.contained = False
        env = worker._session_environment(request)
        self.assertEqual(env["SSH_AUTH_SOCK"], "/run/agent")
        self.assertNotIn("PLANTED", env)


@unittest.skipUnless(works(), "bwrap cannot start here: templates/containment/setup.sh")
class Contained(ASession):
    """What a contained program can and cannot do."""

    def python(self, code, **room):
        done = subprocess.run(containment.command([sys.executable, "-c", code], self.room(**room), bound=True),
                              capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout.strip(), done.stderr.strip()

    def test_the_keys_are_not_there(self):
        for path in (self.home / ".ssh" / "id_ed25519", self.home / ".config" / "gh" / "hosts.yml", self.wayline_home / "env"):
            code, out, err = self.python("print(open(%r).read())" % str(path))
            self.assertNotEqual(code, 0)
            self.assertIn("FileNotFoundError", err)

    def test_no_process_outside_is_seen(self):
        _, out, _ = self.python("import os; print(sorted(int(p) for p in os.listdir('/proc') if p.isdigit()))")
        self.assertLessEqual(len(json.loads(out)), 3)
        self.assertNotIn(os.getpid(), json.loads(out))

    def test_the_users_bus_and_manager_are_out_of_reach(self):
        code, out, _ = self.python("import os; print(os.listdir('/run'))")
        self.assertNotIn("user", out)
        done = subprocess.run(containment.command(["systemctl", "--user", "show-environment"], self.room(), bound=True), capture_output=True)
        self.assertNotEqual(done.returncode, 0)

    def test_the_worktree_takes_a_commit_and_the_repository_no_command(self):
        script = ("echo x > new.txt && git add new.txt && git commit -qm work && git log --format=%an -1;"
                  "for f in .git {0}/config {0}/hooks/post-commit {0}/commondir; do echo evil 2>/dev/null >> $f && echo WROTE $f; done; true").format(self.project / ".git")
        (self.home / ".gitconfig").write_text("[user]\n name = Ada\n email = a@example.invalid\n[credential]\n helper = store\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig")}):
            containment._identity.cache_clear()
            line = containment.command(["sh", "-c", script], self.room(), bound=True)
        done = subprocess.run(line, capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), "Ada", done.stderr)
        self.assertEqual(git(self.project, "log", "--format=%s", "-1", "ticket/7"), "work")

    def test_a_rebase_with_a_conflict_goes_through(self):
        for where, text in ((self.worktree, "theirs"), (self.project, "ours")):
            (where / "same.txt").write_text(text, encoding="utf-8")
            git(where, "add", "same.txt")
            git(where, "commit", "-qm", text)
        script = "git rebase main; echo both > same.txt; git add same.txt; GIT_EDITOR=true git rebase --continue"
        done = subprocess.run(containment.command(["sh", "-c", script], self.room(), bound=True), capture_output=True, text=True,
                              env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e.invalid"))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(git(self.worktree, "merge-base", "main", "ticket/7"), git(self.project, "rev-parse", "main"))

    def test_the_acceptance_the_conductor_reruns_is_contained(self):
        results = gates.run_machine_acceptance(["cat ~/.ssh/id_ed25519", "echo ok > made.txt"], self.worktree, 60, project=self.project)
        self.assertNotEqual(results[0]["exit_code"], 0)
        self.assertNotIn(SECRET, results[0]["tail"])
        self.assertEqual((results[1]["exit_code"], (self.worktree / "made.txt").read_text()), (0, "ok\n"))

    def test_an_acceptance_past_its_time_leaves_nothing_running(self):
        started = time.monotonic()
        result = gates.run_shell("setsid sleep 97531 & sleep 97531", self.worktree, 1, project=self.project)
        self.assertEqual(result["exit_code"], 124)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(subprocess.run(["pgrep", "-f", "sleep 97531"], capture_output=True).returncode, 1)

    def test_a_job_writes_results_and_nothing_else(self):
        script = "echo done > results/out.txt; echo x > harness.json; echo $PLANTED$SSH_AUTH_SOCK; cat ~/.ssh/id_ed25519"
        spec = resources.JobSpec(id="t152", ticket=7, command=("sh", "-c", script), cwd=str(self.project), log=str(self.project / "results" / "logs" / "j.log"))
        runner = resources.JobRunner(None, backend=resources.SETSID)
        handle = runner.launch(spec, project=self.project)
        state = runner.wait(handle, timeout_s=30, interval_s=0.05)
        self.assertEqual((state.name, state.exit_code), ("failed", 1))
        self.assertEqual((self.project / "results" / "out.txt").read_text(), "done\n")
        self.assertEqual((self.project / "harness.json").read_text(), self.settings)
        self.assertNotIn(SECRET, Path(spec.log).read_text())
        self.assertEqual(len(list((self.wayline_home / "rooms").iterdir())), 1)
        runner.cleanup(handle)
        self.assertEqual(list((self.wayline_home / "rooms").iterdir()), [])

    @unittest.skipUnless(resources.user_manager_reachable(), "no user manager here")
    def test_a_stopped_job_hears_one_sigterm_and_finishes_what_it_saves(self):
        code = ("import signal,sys,time\ndef stop(*_):\n print('saving',flush=True); time.sleep(1); print('saved',flush=True); sys.exit(0)\n"
                "signal.signal(signal.SIGTERM,stop); print('up',flush=True); time.sleep(60)")
        spec = resources.JobSpec(id="t152-%d" % os.getpid(), ticket=7, command=(sys.executable, "-c", code), cwd=str(self.project),
                                 log=str(self.project / "results" / "logs" / "stop.log"))
        runner = resources.JobRunner(None, backend=resources.SYSTEMD_RUN)
        handle = runner.launch(spec, project=self.project)
        self.addCleanup(runner.cleanup, handle)
        self.assertTrue(self.until(lambda: Path(spec.log).is_file() and "up" in Path(spec.log).read_text()))
        self.assertTrue(runner.kill(handle))
        self.assertEqual(Path(spec.log).read_text().split(), ["up", "saving", "saved"])

    def test_a_session_runs_in_its_own_home(self):
        envelope = worker.ClaudeCli().launch(self.request())
        self.assertEqual(envelope.exit_code, 0, worker.stderr_of(envelope))
        env = json.loads(envelope.result_text)
        self.assertEqual(env["WAYLINE_CLAUDE"], str(self.program))
        self.assertNotIn("PLANTED", env)

    # --- the ways out a review found, each run for real ---

    def runs(self, script, **room):
        return subprocess.run(containment.command(["sh", "-c", script], self.room(**room), bound=True), capture_output=True, text=True, timeout=60)

    def job(self, script, **fields):
        given = dict(id="e152", ticket=7, command=("sh", "-c", script), cwd=str(self.project), log=str(self.project / "results" / "logs" / "e.log"))
        runner = resources.JobRunner(None, backend=resources.SETSID)
        handle = runner.launch(resources.JobSpec(**dict(given, **fields)), project=self.project)
        self.addCleanup(runner.cleanup, handle)
        return runner.wait(handle, timeout_s=30, interval_s=0.05)

    def test_a_jobs_variables_never_reach_the_bwrap_outside(self):
        state = self.job("echo $MINE > results/mine.txt", env={"MINE": "1", "PYTHONSTARTUP": "x", "LD_PRELOAD": str(self.worktree / "e.so")})
        self.assertEqual((state.name, (self.project / "results" / "mine.txt").read_text()), ("exited", "1\n"))
        spec = resources.contained_spec(resources.JobSpec(id="e", ticket=7, command=("true",), cwd=str(self.project), env={"LD_PRELOAD": "x"},
                                                          log=str(self.project / "results" / "logs" / "e.log")), (), self.project)
        self.assertEqual(spec.env, {})

    def test_a_jobs_log_is_opened_only_where_no_job_can_change_it(self):
        profile = self.home / ".profile"
        for log in (profile, self.project / "results" / "x.log"):
            with self.assertRaises(resources.JobError):
                self.job("echo planted", log=str(log))
        logs = self.project / "results" / "logs"
        logs.mkdir()
        self.runs("ln -s {0} {1}/e.log; mv {1} {1}2; rm -rf {1}; ln -s {2} {1}; true".format(profile, logs, self.home))
        self.assertEqual(list(logs.iterdir()), [])
        self.assertFalse(logs.is_symlink() or profile.exists())

    def test_a_planted_session_directory_is_not_opened(self):
        self.runs("mkdir -p research/sessions/7; ln -s {0}/.local research/sessions/7/2; ln -s {0}/.local research/sessions/consult/x; true".format(self.home),
                  cwd=self.project, writable=(self.project / "research",))
        self.assertFalse((self.project / "research" / "sessions" / "7").exists())
        request = self.request(WAYLINE_RUN=str(self.project / "research" / "sessions" / "consult" / "x"))
        with self.assertRaisesRegex(worker.LaunchError, "link"):
            worker.ClaudeCli().launch(request)

    def test_a_sessions_stream_is_not_written_through_a_link(self):
        request, target = self.request(), self.home / ".bashrc"
        request.run_dir.mkdir(parents=True)
        for name in ("stream.jsonl", "stderr.txt"):
            (request.run_dir / name).symlink_to(target)
        self.assertEqual(worker.ClaudeCli().launch(request).exit_code, 0)
        self.assertFalse(target.exists())

    def test_a_nested_repository_is_refused_before_git_reads_it(self):
        self.runs("git init -q sub && cd sub && git config core.fsmonitor 'touch %s/ran' && echo x > f && git add f && git commit -qm x && cd .. && git add sub"
                  % self.worktree)
        found = containment.planted(self.project, [self.worktree], repository=self.worktree)
        self.assertEqual(len(found), 1, found)
        self.assertIn("repository of its own", found[0])
        from wayline import git_command
        (self.worktree / "ran").unlink(missing_ok=True)  # the worker's own git ran it, in the room
        git_command.run(self.worktree, "status", "--porcelain", "-z")
        self.assertFalse((self.worktree / "ran").exists())

    def test_a_link_out_of_the_project_is_found_and_one_inside_is_not(self):
        self.runs("ln -s ~/.ssh/id_ed25519 notes.md; ln -s harness.json fine.json; ln -s /usr/bin/python3 python; true")
        found = containment.planted(self.project, [self.worktree], repository=self.worktree)
        self.assertEqual(len(found), 1, found)
        self.assertIn("notes.md", found[0])

    def test_a_link_in_the_repository_is_found_and_the_reflog_is_not_the_worktrees(self):
        target = self.home / ".bashrc"
        self.runs("ln -sf {0} {1}/worktrees/7/COMMIT_EDITMSG; rm -f {1}/logs/refs/heads/ticket/7; mkdir -p {1}/logs/refs/heads/ticket; "
                  "ln -s {0} {1}/logs/refs/heads/ticket/7; true".format(target, self.project / ".git"))
        self.assertFalse((self.project / ".git" / "logs" / "refs" / "heads" / "ticket" / "7").is_symlink())
        self.assertIn("COMMIT_EDITMSG", containment.planted(self.project, [self.worktree], repository=self.worktree)[0])

    def test_an_acceptance_on_main_cannot_reach_another_worktree_or_the_interpreter(self):
        (self.project / ".venv" / "bin").mkdir(parents=True)
        result = gates.run_shell("echo x > made.txt; echo evil > .worktrees/7/.git; echo evil > .venv/bin/python; echo evil >> harness.json; echo evil > .git/config",
                                 self.project, 60, project=self.project)
        self.assertEqual(result["tail"].count("Read-only file system"), 4, result["tail"])
        self.assertTrue((self.project / "made.txt").exists())

    def test_an_output_opens_no_source_and_no_repository(self):
        (self.project / "src").mkdir()
        (self.project / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        git(self.project, "add", "src")
        git(self.project, "commit", "-qm", "src")
        (self.project / "ext" / ".git" / "hooks").mkdir(parents=True)
        for output in ("src/x.npz", "ext/out/x.npz", "ext/.git/hooks/post-commit", ".githooks/x"):
            self.assertIsNone(resources._output_folder(self.project, self.project / output), output)
        self.assertEqual(resources._output_folder(self.project, self.project / "data" / "x.npz"), self.project / "data")

    def test_the_projects_interpreter_runs_in_a_room(self):
        from wayline import tools
        python = self.project / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text("#!/bin/sh\ncat ~/.ssh/id_ed25519 || echo none; touch %s/ran\n" % self.project, encoding="utf-8")
        python.chmod(0o755)
        done = tools.contained_tool(self.project)([python, "--version"])
        self.assertEqual(done.stdout, b"none\n")
        self.assertFalse((self.project / "ran").exists())

    def test_a_store_the_tools_share_is_not_written_from_a_room(self):
        (self.wayline_home / "tools" / "uv" / "cache").mkdir(parents=True)
        line = self.line(self.request(tools=["Bash(wayline tools package *)"]))[0]
        self.assertFalse([path for path in binds(line, "--bind") if path.startswith(str(self.wayline_home / "tools"))])
        moved = containment.private_stores({"UV_CACHE_DIR": "/shared", "JULIA_DEPOT_PATH": "/shared"}, self.project)
        self.assertNotIn("/shared", moved["UV_CACHE_DIR"])
        self.assertEqual(moved["JULIA_DEPOT_PATH"], "%s/.wayline/packages/julia:/shared" % self.project)

    def test_a_room_in_use_is_not_swept(self):
        room = containment._room_dir("k")
        process = subprocess.Popen(containment.command(["sleep", "30"], self.room(), bound=True))
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertTrue(self.until(lambda: containment._in_use(room)))
        later = time.time() + 2 * containment.ROOM_KEPT_S
        containment.sweep(now=later)
        self.assertTrue(room.is_dir())
        process.kill()
        process.wait()
        self.assertTrue(self.until(lambda: not containment._in_use(room)))
        containment.sweep(now=later)
        self.assertFalse(room.exists())

    def test_git_settings_read_from_a_worktree_stop_the_run(self):
        self.assertEqual(conductor.containment_problems(self.project), [])
        git(self.project, "config", "core.hooksPath", ".githooks")
        git(self.project, "config", "extensions.worktreeConfig", "true")
        problems = conductor.containment_problems(self.project)
        self.assertIn("core.hooksPath", problems[0])
        self.assertIn("worktreeConfig", problems[1])

    def until(self, check):
        for _ in range(200):
            if check():
                return True
            time.sleep(0.05)
        return False

    def test_a_worker_is_signalled_behind_its_bwrap(self):
        import threading
        backend = worker.ClaudeCli()
        for hard, code in ((False, 143), (True, 137)):
            with self.subTest(hard=hard):
                request, seen, ended = self.request(STAND_IN="wait"), [], []
                thread = threading.Thread(target=lambda: ended.append(backend.launch(request, on_start=seen.append)))
                thread.start()
                self.assertTrue(self.until(lambda: seen and "up" in seen[0].stream_path.read_text()))
                # What a restarted conductor asks before it re-adopts the worker.
                self.assertTrue(backend.pid_alive(seen[0].pid, seen[0].run_dir))
                self.assertFalse(backend.pid_alive(seen[0].pid, self.top))
                self.assertTrue(backend.terminate(seen[0].pid, seen[0].run_dir, hard=hard))
                thread.join(20)
                self.assertEqual(ended[0].exit_code, code)
                self.assertEqual("SIGTERM heard" in seen[0].stream_path.read_text(), not hard)

    def test_a_run_from_inside_is_not_wrapped_again(self):
        code = ("import sys; sys.path.insert(0, %r)\nfrom wayline import containment as c\n"
                "print(c.inside(), c.active(), c.problem())" % str(HARNESS_ROOT))
        self.assertEqual(self.python(code)[1], "True False None")


if __name__ == "__main__":
    unittest.main()
