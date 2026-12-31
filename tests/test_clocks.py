"""Clock system tests using a deterministic fake clock."""
from __future__ import annotations

import pytest

from chess_arena.clocks import (
    ClockConfigError,
    ClockManager,
    TimeWarningScheduler,
    format_duration,
    get_warning_thresholds,
    validate_clock_config,
    warning_thresholds,
)
from conftest import FakeClock


def test_warning_thresholds_exact_spaced_schedule():
    assert get_warning_thresholds(1200) == [300, 180, 60, 30]
    assert get_warning_thresholds(3600) == [300, 180, 60, 30]
    assert get_warning_thresholds(600) == [180, 60, 30]
    assert get_warning_thresholds(300) == [180, 60, 30]
    assert get_warning_thresholds(120) == [60, 30]
    assert get_warning_thresholds(60) == [60, 30]
    assert get_warning_thresholds(30) == [30]
    assert get_warning_thresholds(29) == []
    assert get_warning_thresholds(None) == []
    assert get_warning_thresholds(0) == []


def test_time_warning_scheduler_fires_each_threshold_once():
    sched = TimeWarningScheduler(1200)
    assert sched.tick(1200) == []
    assert sched.tick(300) == [300]
    assert sched.tick(299) == []
    assert sched.tick(300) == []  # never repeats
    assert sched.tick(180) == [180]
    assert sched.tick(60) == [60]
    assert sched.tick(30) == [30]
    # Nothing after the 30-second milestone.
    for rem in (25, 20, 10, 5, 1):
        assert sched.tick(rem) == []
    sched.reset()
    assert sched.tick(1200) == []
    assert sched.tick(300) == [300]


def test_warning_thresholds_scale():
    assert warning_thresholds(1200) == [300.0, 180.0, 60.0, 30.0]
    assert warning_thresholds(30) == [30.0]
    assert warning_thresholds(5) == []
    assert warning_thresholds(None) == []
    assert warning_thresholds(0) == []


def test_validate_one_fourth_restriction():
    assert validate_clock_config(600, 150) == (600.0, 150.0)
    with pytest.raises(ClockConfigError) as exc:
        validate_clock_config(600, 150.5)
    assert "one fourth" in str(exc.value)
    with pytest.raises(ClockConfigError):
        validate_clock_config(None, 0)
    with pytest.raises(ClockConfigError):
        validate_clock_config(-5, None)
    with pytest.raises(ClockConfigError):
        validate_clock_config("abc", None)
    assert validate_clock_config(None, None) == (None, None)


def test_four_modes():
    assert ClockManager(None, None).mode == 1
    assert ClockManager(None, 60).mode == 2
    assert ClockManager(300, None).mode == 3
    assert ClockManager(300, 60).mode == 4


def test_basic_countdown_and_new_turn():
    clock = FakeClock()
    cm = ClockManager(total_limit=300, move_limit=60, clock=clock)
    cm.start()
    assert cm.remaining_total() == 300
    assert cm.remaining_move() == 60
    clock.advance(10)
    assert cm.remaining_total() == 290
    assert cm.remaining_move() == 50
    cm.new_turn()
    assert cm.remaining_total() == 290
    assert cm.remaining_move() == 60
    assert cm.elapsed_total() == 10
    assert cm.elapsed_move() == 0


def test_move_timeout():
    clock = FakeClock()
    cm = ClockManager(total_limit=300, move_limit=60, clock=clock)
    cm.start()
    clock.advance(59.9)
    assert not cm.is_move_expired()
    clock.advance(0.2)
    assert cm.is_move_expired()
    assert not cm.is_total_expired()


def test_total_timeout():
    clock = FakeClock()
    cm = ClockManager(total_limit=300, move_limit=60, clock=clock)
    cm.start()
    clock.advance(299)
    assert not cm.is_total_expired()
    clock.advance(2)
    assert cm.is_total_expired()


def test_warning_schedule_60_seconds():
    clock = FakeClock()
    cm = ClockManager(total_limit=None, move_limit=60, clock=clock)
    cm.start()
    seen: list[float] = []

    def poll():
        for w in cm.poll("white"):
            if w.channel == "move":
                seen.append(w.threshold)

    poll()  # remaining 60 -> 60s milestone fires once
    assert seen == [60.0]
    poll()  # no duplicates
    assert seen == [60.0]
    clock.advance(29)  # 31 left
    poll()
    assert seen == [60.0]
    clock.advance(1)  # 30 left -> final milestone
    poll()
    assert seen == [60.0, 30.0]
    # No further countdown warnings below 30 seconds.
    for _ in range(25):
        clock.advance(1)
        poll()
    assert seen == [60.0, 30.0]
    clock.advance(6)
    assert cm.is_move_expired()


