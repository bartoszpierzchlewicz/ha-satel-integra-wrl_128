"""The Satel Integra integration.

Replaces the AppDaemon app that used to own the panel connection. The ETHM
integration port accepts a single client, so the two cannot run side by side -
disable the AppDaemon app before enabling this.
"""

from __future__ import annotations

import logging

from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir

from .const import (
    ATTR_SATEL_OUTPUT,
    DOMAIN,
    SERVICE_RESCAN_NAMES,
    EVENT_ARM,
    EVENT_ARM_HOME,
    EVENT_DISARM,
    EVENT_TOGGLE_OUTPUT,
)
from .coordinator import SatelConfigEntry, SatelCoordinator
from .installation import FILENAME, InstallationError, load_installation
from .satel import AsyncSatel, SatelError

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.COVER,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: SatelConfigEntry) -> bool:
    """Connect to the panel, discover objects and start monitoring."""
    satel = AsyncSatel(entry.data[CONF_HOST], entry.data[CONF_PORT])
    coordinator = SatelCoordinator(hass, entry, satel)
    await _load_installation(hass, coordinator)

    try:
        await coordinator.async_setup()
    except SatelError as err:
        await satel.close()
        raise ConfigEntryNotReady(str(err)) from err

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_legacy_events(hass, entry, coordinator)
    _register_services(hass)
    coordinator.async_start_monitor(entry)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: SatelConfigEntry) -> bool:
    """Stop monitoring and close the panel connection."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_shutdown()
    return unloaded


def _register_services(hass: HomeAssistant) -> None:
    """Register the name-rescan service, once per HA run.

    Object names are cached on disk because reading them costs about a second
    each. Renaming a zone in the panel therefore needs an explicit nudge; this
    drops the cache and reloads every entry so the next setup reads them fresh.
    """
    if hass.services.has_service(DOMAIN, SERVICE_RESCAN_NAMES):
        return

    async def handle_rescan(call: ServiceCall) -> None:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        for target in entries:
            await target.runtime_data.async_rescan_names()
        for target in entries:
            await hass.config_entries.async_reload(target.entry_id)
        _LOGGER.info("Rescanning Satel object names for %s entries", len(entries))

    hass.services.async_register(DOMAIN, SERVICE_RESCAN_NAMES, handle_rescan)


def _register_legacy_events(
    hass: HomeAssistant, entry: SatelConfigEntry, coordinator: SatelCoordinator
) -> None:
    """Listen for the events the old AppDaemon app handled.

    Scripts and template entities in configuration.yaml may still fire these.
    Keeping them means the switchover needs no config changes. Remove together
    with those templates.
    """

    async def handle_toggle_output(event: Event) -> None:
        output = event.data.get(ATTR_SATEL_OUTPUT)
        if not isinstance(output, int):
            _LOGGER.error(
                "%s fired without a valid '%s' number: %s",
                EVENT_TOGGLE_OUTPUT,
                ATTR_SATEL_OUTPUT,
                event.data,
            )
            return
        _LOGGER.debug(
            "Switching on output %s (%s)",
            output,
            coordinator.output_names.get(output, "unnamed"),
        )
        await _run(coordinator.async_set_output(output, True), f"switch output {output}")

    async def handle_arm(event: Event) -> None:
        await _run(_partitions(coordinator.installation.arm, "arm", coordinator.async_arm), "arm")

    async def handle_arm_home(event: Event) -> None:
        await _run(
            _partitions(coordinator.installation.arm_home, "arm_home", coordinator.async_arm),
            "arm home",
        )

    async def handle_disarm(event: Event) -> None:
        await _run(
            _partitions(coordinator.installation.disarm, "disarm", coordinator.async_disarm),
            "disarm",
        )

    for event_type, handler in (
        (EVENT_TOGGLE_OUTPUT, handle_toggle_output),
        (EVENT_ARM, handle_arm),
        (EVENT_ARM_HOME, handle_arm_home),
        (EVENT_DISARM, handle_disarm),
    ):
        entry.async_on_unload(hass.bus.async_listen(event_type, handler))


async def _load_installation(hass: HomeAssistant, coordinator: SatelCoordinator) -> None:
    """Read the per-installation settings file; a broken one must not stop the alarm."""
    issue_id = "installation_file_invalid"
    try:
        coordinator.installation = await hass.async_add_executor_job(
            load_installation, hass.config.config_dir
        )
    except InstallationError as err:
        _LOGGER.error("Ignoring %s: %s", FILENAME, err)
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=issue_id,
            translation_placeholders={"filename": FILENAME, "error": str(err)},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


async def _partitions(partitions, name: str, command) -> None:
    """Run an arm/disarm command for a configured partition set, if there is one."""
    if not partitions:
        _LOGGER.warning("No '%s' partitions set in %s, ignoring the request", name, FILENAME)
        return
    await command(list(partitions))


async def _run(coro, action: str) -> None:
    """Await a panel command, logging rather than raising into the event bus."""
    try:
        await coro
    except SatelError as err:
        _LOGGER.error("Failed to %s: %s", action, err)
