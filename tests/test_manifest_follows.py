"""The manifest follows a changed artifact (Implementation Decisions 2, 9, 17; ticket 138).

On the toy's live run (ticket 122) code tickets kept editing files earlier runs had registered, the manifest kept the old
hashes, and from then on a drawing's provenance, a redrawing at the paper order, and the paper's independent read all
failed on files that had only moved on. The seams: `provenance.register_artifact` and `provenance.follow_integration`
over a temporary project with its own git history, and what reads a run's file through the manifest: `run_bytes`, the
linter (`lint_passages`), the numbers check, a finding's tags, a drawing's acceptance (`drawings.check`), the reading
view, and the paper's builds (the independent read and the sampled claim verdicts, through the fake launcher).
"""

import json
import subprocess

from tests.projects import ProjectTestCase
from wayline import numbers, provenance
from wayline import project as projects
from wayline.ledger import Ledger

OLD = b'{"auroc": 0.71, "loss": 0.25}\n'
NEW = b'{"auroc": 0.71, "loss": 0.31}\n'
PATH = "results/summary.json"


def git(project, *args):
    done = subprocess.run(["git", "-C", str(project), "-c", "user.email=t@example.org", "-c", "user.name=t", *args],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), done.stderr))
    return done.stdout.strip()


def commit_file(project, relative, data, message):
    """Write `relative` and commit it on the project's main (forced past the ignore list, as a committed result is)."""
    path = project / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    git(project, "add", "-f", "--", relative)
    git(project, "commit", "-q", "-m", message, "--", relative)
    return git(project, "rev-parse", "HEAD")


class FollowCase(ProjectTestCase):
    """A project whose run t2-a1 registered a committed file, and whose later integration (run t5-a1) changed it."""

    def setUp(self):
        super().setUp()
        self.project = self.temp / "follow-project"
        projects.init_project(self.project, harness_root=self.fake_harness(), git=True)
        self.ledger = Ledger(self.project)
        self.first = commit_file(self.project, PATH, OLD, "t2-a1 writes the summary")
        provenance.register_artifact(self.ledger, PATH, None, "t2-a1", 2)

    def integrate(self, data=NEW, run_id="t5-a1", ticket=5):
        base = git(self.project, "rev-parse", "HEAD")
        commit = commit_file(self.project, PATH, data, "%s changes the summary" % run_id)
        return base, commit, provenance.follow_integration(self.ledger, base, commit, run_id, ticket)

    def entries(self):
        return [(entry["run_id"], entry["sha256"], entry.get("commit")) for entry in provenance.read_manifest(self.ledger)["entries"]
                if entry["path"] == PATH]


class FollowTest(FollowCase):
    def test_a_registered_committed_file_keeps_the_commit_its_bytes_are_at(self):
        [(run, digest, commit)] = self.entries()
        self.assertEqual((run, commit), ("t2-a1", self.first))

    def test_a_later_integration_keeps_the_first_runs_bytes_and_adds_its_own(self):
        base, commit, followed = self.integrate()
        self.assertEqual([entry["run_id"] for entry in followed], ["t5-a1"])
        self.assertEqual([(run, commit_) for run, _, commit_ in self.entries()], [("t2-a1", self.first), ("t5-a1", commit)])
        self.assertEqual(provenance.run_bytes(self.project, "t2-a1", PATH), OLD, "the first run's bytes, read back from git")
        self.assertEqual(provenance.run_bytes(self.project, "t5-a1", PATH), NEW)
        self.assertIsNone(provenance.run_bytes(self.project, "t9-a1", PATH), "no run t9-a1 registered it")

    def test_a_discarded_change_reverted_on_main_takes_its_entries_with_it(self):
        base, commit, _ = self.integrate()
        git(self.project, "revert", "--no-edit", "%s..%s" % (base, commit))
        self.assertEqual(provenance.unfollow_revert(self.ledger, "%s..%s" % (base, commit), "t5-a1"), [PATH])
        self.assertEqual([run for run, _, _ in self.entries()], ["t2-a1"])
        self.assertEqual(provenance.run_bytes(self.project, "t2-a1", PATH), OLD)


