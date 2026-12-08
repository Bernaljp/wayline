"""The manifest follows a changed artifact (Implementation Decisions 2, 9, 17; ticket 138).

On the toy's live run (ticket 122) code tickets kept editing files earlier runs had registered, the manifest kept the old
hashes, and from then on a drawing's provenance, a redrawing at the paper order, and the paper's independent read all
failed on files that had only moved on. The seams: the conductor's integration (`_integrate`, keep-if-better's revert)
driven with the fake worker; `provenance.register_artifact`, `follow_integration`, and `drop_reverted_run` over a temporary
project with its own git history; and what reads a run's file through the manifest: `run_bytes`, the linter
(`lint_passages`), the numbers check and its verifier, a finding's tags, a drawing's brief and acceptance
(`drawings.brief`, `drawings.check`), the reading view, a stale result's re-run (`paper_code.moved_numbers`), and the
paper's builds (`builds.gate`: the independent read and the sampled claim verdicts), every session faked at the launcher.
"""

import io
import json
import re
import shutil
import subprocess
import sys
from unittest import mock

from tests.projects import ProjectTestCase
from wayline import numbers, provenance, tickets, worker
from wayline import project as projects
from wayline.ledger import Ledger
from wayline.worker import Envelope, Patch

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


def passing(text="The artifacts carry it."):
    return Envelope(structured_output={"pass": True, "findings": [], "question_limit": text})


def failing(text, locator):
    return Envelope(structured_output={"pass": False, "findings": [{"text": text, "locator": locator, "severity": "blocker"}],
                                       "question_limit": "the claim as tagged"})


def pinned_read(prompt, cwd):
    """What a reader told about a pinned tag reads: the `git show` the prompt names, run where the session runs."""
    found = re.search(r"`git show ([0-9a-f]{40}):([^`]+)`", prompt)
    return git(cwd, "show", "%s:%s" % found.groups()) if found else None


def draw_pinned(folder, project, source):
    """`tests.test_drawings.draw_into`, its generator reading `source` (project-relative) and its draft naming it as input."""
    from tests import test_drawings
    generator = test_drawings.GENERATOR.replace('os.path.join(ROOT, "results", "summary.json")', "os.path.join(ROOT, %r)" % source)
    with mock.patch.object(test_drawings, "GENERATOR", generator):
        test_drawings.draw_into(folder, project)
    from wayline import drawings
    draft = folder / drawings.DRAFT
    draft.write_text(draft.read_text(encoding="utf-8").replace(PATH, source), encoding="utf-8")
    return json.loads((folder / "numbers.json").read_text(encoding="utf-8"))


def drawing_for(project, finding_id):
    """The drawing ticket opened at the run's end over the result holding `finding_id`."""
    from wayline import drawings, results
    held = {finding.get("id"): result.id for result in results.read_results(project) for finding in result.findings}
    opened = drawings.open_drawings(project, drawings.RUN_END)
    fields = {item["id"]: item for item in tickets.read_tickets(project)}
    [ticket] = [fields[identifier] for identifier in opened if drawings.drawing_of(fields[identifier])[0] == held[finding_id]]
    return ticket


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

    def test_a_reverted_change_takes_its_entries_with_it(self):
        base, commit, _ = self.integrate()
        git(self.project, "revert", "--no-edit", "%s..%s" % (base, commit))
        self.assertEqual(provenance.drop_reverted_run(self.ledger, "%s..%s" % (base, commit), "t5-a1"), [PATH])
        self.assertEqual([run for run, _, _ in self.entries()], ["t2-a1"])
        self.assertEqual(provenance.run_bytes(self.project, "t2-a1", PATH), OLD)


