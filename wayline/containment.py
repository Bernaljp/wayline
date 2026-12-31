"""Containment: what a worker, a job, and every other run of a worker's code can see (Implementation Decisions 3, 4, 6; ticket 152).

The command guard reads a command, not a program, so a role that may run `python3` could read whatever the owner can.
`command` turns such a command into its `bwrap` line. Inside it:

- the root is read-only, and the home, its parent, `/run`, `/tmp`, and the harness home are hidden. `/run` hidden is what
  keeps the user's DBus out of reach, and with it `systemd-run --user`, which would start a process outside;
- the processes see only each other (their own `/proc`), so no process of the owner's lends them its environment or its root;
- the project, the harness checkout, and `~/.wayline/tools` are read-only, with what the owner lists in
  `~/.wayline/containment.json` (`{"read": [...]}`);
- what the caller names is read-write, and for a git worktree the parts of its repository a commit writes, never `config`,
  `hooks/`, or the pointer files, through which a command could be planted in the conductor's own git;
- the home and `/tmp` are a **room**: private directories under `~/.wayline/rooms/`, kept so a resume finds its session.

The network is shared. `bwrap` needs leave to make a user namespace, which Ubuntu gives through an AppArmor profile:
`templates/containment/setup.sh` installs it, and `problem` says so until it is there. `WAYLINE_CONTAINMENT=none` turns
containment off. A process already inside is recognized by a directory only `bwrap` could have made (`inside`), and
starts nothing in a second one.
"""

import functools
import glob
import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from wayline import HARNESS_ROOT, git_command

__all__ = ["ContainmentError", "Room", "CONTAINMENT_ENV", "TOKEN", "WIZARD", "OFF_LINE", "off", "inside", "active", "problem",
           "environment", "session_token", "leave_token", "take_token", "session_home", "command", "throwaway", "forget", "sweep", "behind", "owner_reads",
           "package_stores"]

CONTAINMENT_ENV = "WAYLINE_CONTAINMENT"
TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
WIZARD = HARNESS_ROOT / "templates" / "containment" / "setup.sh"
OFF_LINE = "containment is off (%s=none): workers and jobs can read this whole account" % CONTAINMENT_ENV
CONTAINMENT_JSON = "containment.json"
ROOMS = "rooms"
LEFT_TOKEN = ".wayline-token"
ROOM_KEPT_S = 14 * 24 * 3600
# `/run` is root's, so outside a room nobody but root can have made this, and a variable that says "inside" proves nothing.
MARKER = Path("/run/wayline-contained")

# What a launch, a job, and an acceptance run get of the harness's own environment. No token, no agent's socket, no DBus.
PASSED = frozenset((
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "TZ", "LANG", "LANGUAGE", "NO_COLOR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "LD_LIBRARY_PATH", "CUDA_DEVICE_ORDER",
    "WAYLINE_HOME", "WAYLINE_LAUNCHER", "WAYLINE_FAKE_SCRIPT", "WAYLINE_JOBS", "WAYLINE_GROBID_URL",
    "WAYLINE_BACKENDS", "WAYLINE_UNITS", "WAYLINE_UNPINNED", "WAYLINE_NOTIFY", CONTAINMENT_ENV,
))
PASSED_PREFIXES = ("LC_",)

# Never bound, and never the inside or the outside of a path that is, whoever names it.
CREDENTIALS = (".ssh", ".gnupg", ".aws", ".kube", ".docker", ".claude", ".claude.json", ".codex", ".netrc", ".git-credentials",
               ".gitconfig", ".config", ".local/share/keyrings", ".mozilla", ".pki")
DEVICES = ("/dev/nvidia*", "/dev/dri", "/dev/kfd")
RESOLVERS = ("/run/systemd/resolve", "/run/NetworkManager/resolv.conf", "/run/resolvconf")


class ContainmentError(OSError):
    """A command that cannot be contained here, or a path that may not be shown to one; to a caller, a command that did not start."""


@dataclass
class Room:
    """What one contained command may see beyond the root: `key` names its private home, `project` is shown read-only.

    `writable` paths are bound read-write (a directory that is not there is made), `readable` ones read-only when they
    exist. `commits` opens the parts of a writable worktree's repository a commit writes.
    """

    key: str
    cwd: Path
    project: Optional[Path] = None
    writable: tuple = ()
    readable: tuple = ()
    commits: bool = False


# --- whether to contain ---------------------------------------------------------------------------


def off():
    """Whether the owner turned containment off for this process (`WAYLINE_CONTAINMENT=none`)."""
    return os.environ.get(CONTAINMENT_ENV) == "none"


