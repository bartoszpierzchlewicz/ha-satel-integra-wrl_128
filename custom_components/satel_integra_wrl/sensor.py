"""One sensor per Satel partition, reporting what that partition is doing."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import PARTITION_STATES
from .coordinator import ObjectInfo, SatelConfigEntry, SatelCoordinator
from .entity import SatelEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one sensor per partition the panel knows about."""
    coordinator = entry.runtime_data
    async_add_entities(
        SatelPartitionSensor(coordinator, entry, partition)
        for partition in coordinator.partitions.values()
    )


class SatelPartitionSensor(SatelEntity, SensorEntity):
    """A partition, reporting disarmed / arming / armed / triggered.

    One sensor per partition rather than a binary sensor per partition per
    status: the panel reports four separate status sets, and turning those into
    twelve entities for three partitions would bury the useful signal. The raw
    membership is still in the attributes for anyone templating on it.

    Read-only. Arming lives on the alarm panel entity.
    """

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(PARTITION_STATES)

    def __init__(
        self,
        coordinator: SatelCoordinator,
        entry: SatelConfigEntry,
        partition: ObjectInfo,
    ) -> None:
        """Name the entity after the partition name stored in the panel."""
        super().__init__(coordinator, entry, f"partition_{partition.number}")
        self._partition = partition
        self._attr_name = partition.name

    @property
    def native_value(self) -> str | None:
        """Return the partition's current status word."""
        return self.coordinator.partition_status(self._partition.number)

    @property
    def extra_state_attributes(self) -> dict[str, int | bool]:
        """Expose the partition number and each raw status flag."""
        number = self._partition.number
        states = self.coordinator.data.partition_states if self.coordinator.data else {}
        return {
            "partition": number,
            **{
                state.lower(): number in members
                for state, members in states.items()
            },
        }