class CommitlessTest(ProjectTestCase):
    """A manifest made before entries recorded their commit, whose file later moved on with no run registering it again:
    the toy's four files. The run's bytes are found in the path's history when they are read; nothing is migrated."""

    def setUp(self):
        super().setUp()
        self.project = self.temp / "commitless-project"
        projects.init_project(self.project, harness_root=self.fake_harness(), git=True)
        self.ledger = Ledger(self.project)
        (self.project / "results").mkdir(exist_ok=True)
        (self.project / PATH).write_bytes(OLD)
        provenance.register_artifact(self.ledger, PATH, None, "t2-a1", 2)  # before git tracked it: no commit
        self.first = commit_file(self.project, PATH, OLD, "t2-a1's summary")
        commit_file(self.project, "other.txt", b"an unrelated change\n", "t3-a1 writes something else")
        commit_file(self.project, PATH, NEW, "t5-a1 moves the summary on, and nothing registers it")

    def test_the_runs_bytes_are_read_from_the_paths_history_and_the_manifest_is_not_rewritten(self):
        before = (self.project / "research" / "manifest.json").read_text(encoding="utf-8")
        self.assertNotIn("commit", before)
        self.assertEqual(provenance.run_bytes(self.project, "t2-a1", PATH), OLD)
        self.assertEqual(provenance.locate_run(self.project, "t2-a1", PATH).commit, self.first)
        self.assertEqual((self.project / "research" / "manifest.json").read_text(encoding="utf-8"), before)

    def test_a_verdict_is_told_the_commit_the_history_holds_them_at(self):
        note = provenance.pinned_note(self.project, "The loss sat at 0.25 {res:t2-a1/%s#loss}." % PATH)
        self.assertIn("pins the bytes run t2-a1 registered, at commit %s: read them with `git show %s:%s`" % (self.first, self.first, PATH),
                      note)
        self.assertIn("the file at `%s` now holds bytes no run registered" % PATH, note)

    def test_a_drawing_of_the_first_runs_file_reads_its_pinned_copy_and_passes(self):
        from tests.test_results import file
        from wayline import drawings
        from wayline.project import policy_for
        file(self.ledger, "t2-a1-f1", "The loss sits at 0.25.", "The loss", provenance=(PATH + "#loss",))
        ticket = drawing_for(self.project, "t2-a1-f1")
        copy = "research/.cache/runs/t2-a1/%s" % PATH
        self.assertIn("as run t2-a1 registered it; a later run changed the file, so read these bytes at `%s`" % copy,
                      drawings.brief(self.project, ticket))
        self.assertEqual((self.project / copy).read_bytes(), OLD)
        worktree = self.temp / "worktree"
        shipped = draw_pinned(worktree / ticket["touches"][0], self.project, copy)
        self.assertEqual(shipped["loss"], 0.25, "the script read the first run's bytes")
        checked = drawings.check(self.project, ticket, worktree, policy=policy_for(self.project), python=sys.executable)
        self.assertTrue(checked.passed, checked.tail())
        details = [outcome["detail"] for item in checked.items for outcome in item["checks"] if outcome["id"] == "provenance"]
        self.assertIn("%s as run t2-a1 registered it" % PATH, details[0])

    def test_bytes_git_never_tracked_are_said_to_be_nowhere(self):
        (self.project / "results" / "other.json").write_bytes(b'{"loss": 0.4}\n')
        provenance.register_artifact(self.ledger, "results/other.json", None, "t2-a1", 2)
        (self.project / "results" / "other.json").write_bytes(b'{"loss": 0.5}\n')
        note = provenance.pinned_note(self.project, "The loss sat at 0.4 {res:t2-a1/results/other.json#loss}.")
        self.assertIn("pins bytes run t2-a1 registered that no commit in `results/other.json`'s history holds (git never "
                      "tracked them)", note)
        self.assertIsNone(provenance.run_bytes(self.project, "t2-a1", "results/other.json"))


class DrawingTest(FollowCase):
    """A drawing that reads a file a later integration changed passes on the run whose bytes it holds now."""

    def draw_and_check(self):
        from tests.test_drawings import draw_into
        from tests.test_results import file
        from wayline import drawings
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


class CitationTest(FollowCase):
    """A `res` tag resolves against the bytes of the run it names, never the working tree's."""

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

    def test_a_stale_results_re_run_reads_the_runs_own_bytes_before_and_sees_the_number_move(self):
        from wayline import paper_code
        worktree = self.temp / "rerun"
        (worktree / "results").mkdir(parents=True)
        (worktree / PATH).write_bytes(b'{"auroc": 0.71, "loss": 0.40}\n')
        [first] = [finding for finding in provenance.read_findings(self.ledger) if finding["id"] == "t2-a1-f1"]
        moved = paper_code.moved_numbers(self.project, worktree, [first], [PATH])
        self.assertEqual(moved, [{"finding": "t2-a1-f1", "sentence": "The loss sits at 0.25.", "numbers": ["0.25"]}],
                         "0.25 was the run's value, which the re-run's 0.40 no longer holds")