def inside():
    """Whether this process runs in a room already."""
    return MARKER.is_dir()


def active():
    """Whether what this process starts is to be contained: not when it is off, nor from inside a room, which holds it already."""
    return not off() and not inside()


_works = False


def problem():
    """Why nothing can be contained on this machine, with what to do about it; None when it can, or need not."""
    global _works
    if _works or not active():
        return None
    said = "bwrap is not installed"
    if shutil.which("bwrap"):
        try:
            done = subprocess.run(["bwrap", "--unshare-user", "--unshare-pid", "--ro-bind", "/", "/", "--proc", "/proc", "true"],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as failure:
            said = str(failure)
        else:
            if done.returncode == 0:
                _works = True  # only a yes is kept: the dashboard outlives the wizard's run
                return None
            said = (done.stderr.strip().splitlines() or ["exit %d" % done.returncode])[-1]
    return ("workers and jobs cannot be contained on this machine (%s): run bash %s, which needs your password once, "
            "or set %s=none to run them with your whole account in reach" % (said, WIZARD, CONTAINMENT_ENV))


# --- the environment and the login ------------------------------------------------------------------


def environment():
    """What a launch, a job, or an acceptance run inherits: the variables of `PASSED`, and inside a room all that it holds."""
    if inside():
        return dict(os.environ)
    return {name: value for name, value in os.environ.items() if name in PASSED or name.startswith(PASSED_PREFIXES)}


def session_token():
    """The setup token a contained session signs in with: this process's, else the one in `~/.wayline/env`; None without one.

    From inside a room the file is the one `leave_token` left there: the CLI takes the variable from what it starts.
    """
    if os.environ.get(TOKEN):
        return os.environ[TOKEN]
    from wayline.project import home
    try:
        lines = (Path.home() / LEFT_TOKEN if inside() else home() / "env").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        name, sep, value = line.strip().partition("=")
        if sep and name.strip() == TOKEN and value.strip():
            return value.strip().strip("'\"")
    return None


def leave_token(key, token):
    """Leave the setup token in the room `key`, for the session a verb launches from inside it (`wayline consult`)."""
    path = _open_room(key) / "home" / LEFT_TOKEN
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as stream:
        stream.write("%s=%s\n" % (TOKEN, token))


def take_token(key):
    """Remove what `leave_token` left, once the session is over."""
    (_room_dir(key) / "home" / LEFT_TOKEN).unlink(missing_ok=True)


# --- rooms ----------------------------------------------------------------------------------------


def _room_dir(key):
    from wayline.project import home
    return home() / ROOMS / hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:20]


def session_home(run_dir):
    """The home a contained session of `run_dir` has, where it keeps its transcript (`.claude/projects/`)."""
    return _room_dir(Path(run_dir)) / "home"


def _open_room(key):
    """The room's directory with its `home/` and `tmp/`, made on first use: the owner's git name, and nothing else of theirs."""
    room = _room_dir(key)
    for folder in (room, room / "home", room / "tmp"):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.utime(room)  # what `sweep` goes by
    config = room / "home" / ".gitconfig"
    if not config.exists():
        lines = ["[gc]", "\tauto = 0"]  # a gc writes beside `objects/`, where a room may not
        for name, value in _identity():
            lines += ["[user]", "\t%s = %s" % (name, json.dumps(value, ensure_ascii=False))]
        config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return room


@functools.lru_cache(maxsize=None)
def _identity():
    """The owner's `user.name` and `user.email`, without the credential helpers their `~/.gitconfig` holds beside them."""
    found = []
    for name in ("name", "email"):
        done = git_command.run(Path.home(), "config", "--global", "--get", "user." + name, ok=None,
                               fail=lambda done: ContainmentError("the owner's git name could not be read: %s" % git_command.said(done)))
        if done.returncode == 0 and done.stdout.strip():
            found.append((name, done.stdout.strip()))
    return tuple(found)


def forget(key):
    """Remove a room whose command is over and will not be resumed."""
    shutil.rmtree(_room_dir(key), ignore_errors=True)


def sweep(now=None):
    """Remove the rooms nothing opened for `ROOM_KEPT_S`: a session that old is not resumed."""
    from wayline.project import home
    now = time.time() if now is None else now
    for room in (home() / ROOMS).glob("*"):
        try:
            if now - room.stat().st_mtime > ROOM_KEPT_S:
                shutil.rmtree(room, ignore_errors=True)
        except OSError:
            continue


# --- what is shown ---------------------------------------------------------------------------------


