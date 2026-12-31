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

    def test_pause_paper_front_and_setups_code_and_paper_order_answers_run_in_the_chat(self):
        """Setup's eighth answer (who orders the paper, for which venue) is a record; the paper order itself is a card."""
        for command in ("wayline pause --project .",
                        "wayline switch --code-shape package --code-license MIT --project .",
                        "wayline switch --paper-decider yes --paper-venue arxiv --project .",
                        "wayline paper front '{\"authors\": []}' --project ."):
            with self.subTest(command=command):
                self.assertEqual(admits(command, self.allowed, self.denied), (True, None))
                self.assertIsNone(chat.refusal(shlex.split(command)[1:]))

    def test_taking_over_the_owners_public_repository_is_a_card_in_the_chat(self):
        """`--confirm-public` is the owner's one confirmation (decision 17): a confirm row, so the chat returns a card."""
        self.assertIn("switch --confirm-public", self.confirmed)
        self.assertFalse(admits("wayline switch --confirm-public --code-remote owner/name --project .", self.allowed, self.denied)[0])
        for command in ("wayline switch --confirm-public --code-remote owner/name --project .",
                        "wayline switch --code-remote owner/name --confirm-public --project ."):
            with self.subTest(command=command):  # a deny rule matches by prefix; the command's own guard reads every word
                self.assertIn("card", chat.refusal(shlex.split(command)[1:]))
        self.assertIsNone(chat.refusal(shlex.split("wayline switch --code-remote owner/name --project .")[1:]),
                          "the owner's private repository is no confirmation's")
        self.assertEqual(chat.card_problems({"action": "take_over", "args": {"remote": "owner/name"}, "what": "w", "cost": "c"}), [])
        self.assertTrue(chat.card_problems({"action": "take_over", "args": {"remote": "../x"}, "what": "w", "cost": "c"}))
        self.assertTrue(chat.card_problems({"action": "take_over", "args": {}, "what": "w", "cost": "c"}))

    def test_the_four_verbs_that_do_more_than_record_are_cards_in_the_chat_and_run_in_a_terminal(self):
        for command in ("wayline ticket add '{\"title\": \"Re-cut ticket 30 under src/\"}' --project .", "wayline tools install octave --yes --project .",
                        "wayline switch --autonomy autonomous --project .", "wayline evolve --apply 001-x --project ."):
            with self.subTest(command=command):
                self.assertFalse(admits(command, self.allowed, self.denied)[0])
                self.assertIn("card", chat.refusal(shlex.split(command)[1:]))
                self.assertTrue(admits(command, SETUP_RULES)[0], "a conversation in a terminal runs it on the owner's yes")
        for command in ("wayline tools needs --project .", "wayline evolve --project .", "wayline switch --fallback ask --project ."):
            with self.subTest(command=command):
                self.assertEqual(admits(command, self.allowed, self.denied), (True, None))
                self.assertIsNone(chat.refusal(shlex.split(command)[1:]))

    def test_making_the_code_repository_public_is_a_card_in_the_chat(self):
        command = "wayline switch --code-visibility public --project ."
        self.assertFalse(admits(command, self.allowed, self.denied)[0])
        self.assertIn("card", chat.refusal(shlex.split(command)[1:]))
        self.assertIn("card", chat.refusal(["switch", "--code-shape", "package", "--code-visibility", "public", "--project", "."]))


class EachSetupAnswerHasItsCommandTest(unittest.TestCase):
    """Each of the ten questions, and the intake's settings before them, names the command that records its answer, and
    that command runs in the dashboard's chat through its own rules, or is a card the owner confirms there."""

    # Per question, the commands that record its answer: each must be named in its section of the setup reference.
    RECORDS = {
        1: ("wayline document add", "wayline mark"),
        2: ("wayline grill answer",),
        3: ("wayline concern place",),
        4: ("wayline grill answer", "wayline grill ask"),
        5: ("wayline switch --stop-when", "wayline switch --budget"),
        6: ("wayline tools needs", "wayline tools install"),
        7: ("wayline switch --code-shape",),
        8: ("wayline switch --paper-decider",),
        9: ("wayline paper front '{",),
        10: ("wayline reference",),
    }
    # Recorded in the chat by a card the owner confirms: the stopping rule and a budget are confirmed after setup, and an
    # install is always confirmed (ticket 151).
    CARDS = ("wayline switch --stop-when", "wayline switch --budget", "wayline tools install")

    @classmethod
    def setUpClass(cls):
        text = (SKILL / "setup.md").read_text(encoding="utf-8")
        parts = re.split(r"^## ", text, flags=re.M)
        cls.sections = {part.splitlines()[0]: named_commands(part) for part in parts[1:]}
        cls.allowed, cls.denied = chat.allowed_tools(), chat.denied_tools()

    def section(self, number):
        [commands] = [commands for title, commands in self.sections.items() if title.startswith("Setup %d/10" % number)]
        return commands

    def test_each_question_names_the_commands_that_record_its_answer_and_the_chat_runs_them(self):
        self.assertEqual(sorted(self.RECORDS), list(range(1, 11)))
        for number, prefixes in self.RECORDS.items():
            commands = self.section(number)
            for prefix in prefixes:
                with self.subTest(question=number, command=prefix):
                    found = [command for command in commands if command.startswith(prefix)]
                    self.assertTrue(found, "Setup %d/10 names no `%s ...`: %s" % (number, prefix, commands))
                    for command in found:
                        filled = runnable(command)
                        self.assertEqual(admits(filled, SETUP_RULES), (True, None), command)
                        ok, why = admits(filled, self.allowed, self.denied)
                        refused = chat.refusal(shlex.split(filled)[1:])
                        if prefix in self.CARDS:
                            self.assertFalse(ok, "%s is a card in the chat" % command)
                            self.assertIn("card", refused)
                        else:
                            self.assertEqual((ok, why), (True, None), command)
                            self.assertIsNone(refused, command)

    def test_the_intake_spec_goes_in_once_as_the_verbs_argument_with_the_owners_words_in_flags(self):
        [before] = [commands for title, commands in self.sections.items() if title.startswith("Before the first question")]
        [intake] = [command for command in before if command.startswith("wayline intake --from '{")]
        for flag in ("--intent \"", "--data \"", "--constraint \""):
            self.assertIn(flag, intake)
        self.assertEqual(admits(intake, self.allowed, self.denied), (True, None))

    def test_the_code_repository_and_the_paper_order_without_the_intake_spec(self):
        for number in (7, 8):
            with self.subTest(question=number):
                self.assertFalse(any(command.startswith("wayline intake") for command in self.section(number)))


if __name__ == "__main__":
    unittest.main()
