"""Shared D-Bus identifiers for the msi-centered daemon."""

from __future__ import annotations

BUS_NAME = "org.msicenter.Daemon"
OBJECT_PATH = "/org/msicenter/Daemon"
INTERFACE = "org.msicenter.Daemon1"

POLKIT_BUS_NAME = "org.freedesktop.PolicyKit1"
POLKIT_OBJECT_PATH = "/org/freedesktop/PolicyKit1/Authority"
POLKIT_INTERFACE = "org.freedesktop.PolicyKit1.Authority"

ACTION_APPLY = "org.msicenter.apply"
ACTION_PROFILES = "org.msicenter.profiles"
ACTION_EXPERIMENTAL = "org.msicenter.experimental"


def unavailable_message(reason: object) -> str:
    return (
        f"cannot reach msi-centered daemon ({reason}). Is the service running? "
        "Start it with: sudo systemctl enable --now msi-centered"
    )
