"""Lighting module backed by the MSI Katana 4-zone keyboard RGB HID protocol."""

from __future__ import annotations

import copy
import importlib.util
import math
from collections.abc import Mapping
from typing import Any

from msi_center.core.errors import BackendError, ValidationError
from msi_center.core.modules import (
    ApplyOptions,
    ApplyResult,
    DeviceContext,
    ModuleStatus,
)
from msi_center.core.schema import SettingSpec, SettingsSchema
from msi_center.modules.lighting import protocol
from msi_center.modules.lighting.driver import TransportFactory, open_hidapi_transport

DEFAULT_SETTINGS: dict[str, Any] = {
    "effect": "steady",
    "colors": [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 0]],
    "speed": 3.0,
    "direction": "left_to_right",
    "zone_mask": 15,
}

LIGHTING_SCHEMA = SettingsSchema(
    [
        SettingSpec(
            key="effect",
            kind="enum",
            label="Effect",
            description="Lighting effect",
            choices=("steady", "breathing", "color_cycle", "wave", "off"),
            persist="hardware_flash",
        ),
        SettingSpec(
            key="colors",
            kind="color_list",
            label="Zone colors",
            description=(
                "1-13 RGB triples [r,g,b] (0-255); steady: one color per selected "
                "zone or one broadcast color; animated: keyframes"
            ),
            min_items=1,
            max_items=13,
            persist="hardware_flash",
        ),
        SettingSpec(
            key="speed",
            kind="duration",
            label="Speed",
            description="Animation cycle duration in seconds (0.1-60)",
            min_value=0.1,
            max_value=60.0,
            unit="s",
            persist="hardware_flash",
        ),
        SettingSpec(
            key="direction",
            kind="enum",
            label="Wave direction",
            choices=("left_to_right", "right_to_left"),
            persist="hardware_flash",
        ),
        SettingSpec(
            key="zone_mask",
            kind="int",
            label="Zone mask",
            description="Selected zones bitmask (bit 0 leftmost)",
            min_value=1,
            max_value=15,
            persist="hardware_flash",
        ),
    ]
)


