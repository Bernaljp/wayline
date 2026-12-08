"""A worker runs the project's own command form (ticket 133; Implementation Decisions 3, 4, and 7).

Under `dontAsk` a `Bash(python3 *)` rule admits `python3 -m toy.oracle` and refuses
`PYTHONPATH=src python3 -m toy.oracle`: a command with an assignment in front matches no rule. The
project's measure is written in that form, so workers copied it and were refused. The launcher puts
the import path the measure names into the session's environment instead, and the contract says how to
run a command under the rules and how to report one that was refused.

The seams: `objectives.import_path` (what the measures name), `worker.session_env` (the environment the
launch line exports), `worker.assemble_prompt` (the contract), and the conductor's launch request.
"""

import os
from pathlib import Path
from unittest import mock

from tests.projects import ProjectTestCase, open_goal
from tests.test_conductor import ConductorCase, done, patch
from wayline import gates, objectives, tickets, worker
from wayline import project as projects


class ImportPathTest(ProjectTestCase):
    """The import path is the `PYTHONPATH` the project's own measures run with."""

    def setUp(self):
        super().setUp()
        self.project = self.temp / "measured"
        projects.init_project(self.project, harness_root=self.fake_harness(), git=False)

    def test_a_project_with_no_measure_names_no_import_path(self):
        self.assertEqual(objectives.import_path(self.project), ())

    def test_the_toy_measure_names_src(self):
        open_goal(self.project, eval_command="PYTHONPATH=src echo auroc: 0.5")
        self.assertEqual(objectives.import_path(self.project), ("src",))

    def test_every_entry_of_every_measure_once_in_order_through_env(self):
        open_goal(self.project, eval_command="env PYTHONPATH=src:lib echo auroc: 0.5")
        open_goal(self.project, question="And the loss?", metric="loss",
                  eval_command="/usr/bin/env OTHER=1 PYTHONPATH=lib:/opt/shared echo loss: 0.5")
        self.assertEqual(objectives.import_path(self.project), ("src", "lib", "/opt/shared"))

    def test_an_assignment_after_the_command_or_a_shell_expansion_is_not_the_import_path(self):
        open_goal(self.project, eval_command="echo PYTHONPATH=later; echo auroc: 0.5")
        open_goal(self.project, question="And the loss?", metric="loss", eval_command="PYTHONPATH=$HOME/x:src echo loss: 0.5")
        self.assertEqual(objectives.import_path(self.project), ("src",))

    def test_an_unreadable_objectives_file_names_no_import_path(self):
        (self.project / "research" / "objectives.json").write_text("not json", encoding="utf-8")
        self.assertEqual(objectives.import_path(self.project), ())


class SessionEnvTest(ProjectTestCase):
    """The launch line exports the import path, resolved in the session's own worktree."""

    def test_a_relative_entry_resolves_in_the_worktree_and_the_inherited_path_follows(self):
        with mock.patch.dict(os.environ, {"PYTHONPATH": "/inherited"}):
            env = worker.session_env("/proj", 3, 2, ["src/"], import_path=("src", "/opt/shared"), cwd="/proj/.worktrees/3")
        self.assertEqual(env["PYTHONPATH"], "/proj/.worktrees/3/src:/opt/shared:/inherited")

    def test_no_import_path_exports_no_pythonpath(self):
        with mock.patch.dict(os.environ, {"PYTHONPATH": "/inherited"}):
            self.assertNotIn("PYTHONPATH", worker.session_env("/proj", 3, 2, ["src/"], cwd="/proj/.worktrees/3"))

    def test_composing_a_launch_twice_does_not_stack_the_entries(self):
        first = worker.session_env("/proj", 3, 2, ["src/"], import_path=("src",), cwd="/w")
        with mock.patch.dict(os.environ, {"PYTHONPATH": first["PYTHONPATH"]}):
            again = worker.session_env("/proj", 3, 2, ["src/"], import_path=("src",), cwd="/w")
        self.assertEqual(again["PYTHONPATH"].split(os.pathsep).count("/w/src"), 1)


class ContractTest(ProjectTestCase):
    """The contract says how to run a command under the rules and how to report one that was refused."""

    TICKET = {"id": 7, "title": "Smoke-test the oracle", "kind": "experiment", "difficulty": 2, "status": "open",
              "blocked_by": [], "touches": ["experiments/E1/"], "role": "experimenter", "skills": [],
              "acceptance": {"machine": ["test -f experiments/E1/jobs.json"], "quality": []},
              "proposed_by": "planner", "demo": "the job spec is written", "context_pack": []}

    def contract(self, **options):
        role = worker.read_role("experimenter")
        return worker.assemble_prompt(self.TICKET, role, roots=[self.temp], **options).text.split("# The contract")[1]

    def test_the_import_path_is_named_and_the_prefix_is_said_to_be_refused(self):
        text = self.contract(import_path=("src",))
        self.assertIn("`PYTHONPATH` already names `src`", text)
        self.assertIn("`python3 -m <module> ...` with nothing in front", text)
        self.assertIn("`PYTHONPATH=src python3 ...` matches no rule", text)

    def test_the_rules_of_a_command_hold_with_no_import_path(self):
        text = self.contract()
        self.assertNotIn("already names", text)
        for expected in ("One command per Bash call", "`Write` and `Edit`", "heredoc", "redirection",
                         "`Grep`, `Glob`, and `Read`", "in the allowed form before you return `blocked`",
                         "never report a command you did not run as refused"):
            self.assertIn(expected, text)