class WorktreeVerifierTest(FollowCase):
    """At an acceptance the numbers verifier opens the worktree's file: when the attempt itself changed a file an earlier
    run registered, it is told which bytes the earlier run's tag pins, though `main` still holds them."""

    def test_the_verifier_is_told_against_the_worktree_file_it_is_handed(self):
        worktree = self.temp / "worktree"
        (worktree / "results").mkdir(parents=True)
        (worktree / PATH).write_bytes(NEW)
        sentence = "The loss sat at 0.31 {res:t2-a1/%s#loss}." % PATH
        outcome = numbers.check([{"text": sentence, "provenance": []}], numbers.reader(worktree, self.project),
                                own_run="t6-a1", read_run=provenance.run_reader(self.project, roots=[worktree, self.project]))
        self.assertEqual([found.unmatched for found in outcome.sentences], [["0.31"]], "0.25 is what run t2-a1 registered")
        with worker.use_fake() as fake:
            fake.script(failing("The run's file holds 0.25.", PATH + "#loss"), role="verifier")
            numbers.judge(self.project, outcome, ticket=6, author_model="claude-opus-5-5", cwd=worktree)
            prompt = fake.calls[0].request.prompt
        self.assertIn("`{res:t2-a1/%s#loss}` pins the bytes run t2-a1 registered, at commit %s" % (PATH, self.first), prompt)
        self.assertIn("the file at `%s` now holds bytes no run registered" % PATH, prompt)
        self.assertEqual(json.loads(pinned_read(prompt, self.project))["loss"], 0.25)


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


# --- the conductor --------------------------------------------------------------------------------------------------------

SUMMARY_TICKET = """---
id: %(id)d
title: %(title)s
kind: code
difficulty: %(difficulty)d
status: open
blocked_by: %(blocked)s
touches: [summary.json]
role: coder
skills: []
outputs: [summary.json]
acceptance:
  machine: ["test -f summary.json"]
  quality: []
context_pack: [research/INTAKE.md]
origin: research/INTAKE.md#the-intent
proposed_by: planner
demo: "`summary.json` is on main."
---

## Demo

`summary.json` is on `main`.
"""


