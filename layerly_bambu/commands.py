"""
layerly_bambu.commands
~~~~~~~~~~~~~~~~~~~~~~
Factory functions that build the JSON payloads expected by Bambu Lab printers.

All functions return a plain ``dict`` that can be passed directly to
:meth:`~layerly_bambu.connection.PrinterConnection.send_command`.

Example::

    from layerly_bambu.commands import set_speed, pause_print, set_chamber_light

    await conn.send_command(set_speed(3))        # SPORT mode
    await conn.send_command(pause_print())
    await conn.send_command(set_chamber_light(on=True))
"""

from __future__ import annotations

from typing import Any


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _wrap(topic: str, body: dict[str, Any]) -> dict:
    """Wrap a command body inside the standard topic envelope."""
    return {topic: body}


# ---------------------------------------------------------------------------
# Print control
# ---------------------------------------------------------------------------

def pause_print() -> dict:
    """Pause the current print."""
    return _wrap("print", {"command": "pause"})


def resume_print() -> dict:
    """Resume a paused print."""
    return _wrap("print", {"command": "resume"})


def stop_print() -> dict:
    """Abort the current print."""
    return _wrap("print", {"command": "stop"})


def set_speed(level: int) -> dict:
    """
    Change the print-speed preset.

    Parameters
    ----------
    level : int
        1 = Silent, 2 = Standard, 3 = Sport, 4 = Ludicrous
    """
    if level not in (1, 2, 3, 4):
        raise ValueError(f"Speed level must be 1–4, got {level}")
    return _wrap("print", {"command": "print_speed", "param": str(level)})


# ---------------------------------------------------------------------------
# Lighting
# ---------------------------------------------------------------------------

def set_chamber_light(*, on: bool) -> dict:
    """Turn the chamber light on or off."""
    return _wrap("system", {
        "command": "ledctrl",
        "led_node": "chamber_light",
        "led_mode": "on" if on else "off",
        "led_on_time": 500,
        "led_off_time": 500,
        "loop_times": 0,
        "interval_time": 0,
    })


# ---------------------------------------------------------------------------
# Filament / AMS
# ---------------------------------------------------------------------------

def load_filament(ams_unit: int, slot: int) -> dict:
    """
    Command the AMS to load filament from a specific slot.

    Parameters
    ----------
    ams_unit : int
        AMS unit index (0-based).
    slot : int
        Slot index within the unit (0–3).
    """
    return _wrap("print", {
        "command": "ams_change_filament",
        "target": ams_unit * 4 + slot,
        "curr_temp": 220,
        "tar_temp": 220,
    })


def unload_filament() -> dict:
    """Unload the currently loaded filament."""
    return _wrap("print", {"command": "ams_unload"})


def set_ams_mapping(mapping: list[int]) -> dict:
    """
    Override AMS slot mapping for the current print.

    Parameters
    ----------
    mapping : list[int]
        Global tray IDs to assign to each filament colour in order.
        Use 254 or 255 for an external spool.
    """
    return _wrap("print", {
        "command": "ams_filament_setting",
        "ams_id": 255,
        "tray_id": 255,
        "tray_info_idx": 0,
        "tray_color": "00000000",
        "nozzle_temp_min": 0,
        "nozzle_temp_max": 0,
        "tray_type": "",
        "setting_id": "",
        "mapping": mapping,
    })


# ---------------------------------------------------------------------------
# Calibration K-profiles
# ---------------------------------------------------------------------------

def request_k_profiles() -> dict:
    """Request the printer to report all stored K-calibration profiles."""
    return _wrap("print", {"command": "get_pa_calib_result"})


def push_k_profile(
    slot_id: int,
    extruder_id: int,
    nozzle_id: str,
    nozzle_diameter: str,
    filament_id: str,
    label: str,
    k_value: str,
    n_coefficient: str = "0.000000",
) -> dict:
    """
    Write a K-calibration profile to the printer.

    Parameters
    ----------
    slot_id : int
        Target slot on the printer (unique per profile).
    extruder_id : int
        Extruder index (0 = primary/right, 1 = secondary/left).
    nozzle_id : str
        Nozzle type string (e.g. ``"00"``, ``"01"``).
    nozzle_diameter : str
        Nozzle diameter as a string (e.g. ``"0.4"``).
    filament_id : str
        Bambu filament ID string (e.g. ``"GFSA00"``).
    label : str
        Human-readable profile name.
    k_value : str
        Pressure-advance K value string (e.g. ``"0.019000"``).
    n_coefficient : str
        Non-linear coefficient (almost always ``"0.000000"``).
    """
    return _wrap("print", {
        "command": "pa_calib_set",
        "nozzle_diameter": float(nozzle_diameter),
        "pa_calib_tab": [{
            "tray_id": slot_id,
            "cali_idx": slot_id,
            "bed_temp": 0,
            "setting_id": "",
            "extruder_id": extruder_id,
            "nozzle_id": nozzle_id,
            "tray_info_idx": filament_id,
            "name": label,
            "k_value": float(k_value),
            "n_coef": float(n_coefficient),
        }],
    })


