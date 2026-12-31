"""A role's protocol names only verbs its allowlist permits (ticket 147; Implementation Decisions 4 and 17).

A worker runs under `dontAsk`, so a `wayline` command its sidecar does not allow is refused. Each `wayline <verb>`
in backticks in a role's protocol (`prompts/roles/<role>.md`) or agent file (`roles/<role>/agent.md`) must match an
`allowed_tools` rule of that role's sidecar, unless it is listed in `NO_INSTRUCTION` with the reason.
"""

import fnmatch
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MENTION = re.compile(r"`(wayline [a-z][^`]*)`")

# (file, command) -> why the mention is no instruction to the role. A new mention is a decision, not an oversight.
NO_INSTRUCTION = {
    ("prompts/roles/planner.md", "wayline docs build"):
        "says how the harness accepts a `docs` ticket; the planner never runs it",
    ("roles/shape-classifier/agent.md", "wayline figures build-index"):
        "names the command that launched the session; the classifier only reads what it crawled",
}


def command_of(text):
    """The words of a mention up to its first placeholder, option, or quote: `wayline tools run <name> -- x` is `wayline tools run`."""
    words = []
    for word in text.split():
        if word[0] in "<-\"'[" or word == "--":
            break
        words.append(word)
    return " ".join(words)


def permitted(command, rules):
    for rule in rules:
        if not (rule.startswith("Bash(") and rule.endswith(")")):
            continue
        pattern = rule[5:-1]
        if fnmatch.fnmatchcase(command, pattern) or fnmatch.fnmatchcase(command + " x", pattern):
            return True
    return False


class RoleVerbs(unittest.TestCase):
    def mentions(self):
        for sidecar in sorted((ROOT / "roles").glob("*/wayline.json")):
            role = sidecar.parent.name
            rules = json.loads(sidecar.read_text())["allowed_tools"]
            for relative in (f"prompts/roles/{role}.md", f"roles/{role}/agent.md"):
                path = ROOT / relative
                if not path.exists():
                    continue
                for found in MENTION.findall(path.read_text()):
                    yield role, relative, command_of(found), rules

    def test_every_verb_a_role_is_told_to_run_is_allowed(self):
        refused = [f"{role}: {relative} names `{command}`" for role, relative, command, rules in self.mentions()
                   if (relative, command) not in NO_INSTRUCTION and not permitted(command, rules)]
        self.assertEqual([], refused)

    def test_every_exception_still_names_its_command(self):
        seen = {(relative, command) for _, relative, command, _ in self.mentions()}
        self.assertEqual([], sorted(set(NO_INSTRUCTION) - seen), "an exception no mention needs any more is deleted")

    def test_a_worker_may_not_install_a_tool_itself(self):
        for role in ("coder", "experimenter", "plotter"):
            rules = json.loads((ROOT / "roles" / role / "wayline.json").read_text())["allowed_tools"]
            self.assertFalse(permitted("wayline tools install", rules), role)
        for role, command in (("coder", "wayline tools run"), ("coder", "wayline tools package"),
                              ("experimenter", "wayline tools package")):
            rules = json.loads((ROOT / "roles" / role / "wayline.json").read_text())["allowed_tools"]
            self.assertTrue(permitted(command, rules), (role, command))

    def test_the_coder_has_no_ruff_rule(self):
        rules = json.loads((ROOT / "roles" / "coder" / "wayline.json").read_text())["allowed_tools"]
        self.assertNotIn("Bash(ruff *)", rules)
        self.assertNotIn("Bash(ruff *)", (ROOT / ".scratch/wayline/spec.md").read_text().split("**Tool restriction per role**")[1].split("\n")[0])


if __name__ == "__main__":
    unittest.main()
