"""Setup's answers through the routed verbs (Implementation Decision 17, the setup conversation; decision 1; ticket 126).

A session in the project runs under `dontAsk` with `Bash(wayline *)` (the setup fixture's launch), and the dashboard's
chat with one `Bash(wayline <verb>:*)` per verb the routing table lets it run (`chat.allowed_tools`). Under either, a
command reaches the shell only when it is one plain command a rule admits: on the toy's live setup (ticket 122) the
skill's heredocs were refused, the session fell back to `Write` and then to the owner, and setup's seventh and eighth
answers could not be recorded at all. What is checked here is every command the skill and its reference files name,
run through those rules as `dontAsk` reads them, and, in the chat, through the command's own guard (`chat.refusal`).

`admits` is a conservative reading of Claude Code's matching, the one a probe on 2026-12-08 (Claude Code 2.1.339)
agreed with: a heredoc is refused under `dontAsk`, and a single `wayline` command whose words start with a rule's
words runs, its JSON argument in single quotes included. A pipe, a chain, a redirection, or a substitution is
treated as refused here even where Claude Code would admit it (`echo '{}' | wayline ...` ran in the probe), so a
command that passes these tests runs under any reading.
"""

import re
import shlex
import unittest

from tests.paths import HARNESS_ROOT
from wayline import chat

SKILL = HARNESS_ROOT / "skills" / "wayline"
SETUP_RULES = ["Bash(wayline *)"]   # the setup fixture's launch, and ticket 122's session
PLACEHOLDER = re.compile(r"<[^<>\s][^<>]*>")
ALTERNATIVES = re.compile(r"(?<![\w'\"])([\w.=-]+)(?:\|[\w.=-]+)+(?![\w'\"])")  # `auto|ask|wait` in a spelled form


def _compound(command):
    """Why `command` is no single plain command, or None: a heredoc, a pipe, a chain, a redirection, a substitution,
    or a line break, each outside quotes."""
    single = double = False
    index = 0
    while index < len(command):
        char = command[index]
        if char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
        elif char == "\\" and not single:
            index += 1
        elif not single and (char == "`" or command.startswith("$(", index)):
            return "a substitution"
        elif not single and not double:
            if command.startswith("<<", index):
                return "a heredoc"
            if char in "|;&":
                return "a pipe or a chain"
            if char in "<>":
                return "a redirection"
            if char == "\n":
                return "a line break between commands"
        index += 1
    if single or double:
        return "an unclosed quote"
    return None


def _rule_words(rule):
    match = re.fullmatch(r"Bash\((.*?)(?::\*| \*)?\)", rule)
    return shlex.split(match.group(1)) if match else None


def _matches(rule, words):
    wanted = _rule_words(rule)
    return wanted is not None and words[:len(wanted)] == wanted


def admits(command, allowed, denied=()):
    """Whether `dontAsk` with `allowed` and `denied` runs `command`, read conservatively (above): `(ok, why)`."""
    why = _compound(command)
    if why:
        return False, why
    words = shlex.split(command)
    if any(_matches(rule, words) for rule in denied):
        return False, "a deny rule names it"
    if not any(_matches(rule, words) for rule in allowed):
        return False, "no allow rule names it"
    return True, None


def named_commands(text):
    """Every `wayline ...` command a skill file names, as a session would run it: each fenced block whole, as written, and
    each in backticks as prose spells a form, on one line with the first of each `a|b` choice."""
    found = []
    for command in re.findall(r"`wayline ([^`]+)`", text):
        command = PLACEHOLDER.sub("x", " ".join(command.split()))
        found.append("wayline " + ALTERNATIVES.sub(lambda match: match.group(1), command))
    found += [block.strip() for block in re.findall(r"```(?:bash)?\n(.*?)```", text, re.S) if block.strip().startswith("wayline ")]
    return found


def runnable(command):
    """A named command with each `<placeholder>` left in it filled."""
    return PLACEHOLDER.sub("x", command)


class TheRulesAsReadTest(unittest.TestCase):
    """The reading of `dontAsk` the checks below rely on, held to what the live setup and the probe showed."""

    def test_a_heredoc_is_refused_and_an_inline_json_argument_runs(self):
        self.assertFalse(admits("wayline ticket add - --project . <<'EOF'\n{}\nEOF", SETUP_RULES)[0])
        self.assertTrue(admits("wayline ticket add '{\"title\": \"the owner\\u0027s export\"}' --project .", SETUP_RULES)[0])
        self.assertTrue(admits("wayline intake --from '{\"intent\": \"a; b & c | d > e\"}' --project .", SETUP_RULES)[0])

    def test_a_bare_apostrophe_in_the_json_breaks_the_quoting_and_is_refused(self):
        """The live check's first try: the owner's "I'd" written raw inside the single quotes, refused under `dontAsk`."""
        self.assertFalse(admits("wayline ticket add '{\"origin\": \"I'd like a CSV\"}' --project .", SETUP_RULES)[0])
        self.assertTrue(admits("wayline ticket add '{\"origin\": \"I\\u0027d like a CSV\"}' --project .", SETUP_RULES)[0])

    def test_a_chain_a_pipe_and_a_redirection_are_treated_as_refused(self):
        for command in ("wayline status; wayline review", "echo '{}' | wayline ticket add -", "wayline status > out.txt",
                        "wayline objective add \"$(cat q.txt)\""):
            with self.subTest(command=command):
                self.assertFalse(admits(command, SETUP_RULES)[0])

    def test_a_chat_rule_admits_its_verb_alone_and_a_deny_rule_wins(self):
        allowed, denied = ["Bash(wayline ticket add:*)"], ["Bash(wayline switch --stop-when:*)"]
        self.assertTrue(admits("wayline ticket add '{}' --project .", allowed, denied)[0])
        self.assertFalse(admits("wayline tick", allowed, denied)[0])
        self.assertFalse(admits("wayline switch --stop-when objectives", allowed + ["Bash(wayline switch:*)"], denied)[0])