class DrawingTest(FollowCase):
    """A drawing that reads a file a later integration changed passes its provenance check (R4's and R6's on the toy)."""

    def draw_and_check(self):
        import sys
        from tests.test_drawings import draw_into
        from tests.test_results import file
        from wayline import drawings, tickets
        from wayline.project import policy_for
        file(self.ledger, "t2-a1-f1", "The products raise the AUROC to 0.71.", "Do the products raise the AUROC?")
        [identifier] = drawings.open_drawings(self.project, drawings.RUN_END)
        ticket = {fields["id"]: fields for fields in tickets.read_tickets(self.project)}[identifier]
        worktree = self.temp / "worktree"
        draw_into(worktree / ticket["touches"][0], self.project)
        return drawings.check(self.project, ticket, worktree, policy=policy_for(self.project), python=sys.executable)

    def provenance_outcomes(self, checked):
        return [outcome for item in checked.items for outcome in item["checks"] if outcome["id"] == "provenance"]

    def test_the_drawing_passes_on_the_file_the_later_run_registered(self):
        self.integrate()
        checked = self.draw_and_check()
        self.assertEqual(checked.problems, [])
        self.assertTrue(checked.passed, checked.tail())
        outcomes = self.provenance_outcomes(checked)
        self.assertTrue(outcomes and all(outcome["pass"] for outcome in outcomes), outcomes)
        self.assertIn("run t5-a1", outcomes[0]["detail"], "it says whose bytes it read")

    def test_a_file_changed_with_no_run_registering_it_still_fails(self):
        commit_file(self.project, PATH, NEW, "changed by hand, outside any integration")
        outcomes = self.provenance_outcomes(self.draw_and_check())
        self.assertFalse(outcomes[0]["pass"])
        self.assertIn("results/summary.json holds bytes no run registered (the manifest holds it for run t2-a1)", outcomes[0]["detail"])


def paper_build_case():
    """`tests.test_builds.BuildCase`, imported when a test needs it (it pulls in the paper's whole suite of helpers)."""
    from tests.test_builds import BuildCase
    return BuildCase


class PaperReadTest(paper_build_case()):
    """The paper's builds over a project whose `results/summary.json`, registered by run t2-a1 before git tracked it, a
    later integration changed: the independent read and the claim verdicts are told which bytes a `res` tag pins."""

    FIRST = b'{"rmse": 0.12, "error": 0.3, "auroc": 0.71, "loss": 0.25}\n'

    def setUp(self):
        super().setUp()
        git(self.project, "init", "-q")
        (self.project / PATH).write_bytes(self.FIRST)
        provenance.register_artifact(self.ledger, PATH, None, "t2-a1", 2)  # before git tracked it: no commit yet
        self.first = commit_file(self.project, PATH, self.FIRST, "t2-a1's summary")
        commit_file(self.project, PATH, b'{"rmse": 0.30, "error": 0.3, "auroc": 0.71, "loss": 0.31}\n', "t5-a1 changes the summary")
        provenance.follow_integration(self.ledger, self.first, git(self.project, "rev-parse", "HEAD"), "t5-a1", 5)

    def drawing_checked(self):
        import sys
        from tests.test_drawings import draw_into
        from wayline import drawings, tickets
        from wayline.project import policy_for
        [identifier] = drawings.open_drawings(self.project, drawings.RUN_END)
        ticket = {fields["id"]: fields for fields in tickets.read_tickets(self.project)}[identifier]
        worktree = self.temp / "worktree"
        draw_into(worktree / ticket["touches"][0], self.project)
        return drawings.check(self.project, ticket, worktree, policy=policy_for(self.project), python=sys.executable)

    def tagged(self, found, number):
        from tests.test_builds import TAGGED
        found["results"] = found["results"] + "\n\n" + TAGGED
        return found

    def test_a_tag_naming_the_first_run_resolves_to_its_bytes_and_the_drawing_and_the_paper_read_pass(self):
        """The ticket's headline: a run registers a file, a later integration changes it, a `res` tag naming the first
        run still resolves to the first run's bytes, and the drawing and the paper's read pass on it."""
        from tests.test_builds import CLAIM, TAGGED, Verifier
        from wayline import builds
        self.assertEqual(provenance.run_bytes(self.project, "t2-a1", PATH), self.FIRST)
        self.assertEqual(provenance.lint_passages(self.project, [{"id": "P1", "by": "t6-a1", "text": TAGGED}], {}).problems, [])
        self.assertEqual(numbers.check([{"text": TAGGED, "provenance": []}], numbers.reader(self.project),
                                       read_run=provenance.run_reader(self.project)).unmatched, [], "0.12 is the first run's rmse")
        checked = self.drawing_checked()
        self.assertTrue(checked.passed, checked.tail())
        verifier = Verifier()
        outcome = self.take(verifier, change=self.tagged)
        self.assertEqual(outcome["outcome"], "passed")
        pinned = "git show %s:%s" % (self.first, PATH)
        [read] = [prompt for prompt in verifier.prompts if builds.READ_QUESTION in prompt]
        [claim] = [prompt for prompt in verifier.prompts if CLAIM in prompt]
        for prompt in (read, claim):
            self.assertIn("# What you are told", prompt)
            self.assertIn("`{res:t2-a1/%s#rmse}` pins the bytes run t2-a1 registered" % PATH, prompt)
            self.assertIn("the file at `%s` now is run t5-a1's" % PATH, prompt)
            self.assertIn(pinned, prompt)


def reading_case():
    from tests.test_paper_reading import ReadingCase
    return ReadingCase