class TwoRunsTest(ProjectTestCase):
    """The ticket's headline, through the real integration of both runs: run t1-a1 writes `summary.json` and files a
    finding on it, run t2-a1's integration changes the file, and then a drawing of the first run's finding and the paper's
    read of a tag naming the first run read the first run's bytes and pass."""

    def setUp(self):
        super().setUp()
        from tests.test_conductor import ONE_TICKET, done, drive, hold_the_ladder
        from wayline.conductor import Conductor
        self.project = self.temp / "two-runs"
        shutil.copytree(ONE_TICKET, self.project)
        folder = tickets.tickets_dir(self.project)
        (folder / "01-write-the-hello-file.md").unlink()
        (folder / "01-write-the-summary.md").write_text(SUMMARY_TICKET % {"id": 1, "title": "Write the summary", "blocked": "[]", "difficulty": 1},
                                                        encoding="utf-8")
        (folder / "02-move-the-loss.md").write_text(SUMMARY_TICKET % {"id": 2, "title": "Move the loss", "blocked": "[1]", "difficulty": 3},
                                                    encoding="utf-8")
        projects.init_project(self.project)
        hold_the_ladder(self)
        self.ledger = Ledger(self.project)
        with worker.use_fake() as fake:
            fake.script(done(1, outputs_written=["summary.json"], findings=[
                {"text": "The loss sits at 0.25.", "provenance": "summary.json#loss"}]),
                patch=Patch({"summary.json": OLD.decode()}, "ticket 1: write the summary"), ticket="1", role="coder")
            fake.script(done(2, outputs_written=["summary.json"], findings=[
                {"text": "The loss rises to 0.31.", "provenance": "summary.json#loss"},
                {"text": "Before the change it sat at 0.25 {res:t1-a1/summary.json#loss}.", "provenance": "summary.json#loss"}]),
                patch=Patch({"summary.json": NEW.decode()}, "ticket 2: move the loss"), ticket="2", role="coder")
            for _ in range(3):  # ticket 2's Type-B verdicts, at difficulty 3
                fake.script(respond=lambda request, message: passing(), role="verifier")
            drive(Conductor(self.project, out=io.StringIO()))
            self.verdict_prompts = [call.request.prompt for call in fake.calls if call.request.role == "verifier"]
        self.integrated = {event["payload"]["ticket"]: event["payload"]["commit"] for event in self.ledger.read_events()[0]
                           if event["event"] == "integrated"}

    def test_both_runs_keep_their_entries_and_the_first_runs_bytes_stay_readable(self):
        entries = [(entry["run_id"], entry.get("commit")) for entry in provenance.read_manifest(self.ledger)["entries"]
                   if entry["path"] == "summary.json"]
        self.assertEqual(entries, [("t1-a1", self.integrated[1]), ("t2-a1", self.integrated[2])])
        self.assertEqual(provenance.run_bytes(self.project, "t1-a1", "summary.json"), OLD)
        self.assertEqual((self.project / "summary.json").read_bytes(), NEW)

    def test_the_later_tickets_verdict_is_told_which_bytes_its_tag_naming_the_first_run_pins(self):
        self.assertTrue(self.verdict_prompts, "ticket 2 earned a Type-B verdict")
        for prompt in self.verdict_prompts:
            self.assertIn("`{res:t1-a1/summary.json#loss}` pins the bytes run t1-a1 registered, at commit %s" % self.integrated[1],
                          prompt)
            self.assertIn("the file at `summary.json` now holds run t2-a1's bytes", prompt)

    def test_the_general_reports_kill_argument_is_told_too(self):
        from wayline import run_end
        sentence = "Before the change the loss sat at 0.25 {res:t1-a1/summary.json#loss}."
        self.ledger.write_markdown("REPORT.md", "# The general report\n\n%s\n" % sentence)
        self.ledger.write_json(provenance.CLAIMS_CACHE, {"schema_version": 1, "classes": {provenance.sentence_hash(sentence): provenance.CLAIM}})
        with worker.use_fake() as fake:
            for _ in range(2):
                fake.script(respond=lambda request, message: passing(), role="verifier")
            self.assertTrue(run_end.kill_argument(self.project, fall_back=False).passed)
            prompts = [call.request.prompt for call in fake.calls]
        self.assertEqual(len(prompts), 2, "the memo and its adjudication")
        for prompt in prompts:
            self.assertIn("`{res:t1-a1/summary.json#loss}` pins the bytes run t1-a1 registered, at commit %s" % self.integrated[1],
                          prompt)

    def test_a_drawing_of_the_first_runs_finding_reads_its_bytes_and_passes(self):
        from wayline import drawings
        from wayline.project import policy_for
        ticket = drawing_for(self.project, "t1-a1-f1")
        copy = "research/.cache/runs/t1-a1/summary.json"
        self.assertIn("read these bytes at `%s`" % copy, drawings.brief(self.project, ticket))
        worktree = self.temp / "worktree"
        shipped = draw_pinned(worktree / ticket["touches"][0], self.project, copy)
        self.assertEqual(shipped["loss"], 0.25, "the plot was drawn from the first run's bytes, not the file's 0.31")
        checked = drawings.check(self.project, ticket, worktree, policy=policy_for(self.project), python=sys.executable)
        self.assertTrue(checked.passed, checked.tail())
        details = [outcome["detail"] for item in checked.items for outcome in item["checks"] if outcome["id"] == "provenance"]
        self.assertTrue(details and all("summary.json as run t1-a1 registered it" in detail for detail in details), details)

    def test_the_papers_read_of_a_tag_naming_the_first_run_reads_its_bytes_and_passes(self):
        from wayline import builds
        sentence = "The loss sat at 0.25 {res:t1-a1/summary.json#loss}."
        self.ledger.write_markdown("paper/results.md", "## Results {#R1}\n\n%s\n" % sentence)
        cache = {provenance.sentence_hash(sentence): provenance.CLAIM}
        self.ledger.write_json(provenance.CLAIMS_CACHE, {"schema_version": 1, "classes": cache})
        read = []

        def reader(request, message):
            """A session that reads what its prompt pins and passes only on the first run's 0.25."""
            held = pinned_read(request.prompt, self.project)
            read.append(held)
            loss = json.loads(held)["loss"] if held else None
            return passing() if loss == 0.25 else failing("The tag's file holds %s." % loss, "summary.json#loss")

        with worker.use_fake() as fake:
            for _ in range(4):
                fake.script(respond=reader, role="verifier")
            found = builds.gate(self.project, {"version": 1}, 1, classifier=lambda texts: cache)
            prompts = [call.request.prompt for call in fake.calls]
        self.assertEqual([entry["gate"] for entry in found], [builds.KILL, builds.READ, builds.SAMPLED])
        self.assertTrue(all(entry["pass"] for entry in found), found)
        [read_prompt] = [prompt for prompt in prompts if builds.READ_QUESTION in prompt]
        self.assertIn("`{res:t1-a1/summary.json#loss}` pins the bytes run t1-a1 registered, at commit %s" % self.integrated[1],
                      read_prompt)
        self.assertIn("the file at `summary.json` now holds run t2-a1's bytes", read_prompt)
        self.assertTrue(any(provenance.CLAIM_QUESTION.split("\n")[0] in prompt for prompt in prompts), "a claim verdict was sampled")
        self.assertEqual(set(read), {OLD.decode().strip()}, "every session read the first run's bytes")
        self.assertEqual(len(read), len(prompts))


