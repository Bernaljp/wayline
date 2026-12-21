"""Unknown usage is not normal (ticket 144; Implementation Decisions 5, 7, 14, and 16).

A tick that reads no five-hour or all-models window is blind. After `pacing.blind_ticks` of them in a row the action is
`cheap_only`, journaled once; a running conductor takes it, a replayed journal gives the same action, and a blind run
still takes its held sessions one at a time so that its first stream can end the blindness. `per_window_worker_budget`
caps the launches of any five hours, counted from the journal.
"""

import json
import threading
import time
from unittest import mock

from tests.projects import SEVEN_RUNG_LADDER, on_fable
from tests.test_conductor import done, patch
from tests.test_objective_changes import ANSWER
from tests.test_objective_changes import answered as answering_verifier
from tests.test_stop_rule import EmptyFrontierCase
from tests.test_tick import HOUR, NOW, TickCase, ts, usage_text
from tests.test_verdicts_in_flight import HELD, InFlightCase
from tests.test_verdicts import passing
from wayline import conductor, gates, ledger, pacing, project, replay, stopping, worker
from wayline.project import answer
from wayline.provenance import register_artifact


class BlindTickTest(TickCase):
    def pacings(self):
        return [event["payload"] for event in self.events("pacing")]

    def blind_tick(self):
        self.fake.usage_text = "Settings: nothing here is a window\n"
        result = self.run_tick()
        self.now += 15 * 60
        return result

    def action(self):
        return replay.replay(self.events()).pacing["action"]

    def test_the_first_three_blind_ticks_change_nothing_and_the_fourth_slows_the_run_once(self):
        for _ in range(3):
            self.blind_tick()
            self.assertEqual((self.pacings(), self.action()), ([], "normal"))
        self.blind_tick()
        self.assertEqual(self.pacings(), [{"five_hour": None, "seven_day": None, "fable": None,
                                           "action": "cheap_only", "fable_action": "cheap_only"}])
        self.assertEqual(self.action(), "cheap_only")
        for _ in range(3):
            self.blind_tick()
        self.assertEqual(len(self.pacings()), 1, "journaled once, not once per tick")

    def test_a_failed_usage_call_is_blind_too(self):
        self.fake.usage_text = worker.LaunchError("the executable is not on PATH")
        for _ in range(4):
            self.run_tick()
            self.now += 900
        self.assertEqual(self.action(), "cheap_only")

    def test_a_reading_from_usage_returns_the_action_to_what_it_says(self):
        for _ in range(4):
            self.blind_tick()
        self.fake.usage_text = usage_text(24, 23)
        result = self.run_tick()
        self.assertEqual(result.pacing["action"], "normal")
        self.assertEqual(self.action(), "normal")
        self.now += 900
        for _ in range(3):
            self.blind_tick()
        self.assertEqual(self.action(), "normal", "the count began again from the reading")

    def test_a_ticks_own_reading_is_no_reading_since_it_for_the_next_tick(self):
        # The tick notes its time, asks `/usage`, and journals what it read: the event is some seconds younger than the tick.
        with mock.patch.object(ledger, "now_ts", lambda: ts(self.now + 20)):
            self.fake.usage_text = usage_text(24, 23)
            self.run_tick()
            self.assertEqual(len(self.pacings()), 1)
            self.now += 900
            for _ in range(3):
                self.blind_tick()
            self.assertEqual(self.action(), "normal", "three blind ticks since the reading")
            self.blind_tick()
            self.assertEqual(self.action(), "cheap_only", "the fourth blind tick since the reading")

    def test_a_reading_a_worker_streamed_since_the_last_tick_ends_the_blindness(self):
        for _ in range(3):
            self.blind_tick()
        # The conductor journals what a worker's stream read, between two ticks.
        self.journal("pacing", {"five_hour": 0.3, "seven_day": 0.2, "fable": None, "action": "normal", "fable_action": "normal"},
                     at=self.now - 300)
        self.blind_tick()  # finds the reading: not blind, so it counts for nothing
        for _ in range(3):
            self.blind_tick()
        self.assertEqual(self.action(), "normal", "three blind ticks since the reading")
        self.blind_tick()
        self.assertEqual(self.action(), "cheap_only", "the fourth blind tick since the reading")

    def fable_action(self):
        return replay.replay(self.events()).pacing["fable_action"]

    def test_the_blind_event_drops_a_fable_reading_nobody_took_since(self):
        self.journal("pacing", {"five_hour": 0.3, "seven_day": 0.2, "fable": 0.4, "action": "normal", "fable_action": "normal"},
                     at=self.now - 5 * HOUR)
        for _ in range(5):
            self.blind_tick()
        self.assertEqual(self.pacings()[-1], {"five_hour": None, "seven_day": None, "fable": None,
                                              "action": "cheap_only", "fable_action": "cheap_only"})

    def test_a_fable_line_alone_paces_fable_by_what_it_says_and_leaves_the_run_blind(self):
        for _ in range(4):
            self.blind_tick()
        self.fake.usage_text = usage_text(24, 23, 40).split("\n", 2)[-1]
        self.assertNotIn("all models", self.fake.usage_text)
        self.run_tick()
        self.assertEqual((self.action(), self.fable_action()), ("cheap_only", "normal"))

    def test_a_window_that_expired_is_no_new_reading(self):
        """The conductor journals `pacing` again when a window's reset passes: the week it repeats was read long before."""
        self.journal("pacing", {"five_hour": 0.3, "seven_day": 0.2, "fable": None, "action": "normal", "fable_action": "normal"},
                     at=self.now - 5 * HOUR)
        self.blind_tick()  # the first tick of all takes the journal's reading, so it counts for nothing
        for _ in range(3):
            self.blind_tick()
        self.journal("pacing", {"five_hour": None, "seven_day": 0.2, "fable": None, "action": "normal", "fable_action": "normal"},
                     at=self.now - 300)
        self.assertEqual(self.action(), "normal")
        self.blind_tick()
        self.assertEqual(self.action(), "cheap_only", "the fourth blind tick, since nothing was read")

    def test_the_blind_action_never_loosens_a_stop(self):
        self.journal("pacing", {"five_hour": 0.95, "seven_day": 0.2, "fable": None, "action": "stop", "fable_action": "normal"},
                     at=self.now - 10 * HOUR)
        for _ in range(5):
            self.blind_tick()
        self.assertEqual(self.action(), "stop")
        self.assertEqual(len(self.pacings()), 1)


