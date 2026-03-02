"""
layerly_bambu
=============
Bambu Lab printer integration SDK for layerly.cloud.

This package provides a clean, asyncio-first Python interface for:

  - Authenticating with the Bambu Lab Cloud REST API (+ token auto-refresh)
  - Discovering printers on the local network via SSDP
  - Connecting to printers via encrypted MQTT with active heartbeat
  - Decoding printer telemetry into typed dataclasses
  - Building and sending printer commands
  - Uploading print files via FTPS
  - Tracking print sessions from start to finish
  - Dispatching events to layerly.cloud with queue / retry / sampling
  - Managing a fleet of printers via PrinterManager
  - Building RTSP / MJPEG camera stream URLs

Minimal production setup
------------------------
::

    from layerly_bambu import PrinterManager, LayerlyBambuConfig, LayerlyCloudConfig

    cfg = LayerlyBambuConfig()
    cfg.layerly.api_key = "lyr_..."
    cfg.layerly.base_url = "https://layerly.cloud"

    async with PrinterManager(cfg) as mgr:
        await mgr.add_printer("192.168.1.50", "01S00C000000000", "access_code")
        # Events are automatically dispatched to layerly.cloud
"""

# --- Config ---
from .config import (
    BambuRegion,
    CloudConfig,
    DiscoveryConfig,
    FtpConfig,
    HeartbeatConfig,
    LayerlyBambuConfig,
    LayerlyCloudConfig,
    MqttConfig,
)

# --- Cloud ---
from .cloud import AuthResult, BoundDevice, CloudSession, SlicerPreset, TokenBundle

# --- Connection ---
from .connection import PrinterConnection, RawMessage

# --- Discovery ---
from .discovery import FoundPrinter, Scanner

# --- Commands (re-exported as module for dot-access: commands.pause_print()) ---
from . import commands
from .commands import (
    load_filament,
    pause_print,
    push_k_profile,
    request_firmware_info,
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

# --- Printer state ---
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

# --- Transfer ---
from .transfer import FileTransfer

# --- Session tracking ---
from .session import PauseInterval, PrintSession, SessionTracker, TemperatureStats

# --- Webhook dispatcher ---
from .webhook import DispatchStats, EventKind, WebhookDispatcher

# --- Fleet manager ---
from .manager import PrinterManager

# --- Camera ---
from .camera import CameraStream

# --- Exceptions ---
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

__version__ = "1.1.0"

__all__ = [
    # Config
    "BambuRegion",
    "CloudConfig",
    "DiscoveryConfig",
    "FtpConfig",
    "HeartbeatConfig",
    "LayerlyBambuConfig",
    "LayerlyCloudConfig",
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
    "commands",
    "load_filament",
    "pause_print",
    "push_k_profile",
    "request_firmware_info",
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
    # Session tracking
    "PauseInterval",
    "PrintSession",
    "SessionTracker",
    "TemperatureStats",
    # Webhook
    "DispatchStats",
    "EventKind",
    "WebhookDispatcher",
    # Fleet
    "PrinterManager",
    # Camera
    "CameraStream",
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
