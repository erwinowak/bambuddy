"""Tests for layerly_bambu.printer state models and telemetry decoding."""

import pytest
from layerly_bambu.printer import (
    PrinterSnapshot,
    SpeedProfile,
    Severity,
    HmsAlert,
    stage_label,
    STAGE_LABELS,
)
from layerly_bambu.connection import PrinterConnection


# ---------------------------------------------------------------------------
# PrinterSnapshot properties
# ---------------------------------------------------------------------------

class TestPrinterSnapshotProperties:
    def test_is_printing_when_running(self):
        snap = PrinterSnapshot(gcode_state="RUNNING")
        assert snap.is_printing
        assert not snap.is_idle

    def test_is_idle_states(self):
        for state in ("IDLE", "FINISH", "unknown"):
            snap = PrinterSnapshot(gcode_state=state)
            assert snap.is_idle

    def test_has_critical_alert_false_when_no_alerts(self):
        snap = PrinterSnapshot()
        assert not snap.has_critical_alert

    def test_has_critical_alert_true_on_fatal(self):
        snap = PrinterSnapshot(alerts=[
            HmsAlert(code="0300_0100_0002_0001", attribute=0, module=0, severity=Severity.FATAL)
        ])
        assert snap.has_critical_alert

    def test_has_critical_alert_false_on_non_fatal(self):
        snap = PrinterSnapshot(alerts=[
            HmsAlert(code="0300_0100_0002_0001", attribute=0, module=0, severity=Severity.INFO)
        ])
        assert not snap.has_critical_alert

    def test_active_stage_label_when_no_stage(self):
        snap = PrinterSnapshot(active_stage=-1)
        assert snap.active_stage_label == ""

    def test_active_stage_label_when_stage_set(self):
        snap = PrinterSnapshot(active_stage=1)
        assert snap.active_stage_label == "Auto bed leveling"


# ---------------------------------------------------------------------------
# Stage labels
# ---------------------------------------------------------------------------

class TestStageLabels:
    def test_known_stage(self):
        assert stage_label(0) == "Printing"
        assert stage_label(1) == "Auto bed leveling"
        assert stage_label(14) == "Nozzle wipe"

    def test_unknown_stage_fallback(self):
        label = stage_label(999)
        assert "999" in label

    def test_all_labels_are_strings(self):
        for idx, lbl in STAGE_LABELS.items():
            assert isinstance(lbl, str) and lbl


# ---------------------------------------------------------------------------
# Telemetry ingestion (via connection internal method)
# ---------------------------------------------------------------------------

