"""
layerly_bambu.session
~~~~~~~~~~~~~~~~~~~~~
Print-session tracking from job start to completion.

A :class:`PrintSession` is created when a print begins and accumulates:
  - Job metadata (filename, filament mapping, plate, preset)
  - Timestamps (start, pause intervals, end)
  - Layer progress snapshots
  - Temperature statistics
  - HMS alerts raised during the print
  - Final outcome (success / failure / cancelled)

The completed session can be serialised to a dict and forwarded to
layerly.cloud via :class:`~layerly_bambu.webhook.WebhookDispatcher`.

Usage::

    from layerly_bambu.session import SessionTracker

    tracker = SessionTracker(serial="01S00C000000000")

    # Wire up to PrinterConnection callbacks:
    conn = PrinterConnection(..., on_print_start=tracker.on_start, on_print_end=tracker.on_end)

    # Or drive manually:
    tracker.on_state(snapshot)      # feed every state update
    session = tracker.current       # inspect in-progress session
    finished = tracker.last         # inspect last completed session
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .printer import PrinterSnapshot


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_ts() -> float:
    from time import monotonic
    return monotonic()


# ---------------------------------------------------------------------------
# Session data model
# ---------------------------------------------------------------------------


@dataclass
class PauseInterval:
    """A single pause period within a print."""

    paused_at: str
    resumed_at: str | None = None

    @property
    def duration_seconds(self) -> float | None:
        if not self.resumed_at:
            return None
        from datetime import datetime
        fmt = "%Y-%m-%dT%H:%M:%S.%f%z"
        try:
            t0 = datetime.fromisoformat(self.paused_at)
            t1 = datetime.fromisoformat(self.resumed_at)
            return (t1 - t0).total_seconds()
        except ValueError:
            return None


@dataclass
class TemperatureStats:
    """Min/max/average temperature over the lifetime of a print."""

    readings: list[float] = field(default_factory=list, repr=False)

    def record(self, value: float) -> None:
        if value > 0:
            self.readings.append(round(value, 1))

    @property
    def minimum(self) -> float | None:
        return min(self.readings) if self.readings else None

    @property
    def maximum(self) -> float | None:
        return max(self.readings) if self.readings else None

    @property
    def average(self) -> float | None:
        return round(sum(self.readings) / len(self.readings), 1) if self.readings else None

    def to_dict(self) -> dict:
        return {"min": self.minimum, "max": self.maximum, "avg": self.average}


@dataclass
class PrintSession:
    """
    Complete record of a single print job.

    Attributes
    ----------
    session_id : str
        UUID assigned at session creation — use this to correlate with
        layerly.cloud job records.
    printer_serial : str
        Serial number of the printer that ran this job.
    job_name : str
        Human-readable job name from the printer (``subtask_name`` field).
    gcode_file : str
        Remote file path on the printer's SD card.
    subtask_id : str
        Bambu-internal subtask identifier.
    started_at : str
        ISO-8601 UTC timestamp when the print began.
    ended_at : str | None
        ISO-8601 UTC timestamp when the print ended (``None`` if in progress).
    outcome : str
        ``"success"`` | ``"failed"`` | ``"cancelled"`` | ``"in_progress"``
    total_layers : int
        Total layer count reported by the printer.
    peak_progress_pct : float
        Highest progress percentage reached (useful when print is cancelled early).
    pauses : list[PauseInterval]
        All pause/resume intervals during the print.
    alerts : list[dict]
        HMS alerts raised during the print (``{code, severity, message}``).
    nozzle_stats : TemperatureStats
        Nozzle temperature statistics.
    bed_stats : TemperatureStats
        Bed temperature statistics.
    filament_mapping : list[int]
        AMS slot mapping at the time the print started.
    firmware_version : str | None
        Firmware version of the printer at the time of the print.
    """

    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    printer_serial: str = ""
    job_name: str = ""
    gcode_file: str = ""
    subtask_id: str = ""

    started_at: str = field(default_factory=_now_iso)
    ended_at: str | None = None
    outcome: str = "in_progress"

    total_layers: int = 0
    peak_progress_pct: float = 0.0

    pauses: list[PauseInterval] = field(default_factory=list)
    alerts: list[dict] = field(default_factory=list)

    nozzle_stats: TemperatureStats = field(default_factory=TemperatureStats)
    bed_stats: TemperatureStats = field(default_factory=TemperatureStats)

    filament_mapping: list[int] = field(default_factory=list)
    firmware_version: str | None = None

    # Internal monotonic start time for duration calculation
    _started_monotonic: float = field(default_factory=_now_ts, repr=False, compare=False)

    @property
    def is_complete(self) -> bool:
        return self.outcome != "in_progress"

    @property
    def duration_seconds(self) -> float:
        """Elapsed seconds (in-progress) or total duration (completed)."""
        if self.ended_at:
            from datetime import datetime
            try:
                t0 = datetime.fromisoformat(self.started_at)
                t1 = datetime.fromisoformat(self.ended_at)
                return (t1 - t0).total_seconds()
            except ValueError:
                pass
        return _now_ts() - self._started_monotonic

    @property
    def total_pause_seconds(self) -> float:
        """Sum of all completed pause intervals."""
        return sum(p.duration_seconds or 0.0 for p in self.pauses)

    def to_dict(self) -> dict:
        """Serialise to a JSON-ready dict for delivery to layerly.cloud."""
        return {
            "session_id": self.session_id,
            "printer_serial": self.printer_serial,
            "job_name": self.job_name,
            "gcode_file": self.gcode_file,
            "subtask_id": self.subtask_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "outcome": self.outcome,
            "duration_seconds": round(self.duration_seconds, 1),
            "total_pause_seconds": round(self.total_pause_seconds, 1),
            "total_layers": self.total_layers,
            "peak_progress_pct": round(self.peak_progress_pct, 1),
            "pauses": [
                {"paused_at": p.paused_at, "resumed_at": p.resumed_at,
                 "duration_seconds": p.duration_seconds}
                for p in self.pauses
            ],
            "alerts": self.alerts,
            "temperatures": {
                "nozzle": self.nozzle_stats.to_dict(),
                "bed": self.bed_stats.to_dict(),
            },
            "filament_mapping": self.filament_mapping,
            "firmware_version": self.firmware_version,
        }


# ---------------------------------------------------------------------------
# Tracker
# ---------------------------------------------------------------------------


class SessionTracker:
    """
    Wires onto :class:`~layerly_bambu.connection.PrinterConnection` callbacks
    to automatically build and close :class:`PrintSession` objects.

    Parameters
    ----------
    serial : str
        Printer serial number embedded in every session.

    Example
    -------
    ::

        tracker = SessionTracker(serial="01S00C000000000")
        conn = PrinterConnection(
            ...,
            on_state=tracker.on_state,
            on_print_start=tracker.on_start,
            on_print_end=tracker.on_end,
        )
        # After print finishes:
        session_dict = tracker.last.to_dict()
    """

    def __init__(self, serial: str):
        self._serial = serial
        self._current: PrintSession | None = None
        self._last: PrintSession | None = None
        self._was_paused = False

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def current(self) -> PrintSession | None:
        """Active in-progress session, or ``None`` if the printer is idle."""
        return self._current

    @property
    def last(self) -> PrintSession | None:
        """The most recently completed session."""
        return self._last

    # ------------------------------------------------------------------
    # Callbacks — compatible with PrinterConnection signature
    # ------------------------------------------------------------------

    def on_start(self, snap: "PrinterSnapshot") -> None:
        """Call this when a print begins (``on_print_start`` callback)."""
        self._current = PrintSession(
            printer_serial=self._serial,
            job_name=snap.job_name or "",
            gcode_file=snap.gcode_file or "",
            subtask_id=snap.subtask_id or "",
            total_layers=snap.total_layers,
            firmware_version=snap.firmware_version,
        )
        self._was_paused = False

    def on_state(self, snap: "PrinterSnapshot") -> None:
        """
        Call this on every state update (``on_state`` callback).

        Accumulates temperature readings, progress, alerts, and detects
        pause / resume transitions.
        """
        if not self._current:
            return

        s = self._current

        # Progress
        if snap.progress_pct > s.peak_progress_pct:
            s.peak_progress_pct = snap.progress_pct
        if snap.total_layers > s.total_layers:
            s.total_layers = snap.total_layers

        # Temperatures
        s.nozzle_stats.record(snap.heaters.nozzle.actual)
        s.bed_stats.record(snap.heaters.bed.actual)

        # Alerts (deduplicate by code)
        existing_codes = {a["code"] for a in s.alerts}
        for alert in snap.alerts:
            if alert.code not in existing_codes:
                s.alerts.append({
                    "code": alert.code,
                    "severity": alert.severity.name,
                    "message": alert.message,
                })
                existing_codes.add(alert.code)

        # Pause / resume detection
        is_paused = snap.gcode_state == "PAUSE"
        if is_paused and not self._was_paused:
            s.pauses.append(PauseInterval(paused_at=_now_iso()))
        elif not is_paused and self._was_paused and s.pauses:
            last_pause = s.pauses[-1]
            if last_pause.resumed_at is None:
                last_pause.resumed_at = _now_iso()
        self._was_paused = is_paused

    def on_end(self, snap: "PrinterSnapshot") -> None:
        """Call this when a print finishes (``on_print_end`` callback)."""
        if not self._current:
            return

        s = self._current
        s.ended_at = _now_iso()
        s.outcome = "success" if snap.gcode_state == "FINISH" else "failed"

        # Close any open pause interval
        if s.pauses and s.pauses[-1].resumed_at is None:
            s.pauses[-1].resumed_at = s.ended_at

        self._last = s
        self._current = None
        self._was_paused = False

    def cancel(self) -> PrintSession | None:
        """
        Mark the in-progress session as cancelled and return it.

        Call this when the user manually stops a print rather than waiting
        for the ``FAILED`` state from the printer.
        """
        if not self._current:
            return None
        s = self._current
        s.ended_at = _now_iso()
        s.outcome = "cancelled"
        if s.pauses and s.pauses[-1].resumed_at is None:
            s.pauses[-1].resumed_at = s.ended_at
        self._last = s
        self._current = None
        self._was_paused = False
        return s
