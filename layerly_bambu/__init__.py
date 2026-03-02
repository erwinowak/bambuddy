"""
layerly_bambu
=============
Bambu Lab printer integration SDK for layerly.cloud.

This package provides a clean, asyncio-first Python interface for:

  - Authenticating with the Bambu Lab Cloud REST API
  - Discovering printers on the local network via SSDP
  - Connecting to printers via encrypted MQTT
  - Decoding printer telemetry into typed dataclasses
  - Building and sending printer commands
  - Uploading print files via FTPS

Quick start
-----------
Cloud authentication::

    from layerly_bambu import CloudSession, BambuRegion, CloudConfig

    async with CloudSession(CloudConfig(region=BambuRegion.GLOBAL)) as session:
        result = await session.authenticate("you@example.com", "password")
        if result.needs_second_factor:
            # handle TOTP or email verification
            ...
        devices = await session.list_devices()

Local printer connection::

    from layerly_bambu import PrinterConnection, LayerlyBambuConfig

    cfg = LayerlyBambuConfig()
    conn = PrinterConnection("192.168.1.50", "01S00C000000000", "abc123", config=cfg.mqtt)
    await conn.start()

Network discovery::

    from layerly_bambu import Scanner

    printers = await Scanner().scan()
    for p in printers:
        print(p.serial, p.ip, p.model)

Sending commands::

    from layerly_bambu import commands

    await conn.send_command(commands.pause_print())
    await conn.send_command(commands.set_chamber_light(on=True))
    await conn.send_command(commands.set_speed(3))  # Sport

File upload::

    from pathlib import Path
    from layerly_bambu import FileTransfer

    transfer = FileTransfer("192.168.1.50", "abc123")
    remote = await transfer.upload(Path("model.3mf"))
"""

from .cloud import AuthResult, BoundDevice, CloudSession, SlicerPreset, TokenBundle
from .commands import (
    load_filament,
    pause_print,
    push_k_profile,
    request_full_status,
    request_k_profiles,
    resume_print,
    set_air_filtration,
    set_airduct_mode,
    set_auto_recovery,
    set_chamber_light,
    set_first_layer_inspection,
    set_spaghetti_detection,
    set_speed,
    set_timelapse,
    skip_objects,
    start_print,
    stop_print,
    unload_filament,
)
from .config import (
    BambuRegion,
    CloudConfig,
    DiscoveryConfig,
    FtpConfig,
    LayerlyBambuConfig,
    MqttConfig,
)
from .connection import PrinterConnection, RawMessage
from .discovery import FoundPrinter, Scanner
from .exceptions import (
    AuthenticationError,
    CloudApiError,
    CommandError,
    ConnectionError,
    DiscoveryError,
    LayerlyBambuError,
    TransferError,
    VerificationRequired,
)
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
from .transfer import FileTransfer

__version__ = "1.0.0"
__all__ = [
    # Config
    "BambuRegion",
    "CloudConfig",
    "DiscoveryConfig",
    "FtpConfig",
    "LayerlyBambuConfig",
    "MqttConfig",
    # Cloud
    "AuthResult",
    "BoundDevice",
    "CloudSession",
    "SlicerPreset",
    "TokenBundle",
    # Connection
    "PrinterConnection",
    "RawMessage",
    # Discovery
    "FoundPrinter",
    "Scanner",
    # Commands
    "load_filament",
    "pause_print",
    "push_k_profile",
    "request_full_status",
    "request_k_profiles",
    "resume_print",
    "set_air_filtration",
    "set_airduct_mode",
    "set_auto_recovery",
    "set_chamber_light",
    "set_first_layer_inspection",
    "set_spaghetti_detection",
    "set_speed",
    "set_timelapse",
    "skip_objects",
    "start_print",
    "stop_print",
    "unload_filament",
    # Printer state
    "AirductMode",
    "AmsUnit",
    "CalibrationProfile",
    "DetectionOptions",
    "FanSpeeds",
    "FilamentSlot",
    "HeaterSet",
    "HmsAlert",
    "NozzleSpec",
    "PrinterSnapshot",
    "Severity",
    "SpeedProfile",
    "TemperatureReading",
    "stage_label",
    # Transfer
    "FileTransfer",
    # Exceptions
    "LayerlyBambuError",
    "AuthenticationError",
    "VerificationRequired",
    "CloudApiError",
    "ConnectionError",
    "TransferError",
    "DiscoveryError",
    "CommandError",
]