def _shown(path):
    """`path` resolved, refused when it is the home, holds it, or touches a directory credentials live in."""
    from wayline.project import home as harness_home
    path = Path(os.path.realpath(path))
    home = Path(os.path.realpath(Path.home()))
    if path == home or path in home.parents:
        raise ContainmentError("%s holds the whole home, so it is not shown to a worker or a job" % path)
    wayline_home = Path(os.path.realpath(harness_home()))
    secret = [home / name for name in CREDENTIALS] + [wayline_home / "env", wayline_home / "dashboard.json", wayline_home / ROOMS]
    for private in secret:
        if path == private or private in path.parents or path in private.parents:
            raise ContainmentError("%s reaches %s, which is never shown to a worker or a job" % (path, private))
    return path


def owner_reads():
    """The paths `~/.wayline/containment.json` lists under `read`; raises `ContainmentError` for a file that does not say so plainly."""
    from wayline.project import home
    path = home() / CONTAINMENT_JSON
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ()
    except (OSError, ValueError) as failure:
        raise ContainmentError("%s cannot be read: %s" % (path, failure)) from None
    listed = value.get("read") if isinstance(value, dict) else None
    if not isinstance(listed, list) or not all(isinstance(entry, str) and entry.strip() for entry in listed) or set(value) != {"read"}:
        raise ContainmentError('%s is {"read": ["<path>", ...]} and nothing else' % path)
    return tuple(Path(entry).expanduser() for entry in listed)


def _pointer(path):
    """Where a worktree's `.git` file (`gitdir: <path>`) or a `commondir` file points, resolved; None when it is no such file."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    target = text[len("gitdir:"):].strip() if text.startswith("gitdir:") else text
    return Path(os.path.realpath(path.parent / target)) if target else None


def _repository(top):
    """`(git directory, common directory)` of a checkout, the same one twice for a main checkout; None when it is none."""
    dot = top / ".git"
    if dot.is_dir():
        return dot, dot
    git_dir = _pointer(dot) if dot.is_file() else None
    if git_dir is None or not git_dir.is_dir():
        return None
    return git_dir, _pointer(git_dir / "commondir") or git_dir


def _git_mounts(top, commits):
    """`(read-write, read-only)` of a writable checkout's repository.

    A commit writes `objects/`, `refs/`, `logs/`, and the worktree's own directory. Everything else of the common directory
    stays read-only: `config` and `hooks/` name commands git runs, and the conductor's git reads them outside any room. The
    pointer files say which repository that is, so they are read-only too.
    """
    found = _repository(top)
    if found is None:
        return [], []
    git_dir, common = found
    if git_dir == common:
        if not commits:
            return [], [common]
        (common / "hooks").mkdir(exist_ok=True)
        return [common], [common / "config", common / "hooks"]
    read_only = [common, top / ".git"]
    if not commits:
        return [], read_only
    for name in ("objects", "refs", "logs"):
        (common / name).mkdir(exist_ok=True)
    return ([common / "objects", common / "refs", common / "logs", git_dir],
            read_only + [path for path in (git_dir / "commondir", git_dir / "gitdir") if path.exists()])


def _harness_links(project):
    """The harness checkouts a project's `.claude/skills/` and `.claude/workflows/` link into, when they are not this one."""
    roots = set()
    for link in glob.glob(str(project / ".claude" / "*" / "*")):
        if os.path.islink(link):
            root = Path(os.path.realpath(link)).parent.parent
            if (root / "wayline" / "__init__.py").is_file():
                roots.add(root)
    return sorted(roots)


def package_stores(project):
    """What `wayline tools package` writes outside a worktree: the project's own packages, and the stores the tools share."""
    from wayline.tools import tools_home
    project, root = Path(project), tools_home()
    for folder in (project / ".venv", project / ".wayline" / "packages", root / "uv" / "cache"):
        folder.mkdir(parents=True, exist_ok=True)
    shared = [root / "uv" / "cache", root / "mamba", root / "julia" / "depot", root / "envs" / "octave", root / "locks", root / ".tools.lock"]
    return [project / ".venv", project / ".wayline" / "packages"] + [path for path in shared if path.exists()]


READ, WRITE, HIDE = "--ro-bind", "--bind", "--tmpfs"


