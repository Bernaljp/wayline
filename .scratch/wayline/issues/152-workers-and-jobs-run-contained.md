# 152 - Workers and jobs run contained

**What to build:** A worker, a job, and every other run of code a worker wrote sees the project, its tools, and nothing else of the owner's home, so an interpreter a role may run cannot read the owner's keys and cannot push.

`Bash(python *)` and `Bash(python3 *)` are in the allowlists of six roles, and `hooks/command_guard.sh` reads the command, not the program: its own header says `python3 -c` is analysed as an invocation. So a worker reads `~/.ssh`, `~/.config/gh`, `~/.git-credentials`, and `~/.claude` as the owner does, and pushes with them. Its environment is the whole of the conductor's (`ClaudeCli._run`, `wayline/worker.py`: `dict(os.environ)`), agents' sockets and tokens included.

**The two routes, tested on 2027-01-01.** (a) `bwrap` 0.9.0 is installed and fails with "Creating new namespace failed: Permission denied", because `kernel.apparmor_restrict_unprivileged_userns` is 1 and no AppArmor profile names it. AppArmor's authors ship a profile for exactly this, `bwrap-userns-restrict`, which lets `bwrap` make a namespace and takes every capability from what it starts, so no other program gets round the restriction through it; it parses under this machine's AppArmor 4.0.1. (b) A `wayline-worker` user would need a sudoers rule, every project, worktree, and `.git` shared through group ownership, a login of its own, and jobs under a second user manager. (a) is chosen: one root step, no file changes hands, and a job stays in the owner's user manager.

- **One module.** `wayline/containment.py` turns a command into its `bwrap` line. The root is read-only; the home, `/home`, `/run`, `/tmp`, and the harness home are hidden behind private directories; the processes have their own `/proc`; the GPU's devices are passed in; the network stays. `/run` hidden is what keeps the user's DBus out of reach, and with it `systemd-run --user`, which would start a process outside. The X server's abstract socket is refused by a local rule of the profile, since the network is shared.
- **What is bound.** Read-only: the project, the harness checkout, `~/.wayline/tools`, and the paths the owner lists in `~/.wayline/containment.json` (`{"read": ["~/data"]}`), where a path that holds or lies in a credential directory is refused. Read-write: the worktree, `results/`, and three things the worktree, `results/`, and the tools alone leave out. `research/` for a role that may run a `wayline` verb, which writes the ledger from inside the session, except `research/chat/`, where a worker could write the owner's words. The parts of `.git` a commit writes (`objects/`, `refs/`, `logs/`, the worktree's own directory), and never `config`, `hooks/`, or the pointer files, through which a worker would run a command in the conductor's own git. The packages of `wayline tools package`, for a role that may run it.
- **The login.** A contained session has a home of its own, kept under `~/.wayline/rooms/` so a resume finds its transcript, and never sees `~/.claude`. It signs in with the setup token of `~/.wayline/env`, which can only ask a model for answers; without one a launch is refused with the line that says how to write it. The owner's own login is never copied: a session that refreshed it would sign the owner out.
- **The environment.** A launch, a job, and an acceptance run get a named list of variables and what the request sets, not `os.environ`.
- **Where it applies.** Every launch of `ClaudeCli`, every job of both backends, and the runs of a worker's code outside a session, without which the wrap is walked round: the acceptance the conductor reruns, a measure's command, a plan's criteria, a figure's and a drawing's clean rooms, and the recipe of a reference's code. The dashboard's chat is the one launch left out: it has no interpreter and no `Edit`, its verbs are the owner's own (a PDF from anywhere in the home, `gh`, a commit on `main`), and each session or run a verb of it starts is contained in turn. A launch from inside a contained session (`wayline consult`) is already contained and is not wrapped again.
- **When it cannot.** `wayline run`, the tick's relaunch, and the dashboard's button refuse to start with the line that names the wizard, `templates/containment/setup.sh`. `WAYLINE_CONTAINMENT=none` runs without it, and the run says so. The test suite sets it.
- **Signals.** The pid the harness records is `bwrap`'s, which hands no signal on, so `terminate` signals the worker behind it. A restarted conductor still re-adopts a worker that outlived the one before it.

**Known limits, written in the guide.** The network is open, so a worker can send away what it can read, its inference-only token included. A project whose environment is `container` cannot run contained, since Singularity's setuid starter does not work without new privileges: the run refuses it and says so. The Julia depot and the Octave prefix are shared by projects and writable to a role with `wayline tools package`.

**Blocked by:** None - can start immediately.

**Status:** in progress

**GitHub:** [#382](https://github.com/Bernaljp/wayline/issues/382) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 3 (the launch), 4 (guards and permissions), 5 (the acceptance rerun), 6 (jobs); the audit of 2026-12-21, whose limits 4 leaves to the allowlist.

- [ ] Live: in a launched session whose role may run `python3`, `python3 -c` cannot read `~/.ssh/id_ed25519` or `~/.config/gh/hosts.yml`, and `git push` fails for want of a credential, while the same session commits in its worktree, writes `results/`, and runs `wayline accept`.
- [ ] Live: a job on the GPU runs contained under `systemd-run --user`, writes its output, and its unit's states decode as before: exit 0, a nonzero exit, `MemoryMax`, and a kill.
- [ ] A contained command cannot reach the user's DBus, the owner's other processes, or the X server, and cannot write `.git/config`, `.git/hooks`, or the worktree's `.git` file.
- [x] The environment of a launch, a job, and an acceptance run holds no variable outside the list and the request's own; covered with a variable planted in the harness's environment.
- [ ] A `wayline consult` from inside a contained worker launches and answers.
- [ ] `terminate` ends a contained worker, softly and hard, and a restarted conductor re-adopts one that is running.
- [x] Without a working `bwrap`, `wayline run`, the tick, and the dashboard's button refuse to start and name the wizard; with `WAYLINE_CONTAINMENT=none` the run starts and says it is not contained.
- [ ] The wizard installs the profile, checks it as the owner, and says how to undo it.
- [x] The spec, `hooks/command_guard.sh`'s header, the glossary, the user guide, the README, and the changelog say what holds now.
- [x] `python -m unittest` passes.
