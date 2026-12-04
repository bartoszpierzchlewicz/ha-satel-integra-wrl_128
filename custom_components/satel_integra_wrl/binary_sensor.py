"""Binary sensors for Satel Integra zones and outputs."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import guess_device_class, guess_output_device_class, is_diagnostic_zone
from .coordinator import ObjectInfo, SatelConfigEntry, SatelCoordinator
from .entity import SatelEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a sensor per zone in use, and one per output in use."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        SatelZoneBinarySensor(coordinator, entry, zone)
        for zone in coordinator.zones.values()
    ]
    entities += [
        SatelOutputBinarySensor(coordinator, entry, output)
        for output in coordinator.outputs.values()
    ]
    async_add_entities(entities)


class SatelZoneBinarySensor(SatelEntity, BinarySensorEntity):
    """A single Satel zone, on while violated."""

    def __init__(
        self, coordinator: SatelCoordinator, entry: SatelConfigEntry, zone: ObjectInfo
    ) -> None:
        """Name the entity after the zone name stored in the panel."""
        super().__init__(coordinator, entry, f"zone_{zone.number}")
        self._zone = zone
        self._attr_name = zone.name
        self._attr_device_class = guess_device_class(zone.name)
        if is_diagnostic_zone(zone.function, zone.name):
            # Arm/disarm inputs, keyfob indicators and tamper loops are not
            # detectors; parking them here keeps the device page's main list to
            # the zones that actually watch the house.
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        """Return True while the zone is violated."""
        return self.coordinator.is_violated(self._zone.number)

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        """Expose the panel-side identity of the zone for templates."""
        return {
            "zone": self._zone.number,
            "zone_function": self._zone.function,
        }


class SatelOutputBinarySensor(SatelEntity, BinarySensorEntity):
    """A single Satel output, on while active.

    Read-only on purpose. Outputs drive sirens as well as gates and shutters, so
    a switch entity here would put "sound the siren" one stray tap away. The
    things that are safe to drive get their own cover and button entities.

    All of these are diagnostic: an output tells you what the alarm system is
    doing about itself - trouble flags, battery warnings, armed indicators - not
    what is happening in the house.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: SatelCoordinator, entry: SatelConfigEntry, output: ObjectInfo
    ) -> None:
        """Name the entity after the output name stored in the panel."""
        super().__init__(coordinator, entry, f"output_{output.number}")
        self._output = output
        self._attr_name = output.name
        self._attr_device_class = guess_output_device_class(output.name)

    @property
    def is_on(self) -> bool:
        """Return True while the output is active."""
        return self.coordinator.is_output_active(self._output.number)

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        """Expose the panel-side identity of the output for templates."""
        return {
            "output": self._output.number,
            "output_function": self._output.function,
        }
