"""Typed exception hierarchy for MSI Center."""

from __future__ import annotations


class MsiCenterError(Exception):
    """Base class for all MSI Center errors."""


class BackendError(MsiCenterError):
    """A kernel or OS backend could not be read or written."""


class ProfileError(MsiCenterError):
    """A board or user profile is missing, malformed or invalid."""


class ConfigError(MsiCenterError):
    """Daemon configuration is malformed or invalid."""


class DaemonUnavailableError(MsiCenterError):
    """The msi-centered daemon could not be reached over D-Bus."""


class DaemonTimeoutError(MsiCenterError):
    """The daemon accepted the connection but did not answer in time."""


class ValidationError(MsiCenterError):
    """A requested setting value failed schema validation."""


class UnavailableError(MsiCenterError):
    """The requested module, backend or capability is not available."""


class NotAuthorizedError(MsiCenterError):
    """The caller is not authorized for the requested operation."""