class ReadingViewTest(reading_case()):
    """The reading view shows what a `res` tag's locator holds in its run's bytes after a later run changed the file."""

    def test_the_tag_holds_the_first_runs_value_and_opens_no_later_file(self):
        from tests import reading_fixture as fixture
        git(self.project, "init", "-q")
        base = commit_file(self.project, "tests/test_train.py", (self.project / "tests" / "test_train.py").read_bytes(), "t3-a1")
        changed = (self.project / "tests" / "test_train.py").read_text(encoding="utf-8").replace(fixture.BASE_AUROC, "0.8411")
        commit_file(self.project, "tests/test_train.py", changed.encode("utf-8"), "t40-a1 moves the pinned value")
        provenance.follow_integration(self.book, base, git(self.project, "rev-parse", "HEAD"), "t40-a1", 40)
        [tag] = [tag for tag in self.sentence(fixture.PINNED)["tags"] if tag["tag"] == "res:t3-a1/tests/test_train.py#BASE_AUROC"]
        self.assertEqual((tag["held"], tag["values"], tag["problem"]), (["BASE_AUROC = %s" % fixture.BASE_AUROC], [float(fixture.BASE_AUROC)], None))
        self.assertIsNone(tag["open"], "the file at the path now is run t40-a1's")


class IntegrationTest(ProjectTestCase):
    """The conductor's integration follows the manifest: a ticket whose branch changes a file an earlier run registered."""

    def test_the_integrating_run_registers_the_changed_file_and_the_earlier_runs_bytes_stay(self):
        import io
        import shutil
        from tests.test_conductor import ONE_TICKET, done, drive, hold_the_ladder, patch
        from wayline import worker
        from wayline.conductor import Conductor
        project = self.temp / "one-ticket"
        shutil.copytree(ONE_TICKET, project)
        projects.init_project(project)
        hold_the_ladder(self)
        ledger = Ledger(project)
        earlier = commit_file(project, "hello.txt", b"an earlier run's line\n", "t9-a1 writes hello.txt")
        provenance.register_artifact(ledger, "hello.txt", None, "t9-a1", 9)
        with worker.use_fake() as fake:
            fake.script(done(1), patch=patch(), ticket="1", role="coder")
            drive(Conductor(project, out=io.StringIO()))
        integrated = [event["payload"]["commit"] for event in ledger.read_events()[0] if event["event"] == "integrated"]
        self.assertEqual(len(integrated), 1)
        entries = [(entry["run_id"], entry.get("commit")) for entry in provenance.read_manifest(ledger)["entries"]
                   if entry["path"] == "hello.txt"]
        self.assertEqual(entries, [("t9-a1", earlier), ("t1-a1", integrated[0])])
        self.assertEqual(provenance.run_bytes(project, "t9-a1", "hello.txt"), b"an earlier run's line\n")
        self.assertEqual(provenance.run_bytes(project, "t1-a1", "hello.txt"), (project / "hello.txt").read_bytes())


class CitationTest(FollowCase):
    """A citation of a run's file resolves against that run's bytes, never the working tree's."""

    def setUp(self):
        super().setUp()
        from wayline import sections
        sections.file_finding(self.ledger, {"id": "t2-a1-f1", "ticket": 2, "text": "The loss sits at 0.25.",
                                            "provenance": [PATH + "#loss"], "negative": False, "heading": "AUROC"})
        self.integrate()
        sections.file_finding(self.ledger, {"id": "t5-a1-f1", "ticket": 5, "text": "The loss rises to 0.31.",
                                            "provenance": [PATH + "#loss"], "negative": False, "heading": "AUROC"})

    def test_each_finding_is_tagged_with_the_run_whose_bytes_it_was_filed_against(self):
        manifest = provenance.read_manifest(self.ledger)
        tags = {finding["id"]: provenance.finding_tags(finding, manifest) for finding in provenance.read_findings(self.ledger)}
        self.assertEqual(tags, {"t2-a1-f1": ["res:t2-a1/%s#loss" % PATH], "t5-a1-f1": ["res:t5-a1/%s#loss" % PATH]})

    def test_the_linter_resolves_a_tag_naming_either_run(self):
        items = [{"id": "P1", "by": "t6-a1", "text": "The loss sat at 0.25 {res:t2-a1/%s#loss}." % PATH},
                 {"id": "P2", "by": "t6-a1", "text": "It rose to 0.31 {res:t5-a1/%s#loss}." % PATH}]
        found = provenance.lint_passages(self.project, items, {})
        self.assertEqual([problem for problem in found.problems if problem["tag"]], [])

    def test_the_numbers_check_reads_the_first_runs_bytes_for_its_tag(self):
        findings = [{"text": "The loss sat at 0.25 {res:t2-a1/%s#loss}." % PATH, "provenance": []},
                    {"text": "It rose to 0.31 {res:t5-a1/%s#loss}." % PATH, "provenance": []},
                    {"text": "It sat at 0.31 {res:t2-a1/%s#loss}." % PATH, "provenance": []}]
        outcome = numbers.check(findings, numbers.reader(self.project), read_run=provenance.run_reader(self.project))
        self.assertEqual([sentence.unmatched for sentence in outcome.sentences], [[], [], ["0.31"]])
