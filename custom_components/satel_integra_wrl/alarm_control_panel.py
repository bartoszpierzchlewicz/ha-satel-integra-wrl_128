"""Native alarm panel for the Satel Integra partitions.

This mirrors the template alarm_control_panel that lives in configuration.yaml,
but computes its state from the partition sets themselves instead of comparing
stringified lists. Both can coexist: nothing here removes the template one.
"""

from __future__ import annotations

import logging

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatelConfigEntry, SatelCoordinator
from .entity import SatelEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the single alarm panel entity."""
    async_add_entities([SatelAlarmPanel(entry.runtime_data, entry)])


class SatelAlarmPanel(SatelEntity, AlarmControlPanelEntity):
    """The alarm as a whole, across the partitions set in the settings file."""

    _attr_name = None  # the device name alone reads best here
    _attr_code_arm_required = False
    _attr_code_format = None

    def __init__(self, coordinator: SatelCoordinator, entry: SatelConfigEntry) -> None:
        """Claim a unique id under the panel device."""
        super().__init__(coordinator, entry, "alarm_panel")
        install = coordinator.installation
        features = AlarmControlPanelEntityFeature(0)
        if install.arm:
            features |= AlarmControlPanelEntityFeature.ARM_AWAY
        if install.arm_home:
            features |= AlarmControlPanelEntityFeature.ARM_HOME
        if install.arm_night:
            features |= AlarmControlPanelEntityFeature.ARM_NIGHT
        self._attr_supported_features = features

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        """Derive the panel state from the partition status sets.

        Order matters: an alarm in progress outranks being armed, and a running
        exit countdown outranks the partitions not being armed yet.
        """
        data = self.coordinator.data
        if data is None:
            return None

        if data.partition_states.get("TRIGGERED"):
            return AlarmControlPanelState.TRIGGERED

        if data.partition_states.get("EXIT_COUNTDOWN_OVER_10") or data.partition_states.get(
            "EXIT_COUNTDOWN_UNDER_10"
        ):
            return AlarmControlPanelState.ARMING

        install = self.coordinator.installation
        armed = data.partition_states.get("ARMED_MODE0") or set()
        if not armed:
            return AlarmControlPanelState.DISARMED
        if install.arm and armed == set(install.arm):
            return AlarmControlPanelState.ARMED_AWAY
        if install.arm_night and armed == set(install.arm_night):
            return AlarmControlPanelState.ARMED_NIGHT
        if install.arm_home and armed == set(install.arm_home):
            return AlarmControlPanelState.ARMED_HOME
        # Some other combination - armed, but not one of the modes we name.
        _LOGGER.debug("Unrecognised armed partition set: %s", sorted(armed))
        return AlarmControlPanelState.ARMED_CUSTOM_BYPASS

    def _partitions(self, mode: str) -> list[int]:
        """Partitions for a mode from the settings file; refuse if none are set."""
        partitions = list(getattr(self.coordinator.installation, mode))
        if not partitions:
            raise ServiceValidationError(
                f"No '{mode}' partitions are set in satel_integra_wrl.yaml"
            )
        return partitions

    @property
    def extra_state_attributes(self) -> dict[str, list[int]]:
        """Expose the raw partition sets, which is what makes this debuggable."""
        data = self.coordinator.data
        if data is None:
            return {}
        return {
            state.lower(): sorted(partitions)
            for state, partitions in data.partition_states.items()
        }

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Disarm the configured partitions."""
        await self.coordinator.async_disarm(self._partitions("disarm"))

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Arm the 'arm' partition set."""
        await self.coordinator.async_arm(self._partitions("arm"))

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Arm the 'arm_home' partition set."""
        await self.coordinator.async_arm(self._partitions("arm_home"))

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Arm the 'arm_night' partition set."""
        await self.coordinator.async_arm(self._partitions("arm_night"))
