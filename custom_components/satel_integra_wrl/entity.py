"""Shared base class for Satel entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_NAME, DOMAIN
from .coordinator import SatelConfigEntry, SatelCoordinator


class SatelEntity(CoordinatorEntity[SatelCoordinator]):
    """Anything that belongs to the one device representing the panel."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: SatelCoordinator, entry: SatelConfigEntry, key: str
    ) -> None:
        """Attach to the panel device and claim a unique id."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or DEFAULT_NAME,
            manufacturer="Satel",
            model=coordinator.model,
            sw_version=coordinator.firmware or None,
        )
