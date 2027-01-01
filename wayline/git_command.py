"""Every git command the package runs (Implementation Decisions 2 and 5; ticket 145).

A git command can hang: a commit hook, a signing prompt, a dead network mount. Most of the harness's run
while the ledger lock is held, so one that hung stopped the wave for good, and with it everything that takes
that lock. `run` is the one place git is started, always as `git -C <cwd>`, with a timeout, with
`GIT_TERMINAL_PROMPT=0`, with no stdin, and in a session of its own, so nothing git starts can ask at a terminal.

- **A timeout is a failed command.** Git and whatever it started (a hook, ssh, a signing program) are sent
  SIGTERM, on which git removes its lock files, and SIGKILL only once `GRACE_S` has passed; a process that not
  even SIGKILL ends (one stuck on a dead mount) is left behind rather than waited for. What `run` hands back
  then carries the exit code `TIMED_OUT` and says so on its stderr.
- **Each caller keeps its own error.** `fail(done)` makes the exception a failed command raises, in the
  caller's words. A command that never finished always raises it, whatever `ok` accepts: `ok=None` is for a
  caller that reads an answer from git's exit code, and a git that did not finish gave none. Without `fail`
  nothing is raised, so only a call whose result nobody reads may leave it out, which a test checks.
"""

import os
import signal
import subprocess
import tempfile
import time

__all__ = ["run", "said", "finished", "TIMEOUT_S", "LONG_TIMEOUT_S", "GRACE_S", "TIMED_OUT", "NO_PROMPT"]

# What a local command is given, a commit with its hooks included.
TIMEOUT_S = 120
# What a command on the network is given (a clone, a fetch, a push), and one that writes a whole tree or walks a history.
LONG_TIMEOUT_S = 600
# How long git has to remove its lock files after SIGTERM, and how long the kernel has to end it after SIGKILL.
GRACE_S = 10
# The exit codes of a git that gave no answer, as the tool runner numbers them (`tools.run_tool`).
TIMED_OUT, NOT_STARTED, NOT_FOUND = 124, 126, 127
NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0"}
_POLL_S = 0.05
# A repository's own configuration names commands git runs. A nested one a worker left in a tree is not the harness's, so
# neither its file monitor nor its working tree is looked at (ticket 152).
NO_COMMAND = ("-c", "core.fsmonitor=false", "-c", "diff.ignoreSubmodules=dirty")


def run(cwd, *args, identity=(), ok=(0,), fail=None, timeout=None, text=True, runner=None):
    """`git -C <cwd> <identity> <args>`, captured: the finished command, with `returncode`, `stdout`, and `stderr`.

    `identity` is the committer's flags (`-c user.name=...`); `ok` the exit codes accepted, None for any git
    gives; `fail(done)` the exception a command outside them raises. `timeout` is in seconds; left out, it
    is `TIMEOUT_S`, or `LONG_TIMEOUT_S` for `worktree add`, which writes a whole tree. `text=False` hands back
    bytes. `runner(argv, timeout=, env=)` replaces the process, for a caller whose tests record the tool runner; its
    streams are bytes.
    """
    argv = ["git", "-C", str(cwd), *NO_COMMAND, *identity, *(str(arg) for arg in args)]
    if timeout is None:
        timeout = LONG_TIMEOUT_S if args[:2] == ("worktree", "add") else TIMEOUT_S
    done = runner(argv, timeout=timeout, env=dict(NO_PROMPT)) if runner is not None else _execute(argv, timeout, text)
    if fail is not None and (not finished(done) or (ok is not None and done.returncode not in ok)):
        raise fail(done)
    return done


def finished(done):
    """Whether git ran to an end of its own, so its exit code answers what it was asked."""
    return done.returncode not in (TIMED_OUT, NOT_STARTED, NOT_FOUND)


def said(done):
    """What a command printed about its failure, as text: its stderr, else its stdout."""
    printed = done.stderr or done.stdout or ""
    return (printed if isinstance(printed, str) else printed.decode("utf-8", "replace")).strip()


def _execute(argv, timeout, text):
    """Run git to its end, or stop it at `timeout`. Files take its streams rather than pipes, so a process a hook left
    behind, which would hold a pipe open, never keeps the harness waiting after git itself returned."""
    options = {"mode": "w+"} if text else {"mode": "w+b"}
    with tempfile.TemporaryFile(**options) as out, tempfile.TemporaryFile(**options) as err:
        try:
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=dict(os.environ, **NO_PROMPT),
                                       start_new_session=True)
        except OSError as failure:
            code = NOT_FOUND if isinstance(failure, FileNotFoundError) else NOT_STARTED
            return _failed(argv, code, "", str(failure), text)
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _stop(process)
            out.seek(0), err.seek(0)
            note = "git did not finish in %g s and was stopped" % timeout
            printed = err.read()
            printed = (printed if text else printed.decode("utf-8", "replace")).strip()
            return _failed(argv, TIMED_OUT, out.read(), printed + ("\n" if printed else "") + note, text)
        except BaseException:  # the harness itself is ending (Ctrl-C): git, in a session of its own, did not hear it
            _stop(process)
            raise
        out.seek(0), err.seek(0)
        return subprocess.CompletedProcess(argv, process.returncode, out.read(), err.read())


def _failed(argv, code, out, err, text):
    if not text:
        out, err = out or b"", err.encode("utf-8", "replace")
    return subprocess.CompletedProcess(argv, code, out, err)


def _stop(process):
    """End git and all it started: SIGTERM, `GRACE_S` for them to clean up and go, then SIGKILL, waited for no longer."""
    for number in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, number)  # the leader of its own session, so its pid is the group's
        except (ProcessLookupError, PermissionError):
            pass
        deadline = time.monotonic() + GRACE_S
        while process.poll() is None or _group_lives(process.pid):
            if time.monotonic() >= deadline:
                break
            time.sleep(_POLL_S)
        else:
            return


def _group_lives(group):
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