def _mounts(room, folder):
    """Every mount over the read-only root, as `{path: (flag, source)}`; the caller lays them from the shallowest to the deepest."""
    from wayline.project import home as harness_home
    from wayline.tools import tools_home
    home = Path(os.path.realpath(Path.home()))
    mounts = {Path("/run"): (HIDE, None)}
    if home.parent != Path("/"):
        mounts[home.parent] = (HIDE, None)  # other people's homes, and what lies beside this one
    mounts[Path(os.path.realpath("/tmp"))] = mounts[Path("/var/tmp")] = (WRITE, folder / "tmp")
    mounts[home] = (WRITE, folder / "home")
    if harness_home().is_dir():
        mounts[Path(os.path.realpath(harness_home()))] = (HIDE, None)

    reads = [HARNESS_ROOT, tools_home(), *room.readable, *owner_reads()]
    harness = _repository(HARNESS_ROOT)
    if harness is not None:
        reads.append(harness[1])
    writes = []
    if room.project is not None:
        project = Path(room.project)
        reads += [project, *_harness_links(project)]
    locked = []
    for path in room.writable:
        path = Path(path)
        if not path.exists():
            path.mkdir(parents=True)
        writes.append(path)
        opened, kept = _git_mounts(path, room.commits)
        writes += opened
        locked += kept
        if room.project is not None and os.path.realpath(path) == os.path.realpath(room.project):
            locked += [path / "harness.json", path / ".claude"]  # the main checkout: what decides how the next launch is made
        ledger = Path(room.project) / "research" if room.project is not None else None
        if ledger is not None and os.path.realpath(path) in map(os.path.realpath, (ledger, room.project)):
            # The owner's conversation is the one session that is not contained, and the tick ends the process the heartbeat names.
            (ledger / "chat").mkdir(parents=True, exist_ok=True)
            locked += [ledger / "chat", ledger / "conductor.json"]
    # A path named twice keeps the later mode: what a caller may write, unless it is one of the files that stay locked.
    for flag, paths in ((READ, reads), (WRITE, writes), (READ, locked)):
        for path in paths:
            if Path(path).exists():
                shown = _shown(path)
                mounts[shown] = (flag, shown)
    return mounts


def command(argv, room, env=None, bound=False):
    """`argv` as the `bwrap` line that runs it in `room`.

    With `env` the command gets those variables and no other, spelled on the line (a job, whose environment the user manager
    would else fill); without it, it inherits what `bwrap` is started with. `bound` ends the command when whatever started
    `bwrap` ends; a worker is not bound, because it outlives a conductor that dies and the next one re-adopts it.
    """
    trouble = problem()
    if trouble:
        raise ContainmentError(trouble)
    folder = _open_room(room.key)
    line = ["bwrap", "--unshare-user", "--unshare-pid", "--unshare-ipc", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    # The owner's terminal is not a room's: a program that can open it can type into the shell behind it.
    line += ["--ro-bind", "/dev/null", "/dev/tty"]
    for pattern in DEVICES:
        for device in sorted(glob.glob(pattern)):
            line += ["--dev-bind", device, device]
    for path, (flag, source) in sorted(_mounts(room, folder).items(), key=lambda item: len(item[0].parts)):
        line += [flag, str(path)] if source is None else [flag, str(source), str(path)]
        if path == Path("/run"):
            line += ["--dir", str(MARKER)]
            for resolver in RESOLVERS:
                line += ["--ro-bind-try", resolver, resolver]
    if bound:
        line.append("--die-with-parent")
    if env is not None:
        line.append("--clearenv")
        for name in sorted(env):
            line += ["--setenv", name, str(env[name])]
    return line + ["--chdir", os.path.realpath(room.cwd), "--"] + [str(part) for part in argv]


@contextmanager
def throwaway(argv, cwd, project=None, writable=(), readable=()):
    """The line that runs `argv` in a room of its own that goes when the block ends; `argv` as given when nothing is to be contained."""
    if not active():
        yield [str(part) for part in argv]
        return
    key = "throwaway-" + uuid.uuid4().hex
    try:
        yield command(argv, Room(key, Path(cwd), project, tuple(writable), tuple(readable)), bound=True)
    finally:
        forget(key)


# --- signals ---------------------------------------------------------------------------------------


def behind(pid):
    """`(init, workers)` behind a recorded pid that is a `bwrap`: the first process of its room, and what that one started.

    `bwrap` hands no signal on. The first process of a pid namespace ignores a SIGTERM it does not handle, and a SIGKILL of
    it ends the whole room. `(None, ())` for a pid that is no `bwrap`, or whose room is not up yet.
    """
    try:
        name = Path("/proc/%d/comm" % int(pid)).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None, ()
    first = _children(pid) if name == "bwrap" else ()
    return (first[0], _children(first[0])) if first else (None, ())


def _children(pid):
    found = []
    for listing in glob.glob("/proc/%d/task/*/children" % int(pid)):
        try:
            found += [int(child) for child in Path(listing).read_text(encoding="utf-8").split()]
        except OSError:
            continue
    return tuple(found)
