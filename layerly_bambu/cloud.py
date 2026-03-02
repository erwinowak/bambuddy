"""
layerly_bambu.cloud
~~~~~~~~~~~~~~~~~~~
Async client for the Bambu Lab Cloud REST API.

Responsibilities:
  - Authentication (password + optional second factor)
  - Token lifecycle management
  - Device listing
  - Slicer preset CRUD
  - Firmware version queries

Usage example::

    from layerly_bambu.cloud import CloudSession
    from layerly_bambu.config import CloudConfig, BambuRegion

    cfg = CloudConfig(region=BambuRegion.GLOBAL)
    async with CloudSession(cfg) as session:
        result = await session.authenticate("me@example.com", "s3cr3t")
        # result.needs_second_factor → True/False
        devices = await session.list_devices()
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx

from .config import CloudConfig
from .exceptions import AuthenticationError, CloudApiError, VerificationRequired

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Public data classes
# ---------------------------------------------------------------------------


@dataclass
class TokenBundle:
    """Tokens returned after a successful login."""

    access_token: str
    refresh_token: str | None
    expires_at: datetime


@dataclass
class AuthResult:
    """
    Result of the first authentication step.

    If ``needs_second_factor`` is ``True`` then:
      - ``second_factor_kind`` is ``"email"`` or ``"totp"``
      - ``tfa_key`` contains the opaque key needed to complete TOTP verification
    """

    needs_second_factor: bool
    second_factor_kind: str | None = None
    tfa_key: str | None = None


@dataclass
class BoundDevice:
    """A Bambu Lab printer registered to the authenticated account."""

    serial: str
    name: str
    model: str | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class SlicerPreset:
    """A slicer preset (filament / print / printer profile)."""

    preset_id: str
    preset_type: str   # "filament" | "print" | "printer"
    name: str
    base_id: str
    version: str
    setting: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# CloudSession
# ---------------------------------------------------------------------------


class CloudSession:
    """
    Async context-manager that wraps the Bambu Lab Cloud REST API.

    Typical life-cycle::

        async with CloudSession(config) as s:
            await s.authenticate(email, password)
            # if 2FA needed, call s.complete_email_code() or s.complete_totp()
            devices = await s.list_devices()

    Alternatively, restore a previously saved token immediately::

        async with CloudSession(config) as s:
            s.restore_token("ey...")
    """

    # Browser-like headers required by Cloudflare on the TFA endpoint
    _BROWSER_HEADERS: dict[str, str] = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }

    def __init__(
        self,
        config: CloudConfig | None = None,
        *,
        on_token_refreshed: Callable[["TokenBundle"], None] | None = None,
    ):
        self._cfg = config or CloudConfig()
        self._http: httpx.AsyncClient | None = None
        self._tokens: TokenBundle | None = None
        self._on_token_refreshed = on_token_refreshed
        self._refresh_task: asyncio.Task | None = None

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "CloudSession":
        self._http = httpx.AsyncClient(timeout=self._cfg.http_timeout)
        return self

    async def __aexit__(self, *_: Any) -> None:
        self._stop_refresh_task()
        if self._http:
            await self._http.aclose()
            self._http = None

    # ------------------------------------------------------------------
    # Token helpers
    # ------------------------------------------------------------------

    @property
    def authenticated(self) -> bool:
        """``True`` when a non-expired token is held."""
        if not self._tokens:
            return False
        return datetime.now(timezone.utc) < self._tokens.expires_at

    def restore_token(self, access_token: str, refresh_token: str | None = None) -> None:
        """
        Inject a previously persisted access token so the caller does not need
        to run the full login flow again.
        """
        self._tokens = TokenBundle(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=datetime.now(timezone.utc) + timedelta(days=self._cfg.token_lifetime_days),
        )

    def current_token(self) -> TokenBundle | None:
        """Return the active token bundle, or ``None`` if not authenticated."""
        return self._tokens

    def _auth_headers(self) -> dict[str, str]:
        if not self._tokens:
            raise AuthenticationError("Not authenticated — call authenticate() first")
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._tokens.access_token}",
            "User-Agent": "LayerlyBambu/1.0",
        }

    def _store_tokens(self, data: dict) -> None:
        self._tokens = TokenBundle(
            access_token=data["accessToken"],
            refresh_token=data.get("refreshToken"),
            expires_at=datetime.now(timezone.utc) + timedelta(days=self._cfg.token_lifetime_days),
        )
        if self._on_token_refreshed:
            try:
                self._on_token_refreshed(self._tokens)
            except Exception as exc:
                logger.warning("on_token_refreshed callback raised: %s", exc)

    # ------------------------------------------------------------------
    # Auto-refresh background task
    # ------------------------------------------------------------------

    def start_auto_refresh(self, *, refresh_days_before_expiry: int = 3) -> None:
        """
        Start a background task that proactively refreshes the token before it
        expires.

        The task wakes up once per day, checks how many days remain until
        expiry, and re-authenticates ``refresh_days_before_expiry`` days early.
        This requires that a ``refresh_token`` was returned at login time.

        Call this after a successful :meth:`authenticate` or
        :meth:`restore_token`.  The task is automatically cancelled in
        :meth:`__aexit__`.

        Parameters
        ----------
        refresh_days_before_expiry : int
            Refresh the token this many days before it expires.
        """
        self._stop_refresh_task()
        self._refresh_task = asyncio.create_task(
            self._auto_refresh_loop(refresh_days_before_expiry),
            name="layerly-bambu-token-refresh",
        )

    def _stop_refresh_task(self) -> None:
        if self._refresh_task and not self._refresh_task.done():
            self._refresh_task.cancel()
        self._refresh_task = None

    async def _auto_refresh_loop(self, days_before: int) -> None:
        """Background loop that refreshes the access token before it expires."""
        while True:
            await asyncio.sleep(86_400)   # check once per day
            if not self._tokens:
                continue
            remaining = self._tokens.expires_at - datetime.now(timezone.utc)
            if remaining.days <= days_before:
                logger.info("Token expires in %d days — refreshing", remaining.days)
                await self._do_refresh()

    async def _do_refresh(self) -> None:
        """Attempt to exchange the refresh token for a new access token."""
        if not self._tokens or not self._tokens.refresh_token:
            logger.warning("No refresh token available — cannot auto-refresh")
            return
        assert self._http
        try:
            resp = await self._http.post(
                f"{self._cfg.base_url}/v1/user-service/user/refreshtoken",
                headers={"Content-Type": "application/json", "User-Agent": "LayerlyBambu/1.0"},
                json={"refreshToken": self._tokens.refresh_token},
            )
            if resp.status_code == 200:
                self._store_tokens(resp.json())
                logger.info("Token refreshed successfully")
            else:
                logger.warning("Token refresh failed (HTTP %d)", resp.status_code)
        except Exception as exc:
            logger.error("Token refresh error: %s", exc)

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def authenticate(self, email: str, password: str) -> AuthResult:
        """
        Start the login flow.

        Returns an :class:`AuthResult` that tells the caller whether a second
        factor is needed.  If ``result.needs_second_factor`` is ``True`` call
        either :meth:`complete_email_code` or :meth:`complete_totp` depending on
        ``result.second_factor_kind``.
        """
        assert self._http, "Use CloudSession as an async context manager"
        resp = await self._http.post(
            f"{self._cfg.base_url}/v1/user-service/user/login",
            headers={"Content-Type": "application/json", "User-Agent": "LayerlyBambu/1.0"},
            json={"account": email, "password": password},
        )
        data = resp.json()
        logger.debug("authenticate: status=%s login_type=%s", resp.status_code, data.get("loginType"))

        if resp.status_code != 200:
            raise AuthenticationError(data.get("message") or f"HTTP {resp.status_code}")

        login_type = data.get("loginType")
        tfa_key = data.get("tfaKey")

        if login_type == "verifyCode":
            return AuthResult(needs_second_factor=True, second_factor_kind="email")

        if login_type == "tfa" or tfa_key:
            return AuthResult(needs_second_factor=True, second_factor_kind="totp", tfa_key=tfa_key)

        if "accessToken" in data:
            self._store_tokens(data)
            return AuthResult(needs_second_factor=False)

        raise AuthenticationError(data.get("message") or "Unexpected login response")

    async def complete_email_code(self, email: str, code: str) -> None:
        """Finish login by submitting the one-time code that was e-mailed."""
        assert self._http
        resp = await self._http.post(
            f"{self._cfg.base_url}/v1/user-service/user/login",
            headers={"Content-Type": "application/json", "User-Agent": "LayerlyBambu/1.0"},
            json={"account": email, "code": code},
        )
        data = resp.json()
        if resp.status_code == 200 and "accessToken" in data:
            self._store_tokens(data)
            return
        raise AuthenticationError(data.get("message") or "Email code verification failed")

    async def complete_totp(self, tfa_key: str, code: str) -> None:
        """
        Finish login by submitting a TOTP code from an authenticator app.

        The TFA endpoint lives on ``bambulab.com`` (not ``api.bambulab.com``) and
        requires browser-like headers to pass Cloudflare.
        """
        assert self._http
        base = "https://bambulab.com" if "bambulab.com" in self._cfg.base_url else "https://bambulab.cn"
        tfa_url = f"{base}/api/sign-in/tfa"
        headers = {**self._BROWSER_HEADERS, "Content-Type": "application/json", "Origin": base, "Referer": f"{base}/"}

        resp = await self._http.post(tfa_url, headers=headers, json={"tfaKey": tfa_key, "tfaCode": code})
        logger.debug("complete_totp: status=%s", resp.status_code)

        if not resp.text or not resp.text.strip():
            raise AuthenticationError("Bambu Cloud returned empty TOTP response — try again")

        try:
            data = resp.json()
        except Exception:
            raise AuthenticationError(f"Non-JSON TOTP response (status {resp.status_code})")

        access_token = data.get("accessToken") or data.get("token")
        if not access_token:
            for name, value in resp.cookies.items():
                if "token" in name.lower():
                    access_token = value
                    break

        if resp.status_code == 200 and access_token:
            self._tokens = TokenBundle(
                access_token=access_token,
                refresh_token=data.get("refreshToken"),
                expires_at=datetime.now(timezone.utc) + timedelta(days=self._cfg.token_lifetime_days),
            )
            return

        msg = data.get("message") or f"TOTP failed (status {resp.status_code})"
        raise AuthenticationError(msg)

    def logout(self) -> None:
        """Discard the active token."""
        self._tokens = None

    # ------------------------------------------------------------------
    # Devices
    # ------------------------------------------------------------------

    async def list_devices(self) -> list[BoundDevice]:
        """Return all printers bound to the authenticated account."""
        data = await self._get("/v1/iot-service/api/user/bind")
        devices: list[BoundDevice] = []
        for raw in data.get("devices", []):
            devices.append(
                BoundDevice(
                    serial=raw.get("dev_id", ""),
                    name=raw.get("name", ""),
                    model=raw.get("dev_model_name"),
                    raw=raw,
                )
            )
        return devices

    # ------------------------------------------------------------------
    # Firmware
    # ------------------------------------------------------------------

    async def get_firmware_info(self, device_serial: str) -> dict:
        """
        Return firmware information for a specific printer.

        The returned dict contains at minimum:
          - ``current_version`` – currently installed firmware string
          - ``latest_version``  – latest firmware string available
          - ``update_available`` – bool
        """
        data = await self._get(
            "/v1/iot-service/api/user/device/version",
            params={"device_id": device_serial},
        )
        return data.get("data", data)

    # ------------------------------------------------------------------
    # Slicer presets (filament / print / printer profiles)
    # ------------------------------------------------------------------

    async def list_presets(self, slicer_version: str = "02.04.00.70") -> list[SlicerPreset]:
        """
        List all slicer presets available to the authenticated account.

        Parameters
        ----------
        slicer_version:
            Version string forwarded to the Bambu API.  Most callers can leave
            this at the default.
        """
        data = await self._get(
            "/v1/iot-service/api/slicer/setting",
            params={"version": slicer_version},
        )
        presets: list[SlicerPreset] = []
        for raw in data.get("data", {}).get("settings", []):
            presets.append(self._parse_preset(raw))
        return presets

    async def get_preset(self, preset_id: str) -> SlicerPreset:
        """Fetch a single slicer preset by its ID."""
        data = await self._get(f"/v1/iot-service/api/slicer/setting/{preset_id}")
        return self._parse_preset(data)

    async def create_preset(
        self,
        preset_type: str,
        name: str,
        base_id: str,
        setting: dict,
        version: str = "2.0.0.0",
    ) -> SlicerPreset:
        """
        Create a new slicer preset.

        Parameters
        ----------
        preset_type : str
            One of ``"filament"``, ``"print"``, or ``"printer"``.
        name : str
            Human-readable display name.
        base_id : str
            ID of the built-in preset this one inherits from.
        setting : dict
            Key/value pairs that differ from the base preset.
        version : str
            Preset schema version (leave at default unless Bambu changes it).
        """
        setting = dict(setting)
        setting.setdefault("updated_time", str(int(time.time())))
        payload = {"type": preset_type, "name": name, "version": version, "base_id": base_id, "setting": setting}
        data = await self._post("/v1/iot-service/api/slicer/setting", body=payload)
        return self._parse_preset(data)

    async def update_preset(self, preset_id: str, setting: dict, name: str | None = None) -> SlicerPreset:
        """
        Replace an existing preset with new settings.

        Bambu Cloud has no PATCH endpoint; this method deletes the old preset and
        creates a new one, preserving the preset type and base ID.

        Parameters
        ----------
        preset_id:
            ID of the preset to replace.
        setting:
            Complete new settings dict.
        name:
            New display name.  When omitted, the name is extracted from the
            ``*_settings_id`` key inside *setting*.
        """
        current = await self.get_preset(preset_id)
        new_setting = dict(setting)
        new_setting["updated_time"] = str(int(time.time()))

        name_key = {
            "filament": "filament_settings_id",
            "print": "print_settings_id",
            "printer": "printer_settings_id",
        }.get(current.preset_type, "filament_settings_id")

        resolved_name = name
        if not resolved_name:
            raw_name = new_setting.get(name_key, "")
            resolved_name = raw_name.strip('"') if raw_name else current.name

        new_setting[name_key] = f'"{resolved_name}"'

        await self.delete_preset(preset_id)
        return await self.create_preset(
            preset_type=current.preset_type,
            name=resolved_name,
            base_id=current.base_id,
            setting=new_setting,
            version=current.version,
        )

    async def delete_preset(self, preset_id: str) -> None:
        """Permanently delete a slicer preset."""
        assert self._http
        resp = await self._http.delete(
            f"{self._cfg.base_url}/v1/iot-service/api/slicer/setting/{preset_id}",
            headers=self._auth_headers(),
        )
        if resp.status_code not in (200, 204):
            body = resp.json() if resp.content else {}
            raise CloudApiError(body.get("message") or f"Delete failed (HTTP {resp.status_code})", resp.status_code)

    # ------------------------------------------------------------------
    # User profile
    # ------------------------------------------------------------------

    async def get_profile(self) -> dict:
        """Return the authenticated user's Bambu Cloud profile."""
        return await self._get("/v1/design-user-service/my/preference")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get(self, path: str, params: dict | None = None) -> dict:
        assert self._http
        resp = await self._http.get(
            f"{self._cfg.base_url}{path}",
            headers=self._auth_headers(),
            params=params,
        )
        if resp.status_code == 200:
            return resp.json()
        raise CloudApiError(f"GET {path} failed: HTTP {resp.status_code}", resp.status_code)

    async def _post(self, path: str, body: dict) -> dict:
        assert self._http
        resp = await self._http.post(
            f"{self._cfg.base_url}{path}",
            headers=self._auth_headers(),
            json=body,
        )
        data = resp.json()
        if resp.status_code in (200, 201):
            return data
        raise CloudApiError(data.get("message") or f"POST {path} failed: HTTP {resp.status_code}", resp.status_code)

    @staticmethod
    def _parse_preset(raw: dict) -> SlicerPreset:
        return SlicerPreset(
            preset_id=raw.get("setting_id", ""),
            preset_type=raw.get("type", "filament"),
            name=raw.get("name", ""),
            base_id=raw.get("base_id", ""),
            version=raw.get("version", ""),
            setting=raw.get("setting", {}),
        )