class IntegrationTest(ProjectTestCase):
    """One integration over a file an earlier run registered."""

    def test_the_integrating_run_registers_the_changed_file_and_the_earlier_runs_bytes_stay(self):
        from tests.test_conductor import ONE_TICKET, done, drive, hold_the_ladder, patch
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


def jobs_goal_case():
    from tests.test_keep_if_better import JobsGoalCase
    return JobsGoalCase


class DiscardRevertTest(jobs_goal_case()):
    """Keep-if-better discards a change whose branch reached `main` before its jobs ran: the conductor reverts it on `main`
    and the entry its integration gave the file it changed goes with it, the earlier run's entry the latest again."""

    def test_the_reverted_runs_entry_is_dropped_and_the_earlier_runs_stays(self):
        earlier = commit_file(self.project, "sweep/plan.md", b"an earlier plan\n", "t9-a1 writes the plan")
        provenance.register_artifact(self.ledger, "sweep/plan.md", None, "t9-a1", 9)
        self.prior(0.86)
        self.run_sweep(script=self.plain_jobs)
        self.assertIn("ticket 1: discarded by keep-if-better", self.git("log", "--format=%s", "main"))
        entries = [(entry["run_id"], entry.get("commit")) for entry in provenance.read_manifest(self.ledger)["entries"]
                   if entry["path"] == "sweep/plan.md"]
        self.assertEqual(entries, [("t9-a1", earlier)])
        self.assertEqual((self.project / "sweep" / "plan.md").read_bytes(), b"an earlier plan\n")


def build_case():
    from tests.test_builds import BuildCase
    return BuildCase


class PaperBuildTest(build_case()):
    """`tests.test_builds.BuildCase` over a project whose summary, registered by run t2-a1 before git tracked it, a later
    integration changed: a whole paper build passes, its read and its claim verdict told which bytes the tag pins."""

    def test_the_read_and_the_claim_verdict_are_told_the_first_runs_commit(self):
        from tests.test_builds import CLAIM, TAGGED, Verifier
        git(self.project, "init", "-q")
        first = commit_file(self.project, PATH, (self.project / PATH).read_bytes(), "t2-a1's summary")
        commit_file(self.project, PATH, b'{"rmse": 0.30, "error": 0.3}\n', "t5-a1 changes the summary")
        provenance.follow_integration(self.ledger, first, git(self.project, "rev-parse", "HEAD"), "t5-a1", 5)

        def tagged(found, number):
            found["results"] = found["results"] + "\n\n" + TAGGED
            return found

        verifier = Verifier()
        self.assertEqual(self.take(verifier, change=tagged)["outcome"], "passed")
        for question in (CLAIM, "Would a reader find the paper's claims"):
            [prompt] = [prompt for prompt in verifier.prompts if question in prompt]
            self.assertIn("`{res:t2-a1/%s#rmse}` pins the bytes run t2-a1 registered, at commit %s" % (PATH, first), prompt)
            self.assertIn("the file at `%s` now holds run t5-a1's bytes" % PATH, prompt)
