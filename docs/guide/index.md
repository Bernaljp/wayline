# The wayline user guide

Wayline turns a research intent into a project that runs itself under a Claude Code subscription: code decides what
runs, when, and what counts as done; models decide only content. This guide is for the owner of a project and for
someone new to wayline. It describes the release in `CHANGELOG.md`'s `## Unreleased` section (v1.1.0), in the words of
the glossary, `CONTEXT.md`.

You talk with a project normally, in the dashboard's chat or in a Claude Code session in the project, and you never
type a `wayline` verb or a label: the session records what you say through the verbs, asks one line only when
something is unclear, and confirms first what costs money or cannot be undone. Each page says what you say and what you
see first, then lists the verbs the session runs underneath, for reference.

The three autonomies come up on every page:

- `interactive`: you are told each thing as it arises, and you answer each decision.
- `checkpoints` (the default): decision tickets reach you as they open; the rest waits for your next conversation or
  the run's end notice.
- `autonomous`: everything is asked during setup; after it the decider answers what is not human-only, and you get
  only the end notice (and a notice when the login expires or the service refuses it, or when the run keeps dying or hung).

## Pages

1. [Getting started](getting-started.md): installing wayline and its tools, making a project, reaching the dashboard.
2. [Talking with a project](talking.md): the dashboard's chat, a Claude Code session, Remote Control, and setup.
3. [Objectives and goals](objectives.md): recording, proposing, changing, parking, and setting aside; keep-if-better,
   the stopping rule, and the budgets.
4. [Starting midway](midway.md): documents, critiques and concerns, inherited passages, repeated claims, and verifying
   what a project inherited.
5. [The research](research.md): results, the general and current reports, drawings and plots, the plotting library.
6. [The paper](paper.md): the five sections and their passages, editing, consolidation, the outline, references,
   Methods and the code repository, and the paper order with its builds and compilations.
7. [The run](run.md): the account, the marks view, the dashboard's views and actions, and each autonomy after setup.
8. [Software and environments](software.md): harness tools, project tools and packages, licensed software, moving an
   environment.
9. [Upgrading](upgrading.md): `research_version`, why a v1.0.x project is refused, and the two ways on.
