"""Tests for layerly_bambu.discovery — SSDP parsing (no network required)."""

import pytest
from layerly_bambu.discovery import Scanner, _parse_headers, _extract_serial, _build_msearch
from layerly_bambu.config import DiscoveryConfig


# ---------------------------------------------------------------------------
# Header parsing helpers
# ---------------------------------------------------------------------------

class TestHeaderParsing:
    def test_basic_header(self):
        raw = "Content-Type: application/json\r\nX-Custom: value\r\n"
        headers = _parse_headers(raw)
        assert headers["content-type"] == "application/json"
        assert headers["x-custom"] == "value"

    def test_case_insensitive_keys(self):
        headers = _parse_headers("HOST: 239.255.255.250:2021\r\n")
        assert headers["host"] == "239.255.255.250:2021"

    def test_empty_string(self):
        headers = _parse_headers("")
        assert headers == {}


class TestSerialExtraction:
    def test_extracts_serial_from_usn(self):
        usn = "uuid:1234::urn:bambulab-com:device:3dprinter:1::01S00C000000000"
        serial = _extract_serial(usn)
        assert serial == "01S00C000000000"

    def test_returns_none_for_no_match(self):
        assert _extract_serial("uuid:1234") is None

    def test_returns_none_for_empty(self):
        assert _extract_serial("") is None


class TestBuildMsearch:
    def test_contains_search_target(self):
        cfg = DiscoveryConfig()
        msg = _build_msearch(cfg).decode()
        assert cfg.search_target in msg

    def test_contains_host(self):
        cfg = DiscoveryConfig(multicast_group="239.255.255.250", port=2021)
        msg = _build_msearch(cfg).decode()
        assert "239.255.255.250:2021" in msg

    def test_is_valid_http_request(self):
        cfg = DiscoveryConfig()
        msg = _build_msearch(cfg).decode()
        assert msg.startswith("M-SEARCH * HTTP/1.1")


# ---------------------------------------------------------------------------
# SSDP message parsing
# ---------------------------------------------------------------------------

_NOTIFY_EXAMPLE = """\
NOTIFY * HTTP/1.1\r
HOST: 239.255.255.250:2021\r
CACHE-CONTROL: max-age=1800\r
NT: urn:bambulab-com:device:3dprinter:1\r
NTS: ssdp:alive\r
USN: uuid:abc123::urn:bambulab-com:device:3dprinter:1::01S00C000000001\r
DevName.bambu.com: My Printer\r
DevModel.bambu.com: BL-P001\r
DevVersion.bambu.com: 01.07.00.00\r
\r
"""

_MSEARCH_RESPONSE = """\
HTTP/1.1 200 OK\r
CACHE-CONTROL: max-age=1800\r
ST: urn:bambulab-com:device:3dprinter:1\r
USN: uuid:abc123::urn:bambulab-com:device:3dprinter:1::01P00C000000002\r
DevName.bambu.com: Office Printer\r
DevModel.bambu.com: BL-P002\r
\r
"""

_NON_BAMBU = "NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nUSN: uuid:totally-not-bambu\r\n"


class TestSsdpParsing:
    def test_parse_notify_message(self):
        printer = Scanner._parse_ssdp(_NOTIFY_EXAMPLE, "192.168.1.50")
        assert printer is not None
        assert printer.serial == "01S00C000000001"
        assert printer.ip == "192.168.1.50"
        assert printer.name == "My Printer"
        assert printer.model == "BL-P001"

    def test_parse_msearch_response(self):
        printer = Scanner._parse_ssdp(_MSEARCH_RESPONSE, "192.168.1.51")
        assert printer is not None
        assert printer.serial == "01P00C000000002"
        assert printer.name == "Office Printer"

    def test_non_bambu_message_returns_none(self):
        result = Scanner._parse_ssdp(_NON_BAMBU, "10.0.0.1")
        assert result is None

    def test_discovered_at_set(self):
        printer = Scanner._parse_ssdp(_NOTIFY_EXAMPLE, "192.168.1.50")
        assert printer.discovered_at != ""


# ---------------------------------------------------------------------------
# FoundPrinter.to_dict
# ---------------------------------------------------------------------------

class TestFoundPrinterToDict:
    def test_to_dict_contains_required_keys(self):
        from layerly_bambu.discovery import FoundPrinter
        p = FoundPrinter(serial="01S00C000000000", ip="192.168.1.50", name="Test")
        d = p.to_dict()
        assert set(d) >= {"serial", "ip", "name", "model", "discovered_at"}