class EveryNamedCommandRunsTest(unittest.TestCase):
    """Ticket 126: no step of setup, nor any record the conversation makes after it, needs a heredoc, `Write`, or `Edit`."""

    @classmethod
    def setUpClass(cls):
        cls.allowed, cls.denied = chat.allowed_tools(), chat.denied_tools()
        cls.confirmed = chat.confirmed_commands()
        cls.files = {path.name: path.read_text(encoding="utf-8") for path in sorted(SKILL.glob("*.md"))}

    def test_no_skill_file_names_a_heredoc(self):
        for name, text in self.files.items():
            with self.subTest(file=name):
                self.assertNotIn("<<", text)

    def test_the_setup_reference_names_its_commands(self):
        self.assertGreater(len(named_commands(self.files["setup.md"])), 40)

    def test_every_command_runs_under_the_setup_sessions_rules(self):
        for name, text in self.files.items():
            for command in named_commands(text):
                with self.subTest(file=name, command=command):
                    ok, why = admits(runnable(command), SETUP_RULES)
                    self.assertTrue(ok, "`%s` would be refused: %s" % (command, why))

    def test_every_command_runs_in_the_chat_or_is_a_card_the_owner_confirms(self):
        for name, text in self.files.items():
            for command in named_commands(text):
                filled = runnable(command)
                words = shlex.split(filled)[1:]
                with self.subTest(file=name, command=command):
                    ok, why = admits(filled, self.allowed, self.denied)
                    refused = chat.refusal(words + ([] if "--project" in words else ["--project", "."]))
                    if ok:
                        self.assertIsNone(refused, "the chat's tools admit `%s` and its guard refuses it" % command)
                    else:
                        self.assertTrue(refused and "card" in refused,
                                        "`%s` is refused in the chat (%s) and is no card the owner confirms" % (command, why))

    def test_the_drafted_ticket_and_the_paper_order_run_in_the_chat(self):
        for command in ("wayline ticket add '{\"title\": \"Re-cut ticket 30 under src/\"}' --project .", "wayline pause --project .",
                        "wayline switch --code-shape package --code-license MIT --project .",
                        "wayline switch --paper-decider yes --paper-venue arxiv --project .",
                        "wayline paper front '{\"authors\": []}' --project ."):
            with self.subTest(command=command):
                self.assertEqual(admits(command, self.allowed, self.denied), (True, None))
                self.assertIsNone(chat.refusal(shlex.split(command)[1:]))

    def test_making_the_code_repository_public_is_a_card_in_the_chat(self):
        command = "wayline switch --code-visibility public --project ."
        self.assertFalse(admits(command, self.allowed, self.denied)[0])
        self.assertIn("card", chat.refusal(shlex.split(command)[1:]))
        self.assertIn("card", chat.refusal(["switch", "--code-shape", "package", "--code-visibility", "public", "--project", "."]))


class EachSetupAnswerHasItsCommandTest(unittest.TestCase):
    """Each of the ten questions, and the intake's settings before them, names the command that records its answer."""

    @classmethod
    def setUpClass(cls):
        text = (SKILL / "setup.md").read_text(encoding="utf-8")
        parts = re.split(r"^## ", text, flags=re.M)
        cls.sections = {part.splitlines()[0]: named_commands(part) for part in parts[1:]}

    def section(self, number):
        [commands] = [commands for title, commands in self.sections.items() if title.startswith("Setup %d/10" % number)]
        return commands

    def test_the_intake_spec_goes_in_once_as_the_verbs_argument(self):
        [before] = [commands for title, commands in self.sections.items() if title.startswith("Before the first question")]
        self.assertTrue(any(command.startswith("wayline intake --from '{") for command in before), before)

    def test_the_stopping_rule_and_budgets(self):
        commands = self.section(5)
        self.assertTrue(any(command.startswith("wayline switch --stop-when") for command in commands))
        self.assertTrue(any(command.startswith("wayline switch --budget") for command in commands))

    def test_the_code_repository_without_the_intake_spec(self):
        commands = self.section(7)
        self.assertTrue(any(command.startswith("wayline switch --code-shape") for command in commands), commands)
        self.assertFalse(any(command.startswith("wayline intake") for command in commands), commands)

    def test_the_paper_order_without_the_intake_spec(self):
        commands = self.section(8)
        self.assertTrue(any(command.startswith("wayline switch --paper-decider") for command in commands), commands)
        self.assertFalse(any(command.startswith("wayline intake") for command in commands), commands)

    def test_the_front_matter_as_the_verbs_argument(self):
        self.assertTrue(any(command.startswith("wayline paper front '{") for command in self.section(9)))


if __name__ == "__main__":
    unittest.main()