class SurveyorContractTest(ProjectTestCase):
    """A line goes only to a role that holds the tools it names: the surveyor writes no file and runs no project code."""

    def test_the_surveyor_is_told_nothing_of_write_edit_or_the_import_path(self):
        ticket = dict(ContractTest.TICKET, kind="lit", role="surveyor", touches=[],
                      acceptance={"machine": [], "quality": []})
        role = worker.read_role("surveyor")
        text = worker.assemble_prompt(ticket, role, roots=[self.temp], import_path=("src",)).text.split("# The contract")[1]
        self.assertIn("Write no file", text)
        self.assertNotIn("`Write`", text)
        self.assertNotIn("`Edit`", text)
        self.assertNotIn("PYTHONPATH", text)
        self.assertIn("One command per Bash call", text, "it runs `wayline scout`, so the rules of a command are its")
        self.assertIn("never report a command you did not run as refused", text)

    def test_a_role_with_no_shell_is_told_nothing_of_commands(self):
        role = worker.Role(name="reader", description="", system_prompt="", allowed_tools=["Read", "Glob", "Grep"],
                           disallowed_tools=["Bash", "Write", "Edit"])
        text = worker.assemble_prompt(ContractTest.TICKET, role, roots=[self.temp], import_path=("src",)).text
        for absent in ("PYTHONPATH", "One command per Bash call", "refused"):
            self.assertNotIn(absent, text.split("# The contract")[1])


class ConductorLaunchTest(ConductorCase):
    """A worker launched on a project whose measure names `PYTHONPATH=src` gets the path from its environment."""

    def test_the_request_carries_the_worktree_s_src_and_the_prompt_names_it(self):
        open_goal(self.project, eval_command="PYTHONPATH=src echo auroc: 0.5")
        self.conduct((done(), patch()), waves=1)
        call = [call for call in self.calls if call.request.env.get("WAYLINE_TICKET") == "1"][0]
        self.assertEqual(call.request.env["PYTHONPATH"].split(os.pathsep)[0], str(Path(self.worktree(1)) / "src"))
        self.assertIn("`PYTHONPATH` already names `src`", call.request.prompt)

    def test_a_project_with_no_measure_launches_with_no_pythonpath_of_its_own(self):
        with mock.patch.dict(os.environ, {"PYTHONPATH": ""}):
            self.conduct((done(), patch()), waves=1)
        call = [call for call in self.calls if call.request.env.get("WAYLINE_TICKET") == "1"][0]
        self.assertNotIn("PYTHONPATH", call.request.env)
        self.assertNotIn("already names", call.request.prompt)


class AcceptanceTest(ConductorCase):
    """The conductor's acceptance reruns see the import path the worker's session had (Implementation Decisions 4)."""

    CHECK = "python3 -m toyq.check"

    def setUp(self):
        super().setUp()
        package = self.project / "src" / "toyq"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "check.py").write_text("print('toyq imported')\n", encoding="utf-8")
        self.git("add", "--", "src")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "main: the toyq package")
        path = tickets.tickets_dir(self.project) / "01-write-the-hello-file.md"
        fields, body = tickets.read_ticket(path)
        acceptance = dict(fields["acceptance"], machine=list(fields["acceptance"]["machine"]) + [self.CHECK])
        tickets.write_ticket(self.ledger, dict(fields, acceptance=acceptance), body)
        open_goal(self.project, eval_command="PYTHONPATH=src echo auroc: 0.5")

    def test_the_check_passes_for_the_worker_and_in_every_rerun_and_fails_without_the_path(self):
        with mock.patch.dict(os.environ, {"PYTHONPATH": ""}):
            bare = gates.run_machine_acceptance([self.CHECK], self.project, 60)
            self.assertNotEqual(bare[0]["exit_code"], 0, "the module imports only through the project's import path")
            # The worker's own `wayline accept` inherits its session's variables.
            session = worker.session_env(self.project, 1, 1, ["hello.txt"], import_path=objectives.import_path(self.project),
                                         cwd=self.project)
            with mock.patch.dict(os.environ, {"PYTHONPATH": session["PYTHONPATH"]}):
                self.assertEqual(gates.run_machine_acceptance([self.CHECK], self.project, 60)[0]["exit_code"], 0)
            self.conduct((done(), patch()))
        reruns = self.events("acceptance")
        self.assertEqual([event["payload"]["where"] for event in reruns], ["worktree", "rebased", "main"])
        for event in reruns:
            checked = [result for result in event["payload"]["results"] if result["cmd"] == self.CHECK]
            self.assertEqual([result["exit_code"] for result in checked], [0], event["payload"]["where"])
