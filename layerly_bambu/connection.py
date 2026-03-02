"""
layerly_bambu.connection
~~~~~~~~~~~~~~~~~~~~~~~~
Async MQTT connection to a single Bambu Lab printer.

The class :class:`PrinterConnection` wraps paho-mqtt (v2 callback API) and
exposes an asyncio-friendly interface.  It handles:

  - TLS handshake with the printer's self-signed certificate
  - Automatic reconnection with configurable back-off
  - Decoding of the printer's binary-JSON telemetry into :class:`~layerly_bambu.printer.PrinterSnapshot`
  - Publishing commands via :meth:`send_command`
  - Optional in-memory message log for debugging

Usage::

    from layerly_bambu.connection import PrinterConnection
    from layerly_bambu.config import MqttConfig

    async def handle(snap):
        print(snap.gcode_state, snap.progress_pct)

    conn = PrinterConnection(
        ip="192.168.1.50",
        serial="01S00C000000000",
        access_code="12345678",
        on_state=handle,
    )
    await conn.start()
    # ...
    await conn.stop()

.. important::
   Always use ``qos=1`` for outgoing commands.  Printers silently drop
   QoS-0 messages when they are busy sending status updates.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Awaitable

import paho.mqtt.client as mqtt

from .config import HeartbeatConfig, MqttConfig
from .exceptions import ConnectionError as BambuConnectionError
from .printer import (
    AirductMode,
    AmsUnit,
    CalibrationProfile,
    DetectionOptions,
    FanSpeeds,
    FilamentSlot,
    HeaterSet,
    HmsAlert,
    NozzleSpec,
    PrinterSnapshot,
    Severity,
    SpeedProfile,
    TemperatureReading,
    stage_label,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

StateCallback = Callable[[PrinterSnapshot], Awaitable[None] | None]


@dataclass
class RawMessage:
    """A single MQTT message captured in the debug log."""

    ts: str
    topic: str
    direction: str      # "rx" or "tx"
    payload: dict


# ---------------------------------------------------------------------------
# Topic helpers
# ---------------------------------------------------------------------------

def _report_topic(serial: str) -> str:
    return f"device/{serial}/report"


def _request_topic(serial: str) -> str:
    return f"device/{serial}/request"


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------


class PrinterConnection:
    """
    Maintains a persistent MQTT session to one Bambu Lab printer.

    Parameters
    ----------
    ip : str
        Local IP address of the printer.
    serial : str
        Printer serial number (used as MQTT client ID and topic root).
    access_code : str
        20-character LAN access code shown in the printer's network settings.
    config : MqttConfig | None
        MQTT configuration.  Defaults are used when ``None``.
    heartbeat : HeartbeatConfig | None
        Heartbeat / stale-connection config.  When ``None`` heartbeats are
        disabled.
    on_state : StateCallback | None
        Async or sync callable invoked whenever the printer snapshot changes.
    on_print_start : StateCallback | None
        Called when a print transitions into the RUNNING state.
    on_print_end : StateCallback | None
        Called when a print reaches FINISH or FAILED.
    """

    _MQTT_USER = "bblp"

    def __init__(
        self,
        ip: str,
        serial: str,
        access_code: str,
        *,
        config: MqttConfig | None = None,
        heartbeat: HeartbeatConfig | None = None,
        on_state: StateCallback | None = None,
        on_print_start: StateCallback | None = None,
        on_print_end: StateCallback | None = None,
    ):
        self._ip = ip
        self._serial = serial
        self._access_code = access_code
        self._cfg = config or MqttConfig()
        self._hb = heartbeat

        self._on_state = on_state
        self._on_print_start = on_print_start
        self._on_print_end = on_print_end

        self._snapshot = PrinterSnapshot()
        self._client: mqtt.Client | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._reconnect_count = 0
        self._last_rx_time = 0.0
        self._stale_monitor_task: asyncio.Task | None = None

        self._prev_gcode_state: str | None = None
        self._saw_running = False          # guard for duplicate print-start events
        self._completion_fired = False     # guard for duplicate print-end events

        self._log: deque[RawMessage] = deque(maxlen=self._cfg.log_buffer_size)
        self._seq = 0                      # monotonic sequence number for commands

    # ------------------------------------------------------------------
    # Public properties
    # ------------------------------------------------------------------

    @property
    def snapshot(self) -> PrinterSnapshot:
        """Latest known printer state (may be stale if connection dropped)."""
        return self._snapshot

    @property
    def connected(self) -> bool:
        return self._snapshot.online

    @property
    def message_log(self) -> list[RawMessage]:
        """Return a copy of the debug message log (most recent last)."""
        return list(self._log)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Connect to the printer and begin receiving telemetry."""
        self._loop = asyncio.get_running_loop()
        self._last_rx_time = time.monotonic()
        self._client = self._build_client()
        self._client.connect_async(self._ip, self._cfg.port, self._cfg.keepalive)
        self._client.loop_start()

        if self._hb and self._hb.enabled:
            self._stale_monitor_task = asyncio.create_task(
                self._stale_monitor(),
                name=f"stale-monitor-{self._serial}",
            )

    async def stop(self) -> None:
        """Disconnect and clean up."""
        if self._stale_monitor_task:
            self._stale_monitor_task.cancel()
            try:
                await self._stale_monitor_task
            except asyncio.CancelledError:
                pass
            self._stale_monitor_task = None
        if self._client:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None
        self._snapshot = PrinterSnapshot(online=False)

    # ------------------------------------------------------------------
    # Stale-connection monitor
    # ------------------------------------------------------------------

    async def _stale_monitor(self) -> None:
        """
        Runs as a background task while connected.

        Checks ``_last_rx_time`` every ``heartbeat.interval`` seconds.
        If no message has been received for ``heartbeat.stale_after`` seconds,
        the connection is considered dead and a reconnect is forced.
        """
        assert self._hb
        while True:
            await asyncio.sleep(self._hb.interval)
            if not self._client:
                break
            age = time.monotonic() - self._last_rx_time
            if age > self._hb.stale_after and self._snapshot.online:
                logger.warning(
                    "No message from %s for %.0fs (threshold %.0fs) — forcing reconnect",
                    self._serial, age, self._hb.stale_after,
                )
                self._snapshot = PrinterSnapshot(online=False)
                self._fire(self._on_state, self._snapshot)
                try:
                    self._client.reconnect()
                    self._last_rx_time = time.monotonic()
                except Exception as exc:
                    logger.error("Force-reconnect failed for %s: %s", self._serial, exc)

    async def send_command(self, payload: dict) -> None:
        """
        Publish a JSON command to the printer's request topic.

        The ``sequence_id`` field is injected automatically.
        """
        if not self._client:
            raise BambuConnectionError("Not connected")
        self._seq += 1
        payload.setdefault("sequence_id", str(self._seq).zfill(8))
        raw = json.dumps(payload)
        self._client.publish(
            _request_topic(self._serial),
            raw,
            qos=self._cfg.command_qos,
        )
        if self._cfg.log_messages:
            self._log.append(RawMessage(
                ts=_utcnow(),
                topic=_request_topic(self._serial),
                direction="tx",
                payload=payload,
            ))

    # ------------------------------------------------------------------
    # MQTT client construction
    # ------------------------------------------------------------------

    def _build_client(self) -> mqtt.Client:
        client = mqtt.Client(
            client_id=self._serial,
            protocol=mqtt.MQTTv311,
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        )
        client.username_pw_set(self._MQTT_USER, self._access_code)

        tls_ctx = ssl.create_default_context()
        tls_ctx.check_hostname = False
        tls_ctx.verify_mode = ssl.CERT_NONE
        client.tls_set_context(tls_ctx)

        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message

        reconnect_delay = int(self._cfg.reconnect_delay)
        client.reconnect_delay_set(min_delay=reconnect_delay, max_delay=reconnect_delay * 4)
        return client

    # ------------------------------------------------------------------
    # MQTT callbacks (called from paho's network thread)
    # ------------------------------------------------------------------

    def _on_connect(self, client: mqtt.Client, _userdata, _flags, reason_code, _props) -> None:
        if reason_code == 0:
            logger.info("Connected to printer %s at %s", self._serial, self._ip)
            self._reconnect_count = 0
            client.subscribe(_report_topic(self._serial), qos=1)
            self._snapshot = PrinterSnapshot(online=True)
            self._fire(self._on_state, self._snapshot)
        else:
            logger.warning("Connection to %s refused: rc=%s", self._serial, reason_code)

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _props) -> None:
        self._snapshot = PrinterSnapshot(online=False)
        self._reconnect_count += 1
        logger.warning("Disconnected from %s (rc=%s, attempt %d)", self._serial, reason_code, self._reconnect_count)
        self._fire(self._on_state, self._snapshot)

    def _on_message(self, _client: mqtt.Client, _userdata, message: mqtt.MQTTMessage) -> None:
        self._last_rx_time = time.monotonic()
        try:
            payload = json.loads(message.payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return

        if self._cfg.log_messages:
            self._log.append(RawMessage(
                ts=_utcnow(),
                topic=message.topic,
                direction="rx",
                payload=payload,
            ))

        self._ingest(payload)

    # ------------------------------------------------------------------
    # Telemetry ingestion
    # ------------------------------------------------------------------

    def _ingest(self, payload: dict) -> None:
        """Decode an incoming MQTT payload and update the snapshot."""
        changed = False

        print_data = payload.get("print", {})
        device_data = payload.get("device", {})
        info_data = payload.get("info", {})

        if print_data:
            changed = self._update_from_print(print_data) or changed
        if device_data:
            changed = self._update_from_device(device_data) or changed
        if info_data:
            changed = self._update_from_info(info_data) or changed

        if changed:
            self._snapshot.raw = payload
            self._fire(self._on_state, self._snapshot)
            self._check_print_lifecycle()

    def _update_from_print(self, p: dict) -> bool:
        s = self._snapshot
        prev_state = s.gcode_state

        if "gcode_state" in p:
            s.gcode_state = p["gcode_state"]
        if "subtask_name" in p:
            s.job_name = p["subtask_name"] or None
        if "gcode_file" in p:
            s.gcode_file = p["gcode_file"] or None
        if "subtask_id" in p:
            s.subtask_id = p["subtask_id"] or None
        if "mc_percent" in p:
            pct = float(p["mc_percent"])
            if pct > 0:
                s.progress_pct = pct
        if "mc_remaining_time" in p:
            s.remaining_seconds = int(p["mc_remaining_time"]) * 60
        if "layer_num" in p and int(p["layer_num"]) > 0:
            s.current_layer = int(p["layer_num"])
        if "total_layer_num" in p:
            s.total_layers = int(p["total_layer_num"])

        if "stg_cur" in p:
            s.active_stage = int(p["stg_cur"])
        if "stg" in p and isinstance(p["stg"], list):
            s.pending_stages = p["stg"]

        # Temperatures
        if "bed_temper" in p or "bed_target_temper" in p:
            s.heaters.bed = TemperatureReading(
                actual=float(p.get("bed_temper", s.heaters.bed.actual)),
                target=float(p.get("bed_target_temper", s.heaters.bed.target)),
            )
        if "nozzle_temper" in p or "nozzle_target_temper" in p:
            s.heaters.nozzle = TemperatureReading(
                actual=float(p.get("nozzle_temper", s.heaters.nozzle.actual)),
                target=float(p.get("nozzle_target_temper", s.heaters.nozzle.target)),
            )
        if "chamber_temper" in p:
            ct = float(p["chamber_temper"])
            if s.heaters.chamber is None:
                s.heaters.chamber = TemperatureReading()
            s.heaters.chamber.actual = ct

        # Fans
        if "cooling_fan_speed" in p:
            raw = int(p["cooling_fan_speed"])
            s.fans.part_cooling = round(raw / 15 * 100) if raw <= 15 else raw
        if "big_fan1_speed" in p:
            raw = int(p["big_fan1_speed"])
            s.fans.auxiliary = round(raw / 15 * 100) if raw <= 15 else raw
        if "big_fan2_speed" in p:
            raw = int(p["big_fan2_speed"])
            s.fans.chamber_exhaust = round(raw / 15 * 100) if raw <= 15 else raw
        if "heatbreak_fan_speed" in p:
            raw = int(p["heatbreak_fan_speed"])
            s.fans.heatbreak = round(raw / 15 * 100) if raw <= 15 else raw

        # Lighting and peripherals
        if "lights_report" in p:
            for entry in p["lights_report"]:
                if entry.get("node") == "chamber_light":
                    s.chamber_light_on = entry.get("mode") == "on"
        if "sdcard" in p:
            s.sdcard_present = bool(p["sdcard"])
        if "timelapse" in p:
            s.timelapse_active = bool(p["timelapse"])
        if "ipcam" in p:
            cam = p["ipcam"]
            s.camera_streaming = bool(cam.get("ipcam_dev", cam.get("enable", False))) if isinstance(cam, dict) else bool(cam)

        # Speed
        if "spd_lvl" in p:
            try:
                s.speed_profile = SpeedProfile(int(p["spd_lvl"]))
            except ValueError:
                pass

        if "tray_now" in p:
            s.active_tray_id = int(p["tray_now"])

        if "wifi_signal" in p:
            sig = p["wifi_signal"]
            try:
                s.wifi_rssi = int(str(sig).replace("dBm", "").strip())
            except (ValueError, AttributeError):
                pass

        # AMS
        ams_data = p.get("ams", {})
        if ams_data and "ams" in ams_data:
            s.ams_units = self._decode_ams(ams_data["ams"])

        # HMS alerts
        hms = p.get("hms", [])
        if hms is not None:
            s.alerts = self._decode_hms(hms)

        # Home flags (bit 11 = save to sdcard)
        if "home_flag" in p:
            flags = int(p["home_flag"])
            s.save_to_sdcard = bool(flags & (1 << 11))

        # Developer / LAN mode (bit 0x20000000 in "fun" field)
        if "fun" in p:
            fun = int(p["fun"])
            s.developer_lan_mode = bool(fun & 0x20000000)

        # AI detection options
        if "xcam" in p:
            s.detection = self._decode_detection(p["xcam"])

        # Printable objects (skip-object feature)
        if "s_obj" in p:
            s.printable_objects = {entry["identify_id"]: entry.get("name", "") for entry in p["s_obj"]}
        if "skip_objects" in p:
            s.skipped_objects = list(p["skip_objects"])

        return s.gcode_state != prev_state or True  # always signal update

    def _update_from_device(self, d: dict) -> bool:
        s = self._snapshot
        extruder_info = d.get("extruder", {}).get("info", [])
        if extruder_info:
            s.nozzles = [
                NozzleSpec(
                    material=e.get("type", ""),
                    diameter_mm=e.get("diameter", ""),
                )
                for e in extruder_info
            ]
        return bool(extruder_info)

    def _update_from_info(self, info: dict) -> bool:
        for module in info.get("module", []):
            if module.get("name") == "ota":
                self._snapshot.firmware_version = module.get("sw_ver")
                return True
        return False

    # ------------------------------------------------------------------
    # Decoders
    # ------------------------------------------------------------------

    @staticmethod
    def _decode_ams(raw_units: list[dict]) -> list[AmsUnit]:
        units = []
        for u in raw_units:
            slots = []
            for t in u.get("tray", []):
                if not t:
                    continue
                slots.append(FilamentSlot(
                    slot_index=int(t.get("id", 0)),
                    filament_id=t.get("tray_id", ""),
                    color_hex=t.get("tray_color", ""),
                    material=t.get("tray_type", ""),
                    brand=t.get("tray_sub_brands", ""),
                    remaining_pct=t.get("remain") if t.get("remain") is not None else None,
                    k_value=float(t["k"]) if t.get("k") else None,
                ))
            units.append(AmsUnit(
                unit_id=int(u.get("id", 0)),
                humidity_pct=u.get("humidity"),
                temperature_c=float(u["temp"]) if u.get("temp") else None,
                slots=slots,
            ))
        return units

    @staticmethod
    def _decode_hms(raw: list[dict]) -> list[HmsAlert]:
        alerts = []
        for entry in raw:
            try:
                sev_val = int(entry.get("severity_level", 3))
                alerts.append(HmsAlert(
                    code=str(entry.get("hms_code", "")),
                    attribute=int(entry.get("hms_attr", 0)),
                    module=int(entry.get("hms_module", 0)),
                    severity=Severity(sev_val) if sev_val in (1, 2, 3, 4) else Severity.COMMON,
                    message=entry.get("hms_msg", ""),
                ))
            except (KeyError, ValueError):
                continue
        return alerts

    @staticmethod
    def _decode_detection(xcam: dict) -> DetectionOptions:
        d = DetectionOptions()
        d.spaghetti_detection = bool(xcam.get("spaghetti_detector", False))
        d.halt_on_spaghetti = bool(xcam.get("print_halt", False))
        d.spaghetti_sensitivity = xcam.get("halt_print_sensitivity", "medium")
        d.first_layer_inspection = bool(xcam.get("first_layer_inspector", False))
        d.print_quality_monitoring = bool(xcam.get("printing_monitor", False))
        d.buildplate_marker = bool(xcam.get("buildplate_marker_detector", False))
        d.allow_skip_parts = bool(xcam.get("allow_skip_parts", False))
        return d

    # ------------------------------------------------------------------
    # Print lifecycle events
    # ------------------------------------------------------------------

    def _check_print_lifecycle(self) -> None:
        state = self._snapshot.gcode_state
        prev = self._prev_gcode_state
        self._prev_gcode_state = state

        if state == "RUNNING" and not self._saw_running:
            self._saw_running = True
            self._completion_fired = False
            self._fire(self._on_print_start, self._snapshot)
        elif state in ("FINISH", "FAILED") and self._saw_running and not self._completion_fired:
            self._completion_fired = True
            self._saw_running = False
            self._fire(self._on_print_end, self._snapshot)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _fire(self, cb: StateCallback | None, snap: PrinterSnapshot) -> None:
        """Schedule a callback (sync or async) on the event loop."""
        if not cb:
            return
        if self._loop and self._loop.is_running():
            result = cb(snap)
            if asyncio.iscoroutine(result):
                fut = asyncio.run_coroutine_threadsafe(result, self._loop)
                fut.add_done_callback(lambda f: f.exception() and logger.error("Callback error: %s", f.exception()))
        else:
            try:
                result = cb(snap)
                if asyncio.iscoroutine(result):
                    result.close()  # discard if no loop
            except Exception as exc:
                logger.error("Callback raised: %s", exc)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()