# ---------------------------------------------------------------------------
# Printer settings / configuration
# ---------------------------------------------------------------------------

def set_timelapse(*, enabled: bool) -> dict:
    """Enable or disable timelapse recording."""
    return _wrap("print", {"command": "set_print_option", "timelapse": enabled})


def set_first_layer_inspection(*, enabled: bool) -> dict:
    """Toggle first-layer inspection (AI feature)."""
    return _wrap("print", {
        "command": "set_print_option",
        "first_layer_inspector": enabled,
    })


def set_spaghetti_detection(*, enabled: bool, halt: bool = True) -> dict:
    """
    Toggle spaghetti detection.

    Parameters
    ----------
    enabled : bool
        Whether to enable the detector.
    halt : bool
        If ``True``, the printer will pause on detection.
    """
    return _wrap("print", {
        "command": "set_print_option",
        "spaghetti_detector": enabled,
        "print_halt": halt,
    })


def set_auto_recovery(*, enabled: bool) -> dict:
    """Toggle automatic step-loss recovery."""
    return _wrap("print", {
        "command": "print_option",
        "auto_recovery_step_loss": enabled,
    })


def set_air_filtration(*, enabled: bool) -> dict:
    """Toggle the printer's built-in air filtration / purifier."""
    return _wrap("system", {"command": "set_accessories", "air_filter": enabled})


def skip_objects(object_ids: list[int]) -> dict:
    """
    Tell the printer to skip specific objects mid-print.

    Parameters
    ----------
    object_ids : list[int]
        ``identify_id`` values from :attr:`~layerly_bambu.printer.PrinterSnapshot.printable_objects`.
    """
    return _wrap("print", {
        "command": "obj_process",
        "obj_list": [{"obj_id": oid, "obj_status": "skip"} for oid in object_ids],
    })


# ---------------------------------------------------------------------------
# Start a print
# ---------------------------------------------------------------------------

def start_print(
    filename: str,
    *,
    plate: int = 1,
    ams_mapping: list[int] | None = None,
    timelapse: bool = False,
    bed_leveling: bool = True,
    flow_calibration: bool = False,
    vibration_compensation: bool = True,
    layer_inspect: bool = True,
    use_ams: bool = True,
) -> dict:
    """
    Build a ``gcode_file`` print command.

    Parameters
    ----------
    filename : str
        Remote path of the file on the printer's SD card (e.g. ``"/cache/myfile.3mf"``).
    plate : int
        Plate index to print (1-based, as labelled in the slicer).
    ams_mapping : list[int] | None
        AMS slot override mapping.  ``None`` uses the printer's default assignment.
    timelapse : bool
        Enable timelapse recording for this print.
    bed_leveling : bool
        Run auto bed leveling before printing.
    flow_calibration : bool
        Run dynamic flow calibration before printing.
    vibration_compensation : bool
        Run motor-noise / vibration compensation before printing.
    layer_inspect : bool
        Enable first-layer inspection.
    use_ams : bool
        Whether to use the AMS for filament.
    """
    payload: dict[str, Any] = {
        "command": "project_file",
        "param": f"Metadata/plate_{plate}.gcode",
        "url": f"ftp://{filename}",
        "bed_type": "auto",
        "timelapse": timelapse,
        "bed_leveling": bed_leveling,
        "flow_cali": flow_calibration,
        "vibration_cali": vibration_compensation,
        "layer_inspect": layer_inspect,
        "use_ams": use_ams,
    }
    if ams_mapping is not None:
        payload["ams_mapping"] = ams_mapping
    return _wrap("print", payload)


# ---------------------------------------------------------------------------
# Diagnostics / info requests
# ---------------------------------------------------------------------------

def request_full_status() -> dict:
    """Ask the printer to broadcast a full status report."""
    return _wrap("pushing", {"command": "pushall"})


def request_firmware_info() -> dict:
    """Request firmware / module version information."""
    return _wrap("info", {"command": "get_version"})


def set_airduct_mode(*, heating: bool) -> dict:
    """
    Set the chamber air-duct direction.

    Parameters
    ----------
    heating : bool
        ``True`` = heating mode, ``False`` = cooling mode.
    """
    return _wrap("print", {"command": "set_ctt", "mode": 1 if heating else 0})
