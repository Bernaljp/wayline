"""Unknown usage is not normal (ticket 144; Implementation Decisions 5, 7, 14, and 16).

A tick that reads no five-hour or all-models window is blind. After `pacing.blind_ticks` of them in a row the action is
`cheap_only`, journaled once; a running conductor takes it, a replayed journal gives the same action, and a blind run
still takes its held sessions one at a time so that its first stream can end the blindness. `per_window_worker_budget`
caps the launches of any five hours, counted from the journal.
"""

import time

from tests.test_tick import HOUR, NOW, TickCase, ts, usage_text
from tests.test_verdicts_in_flight import HELD, InFlightCase
from tests.test_verdicts import passing
from wayline import conductor, gates, pacing, project, replay, worker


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
                                           "action": "cheap_only", "fable_action": "normal"}])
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


class LaunchCapTest(InFlightCase):
    def launched(self, identifier, at):
        self.ledger.append_event("ticket_launched", {"ticket": identifier, "attempt": 1, "role": "coder", "model": "sonnet",
                                                     "effort": "low", "skills": [], "worktree": "w", "pid": 1, "context_chars": 1,
                                                     "prompt_sha256": "0" * 64, "difficulty": 1}, ticket=identifier, ts=ts(at))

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


def machine_done():
    from tests.test_conductor import done
    return done()


def machine_patch():
    from tests.test_conductor import patch
    return patch()
