# 143 - Harness launches disable auto memory

**What to build:** No session the harness launches reads or writes Claude Code's auto memory.

Claude Code keeps a `MEMORY.md` per repository and loads it into every session there, and all worktrees of one repository share it. A ticket's worker runs in a worktree of the project, its verifier and the decider run in the project, and so do the owner's own sessions: what an author noted in memory reaches the session that judges it, which Implementation Decision 11 forbids (a verdict comes from a fresh session that carries none of the author's context), and either can write into what the owner's sessions read. Nothing in the harness turns it off today: the name `CLAUDE_CODE_DISABLE_AUTO_MEMORY` appears nowhere in the package.

- `LaunchRequest.__post_init__` (`wayline/worker.py:166`) already sets the variables every launch carries (`NO_LEGACY_REMAP`, `NO_BYTECODE`, the output cap). It sets `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` beside them, and there a caller's own value does not win, unlike the others' `setdefault`.
- That one place covers every session: a ticket's worker, each resume, a verdict, the decider, the planner, every other role, the smoke launch, and the dashboard's chat, whose `chat_request` (`wayline/chat.py:214`) builds a `LaunchRequest` too. `request.env` is laid over the process's environment in `ClaudeCli._run` (`wayline/worker.py:1835`), so a value the owner exported does not reach a session.
- The owner's own sessions in the project, started by hand, keep their memory.

The installed CLI (2.1.353) knows the variable.

**Blocked by:** None - can start immediately.

**Status:** ready-for-agent

**GitHub:** [#371](https://github.com/Bernaljp/wayline/issues/371) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 3 (the worker launcher), 11 (verification: the fresh verifier session); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] A test reads the environment a launched child process received, through the stand-in executable `tests/test_worker.py` already uses, for a launch and for a resume, and finds `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, also when the parent process exports `0`.
- [ ] The same holds for a chat session's request and for a verdict's.
- [ ] Decision 3's launch line in the spec names the variable.
- [ ] `python -m unittest` passes.
