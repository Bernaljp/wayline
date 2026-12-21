# 145 - One git wrapper with a timeout

**What to build:** No git command can hang the harness, and a conductor that hangs anyway is ended by the tick.

`conductor._git_command` (`wayline/conductor.py:419`) runs git with no timeout, and `_commit_ledger` (`wayline/conductor.py:7558`) calls it five to six times while it holds the ledger lock. A commit hook, a signing prompt, or a dead network mount there stops the wave for good, and with it everything that takes that lock. Ten more helpers wrap git their own way, in `evolve`, `intake`, `methods`, `plan`, `project`, `provenance`, `reproduce`, `code_dossier`, `code_repository`, and the fake launcher in `worker`; three of them have a timeout (`provenance` 60 s, `methods` 120 s, `code_repository` 600 s), and only `code_repository`'s network commands set `GIT_TERMINAL_PROMPT=0`. `account.commit_edit`, `methods_inventory`, `docs`, `fixtures`, `provenance`, and `code_dossier` also call git directly.

- **One helper.** A module of its own runs every git command the package runs: `git -C <cwd>`, a timeout, `GIT_TERMINAL_PROMPT=0`, no stdin, the committer identity flags, and the exit codes the caller accepts. Each caller keeps its own error class and its own words. The default timeout suits a local command; a clone, a fetch, and a push pass a longer one. `methods` and `code_repository` keep the runner their tests inject.
- **A timeout is a failed command.** Git is asked to stop (SIGTERM) and killed only after a grace period: `subprocess.run`'s own timeout kills outright, which leaves `.git/index.lock` behind, and every later commit then fails.
- **The tick ends a hung conductor.** Today the tick says the conductor has not waved for N seconds and relaunches nothing (`wayline/tick.py:705`). When the heartbeat is older than a policy multiple of `heartbeat_stale_s`, a new key of `policy.json`, the tick ends the conductor whose lock is held (SIGTERM to the heartbeat's pid, then SIGKILL after a grace period), says so, notifies the owner once, and goes on to the relaunch decision. A lock held under a heartbeat that names no pid is only reported.
- **The multiple clears an honest wave.** The heartbeat is written at a wave's start and end, and a wave waits inside itself for the planner's sessions, each of up to 180 minutes (`budget.large`), 36 times `heartbeat_stale_s`. So the wave beats around each session it waits for, as `_compile` already does around a compilation (`wayline/conductor.py:3888`), and the multiple ships at 40, which is 200 minutes.
- **The check comes before the lock.** The tick writes to the ledger before it looks at the heartbeat: a login ticket, the `pacing` event (`wayline/tick.py:1016`), and the references tried again. A conductor hung in a ledger commit holds that lock, so the tick would hang behind it. The heartbeat is read, and a hung conductor ended, before any step that takes the lock.

**Blocked by:** 142 - The unit install refuses a temporary home (both edit `wayline/tick.py`). It blocks 146.

**Status:** ready-for-agent

**GitHub:** [#373](https://github.com/Bernaljp/wayline/issues/373) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 2 (the ledger lock), 5 (the conductor's process and heartbeat), 7 (the tick contract), 14 (the policy table); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] A test finds no git command run outside the shared helper in `wayline/`.
- [ ] A git command that outlives its timeout raises the caller's own error, leaves no `.git/index.lock`, and releases the ledger lock; covered with a stand-in git that sleeps.
- [ ] Every git command carries `GIT_TERMINAL_PROMPT=0`.
- [ ] A tick over a conductor whose heartbeat is past the multiple ends it and relaunches in the same tick; one between `heartbeat_stale_s` and the multiple is reported and left alone.
- [ ] The same tick finishes while the hung conductor holds the ledger lock.
- [ ] A wave that waits an hour for a planner's session is not ended.
- [ ] The spec's policy table names the multiple.
- [ ] `python -m unittest` passes.
