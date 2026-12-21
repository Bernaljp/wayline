# 147 - A role's protocol names only verbs its allowlist permits

**What to build:** A worker is never told to run a `wayline` verb its permission rules refuse.

`prompts/roles/coder.md` (lines 32 and 33) tells the coder to call the ticket's tools through `wayline tools run <name> -- <args>` and to install a package with `wayline tools package`, and `prompts/roles/experimenter.md` (line 45) names `wayline tools package`. Neither `roles/coder/wayline.json` nor `roles/experimenter/wayline.json` allows a `wayline tools` command, and a worker runs under `dontAsk`, so the command is refused. The plotter's sidecar has the rule its protocol needs (`Bash(wayline tools run *)`).

- **The two sidecars.** The coder gets `Bash(wayline tools run *)` and `Bash(wayline tools package *)`; the experimenter gets `Bash(wayline tools package *)`. The rules name the verb's action rather than `Bash(wayline tools *)`, which would also let a worker run `wayline tools install <name> --yes` and so answer the owner's software decision itself.
- **`ruff`.** The coder's protocol forbids calling a tool by its name on the `PATH`, and its sidecar allows `Bash(ruff *)`. The rule goes, from the sidecar and from the coder's list in Implementation Decision 4 of the spec.
- **The test.** For every role, each `wayline <verb>` in backticks in its protocol (`prompts/roles/<role>.md`) and its agent file (`roles/<role>/agent.md`) matches an allow rule of its sidecar. Read over every role today, it finds the three commands above and two that are no instruction to the role: `prompts/roles/planner.md:102` says how a `docs` ticket is accepted, and `roles/shape-classifier/agent.md:6` says which command launched the session. The test lists those two with the reason, so a new mention is a decision and not an oversight.

**Blocked by:** None - can start immediately.

**Status:** ready-for-agent

**GitHub:** [#375](https://github.com/Bernaljp/wayline/issues/375) (mirror; the local file is the source)

**Milestone:** after M8 (v1.1.x). **Spec:** Implementation Decisions 4 (tool restriction per role), 17 (project tools and the software decision, ticket 82); the audit of 2026-12-21, `.scratch/wayline/audit-2026-12.md`.

- [ ] The coder's sidecar allows `wayline tools run` and `wayline tools package`, the experimenter's allows `wayline tools package`, and neither allows `wayline tools install`.
- [ ] `Bash(ruff *)` is gone from the coder's sidecar and from the spec's list.
- [ ] A test over every role in `roles/` fails when a protocol or an agent file names a `wayline` verb no allow rule of the role matches, and its exceptions each carry a reason.
- [ ] `python -m unittest` passes.
