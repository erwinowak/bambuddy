"""
layerly_bambu.printer
~~~~~~~~~~~~~~~~~~~~~
Data-class hierarchy representing the full observable state of a Bambu Lab
printer as decoded from MQTT telemetry messages.

All fields are safe to read at any time — the :class:`PrinterSnapshot` is
assembled by :class:`~layerly_bambu.connection.PrinterConnection` and replaced
atomically so callers never see a partially-updated object.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class SpeedProfile(IntEnum):
    """Print-speed presets selectable on the printer."""

    SILENT = 1
    STANDARD = 2
    SPORT = 3
    LUDICROUS = 4


class AirductMode(IntEnum):
    """Chamber air-duct direction."""

    COOLING = 0
    HEATING = 1


class Severity(IntEnum):
    """HMS error severity level."""

    FATAL = 1
    SERIOUS = 2
    COMMON = 3
    INFO = 4


# ---------------------------------------------------------------------------
# Sub-components
# ---------------------------------------------------------------------------


@dataclass
class TemperatureReading:
    """Current and target temperature for a single heater zone."""

    actual: float = 0.0
    target: float = 0.0


@dataclass
class HeaterSet:
    """
    Temperatures for all heater zones reported by the printer.

    ``chamber`` is ``None`` for models that lack a physical chamber sensor
    (P1P, P1S, A1, A1 Mini).
    """

    nozzle: TemperatureReading = field(default_factory=TemperatureReading)
    bed: TemperatureReading = field(default_factory=TemperatureReading)
    chamber: TemperatureReading | None = None


@dataclass
class FanSpeeds:
    """
    Percentage fan speeds (0–100).  ``None`` indicates the printer does not
    expose that sensor.
    """

    part_cooling: int | None = None
    auxiliary: int | None = None
    chamber_exhaust: int | None = None
    heatbreak: int | None = None


@dataclass
class NozzleSpec:
    """Hardware specification of a single nozzle / extruder."""

    material: str = ""        # e.g. "stainless_steel" or "hardened_steel"
    diameter_mm: str = ""     # e.g. "0.4"


@dataclass
class FilamentSlot:
    """One slot inside an AMS unit."""

    slot_index: int = 0
    filament_id: str = ""
    color_hex: str = ""       # six-character hex string, no leading '#'
    material: str = ""
    brand: str = ""
    remaining_pct: int | None = None
    k_value: float | None = None


@dataclass
class AmsUnit:
    """A single AMS (Automatic Material Station) housing up to four slots."""

    unit_id: int = 0
    humidity_pct: int | None = None
    temperature_c: float | None = None
    slots: list[FilamentSlot] = field(default_factory=list)


@dataclass
class CalibrationProfile:
    """
    Pressure-advance (K-value) calibration profile stored on the printer.

    These are managed via the K-profile MQTT commands and represent the
    printer's internal library of per-filament tuning entries.
    """

    slot_id: int = 0
    extruder_id: int = 0
    nozzle_diameter: str = ""
    filament_id: str = ""
    label: str = ""
    k_value: str = "0.000000"
    n_coefficient: str = "0.000000"


@dataclass
class HmsAlert:
    """
    A Health Management System (HMS) alert emitted by the printer.

    The ``code`` can be looked up in Bambu Lab's public wiki at
    ``https://wiki.bambulab.com/en/x1/troubleshooting/hmscode/<attr>_<module>``.
    """

    code: str
    attribute: int
    module: int
    severity: Severity
    message: str = ""


@dataclass
class DetectionOptions:
    """
    AI-assisted print-monitoring toggles and their sensitivity settings.

    All booleans default to the printer's factory configuration.
    """

    spaghetti_detection: bool = False
    halt_on_spaghetti: bool = False
    spaghetti_sensitivity: str = "medium"   # "low" | "medium" | "high"
    first_layer_inspection: bool = False
    print_quality_monitoring: bool = False
    buildplate_marker: bool = False
    allow_skip_parts: bool = False
    nozzle_clumping: bool = True
    nozzle_clumping_sensitivity: str = "medium"
    pileup_detection: bool = True
    pileup_sensitivity: str = "medium"
    airprint_detection: bool = True
    airprint_sensitivity: str = "medium"
    auto_recovery_step_loss: bool = True
    filament_tangle_detection: bool = False


# ---------------------------------------------------------------------------
# Stage names (decoded from the printer's stg_cur / stg fields)
# ---------------------------------------------------------------------------

STAGE_LABELS: dict[int, str] = {
    0: "Printing",
    1: "Auto bed leveling",
    2: "Bed pre-heat",
    3: "Vibration compensation",
    4: "Filament change",
    5: "Pause (M400)",
    6: "Pause (filament runout)",
    7: "Nozzle heat-up",
    8: "Dynamic flow calibration",
    9: "Bed surface scan",
    10: "First-layer inspection",
    11: "Bed type detection",
    12: "Micro-lidar calibration",
    13: "Toolhead homing",
    14: "Nozzle wipe",
    15: "Nozzle temperature check",
    16: "User pause",
    17: "Pause (front door)",
    18: "Micro-lidar re-calibration",
    19: "Flow ratio calibration",
    20: "Pause (nozzle fault)",
    21: "Pause (bed fault)",
    22: "Filament unload",
    23: "Pause (step loss)",
    24: "Filament load",
    25: "Motor noise cancel",
    26: "Pause (AMS offline)",
    27: "Pause (heatbreak fan slow)",
    28: "Pause (chamber temperature)",
    29: "Chamber cooldown",
    30: "Pause (user G-code)",
    31: "Motor noise test",
    32: "Pause (nozzle clog)",
    33: "Pause (cutter fault)",
    34: "Pause (first-layer error)",
    35: "Pause (nozzle clogged)",
    36: "Motion precision measurement",
    37: "Motion precision enhancement",
    38: "Motion accuracy measurement",
    39: "Nozzle offset calibration",
    40: "High-temp bed leveling",
    41: "Quick-release lever check",
    42: "Door and cover check",
    43: "Laser calibration",
    44: "Platform check",
    45: "BirdsEye camera locate",
    46: "BirdsEye camera calibrate",
    47: "Bed leveling phase 1",
    48: "Bed leveling phase 2",
    49: "Chamber heat-up",
    50: "Bed cooldown",
    51: "Calibration lines",
    52: "Material check",
    53: "Live-view camera calibration",
    54: "Waiting for bed temp",
    55: "Material position check",
    56: "Cutting module offset calibration",
    57: "Surface measurement",
    58: "Thermal pre-conditioning",
    59: "Blade holder homing",
    60: "Camera offset calibration",
    61: "Blade holder calibration",
    62: "Hotend pick-and-place test",
    63: "Waiting for chamber temp",
    64: "Hotend preparation",
    65: "Nozzle clog calibration",
    66: "Chamber air purification",
    74: "Preparing print",
    77: "AMS preparation",
}


def stage_label(stage_index: int) -> str:
    """Return the human-readable label for a numeric stage index."""
    return STAGE_LABELS.get(stage_index, f"Stage {stage_index}")


# ---------------------------------------------------------------------------
# Top-level snapshot
# ---------------------------------------------------------------------------


@dataclass
class PrinterSnapshot:
    """
    Immutable snapshot of a printer's state at a single point in time.

    Created by :class:`~layerly_bambu.connection.PrinterConnection` every time
    a relevant MQTT message arrives and exposed through the
    ``on_state`` callback.
    """

    # Connection
    online: bool = False

    # Gcode / print lifecycle
    gcode_state: str = "unknown"      # IDLE | RUNNING | PAUSE | FAILED | FINISH
    job_name: str | None = None       # Human-readable job name
    gcode_file: str | None = None     # Remote file path on printer
    subtask_id: str | None = None
    progress_pct: float = 0.0
    remaining_seconds: int = 0
    current_layer: int = 0
    total_layers: int = 0

    # Stage / calibration
    active_stage: int = -1            # -1 means not in a calibration stage
    pending_stages: list[int] = field(default_factory=list)

    # Temperatures
    heaters: HeaterSet = field(default_factory=HeaterSet)

    # Fans
    fans: FanSpeeds = field(default_factory=FanSpeeds)

    # Nozzles (index 0 = primary / right, index 1 = secondary / left on dual)
    nozzles: list[NozzleSpec] = field(default_factory=lambda: [NozzleSpec()])

    # AMS units
    ams_units: list[AmsUnit] = field(default_factory=list)

    # Currently active filament slot (global tray ID; 254/255 = external spool)
    active_tray_id: int = 255

    # Speed and behaviour
    speed_profile: SpeedProfile = SpeedProfile.STANDARD
    airduct_mode: AirductMode = AirductMode.COOLING
    chamber_light_on: bool = False

    # Features
    sdcard_present: bool = False
    save_to_sdcard: bool = False
    timelapse_active: bool = False
    camera_streaming: bool = False
    wifi_rssi: int | None = None      # dBm, None if unavailable
    developer_lan_mode: bool | None = None  # None = unknown

    # HMS alerts
    alerts: list[HmsAlert] = field(default_factory=list)

    # Calibration profiles
    calibration_profiles: list[CalibrationProfile] = field(default_factory=list)

    # Print monitoring / AI options
    detection: DetectionOptions = field(default_factory=DetectionOptions)

    # Printable objects (for skip-object feature): {object_id: label}
    printable_objects: dict[int, str] = field(default_factory=dict)
    skipped_objects: list[int] = field(default_factory=list)

    # Firmware
    firmware_version: str | None = None

    # Full raw MQTT payload — useful for debugging / forward-compatibility
    raw: dict = field(default_factory=dict)

    @property
    def active_stage_label(self) -> str:
        return stage_label(self.active_stage) if self.active_stage >= 0 else ""

    @property
    def is_printing(self) -> bool:
        return self.gcode_state == "RUNNING"

    @property
    def is_idle(self) -> bool:
        return self.gcode_state in ("IDLE", "FINISH", "unknown")

    @property
    def has_critical_alert(self) -> bool:
        return any(a.severity == Severity.FATAL for a in self.alerts)
