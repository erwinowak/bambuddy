"""Tests for layerly_bambu.commands"""

import pytest
from layerly_bambu import commands


class TestPrintControl:
    def test_pause_returns_print_command(self):
        cmd = commands.pause_print()
        assert cmd["print"]["command"] == "pause"

    def test_resume_returns_print_command(self):
        cmd = commands.resume_print()
        assert cmd["print"]["command"] == "resume"

    def test_stop_returns_print_command(self):
        cmd = commands.stop_print()
        assert cmd["print"]["command"] == "stop"

    def test_set_speed_valid_levels(self):
        for level in (1, 2, 3, 4):
            cmd = commands.set_speed(level)
            assert cmd["print"]["command"] == "print_speed"
            assert cmd["print"]["param"] == str(level)

    def test_set_speed_invalid_raises(self):
        with pytest.raises(ValueError):
            commands.set_speed(0)
        with pytest.raises(ValueError):
            commands.set_speed(5)


class TestLighting:
    def test_chamber_light_on(self):
        cmd = commands.set_chamber_light(on=True)
        assert cmd["system"]["led_mode"] == "on"
        assert cmd["system"]["led_node"] == "chamber_light"

    def test_chamber_light_off(self):
        cmd = commands.set_chamber_light(on=False)
        assert cmd["system"]["led_mode"] == "off"


class TestFilament:
    def test_load_filament_tray_calculation(self):
        # Unit 0, slot 2 → tray 2
        cmd = commands.load_filament(ams_unit=0, slot=2)
        assert cmd["print"]["target"] == 2

    def test_load_filament_second_unit(self):
        # Unit 1, slot 0 → tray 4
        cmd = commands.load_filament(ams_unit=1, slot=0)
        assert cmd["print"]["target"] == 4

    def test_unload_filament(self):
        cmd = commands.unload_filament()
        assert cmd["print"]["command"] == "ams_unload"

    def test_ams_mapping_included(self):
        cmd = commands.set_ams_mapping([0, 1, 2, 3])
        assert cmd["print"]["mapping"] == [0, 1, 2, 3]


class TestStartPrint:
    def test_basic_start(self):
        cmd = commands.start_print("/cache/test.3mf")
        p = cmd["print"]
        assert p["command"] == "project_file"
        assert "/cache/test.3mf" in p["url"]
        assert p["bed_leveling"] is True

    def test_plate_selector(self):
        cmd = commands.start_print("/cache/model.3mf", plate=3)
        assert "plate_3.gcode" in cmd["print"]["param"]

    def test_ams_mapping_optional(self):
        cmd_without = commands.start_print("/cache/model.3mf")
        assert "ams_mapping" not in cmd_without["print"]

        cmd_with = commands.start_print("/cache/model.3mf", ams_mapping=[0, 1])
        assert cmd_with["print"]["ams_mapping"] == [0, 1]

    def test_all_options(self):
        cmd = commands.start_print(
            "/cache/model.3mf",
            timelapse=True,
            bed_leveling=False,
            flow_calibration=True,
            vibration_compensation=False,
            layer_inspect=False,
            use_ams=False,
        )
        p = cmd["print"]
        assert p["timelapse"] is True
        assert p["bed_leveling"] is False
        assert p["flow_cali"] is True
        assert p["vibration_cali"] is False
        assert p["layer_inspect"] is False
        assert p["use_ams"] is False


class TestDiagnostics:
    def test_request_full_status(self):
        cmd = commands.request_full_status()
        assert cmd["pushing"]["command"] == "pushall"

    def test_request_firmware_info(self):
        cmd = commands.request_firmware_info()
        assert cmd["info"]["command"] == "get_version"


class TestDetectionOptions:
    def test_spaghetti_detection_enabled(self):
        cmd = commands.set_spaghetti_detection(enabled=True, halt=True)
        assert cmd["print"]["spaghetti_detector"] is True
        assert cmd["print"]["print_halt"] is True

    def test_spaghetti_detection_disabled(self):
        cmd = commands.set_spaghetti_detection(enabled=False, halt=False)
        assert cmd["print"]["spaghetti_detector"] is False

    def test_auto_recovery(self):
        cmd = commands.set_auto_recovery(enabled=True)
        assert cmd["print"]["auto_recovery_step_loss"] is True


class TestKProfile:
    def test_push_k_profile_structure(self):
        cmd = commands.push_k_profile(
            slot_id=1, extruder_id=0, nozzle_id="00",
            nozzle_diameter="0.4", filament_id="GFSA00",
            label="My Profile", k_value="0.019000",
        )
        tab = cmd["print"]["pa_calib_tab"][0]
        assert tab["k_value"] == pytest.approx(0.019)
        assert tab["name"] == "My Profile"
        assert tab["tray_info_idx"] == "GFSA00"

    def test_request_k_profiles(self):
        cmd = commands.request_k_profiles()
        assert cmd["print"]["command"] == "get_pa_calib_result"
