"""Lighting module package (MSI Katana 4-zone keyboard RGB)."""

from __future__ import annotations

from msi_center.modules.lighting import protocol
from msi_center.modules.lighting.module import (
    DEFAULT_SETTINGS,
    LIGHTING_SCHEMA,
    LightingModule,
)

__all__ = [
    "DEFAULT_SETTINGS",
    "LIGHTING_SCHEMA",
    "LightingModule",
    "protocol",
]