def test_warnings_reset_on_new_turn():
    clock = FakeClock()
    cm = ClockManager(None, 30, clock=clock)
    cm.start()
    assert [w.threshold for w in cm.poll("white")] == [30.0]
    assert cm.poll("white") == []
    cm.new_turn()
    assert [w.threshold for w in cm.poll("black")] == [30.0]


def test_total_warnings_channel():
    clock = FakeClock()
    cm = ClockManager(1200, None, clock=clock)
    cm.start()
    clock.advance(900)  # 300s remain -> 5 min milestone
    events = cm.poll("white")
    total = [e.threshold for e in events if e.channel == "total"]
    assert total == [300.0]
    assert all(e.channel == "total" for e in events)


def test_dynamic_total_increase_preserves_elapsed():
    clock = FakeClock()
    cm = ClockManager(1800, None, clock=clock)
    cm.start()
    clock.advance(1200)  # 20 minutes elapsed
    assert cm.remaining_total() == 600
    cm.set_limits(3600, None)
    assert cm.elapsed_total() == 1200
    assert cm.remaining_total() == 2400  # 40 minutes
    assert not cm.is_total_expired()


def test_dynamic_total_decrease_can_expire_immediately():
    clock = FakeClock()
    cm = ClockManager(1800, None, clock=clock)
    cm.start()
    clock.advance(1200)
    cm.set_limits(600, None)
    assert cm.remaining_total() == -600
    assert cm.is_total_expired()


def test_switching_modes():
    clock = FakeClock()
    cm = ClockManager(None, None, clock=clock)
    cm.start()
    assert cm.mode == 1
    clock.advance(40)
    assert not cm.is_move_expired() and not cm.is_total_expired()
    cm.set_limits(600, 60)
    assert cm.mode == 4
    # elapsed total 40 preserved, new move limit 60 with turn elapsed 40 -> 20 left
    assert cm.remaining_total() == 560
    assert cm.remaining_move() == 20
    cm.set_limits(None, None)
    assert cm.mode == 1
    assert cm.remaining_total() is None and cm.remaining_move() is None
    assert not cm.is_total_expired() and not cm.is_move_expired()


def test_changing_move_time_during_active_turn():
    clock = FakeClock()
    cm = ClockManager(None, 60, clock=clock)
    cm.start()
    clock.advance(20)
    assert cm.remaining_move() == 40
    cm.set_limits(None, 30)
    assert cm.remaining_move() == 10
    assert not cm.is_move_expired()
    cm.set_limits(None, 15)
    assert cm.remaining_move() == -5
    assert cm.is_move_expired()


def test_switching_from_limited_move_to_unlimited_clears_expiry():
    clock = FakeClock()
    cm = ClockManager(None, 10, clock=clock)
    cm.start()
    clock.advance(20)
    assert cm.is_move_expired()
    cm.set_limits(None, None)
    assert not cm.is_move_expired()
    assert cm.remaining_move() is None


def test_pause_and_resume_freeze_clocks():
    clock = FakeClock()
    cm = ClockManager(300, 60, clock=clock)
    cm.start()
    clock.advance(10)
    cm.pause()
    assert cm.paused
    clock.advance(100)
    assert cm.elapsed_total() == 10
    assert cm.remaining_total() == 290
    assert cm.remaining_move() == 50
    assert not cm.is_move_expired()
    cm.resume()
    assert not cm.paused
    clock.advance(5)
    assert cm.elapsed_total() == 15
    assert cm.remaining_total() == 285
    assert cm.remaining_move() == 45


def test_stop_freezes_permanently():
    clock = FakeClock()
    cm = ClockManager(300, 60, clock=clock)
    cm.start()
    clock.advance(10)
    cm.stop()
    clock.advance(1000)
    assert cm.elapsed_total() == 10
    assert cm.remaining_total() == 290


def test_snapshot_fields():
    clock = FakeClock()
    cm = ClockManager(600, 60, clock=clock)
    cm.start()
    clock.advance(30)
    snap = cm.snapshot()
    assert snap["mode"] == 4
    assert snap["total_limit"] == 600 and snap["move_limit"] == 60
    assert snap["remaining_total"] == 570
    assert snap["remaining_move"] == 30
    assert snap["elapsed_total"] == 30
    assert snap["elapsed_move"] == 30
    assert snap["total_expired"] is False and snap["move_expired"] is False


def test_format_duration():
    assert format_duration(None) == "unlimited"
    assert format_duration(0) == "0s"
    assert format_duration(45) == "45s"
    assert format_duration(60) == "1m"
    assert format_duration(90) == "1m 30s"
    assert format_duration(3600) == "1h 00m"
    assert format_duration(5400) == "1h 30m"
