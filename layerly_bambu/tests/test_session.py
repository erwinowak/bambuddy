"""Tests for layerly_bambu.session"""

import time
import pytest
from layerly_bambu.session import SessionTracker, PrintSession, PauseInterval
from layerly_bambu.printer import PrinterSnapshot, HmsAlert, Severity


def _snap(**kwargs) -> PrinterSnapshot:
    defaults = dict(
        gcode_state="RUNNING",
        job_name="test_job.3mf",
        gcode_file="/cache/test_job.3mf",
        subtask_id="sub123",
        total_layers=100,
        progress_pct=0.0,
    )
    defaults.update(kwargs)
    return PrinterSnapshot(**defaults)


class TestSessionTracker:
    def test_current_is_none_before_start(self):
        t = SessionTracker(serial="TEST001")
        assert t.current is None

    def test_session_created_on_start(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        assert t.current is not None
        assert t.current.printer_serial == "TEST001"
        assert t.current.job_name == "test_job.3mf"

    def test_session_outcome_in_progress(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        assert t.current.outcome == "in_progress"

    def test_state_updates_progress(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        t.on_state(_snap(progress_pct=42.0))
        assert t.current.peak_progress_pct == pytest.approx(42.0)

    def test_peak_progress_never_decreases(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        t.on_state(_snap(progress_pct=80.0))
        t.on_state(_snap(progress_pct=79.0))  # shouldn't decrease peak
        assert t.current.peak_progress_pct == pytest.approx(80.0)

    def test_alerts_accumulated(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        snap = _snap()
        snap.alerts = [HmsAlert(code="ERR001", attribute=0, module=0, severity=Severity.COMMON, message="Test error")]
        t.on_state(snap)
        assert len(t.current.alerts) == 1
        assert t.current.alerts[0]["code"] == "ERR001"

    def test_alerts_deduplicated(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        snap = _snap()
        snap.alerts = [HmsAlert(code="ERR001", attribute=0, module=0, severity=Severity.COMMON)]
        t.on_state(snap)
        t.on_state(snap)  # same alert again
        assert len(t.current.alerts) == 1

    def test_pause_detected(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        t.on_state(_snap(gcode_state="PAUSE"))
        assert len(t.current.pauses) == 1
        assert t.current.pauses[0].resumed_at is None

    def test_resume_closes_pause(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        t.on_state(_snap(gcode_state="PAUSE"))
        t.on_state(_snap(gcode_state="RUNNING"))
        assert t.current.pauses[0].resumed_at is not None

    def test_on_end_success(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        t.on_end(_snap(gcode_state="FINISH"))
        assert t.current is None
        assert t.last is not None
        assert t.last.outcome == "success"
        assert t.last.ended_at is not None

    def test_on_end_failure(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        t.on_end(_snap(gcode_state="FAILED"))
        assert t.last.outcome == "failed"

    def test_cancel(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        session = t.cancel()
        assert session is not None
        assert session.outcome == "cancelled"
        assert t.current is None

    def test_cancel_closes_open_pause(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        t.on_state(_snap(gcode_state="PAUSE"))
        t.cancel()
        assert t.last.pauses[0].resumed_at is not None

    def test_on_end_without_start_does_nothing(self):
        t = SessionTracker(serial="TEST001")
        t.on_end(_snap(gcode_state="FINISH"))   # should not raise
        assert t.last is None

    def test_temperature_stats_collected(self):
        t = SessionTracker(serial="TEST001")
        t.on_start(_snap())
        from layerly_bambu.printer import TemperatureReading, HeaterSet
        snap = _snap()
        snap.heaters.nozzle = TemperatureReading(actual=220.0, target=220.0)
        snap.heaters.bed = TemperatureReading(actual=60.0, target=60.0)
        t.on_state(snap)
        t.on_state(snap)
        assert t.current.nozzle_stats.average == pytest.approx(220.0)
        assert t.current.bed_stats.average == pytest.approx(60.0)


class TestPrintSession:
    def test_to_dict_structure(self):
        s = PrintSession(
            printer_serial="TEST001",
            job_name="my_print.3mf",
        )
        d = s.to_dict()
        assert d["printer_serial"] == "TEST001"
        assert d["job_name"] == "my_print.3mf"
        assert d["outcome"] == "in_progress"
        assert "session_id" in d
        assert "started_at" in d
        assert "temperatures" in d
        assert "pauses" in d

    def test_is_complete_false_for_in_progress(self):
        s = PrintSession()
        assert not s.is_complete

    def test_is_complete_true_for_finished(self):
        s = PrintSession(outcome="success", ended_at="2026-01-01T00:00:00+00:00")
        assert s.is_complete

    def test_total_pause_seconds(self):
        s = PrintSession()
        s.pauses = [
            PauseInterval(paused_at="2026-01-01T10:00:00+00:00", resumed_at="2026-01-01T10:00:30+00:00"),
            PauseInterval(paused_at="2026-01-01T10:01:00+00:00", resumed_at="2026-01-01T10:02:00+00:00"),
        ]
        assert s.total_pause_seconds == pytest.approx(90.0)


class TestPauseInterval:
    def test_duration_none_when_not_resumed(self):
        p = PauseInterval(paused_at="2026-01-01T10:00:00+00:00")
        assert p.duration_seconds is None

    def test_duration_calculated_when_resumed(self):
        p = PauseInterval(
            paused_at="2026-01-01T10:00:00+00:00",
            resumed_at="2026-01-01T10:01:30+00:00",
        )
        assert p.duration_seconds == pytest.approx(90.0)