class BlindConductorTest(InFlightCase):
    def blind(self):
        self.ledger.append_event("pacing", {"five_hour": None, "seven_day": None, "fable": None,
                                            "action": "cheap_only", "fable_action": "normal"})

    def reading(self, action="cheap_only", five_hour=0.85):
        self.ledger.append_event("pacing", {"five_hour": five_hour, "seven_day": 0.1, "fable": None,
                                            "action": action, "fable_action": "normal"})

    def test_a_running_conductor_takes_the_blind_action_and_a_replay_gives_the_same(self):
        self.retire_ticket_one()
        self.commit_research()
        made = self.conductor()
        made.wave()
        self.assertEqual(made.action, "normal")
        self.blind()
        made.wave()
        self.assertEqual(made.action, "cheap_only")
        self.assertEqual(replay.replay(self.events()).pacing["action"], made.action)
        restarted = self.conductor()
        restarted.wave()
        self.assertEqual(restarted.action, "cheap_only", "a restart replays the journal to the same action")

    def test_a_blind_run_with_only_two_queued_verdicts_takes_them_one_at_a_time_and_ends(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.done_ticket(3)
        self.commit_research()
        self.blind()
        for _ in range(2):
            self.fake.script(passing(), role=gates.VERIFIER, delay=HELD)
        made = self.conductor()
        made.wave()
        self.assertEqual(len(made.in_slots), 1, "one held session is taken, not both")
        self.fake.release()
        self.settle_slots(made)
        made.wave()
        self.fake.release()
        self.settle_slots(made)
        made.wave()
        self.assertEqual(self.accepted(), [2, 3])

    def test_a_cheap_only_a_reading_set_still_holds_the_verdicts(self):
        self.retire_ticket_one()
        self.done_ticket(2)
        self.commit_research()
        self.reading()
        made = self.conductor()
        made.wave()
        self.assertEqual((made.in_slots, self.fake.calls), ({}, []))
        self.assertEqual(made.action, "cheap_only")

    def test_a_reading_from_a_workers_stream_ends_the_blind_action(self):
        self.retire_ticket_one()
        self.commit_research()
        self.blind()
        made = self.conductor()
        made.wave()
        self.assertEqual(made.action, "cheap_only")
        made.windows.record("five_hour", 0.2, None, time.time())
        made.windows.record("seven_day", 0.2, None, time.time())
        made.wave()
        self.assertEqual(made.action, "normal")
        self.assertEqual(replay.replay(self.events()).pacing["action"], "normal")


class BlindFableRungTest(InFlightCase):
    """A Fable rung reads Fable's weekly window and the all-models week (decision 16): blind, it steps down as every rung does."""

    def journal(self, five_hour=None, seven_day=None, fable=None, action="cheap_only", fable_action="cheap_only"):
        self.ledger.append_event("pacing", {"five_hour": five_hour, "seven_day": seven_day, "fable": fable,
                                            "action": action, "fable_action": fable_action})

    def blind_conductor(self):
        self.retire_ticket_one()
        self.commit_research()
        on_fable(self.project, SEVEN_RUNG_LADDER)
        self.journal()
        made = self.conductor()
        made.wave()
        self.assertEqual((made.action, made.fable_action), ("cheap_only", "cheap_only"))
        return made

    def test_a_fable_launch_steps_down_under_the_blind_action_and_after_a_restart(self):
        made = self.blind_conductor()
        self.assertEqual(made._launch_rung(99, 7), 6)
        restarted = self.conductor()
        restarted.wave()
        self.assertEqual(restarted._launch_rung(99, 7), 6)

    def test_a_reading_of_the_five_hour_window_alone_leaves_fable_blind_until_a_window_it_reads_comes(self):
        made = self.blind_conductor()
        made.windows.record("five_hour", 0.2, None, time.time())
        made.wave()
        self.assertEqual((made.action, made.fable_action), ("normal", "cheap_only"))
        restarted = self.conductor()
        restarted.wave()
        self.assertEqual((restarted.action, restarted.fable_action), ("normal", "cheap_only"))
        for conducting in (made, restarted):
            conducting.windows.record("fable", 0.3, None, time.time())
            conducting.wave()
            self.assertEqual(conducting.fable_action, "normal")
        self.assertEqual(made._launch_rung(99, 7), 7)

    def test_a_reading_of_the_week_ends_both(self):
        made = self.blind_conductor()
        self.journal(seven_day=0.2, action="normal", fable_action="normal")  # the tick's
        made.wave()
        self.assertEqual((made.action, made.fable_action), ("normal", "normal"))

    def test_a_fable_reading_taken_before_the_blindness_ends_nothing(self):
        self.journal(five_hour=0.2, seven_day=0.2, fable=0.3, action="normal", fable_action="normal")
        made = self.blind_conductor()
        before = len(self.events("pacing"))
        made.wave()
        self.assertEqual(made.fable_action, "cheap_only")
        self.assertEqual(len(self.events("pacing")), before)


class BlindObjectivesTest(EmptyFrontierCase):
    """The work an empty frontier's answers leave, which `cheap_only` holds: a blind run with nothing else still takes it."""

    def setUp(self):
        super().setUp()
        (self.project / "results").mkdir(exist_ok=True)
        (self.project / "results" / "sweep.json").write_text(json.dumps({"auroc": 0.70}) + "\n", encoding="utf-8")
        register_artifact(self.project, "results/sweep.json", None, "t1-a1", 1)

    def answered(self, choice):
        """A run that ended on its empty frontier, then the owner's answer about O1, the one objective left open."""
        self.conduct((done(), patch()))
        asks = self.asks()
        answer(self.project, asks["O2"]["id"], "park it")
        answer(self.project, asks["O1"]["id"], choice)

    def pacing(self, five_hour=None, seven_day=None):
        self.ledger.append_event("pacing", {"five_hour": five_hour, "seven_day": seven_day, "fable": None,
                                            "action": "cheap_only", "fable_action": "cheap_only"})

    def test_the_answer_as_it_stands_is_written_though_the_run_is_blind(self):
        self.answered(stopping.ANSWER)
        self.pacing()
        results = self.conduct((answering_verifier(ANSWER), None))
        self.assertEqual((self.objective("O1")["status"], self.objective("O1")["answer"]), ("answered", ANSWER))
        self.assertTrue(results[-1].ended)
        self.assertEqual(self.conductor.action, "cheap_only", "no window was read")

    def test_the_replan_is_cut_though_the_run_is_blind(self):
        self.answered(stopping.REPLAN)
        self.pacing()
        results = self.conduct()
        self.assertEqual([cut.kind for cut in self.planned], ["revise"])
        self.assertTrue(results[-1].ended)

    def test_a_cheap_only_a_reading_set_holds_the_replan(self):
        self.answered(stopping.REPLAN)
        self.pacing(five_hour=0.85, seven_day=0.1)
        results = self.conduct(waves=3)
        self.assertEqual(self.planned, [])
        self.assertFalse(results[-1].ended, "the replan is owed still, so the run waits")


class BlindAfterAReadingTest(InFlightCase):
    """A conductor that read a window once, whose workers then went quiet: the usual blind run (ticket 144)."""

    def stamped(self, payload, at):
        self.ledger.append_event("pacing", payload, ts=ts(at))

    def reading(self, at, action="normal", five_hour=0.2):
        self.stamped({"five_hour": five_hour, "seven_day": 0.1, "fable": None, "action": action, "fable_action": "normal"}, at)

    def blind(self, at):
        self.stamped({"five_hour": None, "seven_day": None, "fable": None, "action": "cheap_only", "fable_action": "normal"}, at)

    def pacings(self):
        return self.events("pacing")

    def test_the_blind_action_outranks_a_reading_the_conductor_took_before_it(self):
        self.retire_ticket_one()
        self.commit_research()
        now = time.time()
        self.reading(now - 3 * HOUR)
        made = self.conductor()
        made.wave()
        self.assertEqual(made.action, "normal")
        self.blind(now - 10)
        before = len(self.pacings())
        made.wave()
        made.wave()
        self.assertEqual(made.action, "cheap_only")
        self.assertEqual(len(self.pacings()), before, "the old utilizations are not journaled again as a new reading")
        self.assertEqual(replay.replay(self.events()).pacing["action"], "cheap_only")
        restarted = self.conductor()
        restarted.wave()
        self.assertEqual(restarted.action, "cheap_only", "a restart replays the journal to the same state")
        self.assertEqual(len(self.pacings()), before)

    def test_only_a_reading_observed_after_the_blind_event_ends_it(self):
        self.retire_ticket_one()
        self.commit_research()
        now = time.time()
        self.reading(now - 3 * HOUR)
        self.blind(now - 100)
        made = self.conductor()
        made.wave()
        self.assertEqual(made.action, "cheap_only")
        made.windows.record("five_hour", 0.3, None, now)  # a stream's reading, observed after the blind event
        made.wave()
        self.assertEqual(made.action, "normal")
        self.assertEqual(replay.replay(self.events()).pacing["action"], "normal")

    def test_a_tick_s_reading_journaled_after_the_blind_event_ends_it_for_a_conductor_and_a_restart(self):
        self.retire_ticket_one()
        self.commit_research()
        now = time.time()
        self.reading(now - 3 * HOUR)
        self.blind(now - 100)
        made = self.conductor()
        made.wave()
        self.reading(now - 5, five_hour=0.4)
        made.wave()
        self.assertEqual(made.action, "normal")
        restarted = self.conductor()
        restarted.wave()
        self.assertEqual(restarted.action, "normal")

    def test_a_stop_stands_through_a_blind_event(self):
        self.retire_ticket_one()
        self.commit_research()
        now = time.time()
        self.reading(now - 600, action="stop", five_hour=0.95)
        made = self.conductor()
        made.wave()
        self.assertEqual(made.action, "stop")
        self.blind(now - 10)
        made.wave()
        self.assertEqual(made.action, "stop")


class CapCase(InFlightCase):
    def launched(self, identifier, at):
        self.ledger.append_event("ticket_launched", {"ticket": identifier, "attempt": 1, "role": "coder", "model": "sonnet",
                                                     "effort": "low", "skills": [], "worktree": "w", "pid": 1, "context_chars": 1,
                                                     "prompt_sha256": "0" * 64, "difficulty": 1}, ticket=identifier, ts=ts(at))


class LaunchCapTest(CapCase):
    def test_at_the_budget_the_next_launch_waits_until_the_oldest_leaves_five_hours(self):
        now = time.time()
        self.launched(8, now - 4 * HOUR)
        self.launched(9, now - HOUR)
        self.fake.script(machine_done(), patch=machine_patch(), ticket=1)
        made = self.conductor(per_window_worker_budget=2)
        made.wave()
        self.assertEqual(self.events("ticket_launched")[-1]["payload"]["ticket"], 9, "nothing launched at the cap")
        self.assertIn("launch cap", made.out.getvalue())
        self.assertEqual(pacing.launch_wait(made._launched, 2, now)[1], pacing.epoch(ts(now - 4 * HOUR)) + 5 * HOUR)
        status = project.window_status(self.events(), policy={"per_window_worker_budget": 2})
        self.assertEqual((status["launches"], status["launch_cap"]), (2, 2))
        self.assertIsNotNone(status["launch_waits_until"])

    def test_a_restarted_conductor_counts_the_same_and_null_sets_no_cap(self):
        now = time.time()
        self.launched(8, now - HOUR)
        self.launched(9, now - HOUR)
        again = self.conductor(per_window_worker_budget=2)
        again._tail()
        self.assertEqual(again._launch_room(), 0)
        free = self.conductor(per_window_worker_budget=None)
        free._tail()
        self.assertGreater(free._launch_room(), 1000)
        old = self.conductor(per_window_worker_budget=2)
        self.ledger.append_event("ticket_launched", {"ticket": 7}, ticket=7, ts=ts(now - 6 * HOUR))
        old._tail()
        self.assertEqual(old._launch_room(), 0, "two in the five hours; the one six hours ago is not counted")

    def test_under_the_budget_the_launch_goes_ahead(self):
        self.fake.script(machine_done(), patch=machine_patch(), ticket=1)
        made = self.conductor(per_window_worker_budget=1)
        wave = made.wave()
        self.assertEqual(wave.launched, [1])
        again = made.wave()
        self.assertEqual(again.launched, [])

    def test_four_sessions_that_start_together_are_counted_once_each(self):
        """Each session journals its launch on a thread of its own; only the wave's thread folds the journal, so no launch is
        folded twice. The barrier is the race: every fold another thread takes is held until the other three are in theirs."""
        self.retire_ticket_one()
        for identifier in range(2, 6):
            self.open_ticket(identifier)
            self.fake.script(machine_done(), ticket=identifier, delay=HELD)
        self.commit_research()
        made = self.conductor(max_parallel_workers=4, per_window_worker_budget=10)
        waves, together, read = threading.current_thread(), threading.Barrier(4, timeout=5), ledger.Ledger.read_events

        def read_together(self, offset=0):
            found = read(self, offset)
            if threading.current_thread() is not waves:
                together.wait()
            return found

        with mock.patch.object(ledger.Ledger, "read_events", read_together):
            self.assertEqual(made.wave().launched, [2, 3, 4, 5])
        self.assertEqual(made._launch_room(), 6)
        self.assertEqual(made.offset, made.ledger.journal_path.stat().st_size)

    def test_a_session_that_just_began_counts_before_the_wave_that_started_it_ends(self):
        made = self.conductor(per_window_worker_budget=1)
        self.fake.script(machine_done(), patch=machine_patch(), ticket=1, delay=HELD)
        rooms, start = [], conductor.Conductor._start

        def then_ask(self, picks, result):
            start(self, picks, result)
            rooms.append(self._launch_room())

        with mock.patch.object(conductor.Conductor, "_start", then_ask):
            made.wave()
        self.assertEqual(rooms, [0])


class ResumeAtTheCapTest(CapCase):
    """Every session the conductor starts waits at the cap, a resume and a relaunch as much as a launch."""

    def started(self):
        return [(event["event"], event["payload"].get("reason")) for event in self.events()
                if event["event"] in ("ticket_launched", "ticket_resumed")]

    def waves(self, made, count=1):
        for _ in range(count):
            wave = made.wave()
            made.settle(30)
        return wave

    def test_the_resume_after_a_failed_acceptance_waits_for_room_and_is_taken_when_it_comes(self):
        self.fake.script(machine_done(), ticket=1)  # no file written, so the acceptance fails
        self.fake.script(machine_done(), patch=machine_patch(), ticket=1)
        made = self.conductor(per_window_worker_budget=1)
        self.waves(made, 4)
        self.assertEqual(self.started(), [("ticket_launched", None)])
        self.assertEqual(made.out.getvalue().count("launch cap"), 1, "the wait is said once")
        made.clock = lambda: time.time() + 5 * HOUR + 60
        self.waves(made, 2)
        self.assertEqual(self.started(), [("ticket_launched", None), ("ticket_resumed", "acceptance_failed")])
        self.assertEqual([event["payload"]["ticket"] for event in self.events("ticket_done")], [1])

    def test_the_resume_after_an_invalid_result_waits_for_room(self):
        self.fake.script(worker.Envelope(structured_output=None, errors=["no structured result"]), ticket=1)
        made = self.conductor(per_window_worker_budget=1)
        self.waves(made, 3)
        self.assertEqual(self.started(), [("ticket_launched", None)])

    def test_a_restart_adopts_a_running_worker_at_the_cap_and_makes_a_dead_one_wait(self):
        self.launched(1, time.time() - HOUR)  # its pid is nobody's: the worker died before its session started
        made = self.conductor(per_window_worker_budget=1)
        self.waves(made, 2)
        self.assertEqual(self.started(), [("ticket_launched", None)], "the relaunch waits")
        with mock.patch.object(conductor.Conductor, "_alive", lambda self, attempt: True):
            again = self.conductor(per_window_worker_budget=1)
            again.wave()
        self.assertEqual(self.started()[1:], [("ticket_resumed", "readopted")], "a session already running is taken up")

    def test_a_run_whose_only_work_waits_at_the_cap_neither_ends_nor_spins(self):
        self.fake.script(machine_done(), ticket=1)
        made = self.conductor(per_window_worker_budget=1, poll_seconds=0.2)
        ready = []

        def wait(seconds):
            made.settle(30)
            ready.append(made._ready())

        waves = made.run(max_waves=5, wait=wait)
        self.assertFalse(any(wave.ended for wave in waves))
        self.assertEqual(self.events("run_ended"), [])
        self.assertEqual(ready[1:], [False] * 3, "nothing wakes the run while its resume waits for room")


def machine_done():
    from tests.test_conductor import done
    return done()


def machine_patch():
    from tests.test_conductor import patch
    return patch()
