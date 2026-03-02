"""
layerly_bambu.manager
~~~~~~~~~~~~~~~~~~~~~
Fleet manager: orchestrates multiple :class:`~layerly_bambu.connection.PrinterConnection`
instances and pipes their events through
:class:`~layerly_bambu.webhook.WebhookDispatcher` to layerly.cloud.

The :class:`PrinterManager` is the main entry point for production use.
It ties together every other SDK component:

  - Holds a registry of printers (keyed by serial)
  - Opens / closes MQTT connections on demand
  - Runs heartbeat tasks for every live connection
  - Tracks print sessions via :class:`~layerly_bambu.session.SessionTracker`
  - Delivers all events to layerly.cloud through the webhook dispatcher
  - Exposes the latest snapshot for each printer

Usage::

    from layerly_bambu.manager import PrinterManager
    from layerly_bambu.config import LayerlyBambuConfig, LayerlyCloudConfig

    cfg = LayerlyBambuConfig()
    cfg.layerly.api_key = "lyr_..."
    cfg.layerly.base_url = "https://layerly.cloud"

    async with PrinterManager(cfg) as mgr:
        await mgr.add_printer("192.168.1.50", "01S00C000000000", "abc123")
        await mgr.add_printer("192.168.1.51", "01P00A000000000", "xyz789")

        # Get current state of any printer
        snap = mgr.snapshot("01S00C000000000")

        # Send a command
        from layerly_bambu import commands
        await mgr.send_command("01S00C000000000", commands.set_chamber_light(on=True))

        # Remove a printer
        await mgr.remove_printer("01P00A000000000")
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from . import commands
from .config import LayerlyBambuConfig
from .connection import PrinterConnection
from .printer import PrinterSnapshot
from .session import SessionTracker
from .webhook import EventKind, WebhookDispatcher

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Internal printer record
# ---------------------------------------------------------------------------


@dataclass
class _PrinterEntry:
    serial: str
    ip: str
    model: str | None
    connection: PrinterConnection
    tracker: SessionTracker
    heartbeat_task: asyncio.Task | None = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------


class PrinterManager:
    """
    Central orchestrator for a fleet of Bambu Lab printers.

    Parameters
    ----------
    config : LayerlyBambuConfig
        Full SDK configuration including layerly.cloud settings.

    Notes
    -----
    Use as an async context manager to ensure all connections and the webhook
    dispatcher are cleanly shut down::

        async with PrinterManager(cfg) as mgr:
            ...
    """

    def __init__(self, config: LayerlyBambuConfig | None = None):
        self._cfg = config or LayerlyBambuConfig()
        self._printers: dict[str, _PrinterEntry] = {}
        self._dispatcher: WebhookDispatcher | None = None

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "PrinterManager":
        self._dispatcher = WebhookDispatcher(self._cfg.layerly)
        await self._dispatcher.__aenter__()
        return self

    async def __aexit__(self, *_: Any) -> None:
        # Remove all printers gracefully
        for serial in list(self._printers):
            await self.remove_printer(serial)
        if self._dispatcher:
            await self._dispatcher.__aexit__(None, None, None)

    # ------------------------------------------------------------------
    # Printer registry
    # ------------------------------------------------------------------

    @property
    def serials(self) -> list[str]:
        """Serial numbers of all registered printers."""
        return list(self._printers)

    def snapshot(self, serial: str) -> PrinterSnapshot | None:
        """Return the latest snapshot for *serial*, or ``None`` if unknown."""
        entry = self._printers.get(serial)
        return entry.connection.snapshot if entry else None

    def all_snapshots(self) -> dict[str, PrinterSnapshot]:
        """Return a ``{serial: snapshot}`` dict for all registered printers."""
        return {s: e.connection.snapshot for s, e in self._printers.items()}

    def current_session(self, serial: str):
        """Return the in-progress :class:`~layerly_bambu.session.PrintSession` or ``None``."""
        entry = self._printers.get(serial)
        return entry.tracker.current if entry else None

    def last_session(self, serial: str):
        """Return the last completed :class:`~layerly_bambu.session.PrintSession` or ``None``."""
        entry = self._printers.get(serial)
        return entry.tracker.last if entry else None

    # ------------------------------------------------------------------
    # Adding / removing printers
    # ------------------------------------------------------------------

    async def add_printer(
        self,
        ip: str,
        serial: str,
        access_code: str,
        *,
        model: str | None = None,
    ) -> None:
        """
        Register a printer and open its MQTT connection.

        Parameters
        ----------
        ip : str
            Local IP address of the printer.
        serial : str
            Printer serial number.
        access_code : str
            LAN access code from the printer's network settings.
        model : str | None
            Optional model string for logging and camera URL construction.
        """
        if serial in self._printers:
            logger.debug("Printer %s already registered — skipping", serial)
            return

        tracker = SessionTracker(serial=serial)

        conn = PrinterConnection(
            ip=ip,
            serial=serial,
            access_code=access_code,
            config=self._cfg.mqtt,
            on_state=self._make_state_handler(serial, tracker),
            on_print_start=self._make_start_handler(serial, tracker),
            on_print_end=self._make_end_handler(serial, tracker),
        )

        entry = _PrinterEntry(
            serial=serial,
            ip=ip,
            model=model,
            connection=conn,
            tracker=tracker,
        )
        self._printers[serial] = entry

        await conn.start()
        logger.info("Added printer %s @ %s", serial, ip)

        if self._cfg.heartbeat.enabled:
            entry.heartbeat_task = asyncio.create_task(
                self._heartbeat_loop(serial),
                name=f"heartbeat-{serial}",
            )

        # Notify layerly.cloud that a printer has come online
        await self._dispatch_connection_event(serial, connected=True)

    async def remove_printer(self, serial: str) -> None:
        """Disconnect and deregister a printer."""
        entry = self._printers.pop(serial, None)
        if not entry:
            return
        if entry.heartbeat_task:
            entry.heartbeat_task.cancel()
            try:
                await entry.heartbeat_task
            except asyncio.CancelledError:
                pass
        await entry.connection.stop()
        await self._dispatch_connection_event(serial, connected=False)
        logger.info("Removed printer %s", serial)

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    async def send_command(self, serial: str, payload: dict) -> None:
        """
        Send a command to a specific printer.

        Parameters
        ----------
        serial : str
            Target printer serial.
        payload : dict
            Command dict produced by any function in
            :mod:`layerly_bambu.commands`.
        """
        entry = self._printers.get(serial)
        if not entry:
            raise KeyError(f"Printer {serial!r} is not registered")
        await entry.connection.send_command(payload)

    async def broadcast_command(self, payload: dict) -> None:
        """Send the same command to every registered printer in parallel."""
        await asyncio.gather(
            *(self.send_command(serial, payload) for serial in self._printers),
            return_exceptions=True,
        )

    # ------------------------------------------------------------------
    # Internal callback factories
    # ------------------------------------------------------------------

    def _make_state_handler(self, serial: str, tracker: SessionTracker):
        async def _handler(snap: PrinterSnapshot) -> None:
            tracker.on_state(snap)
            if self._dispatcher:
                from .integration_example import build_layerly_event
                payload = build_layerly_event(snap, serial)
                await self._dispatcher.enqueue(payload, kind=EventKind.STATE, serial=serial)
        return _handler

    def _make_start_handler(self, serial: str, tracker: SessionTracker):
        async def _handler(snap: PrinterSnapshot) -> None:
            tracker.on_start(snap)
            logger.info("Print started on %s: %s", serial, snap.job_name)
            session = tracker.current
            if self._dispatcher and session:
                payload = {
                    "event": "print_start",
                    "serial": serial,
                    "session": session.to_dict(),
                    "snapshot": _snap_to_dict(snap),
                }
                await self._dispatcher.enqueue(payload, kind=EventKind.PRINT_START, serial=serial)
        return _handler

    def _make_end_handler(self, serial: str, tracker: SessionTracker):
        async def _handler(snap: PrinterSnapshot) -> None:
            tracker.on_end(snap)
            session = tracker.last
            logger.info("Print ended on %s: %s (%s)", serial, snap.job_name, snap.gcode_state)
            if self._dispatcher and session:
                payload = {
                    "event": "print_end",
                    "serial": serial,
                    "session": session.to_dict(),
                    "snapshot": _snap_to_dict(snap),
                }
                await self._dispatcher.enqueue(payload, kind=EventKind.PRINT_END, serial=serial)
        return _handler

    # ------------------------------------------------------------------
    # Connection event
    # ------------------------------------------------------------------

    async def _dispatch_connection_event(self, serial: str, *, connected: bool) -> None:
        if not self._dispatcher:
            return
        payload = {
            "event": "connection",
            "serial": serial,
            "connected": connected,
        }
        await self._dispatcher.enqueue(payload, kind=EventKind.CONNECTION, serial=serial)

    # ------------------------------------------------------------------
    # Heartbeat
    # ------------------------------------------------------------------

    async def _heartbeat_loop(self, serial: str) -> None:
        """
        Periodically probe the printer.  If no reply arrives within
        ``stale_after`` seconds the connection is marked offline and a
        reconnect is triggered.
        """
        hb = self._cfg.heartbeat
        while True:
            await asyncio.sleep(hb.interval)

            entry = self._printers.get(serial)
            if not entry:
                break

            conn = entry.connection
            if not conn.connected:
                continue

            try:
                await conn.send_command(commands.request_full_status())
                logger.debug("Heartbeat sent to %s", serial)
            except Exception as exc:
                logger.warning("Heartbeat send failed for %s: %s", serial, exc)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _snap_to_dict(snap: PrinterSnapshot) -> dict:
    """Minimal snapshot dict for embedding in event payloads."""
    return {
        "gcode_state": snap.gcode_state,
        "progress_pct": round(snap.progress_pct, 1),
        "layer": snap.current_layer,
        "total_layers": snap.total_layers,
        "nozzle_actual": snap.heaters.nozzle.actual,
        "bed_actual": snap.heaters.bed.actual,
        "job_name": snap.job_name,
    }
