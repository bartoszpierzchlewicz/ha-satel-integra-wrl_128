"""Momentary Satel outputs exposed as buttons."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatelConfigEntry, SatelCoordinator
from .entity import SatelEntity
from .installation import ButtonConfig


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one button per configured momentary output."""
    async_add_entities(
        SatelButton(entry.runtime_data, entry, config)
        for config in entry.runtime_data.installation.buttons
    )


class SatelButton(SatelEntity, ButtonEntity):
    """Pulses one output, the way pressing a remote does."""

    def __init__(
        self,
        coordinator: SatelCoordinator,
        entry: SatelConfigEntry,
        config: ButtonConfig,
    ) -> None:
        """Remember which output to pulse."""
        super().__init__(coordinator, entry, f"button_{config.key}")
        self._config = config
        self._attr_name = config.name

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        """Expose the wiring for troubleshooting."""
        return {"output": self._config.output}

    async def async_press(self) -> None:
        """Pulse the output."""
        await self.coordinator.async_set_output(self._config.output, True)
