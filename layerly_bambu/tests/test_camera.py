"""Tests for layerly_bambu.camera"""

import pytest
from layerly_bambu.camera import CameraStream


class TestCameraStream:
    def _stream(self, **kwargs):
        defaults = dict(ip="192.168.1.50", access_code="abc123", serial="01S00C000000000")
        defaults.update(kwargs)
        return CameraStream(**defaults)

    def test_rtsps_url_format(self):
        s = self._stream()
        url = s.rtsps_url()
        assert url == "rtsps://bblp:abc123@192.168.1.50:322/streaming/live/1"

    def test_rtsps_url_masked_hides_access_code(self):
        s = self._stream()
        url = s.rtsps_url_masked()
        assert "abc123" not in url
        assert "****" in url
        assert "192.168.1.50" in url

    def test_mjpeg_available_for_x1c(self):
        s = self._stream(model="X1C")
        assert s.mjpeg_snapshot_url() is not None
        assert "192.168.1.50:10000" in s.mjpeg_snapshot_url()

    def test_mjpeg_available_for_p1s(self):
        s = self._stream(model="P1S")
        assert s.mjpeg_snapshot_url() is not None

    def test_mjpeg_not_available_for_a1(self):
        s = self._stream(model="A1")
        assert s.mjpeg_snapshot_url() is None
        assert s.mjpeg_stream_url() is None

    def test_mjpeg_not_available_when_model_unknown(self):
        s = self._stream(model=None)
        assert s.mjpeg_snapshot_url() is None

    def test_mjpeg_stream_url_differs_from_snapshot(self):
        s = self._stream(model="X1C")
        assert s.mjpeg_stream_url() != s.mjpeg_snapshot_url()
        assert "stream" in s.mjpeg_stream_url()
        assert "snapshot" in s.mjpeg_snapshot_url()

    def test_to_dict_no_access_code(self):
        s = self._stream(model="P1S")
        d = s.to_dict()
        # The actual secret access code value must not appear in the dict
        assert "abc123" not in str(d)

    def test_to_dict_has_required_keys(self):
        s = self._stream(model="X1C")
        d = s.to_dict()
        required = {"serial", "model", "ip", "rtsps_port", "rtsps_path",
                    "rtsps_url_template", "mjpeg_snapshot_url", "has_mjpeg"}
        assert required <= set(d)

    def test_to_dict_has_mjpeg_true_for_capable_model(self):
        s = self._stream(model="X1C")
        assert s.to_dict()["has_mjpeg"] is True

    def test_to_dict_has_mjpeg_false_for_a1(self):
        s = self._stream(model="A1")
        assert s.to_dict()["has_mjpeg"] is False

    def test_ffmpeg_snapshot_args_list(self):
        s = self._stream()
        args = s.ffmpeg_snapshot_args()
        assert isinstance(args, list)
        assert "-i" in args
        assert s.rtsps_url() in args

    def test_ffmpeg_record_args_duration(self):
        s = self._stream()
        args = s.ffmpeg_record_args("out.mp4", duration_seconds=30)
        assert "-t" in args
        assert "30" in args
        assert "out.mp4" in args

    def test_ffmpeg_record_args_no_duration(self):
        s = self._stream()
        args = s.ffmpeg_record_args("out.mp4")
        assert "-t" not in args

    def test_model_matching_case_insensitive(self):
        s = self._stream(model="x1c")
        assert s.mjpeg_snapshot_url() is not None

    def test_model_with_spaces(self):
        # "BL-P001" maps to X1C family
        s = self._stream(model="BL-P001")
        assert s.mjpeg_snapshot_url() is not None