class LightingModule:
    name = "lighting"
    title = "Lighting"
    description = "Keyboard RGB lighting (MSI Katana 4-zone HID protocol)"
    requires: tuple[str, ...] = ("hidraw", "hidapi")
    provides_ui = True

    def __init__(self, transport_factory: TransportFactory | None = None) -> None:
        self._uses_default_transport = transport_factory is None
        self._transport_factory = transport_factory or open_hidapi_transport
        self._vendor_id = protocol.DEFAULT_VENDOR_ID
        self._product_id = protocol.DEFAULT_PRODUCT_ID
        self._available = False
        self._reason: str | None = "not_probed"
        self._known = False
        self._unverified = True
        self._settings: dict[str, Any] = copy.deepcopy(DEFAULT_SETTINGS)
        self._capabilities: dict[str, dict[str, Any]] = {}

    def _unavailable_status(self, reason: str) -> ModuleStatus:
        self._available = False
        self._reason = reason
        self._known = False
        self._capabilities = {}
        return ModuleStatus(state="unavailable", reason=reason, capabilities={})

    def probe(self, ctx: DeviceContext) -> ModuleStatus:
        snapshot = ctx.snapshot
        kb_rgb = snapshot.board_profile.kb_rgb if snapshot.board_profile is not None else None
        if kb_rgb is not None:
            if kb_rgb.protocol != protocol.PROTOCOL_NAME:
                return self._unavailable_status(f"unsupported_protocol:{kb_rgb.protocol}")
            vendor_id, product_id = kb_rgb.vid, kb_rgb.pid
        else:
            vendor_id = protocol.DEFAULT_VENDOR_ID
            product_id = protocol.DEFAULT_PRODUCT_ID

        if self._uses_default_transport and importlib.util.find_spec("hid") is None:
            return self._unavailable_status("dependency_missing:hidapi")
        matches = [
            device
            for device in snapshot.hidraw_devices
            if device.vid == vendor_id and device.pid == product_id
        ]
        if not matches:
            return self._unavailable_status("hid_controller_missing")
        if not any(device.node_exists for device in matches):
            return self._unavailable_status("hid_controller_node_missing")

        self._vendor_id = vendor_id
        self._product_id = product_id
        self._available = True
        self._reason = None
        self._capabilities = {
            "lighting.keyboard_rgb_4zone": {
                "protocol": protocol.PROTOCOL_NAME,
                "vendor_id": f"0x{vendor_id:04x}",
                "product_id": f"0x{product_id:04x}",
                "zones": 4,
                "max_colors": protocol.MAX_COLOR_KEYFRAMES,
            }
        }
        return ModuleStatus(state="available", capabilities=dict(self._capabilities))

    def schema(self) -> SettingsSchema:
        return LIGHTING_SCHEMA

    def validate_settings(self, settings: Mapping[str, Any]) -> None:
        """Validate cross-field constraints used by profiles and restore configs."""
        effect = settings.get("effect")
        colors = settings.get("colors")
        zone_mask = settings.get("zone_mask")
        if (
            effect == "steady"
            and isinstance(colors, list)
            and isinstance(zone_mask, int)
            and not isinstance(zone_mask, bool)
        ):
            zones = sum(1 for index in range(4) if zone_mask & (1 << index))
            if len(colors) not in {1, zones}:
                raise ValidationError(
                    "steady effect needs 1 color or one per selected zone "
                    f"({zones})"
                )

    def get_state(self) -> dict[str, Any]:
        return {
            "known": self._known,
            "unverified": True,
            "settings": None if not self._known else copy.deepcopy(self._settings),
        }

    def _build_packets(
        self,
        effect: str,
        colors: list[tuple[int, int, int]],
        speed: float,
        direction: str,
        zone_mask: int,
    ) -> list[bytes]:
        packets: list[bytes] = []
        if effect == "off":
            packets.append(protocol.build_select_zones_packet(zone_mask))
            packets.append(
                protocol.build_set_effect_packet(
                    "off",
                    [(0, 0, 0)],
                    protocol.DEFAULT_SPEED_SECONDS,
                    protocol.DEFAULT_DIRECTION,
                )
            )
            return packets
        if effect == "steady":
            zones = [index for index in range(4) if zone_mask & (1 << index)]
            if len(colors) == 1:
                zone_colors = {zone: colors[0] for zone in zones}
            elif len(colors) == len(zones):
                zone_colors = dict(zip(zones, colors, strict=True))
            else:
                raise ValidationError(
                    f"steady effect needs 1 color or one per selected zone ({len(zones)})"
                )
            for zone in zones:
                packets.append(protocol.build_select_zones_packet(1 << zone))
                packets.append(
                    protocol.build_set_effect_packet(
                        "steady",
                        [zone_colors[zone]],
                        protocol.DEFAULT_SPEED_SECONDS,
                        protocol.DEFAULT_DIRECTION,
                    )
                )
            return packets
        packets.append(protocol.build_select_zones_packet(zone_mask))
        packets.append(
            protocol.build_set_effect_packet(effect, colors, speed, direction)
        )
        return packets

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult:
        merged = copy.deepcopy(self._settings)
        merged.update(copy.deepcopy(dict(patch)))

        effect = merged.get("effect")
        direction = merged.get("direction")
        speed_raw = merged.get("speed")
        try:
            protocol.validate_effect(effect if isinstance(effect, str) else "")
            protocol.validate_direction(direction if isinstance(direction, str) else "")
            colors = protocol.validate_colors(merged.get("colors", []))
            zone_mask = protocol.validate_zone_mask(merged.get("zone_mask", 0))
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if (
            isinstance(speed_raw, bool)
            or not isinstance(speed_raw, (int, float))
            or not math.isfinite(speed_raw)
            or not 0.1 <= float(speed_raw) <= 60.0
        ):
            raise ValidationError("speed must be between 0.1 and 60 seconds")
        speed = float(speed_raw)
        assert isinstance(effect, str) and isinstance(direction, str)

        try:
            packets = self._build_packets(effect, colors, speed, direction, zone_mask)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if options.save:
            packets.append(protocol.build_save_flash_packet())

        transport = None
        sent = 0
        try:
            transport = self._transport_factory(self._vendor_id, self._product_id)
            for packet in packets:
                transport.send_feature_report(packet)
                sent += 1
        except BackendError:
            if sent > 0:
                self._known = False
            raise
        except Exception as exc:
            if sent > 0:
                self._known = False
            raise BackendError(f"lighting HID write failed: {exc}") from exc
        finally:
            if transport is not None:
                try:
                    transport.close()
                except Exception:
                    pass

        self._settings = {
            "effect": effect,
            "colors": [list(color) for color in colors],
            "speed": speed,
            "direction": direction,
            "zone_mask": zone_mask,
        }
        self._known = True
        self._unverified = True
        return ApplyResult(
            module=self.name,
            requested=copy.deepcopy(dict(patch)),
            applied=copy.deepcopy(self._settings),
            read_back=None,
            verification="write_ack",
        )

    def export_profile(self) -> dict[str, Any]:
        if not self._known:
            return {}
        return copy.deepcopy(self._settings)

    def on_profile(
        self, settings: Mapping[str, Any], options: ApplyOptions
    ) -> ApplyResult:
        return self.apply(settings, options)

    def on_boot_restore(self, saved: Mapping[str, Any]) -> ApplyResult:
        return self.apply(saved, ApplyOptions())
