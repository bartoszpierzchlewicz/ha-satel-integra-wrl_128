"""Roller shutters driven by pairs of Satel outputs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import SatelConfigEntry, SatelCoordinator
from .entity import SatelEntity
from .installation import CoverConfig


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one cover per configured shutter."""
    async_add_entities(
        SatelCover(entry.runtime_data, entry, config)
        for config in entry.runtime_data.installation.covers
    )


class SatelCover(SatelEntity, CoverEntity, RestoreEntity):
    """A shutter with an up output and a down output, and no stop.

    The panel gives no position feedback and the outputs are momentary, so the
    open/closed state is only ever what we last commanded. `assumed_state` tells
    the frontend as much, which is why it renders separate up and down buttons
    instead of a single toggle.
    """

    _attr_device_class = CoverDeviceClass.SHUTTER
    _attr_supported_features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE
    _attr_assumed_state = True

    def __init__(
        self,
        coordinator: SatelCoordinator,
        entry: SatelConfigEntry,
        config: CoverConfig,
    ) -> None:
        """Remember which outputs drive this shutter."""
        super().__init__(coordinator, entry, f"cover_{config.key}")
        self._config = config
        self._attr_name = config.name
        self._closed: bool | None = None

    async def async_added_to_hass(self) -> None:
        """Recover the last commanded direction across a restart."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            if last.state == "closed":
                self._closed = True
            elif last.state == "open":
                self._closed = False

    @property
    def is_closed(self) -> bool | None:
        """Return the last commanded position, or None if we never commanded one."""
        return self._closed

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        """Expose the wiring, so a mis-mapped shutter is obvious in the UI."""
        return {
            "open_output": self._config.open_output,
            "close_output": self._config.close_output,
        }

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Pulse the up output."""
        await self.coordinator.async_set_output(self._config.open_output, True)
        self._closed = False
        self.async_write_ha_state()

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Pulse the down output."""
        await self.coordinator.async_set_output(self._config.close_output, True)
        self._closed = True
        self.async_write_ha_state()