class TestTelemetryIngestion:
    """Unit tests for the MQTT payload decoder inside PrinterConnection."""

    def _make_conn(self):
        return PrinterConnection(
            ip="127.0.0.1",
            serial="01TESTSERIAL000",
            access_code="00000000",
        )

    def test_decode_gcode_state(self):
        conn = self._make_conn()
        conn._ingest({"print": {"gcode_state": "RUNNING", "mc_percent": 42.5}})
        assert conn.snapshot.gcode_state == "RUNNING"
        assert conn.snapshot.progress_pct == pytest.approx(42.5)

    def test_decode_temperatures(self):
        conn = self._make_conn()
        conn._ingest({"print": {
            "nozzle_temper": 220.3,
            "nozzle_target_temper": 220.0,
            "bed_temper": 60.1,
            "bed_target_temper": 60.0,
        }})
        assert conn.snapshot.heaters.nozzle.actual == pytest.approx(220.3)
        assert conn.snapshot.heaters.bed.target == pytest.approx(60.0)

    def test_decode_chamber_temperature(self):
        conn = self._make_conn()
        conn._ingest({"print": {"chamber_temper": 35.0}})
        assert conn.snapshot.heaters.chamber is not None
        assert conn.snapshot.heaters.chamber.actual == pytest.approx(35.0)

    def test_decode_fan_speeds_raw_scale(self):
        conn = self._make_conn()
        # Raw value 15 out of 15 → 100%
        conn._ingest({"print": {"cooling_fan_speed": "15"}})
        assert conn.snapshot.fans.part_cooling == 100

    def test_decode_fan_speeds_zero(self):
        conn = self._make_conn()
        conn._ingest({"print": {"cooling_fan_speed": "0"}})
        assert conn.snapshot.fans.part_cooling == 0

    def test_decode_speed_profile(self):
        conn = self._make_conn()
        conn._ingest({"print": {"spd_lvl": 3}})
        assert conn.snapshot.speed_profile == SpeedProfile.SPORT

    def test_decode_chamber_light(self):
        conn = self._make_conn()
        conn._ingest({"print": {"lights_report": [{"node": "chamber_light", "mode": "on"}]}})
        assert conn.snapshot.chamber_light_on is True

    def test_decode_ams(self):
        conn = self._make_conn()
        conn._ingest({"print": {"ams": {"ams": [{
            "id": 0, "humidity": 4, "temp": "25.5",
            "tray": [
                {"id": 0, "tray_id": "GFA00", "tray_color": "FF0000FF", "tray_type": "PLA",
                 "tray_sub_brands": "Bambu", "remain": 80, "k": "0.019"},
                None,
            ],
        }]}}})
        assert len(conn.snapshot.ams_units) == 1
        unit = conn.snapshot.ams_units[0]
        assert unit.humidity_pct == 4
        assert len(unit.slots) == 1
        slot = unit.slots[0]
        assert slot.filament_id == "GFA00"
        assert slot.color_hex == "FF0000FF"
        assert slot.k_value == pytest.approx(0.019)

    def test_decode_hms_alerts(self):
        conn = self._make_conn()
        conn._ingest({"print": {"hms": [{
            "hms_code": "0300010000020001",
            "hms_attr": 3,
            "hms_module": 1,
            "severity_level": 2,
            "hms_msg": "Nozzle clog",
        }]}})
        assert len(conn.snapshot.alerts) == 1
        alert = conn.snapshot.alerts[0]
        assert alert.severity == Severity.SERIOUS
        assert alert.message == "Nozzle clog"

    def test_hms_alerts_empty_list_clears(self):
        conn = self._make_conn()
        conn._snapshot.alerts = [
            HmsAlert(code="X", attribute=0, module=0, severity=Severity.INFO)
        ]
        conn._ingest({"print": {"hms": []}})
        assert conn.snapshot.alerts == []

    def test_decode_firmware_version(self):
        conn = self._make_conn()
        conn._ingest({"info": {"module": [
            {"name": "ota", "sw_ver": "01.08.00.00"},
            {"name": "esp32", "sw_ver": "00.03.12.00"},
        ]}})
        assert conn.snapshot.firmware_version == "01.08.00.00"

    def test_decode_wifi_rssi(self):
        conn = self._make_conn()
        conn._ingest({"print": {"wifi_signal": "-65dBm"}})
        assert conn.snapshot.wifi_rssi == -65

    def test_decode_sdcard_flag(self):
        conn = self._make_conn()
        conn._ingest({"print": {"sdcard": True}})
        assert conn.snapshot.sdcard_present is True

    def test_decode_tray_now(self):
        conn = self._make_conn()
        conn._ingest({"print": {"tray_now": 2}})
        assert conn.snapshot.active_tray_id == 2

    def test_decode_active_stage(self):
        conn = self._make_conn()
        conn._ingest({"print": {"stg_cur": 14}})
        assert conn.snapshot.active_stage == 14

    def test_decode_subtask_name(self):
        conn = self._make_conn()
        conn._ingest({"print": {"subtask_name": "my_model.3mf"}})
        assert conn.snapshot.job_name == "my_model.3mf"

    def test_subtask_name_empty_string_becomes_none(self):
        conn = self._make_conn()
        conn._ingest({"print": {"subtask_name": ""}})
        assert conn.snapshot.job_name is None

    def test_decode_xcam_detection(self):
        conn = self._make_conn()
        conn._ingest({"print": {"xcam": {
            "spaghetti_detector": True,
            "print_halt": True,
            "first_layer_inspector": True,
            "printing_monitor": False,
        }}})
        d = conn.snapshot.detection
        assert d.spaghetti_detection is True
        assert d.halt_on_spaghetti is True
        assert d.first_layer_inspection is True
        assert d.print_quality_monitoring is False

    def test_unknown_payload_keys_ignored(self):
        conn = self._make_conn()
        # Should not raise
        conn._ingest({"print": {"future_unknown_field": 42, "another_new_field": "foo"}})

    def test_non_print_top_level_ignored_gracefully(self):
        conn = self._make_conn()
        conn._ingest({"completely_unknown_section": {"data": 1}})
