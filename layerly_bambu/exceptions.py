"""
layerly_bambu.exceptions
~~~~~~~~~~~~~~~~~~~~~~~
All exception types raised by the Layerly Bambu SDK.
"""


class LayerlyBambuError(Exception):
    """Root exception for all SDK errors."""


class AuthenticationError(LayerlyBambuError):
    """Raised when cloud authentication fails or a token is missing / expired."""


class VerificationRequired(LayerlyBambuError):
    """
    Raised after the initial login call when a second factor is needed.

    Attributes
    ----------
    kind : str
        Either ``"email"`` (a one-time code was sent by e-mail) or
        ``"totp"`` (the user must supply a code from an authenticator app).
    tfa_key : str | None
        The opaque key returned by Bambu Cloud that must be forwarded when
        completing TOTP verification.
    """

    def __init__(self, kind: str, tfa_key: str | None = None):
        self.kind = kind
        self.tfa_key = tfa_key
        super().__init__(f"Second-factor required: {kind}")


class CloudApiError(LayerlyBambuError):
    """Raised when the Bambu Cloud REST API returns an unexpected response."""

    def __init__(self, message: str, status_code: int | None = None):
        self.status_code = status_code
        super().__init__(message)


class ConnectionError(LayerlyBambuError):
    """Raised when the MQTT connection to a printer cannot be established."""


class TransferError(LayerlyBambuError):
    """Raised when an FTP file transfer to a printer fails."""


class DiscoveryError(LayerlyBambuError):
    """Raised when network discovery encounters a fatal socket error."""


class CommandError(LayerlyBambuError):
    """Raised when a printer command is rejected or times out."""
