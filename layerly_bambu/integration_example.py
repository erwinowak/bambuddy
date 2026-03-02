"""
layerly_bambu — integration example for layerly.cloud
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
This module shows how layerly.cloud can embed the SDK to:

  1. Authenticate a user's Bambu Lab account and persist the token.
  2. Discover printers on their local network.
  3. Open a live MQTT connection and stream printer state.
  4. Send commands (pause, speed, light, etc.).
  5. Upload a 3MF print file and start a print.

Run directly to try the discovery + MQTT demo::

    python -m layerly_bambu.integration_example
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from layerly_bambu import (
    BambuRegion,
    CloudConfig,
    CloudSession,
    DiscoveryConfig,
    FileTransfer,
    FtpConfig,
    LayerlyBambuConfig,
    MqttConfig,
    PrinterConnection,
    PrinterSnapshot,
    Scanner,
    commands,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 1.  Cloud authentication
# ---------------------------------------------------------------------------

async def cloud_login_example(email: str, password: str) -> str | None:
    """
    Authenticate with Bambu Lab Cloud and return the access token string.

    In a real layerly.cloud flow you would:
      - Store the returned token encrypted in the user's account record.
      - Restore it via ``session.restore_token(saved_token)`` on subsequent requests.
      - Re-run the full login only when the token expires.
    """
    cfg = CloudConfig(region=BambuRegion.GLOBAL, http_timeout=20.0)

    async with CloudSession(cfg) as session:
        result = await session.authenticate(email, password)

        if result.needs_second_factor:
            if result.second_factor_kind == "totp":
                code = input("Enter your authenticator app code: ")
                await session.complete_totp(result.tfa_key, code)
            else:
                code = input("Enter the code sent to your e-mail: ")
                await session.complete_email_code(email, code)

        token_bundle = session.current_token()
        logger.info("Authenticated. Token expires at %s", token_bundle.expires_at)

        # List printers registered to this account
        devices = await session.list_devices()
        for dev in devices:
            logger.info("Device: %s  serial=%s  model=%s", dev.name, dev.serial, dev.model)

        return token_bundle.access_token if token_bundle else None


# ---------------------------------------------------------------------------
# 2.  Local network discovery
# ---------------------------------------------------------------------------

async def discover_printers() -> list[dict]:
    """
    Scan the local network for Bambu Lab printers.

    Returns a list of dicts suitable for storing in layerly.cloud's database
    as candidate printer records.
    """
    cfg = DiscoveryConfig(scan_timeout=10.0)
    scanner = Scanner(cfg)
    found = await scanner.scan()

    results = []
    for p in found:
        logger.info("Found: %s  ip=%s  model=%s", p.serial, p.ip, p.model)
        results.append(p.to_dict())

    return results


# ---------------------------------------------------------------------------
# 3.  Live printer monitoring
# ---------------------------------------------------------------------------

async def monitor_printer(ip: str, serial: str, access_code: str) -> None:
    """
    Connect to a printer and print state updates for 30 seconds.
    """
    cfg = MqttConfig(
        keepalive=60,
        command_qos=1,
        log_messages=True,
        log_buffer_size=50,
    )

    events: list[PrinterSnapshot] = []

    async def on_state(snap: PrinterSnapshot) -> None:
        events.append(snap)
        logger.info(
            "[%s] state=%s  progress=%.1f%%  layer=%d/%d  nozzle=%.1f°",
            serial,
            snap.gcode_state,
            snap.progress_pct,
            snap.current_layer,
            snap.total_layers,
            snap.heaters.nozzle.actual,
        )
        if snap.alerts:
            for alert in snap.alerts:
                logger.warning("HMS alert [%s] %s", alert.severity.name, alert.message)

    async def on_print_start(snap: PrinterSnapshot) -> None:
        logger.info("Print started: %s", snap.job_name)

    async def on_print_end(snap: PrinterSnapshot) -> None:
        logger.info("Print finished: state=%s", snap.gcode_state)

    conn = PrinterConnection(
        ip=ip,
        serial=serial,
        access_code=access_code,
        config=cfg,
        on_state=on_state,
        on_print_start=on_print_start,
        on_print_end=on_print_end,
    )

    await conn.start()

    # Request a full status dump so we get current state immediately
    await asyncio.sleep(1)
    await conn.send_command(commands.request_full_status())

    # Run for 30 seconds, then send a demo command and disconnect
    await asyncio.sleep(30)

    # Example: enable chamber light, then stop
    await conn.send_command(commands.set_chamber_light(on=True))
    await conn.stop()

    logger.info("Captured %d state updates", len(events))


# ---------------------------------------------------------------------------
# 4.  Upload and start a print
# ---------------------------------------------------------------------------

async def upload_and_print(
    ip: str,
    serial: str,
    access_code: str,
    local_file: Path,
    printer_model: str | None = None,
) -> None:
    """
    Upload a 3MF file to the printer, then start a print.

    Parameters
    ----------
    ip : str
        Printer IP address.
    serial : str
        Printer serial number.
    access_code : str
        LAN access code.
    local_file : Path
        Path to the .3mf / .gcode file on disk.
    printer_model : str | None
        Model code (used to select the correct FTP SSL mode).
    """
    ftp_cfg = FtpConfig(timeout=60.0, max_retries=3, upload_path="/cache/")

    total_size = local_file.stat().st_size

    def report_progress(sent: int, total: int) -> None:
        pct = sent / total * 100 if total else 0
        logger.info("Upload: %.1f%%", pct)

    transfer = FileTransfer(
        ip=ip,
        access_code=access_code,
        config=ftp_cfg,
        printer_model=printer_model,
        on_progress=report_progress,
    )

    remote_path = await transfer.upload(local_file)
    logger.info("Uploaded to %s", remote_path)

    # Connect via MQTT and issue the print command
    conn = PrinterConnection(ip=ip, serial=serial, access_code=access_code)
    await conn.start()
    await asyncio.sleep(1)

    print_cmd = commands.start_print(
        filename=remote_path,
        plate=1,
        timelapse=True,
        bed_leveling=True,
        flow_calibration=False,
        vibration_compensation=True,
        layer_inspect=True,
    )
    await conn.send_command(print_cmd)
    logger.info("Print command sent for %s", local_file.name)

    await conn.stop()


# ---------------------------------------------------------------------------
# 5.  Layerly webhook payload builder
# ---------------------------------------------------------------------------

def build_layerly_event(snap: PrinterSnapshot, serial: str) -> dict:
    """
    Convert a :class:`PrinterSnapshot` to a JSON-serialisable dict ready to be
    POSTed to layerly.cloud's inbound event endpoint.

    This is the glue function that bridges the SDK and the layerly.cloud backend.
    """
    return {
        "source": "bambu",
        "serial": serial,
        "online": snap.online,
        "job": {
            "name": snap.job_name,
            "state": snap.gcode_state,
            "progress_pct": round(snap.progress_pct, 1),
            "remaining_s": snap.remaining_seconds,
            "layer": snap.current_layer,
            "total_layers": snap.total_layers,
        },
        "temperatures": {
            "nozzle": {"actual": snap.heaters.nozzle.actual, "target": snap.heaters.nozzle.target},
            "bed": {"actual": snap.heaters.bed.actual, "target": snap.heaters.bed.target},
            "chamber": (
                {"actual": snap.heaters.chamber.actual} if snap.heaters.chamber else None
            ),
        },
        "fans": {
            "part_cooling": snap.fans.part_cooling,
            "auxiliary": snap.fans.auxiliary,
            "chamber_exhaust": snap.fans.chamber_exhaust,
        },
        "ams": [
            {
                "unit": unit.unit_id,
                "humidity_pct": unit.humidity_pct,
                "slots": [
                    {
                        "index": slot.slot_index,
                        "filament_id": slot.filament_id,
                        "color": slot.color_hex,
                        "material": slot.material,
                    }
                    for slot in unit.slots
                ],
            }
            for unit in snap.ams_units
        ],
        "alerts": [
            {"code": a.code, "severity": a.severity.name, "message": a.message}
            for a in snap.alerts
        ],
        "speed_profile": snap.speed_profile.name,
        "firmware": snap.firmware_version,
        "wifi_rssi": snap.wifi_rssi,
    }


# ---------------------------------------------------------------------------
# Entry point for quick manual testing
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    async def _main():
        logger.info("Scanning for printers on the local network …")
        printers = await discover_printers()
        if not printers:
            logger.info("No printers found. Make sure the printer is on the same network.")
            return

        first = printers[0]
        logger.info("Using printer %s @ %s", first["serial"], first["ip"])
        logger.info("Enter the access code from the printer's network settings:")
        code = input("Access code: ")

        await monitor_printer(first["ip"], first["serial"], code)

    asyncio.run(_main())
