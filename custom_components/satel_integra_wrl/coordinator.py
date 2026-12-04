"""Connection manager, discovery and polling for the Satel Integra integration."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    CONF_CODE,
    DOMAIN,
    LEGACY_STORAGE_PREFIX,
    PARTITION_ARMED,
    PARTITION_ARMING,
    PARTITION_DISARMED,
    PARTITION_TRIGGERED,
    POLL_INTERVAL,
    RECONNECT_INTERVAL,
)
from .installation import Installation
from .legacy import (
    publish_outputs,
    publish_partitions,
    remove_all as remove_legacy_states,
)
from .satel import (
    FUNCTION_NOT_USED,
    KIND_OUTPUT,
    KIND_PARTITION,
    KIND_ZONE,
    PARTITION_COMMANDS,
    AsyncSatel,
    SatelError,
)

_LOGGER = logging.getLogger(__name__)

# Re-read everything this often even when the panel reports no change. The 0x7F
# change flags are cleared by whoever reads them first, so an edge can be lost
# if anything else ever talks to the panel; this heals it.
FULL_RESYNC_INTERVAL = 30.0

# The 0xEE "read name" command addresses the object with a single byte.
MAX_OBJECT_NUMBER = 255

# Integra supports at most 32 partitions.
MAX_PARTITIONS = 32

# Version of the on-disk name cache. Bump to force a rescan on upgrade.
STORE_VERSION = 1

# Flush the name cache this often while scanning, so an interrupted scan is not
# thrown away. A full scan is ~250 round trips at roughly 300ms each; losing all
# of that to a restart at second 70 would be maddening.
SAVE_EVERY = 24

# How the 0x7F "what changed" response maps onto follow-up queries, as
# (byte offset in the response, bitmask). Offset 0 is the echoed 0x7F command,
# so the first flag byte is at offset 1. These offsets and masks are carried
# over verbatim from the AppDaemon app that ran against this very panel.
FLAG_ZONES = (1, 0b00000001)
FLAG_OUTPUTS = (3, 0b10000000)
FLAG_PARTITIONS: dict[str, tuple[int, int]] = {
    "ARMED_MODE0": (2, 0b00000100),
    "EXIT_COUNTDOWN_OVER_10": (2, 0b10000000),
    "EXIT_COUNTDOWN_UNDER_10": (3, 0b00000001),
    "TRIGGERED": (3, 0b00001000),
}

# Partitions the panel can report on. Read once at startup so the template
# alarm panel is never left staring at a missing entity.
PARTITION_STATES = tuple(PARTITION_COMMANDS)


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    """One zone, output or partition that the panel reports as being in use."""

    number: int
    name: str
    function: int


@dataclass
class SatelData:
    """Everything we currently believe about the panel."""

    zones: set[int] = field(default_factory=set)
    outputs: set[int] = field(default_factory=set)
    partition_states: dict[str, set[int]] = field(default_factory=dict)


type SatelConfigEntry = ConfigEntry[SatelCoordinator]


class SatelCoordinator(DataUpdateCoordinator[SatelData]):
    """Owns the panel connection and publishes its state."""

    def __init__(
        self, hass: HomeAssistant, entry: SatelConfigEntry, satel: AsyncSatel
    ) -> None:
        """Set up a push-only coordinator (HA never polls us; we poll the panel)."""
        super().__init__(
            hass, _LOGGER, name=DOMAIN, config_entry=entry, update_interval=None
        )
        self.satel = satel
        self.code: str = entry.data.get(CONF_CODE, "")
        self.zones: dict[int, ObjectInfo] = {}
        self.partition_names: dict[int, str] = {}
        self.partitions: dict[int, ObjectInfo] = {}
        self.output_names: dict[int, str] = {}
        self.outputs: dict[int, ObjectInfo] = {}
        self.installation = Installation()
        self.model = "Integra"
        self.firmware = ""
        self._monitor_task: asyncio.Task | None = None
        # Keyed by the panel's address rather than the config entry, so removing
        # and re-adding the integration does not throw the names away. The
        # entry-scoped file is the older layout and gets adopted on first load.
        self._store: Store = Store(
            hass, STORE_VERSION, f"{LEGACY_STORAGE_PREFIX}.names_{slugify(entry.unique_id or entry.entry_id)}"
        )
        self._legacy_store: Store = Store(
            hass, STORE_VERSION, f"{LEGACY_STORAGE_PREFIX}.{entry.entry_id}"
        )
        self._names_dirty = False

    # --- setup -------------------------------------------------------------

    async def async_setup(self) -> None:
        """Connect, identify the panel, discover objects and read initial state."""
        started = time.monotonic()
        await self.satel.connect()
        self.model, self.firmware = await self.satel.read_version()
        zone_count = await self.satel.read_zone_count()
        _LOGGER.debug(
            "Panel is %s firmware %s, scanning %s zones", self.model, self.firmware, zone_count
        )

        await self._load_names()

        # Zones and outputs are scanned eagerly - their names decide which
        # entities exist. Partition names stay on demand, because we only ever
        # need the two or three that actually appear in a status.
        self.zones = await self._discover(KIND_ZONE, zone_count)
        self.outputs = await self._discover(KIND_OUTPUT, zone_count)
        self.output_names.update({n: o.name for n, o in self.outputs.items()})
        self.partitions = await self._discover_partitions()
        self.partition_names.update({n: p.name for n, p in self.partitions.items()})
        await self._save_names()

        _LOGGER.info(
            "Discovered %s zones, %s outputs and %s partitions on %s in %.1fs; zones: %s",
            len(self.zones),
            len(self.outputs),
            len(self.partitions),
            self.model,
            time.monotonic() - started,
            ", ".join(f"{z.number}={z.name}" for z in self.zones.values()),
        )

        self.async_set_updated_data(await self._read_everything())

    async def _load_names(self) -> None:
        """Seed the driver's name cache from disk, if we have one for this panel.

        Object names live in the panel's own configuration and change when
        somebody edits it in DloadX - which is to say almost never. So they are
        read once and kept: no expiry, and no rescan just because the firmware
        was updated. Use the rescan_names service after renaming something.
        """
        stored = await self._store.async_load()
        if not stored:
            stored = await self._adopt_legacy_store()

        if not stored:
            _LOGGER.info(
                "No cached object names for this panel yet - reading them now. "
                "That is one round trip per object and happens only once"
            )
            return

        # A different panel answering on the same address is the one case where
        # the cached names are certainly wrong. Caches written before the model
        # was recorded carry no "model" key at all - those are trusted, because
        # discarding them would mean a pointless full rescan on upgrade.
        if "model" in stored and stored["model"] != self.model:
            _LOGGER.info(
                "Panel model changed (%s -> %s), reading object names again",
                stored["model"],
                self.model,
            )
            return

        names = stored.get("names", {})
        self.satel.import_names(names)
        _LOGGER.info(
            "Loaded %s cached object names, read from the panel on %s",
            len(names),
            stored.get("scanned_firmware", "an earlier firmware"),
        )

    async def _adopt_legacy_store(self) -> dict | None:
        """Migrate a cache written under the older, entry-scoped key."""
        stored = await self._legacy_store.async_load()
        if not stored:
            return None
        _LOGGER.debug("Adopting name cache from the entry-scoped store")
        await self._store.async_save(stored)
        await self._legacy_store.async_remove()
        return stored

    async def _save_names(self) -> None:
        """Persist the driver's name cache, so restarts cost no round trips."""
        await self._store.async_save(
            {
                "model": self.model,
                "scanned_firmware": self.firmware,
                "names": self.satel.export_names(),
            }
        )
        self._names_dirty = False

    async def _ensure_names(self, kind: int, numbers: set[int]) -> dict[int, str]:
        """Resolve names for the given objects, querying only what is unknown."""
        resolved: dict[int, str] = {}
        for number in sorted(numbers):
            if number > MAX_OBJECT_NUMBER:
                continue
            known = self.satel.has_name(kind, number)
            info = await self.satel.read_name(kind, number)
            if not known:
                self._names_dirty = True
            if info is not None and info[1]:
                resolved[number] = info[1]
        return resolved

    async def async_rescan_names(self) -> None:
        """Forget every cached name so the next setup reads them from the panel."""
        await self._store.async_remove()
        await self._legacy_store.async_remove()

    async def _discover_partitions(self) -> dict[int, ObjectInfo]:
        """Read the partition list.

        Partitions cannot be filtered on the function byte the way zones and
        outputs are: real ones come back with function 0 as well, so carrying a name is the
        only usable evidence that a partition exists.
        """
        found: dict[int, ObjectInfo] = {}
        for number in range(1, MAX_PARTITIONS + 1):
            info = await self.satel.read_name(KIND_PARTITION, number)
            if info is None or not info[1]:
                continue
            found[number] = ObjectInfo(number=number, name=info[1], function=info[0])
        return found

    async def _discover(self, kind: int, count: int) -> dict[int, ObjectInfo]:
        """Read names for objects 1..count, keeping the ones actually in use.

        A function byte of 0 means "not used" in the panel's configuration,
        which is the only reliable way to tell a wired-up zone from one of the
        128 slots the model merely supports.
        """
        if count > MAX_OBJECT_NUMBER:
            # The 0xEE command carries the object number in a single byte, so
            # object 256 is simply not addressable this way. Only the Integra
            # 256 Plus can reach that far, and only for its very last object.
            _LOGGER.warning(
                "Panel reports %s objects of kind %s but only %s can be named "
                "over the integration protocol; ignoring the rest",
                count,
                kind,
                MAX_OBJECT_NUMBER,
            )
            count = MAX_OBJECT_NUMBER

        found: dict[int, ObjectInfo] = {}
        queried = 0
        for number in range(1, count + 1):
            if not self.satel.has_name(kind, number):
                queried += 1
            info = await self.satel.read_name(kind, number)
            if queried and queried % SAVE_EVERY == 0:
                await self._save_names()
                queried = 0
            if info is None:
                continue          # the panel has no such object
            function, name = info
            if function == FUNCTION_NOT_USED or not name:
                continue          # present but configured as unused
            found[number] = ObjectInfo(number=number, name=name, function=function)
        return found

    def async_start_monitor(self, entry: SatelConfigEntry) -> None:
        """Start the polling loop as a background task owned by the entry."""
        self._monitor_task = entry.async_create_background_task(
            self.hass, self.async_monitor(), f"{entry.entry_id}-monitor"
        )

    async def async_shutdown(self) -> None:
        """Stop polling, close the connection and clear the legacy states.

        The monitor task has to die first: HA only cancels entry background
        tasks after async_unload_entry returns, so a loop left running would see
        the closed socket and cheerfully reconnect to a panel we just released.
        """
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._monitor_task
            self._monitor_task = None

        await super().async_shutdown()
        await self.satel.close()
        remove_legacy_states(self.hass, list(PARTITION_STATES))

    # --- reading -----------------------------------------------------------

    async def _read_everything(self) -> SatelData:
        """Read zones, outputs and every partition status in one go."""
        data = SatelData(
            zones=await self.satel.read_violated_zones(),
            outputs=await self.satel.read_outputs(),
        )
        for state, command in PARTITION_COMMANDS.items():
            data.partition_states[state] = await self.satel.read_partitions(command)
        await self._resolve_referenced_names(data)
        return data

    async def _resolve_referenced_names(self, data: SatelData) -> None:
        """Make sure every object mentioned in `data` has a name we can print."""
        self.output_names.update(await self._ensure_names(KIND_OUTPUT, data.outputs))
        mentioned: set[int] = set()
        for partitions in data.partition_states.values():
            mentioned |= partitions
        self.partition_names.update(
            await self._ensure_names(KIND_PARTITION, mentioned)
        )
        if self._names_dirty:
            await self._save_names()

    def _publish_legacy(self, data: SatelData) -> None:
        """Mirror the state into the entity ids the old AppDaemon app used."""
        publish_outputs(self.hass, data.outputs, self.output_names)
        for state, partitions in data.partition_states.items():
            publish_partitions(self.hass, state, partitions, self.partition_names)

    def async_set_updated_data(self, data: SatelData) -> None:
        """Push new data to entities and to the legacy states together."""
        self._publish_legacy(data)
        super().async_set_updated_data(data)

    # --- polling -----------------------------------------------------------

    async def async_monitor(self) -> None:
        """Poll the panel forever, reconnecting as needed.

        Runs as a background task for the lifetime of the config entry, so the
        only way out is cancellation.
        """
        since_resync = 0.0
        while True:
            try:
                if not self.satel.connected:
                    await self.satel.connect()
                    self.async_set_updated_data(await self._read_everything())
                    since_resync = 0.0

                since_resync += POLL_INTERVAL
                if since_resync >= FULL_RESYNC_INTERVAL:
                    since_resync = 0.0
                    everything = await self._read_everything()
                    if everything != self.data:
                        self.async_set_updated_data(everything)
                    await asyncio.sleep(POLL_INTERVAL)
                    continue

                await self._poll_once()
                await asyncio.sleep(POLL_INTERVAL)

            except asyncio.CancelledError:
                raise
            except SatelError as err:
                _LOGGER.warning(
                    "Lost contact with the panel (%s), retrying in %ss",
                    err,
                    RECONNECT_INTERVAL,
                )
                await self.satel.close()
                self.async_set_update_error(err)
                await asyncio.sleep(RECONNECT_INTERVAL)
            except Exception:  # noqa: BLE001 - a crash here would stop all updates silently
                _LOGGER.exception("Unexpected error in the Satel monitor loop")
                await self.satel.close()
                await asyncio.sleep(RECONNECT_INTERVAL)

    async def _poll_once(self) -> None:
        """Ask what changed and re-read only those parts."""
        changes = await self.satel.poll_changes()
        if len(changes) < 4:
            raise SatelError(f"Short 0x7F response: {changes!r}")

        def flagged(flag: tuple[int, int]) -> bool:
            index, mask = flag
            return bool(changes[index] & mask)

        current = self.data or SatelData()
        updated = SatelData(
            zones=set(current.zones),
            outputs=set(current.outputs),
            partition_states={k: set(v) for k, v in current.partition_states.items()},
        )
        dirty = False

        if flagged(FLAG_ZONES):
            updated.zones = await self.satel.read_violated_zones()
            dirty = dirty or updated.zones != current.zones

        if flagged(FLAG_OUTPUTS):
            updated.outputs = await self.satel.read_outputs()
            dirty = dirty or updated.outputs != current.outputs

        for state, flag in FLAG_PARTITIONS.items():
            if not flagged(flag):
                continue
            partitions = await self.satel.read_partitions(PARTITION_COMMANDS[state])
            updated.partition_states[state] = partitions
            dirty = dirty or partitions != current.partition_states.get(state)

        if dirty:
            await self._resolve_referenced_names(updated)
            self.async_set_updated_data(updated)

    # --- commands ----------------------------------------------------------

    def _require_code(self, action: str) -> str:
        """Return the configured user code, or raise if none was entered."""
        if not self.code:
            raise SatelError(
                f"Cannot {action}: no user code configured for this Satel entry"
            )
        return self.code

    async def async_arm(self, partitions: list[int], mode: int = 0) -> None:
        """Arm the given partitions."""
        await self.satel.arm(self._require_code("arm"), partitions, mode)

    async def async_disarm(self, partitions: list[int]) -> None:
        """Disarm the given partitions."""
        await self.satel.disarm(self._require_code("disarm"), partitions)

    async def async_set_output(self, output: int, state: bool) -> None:
        """Switch one output on or off."""
        await self.satel.set_output(self._require_code("switch outputs"), output, state)

    def is_violated(self, zone: int) -> bool:
        """Return True while the given zone is violated."""
        return bool(self.data and zone in self.data.zones)

    def is_output_active(self, output: int) -> bool:
        """Return True while the given output is on."""
        return bool(self.data and output in self.data.outputs)

    def partition_status(self, partition: int) -> str | None:
        """Return one word for what the given partition is currently doing.

        Ordered the way the alarm panel entity orders things: an alarm outranks
        being armed, and a running exit countdown outranks not being armed yet.
        """
        if self.data is None:
            return None
        states = self.data.partition_states
        if partition in states.get("TRIGGERED", ()):
            return PARTITION_TRIGGERED
        if partition in states.get("EXIT_COUNTDOWN_OVER_10", ()) or partition in states.get(
            "EXIT_COUNTDOWN_UNDER_10", ()
        ):
            return PARTITION_ARMING
        if partition in states.get("ARMED_MODE0", ()):
            return PARTITION_ARMED
        return PARTITION_DISARMED
