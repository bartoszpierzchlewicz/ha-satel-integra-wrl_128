"""Compatibility shim reproducing the states published by the old AppDaemon app.

Everything in this module exists only so that the hand-written templates in
configuration.yaml, three automations and the Lovelace dashboard keep working
unchanged on the day AppDaemon is switched off. They read states such as

    sensor.satel_state_armed_mode0            == "[1, 2, 3]"
    sensor.satel_state_exit_countdown_over_10 == "[]"

which are Python list reprs, not anything a sane integration would publish. We
write them the same way the old app did - straight into the state machine, with
no entity registry entry - precisely so that deleting this file later removes
every trace of them.

Delete this module, its import in __init__.py, and the templates that read it,
once the native entities have taken over.
"""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

LEGACY_ENTITIES = (
    "sensor.satel_outputs",
    "sensor.satel_output_names",
)


def _write(hass: HomeAssistant, entity_id: str, value: list, friendly_name: str) -> None:
    """Write one legacy state, stringified exactly as AppDaemon's set_state did."""
    hass.states.async_set(entity_id, str(value), {"friendly_name": friendly_name})


def publish_outputs(hass: HomeAssistant, outputs: set[int], names: dict[int, str]) -> None:
    """Publish the active-output sensors."""
    ordered = sorted(outputs)
    _write(hass, "sensor.satel_outputs", ordered, "Active Satel Alarm outputs")
    _write(
        hass,
        "sensor.satel_output_names",
        [names.get(o, str(o)) for o in ordered],
        "Active Satel Alarm output names",
    )


def publish_partitions(
    hass: HomeAssistant, state: str, partitions: set[int], names: dict[int, str]
) -> None:
    """Publish one partition-status sensor pair.

    `state` is an AlarmState name such as ARMED_MODE0. The template
    alarm_control_panel in configuration.yaml compares these states literally,
    so the formatting has to stay byte-for-byte what AppDaemon produced.
    """
    ordered = sorted(partitions)
    _write(
        hass,
        f"sensor.satel_state_{state.lower()}",
        ordered,
        f"Active Satel Alarm state {state}",
    )
    _write(
        hass,
        f"sensor.satel_state_names_{state.lower()}",
        [names.get(p, str(p)) for p in ordered],
        f"Active Satel Alarm state names {state}",
    )


def remove_all(hass: HomeAssistant, partition_states: list[str]) -> None:
    """Drop every legacy state, so unloading the entry does not leave stale ones."""
    for entity_id in LEGACY_ENTITIES:
        hass.states.async_remove(entity_id)
    for state in partition_states:
        hass.states.async_remove(f"sensor.satel_state_{state.lower()}")
        hass.states.async_remove(f"sensor.satel_state_names_{state.lower()}")
