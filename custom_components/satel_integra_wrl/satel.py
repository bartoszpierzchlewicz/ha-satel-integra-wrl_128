"""Asynchronous client for the Satel Integra integration protocol (ETHM-1).

Derived from the AppDaemon `satelIntegra.py` app that previously served this
installation, with the frame byte-stuffing bug fixed and object-name / version
queries added so the integration can discover zones by itself.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from enum import Enum, unique

_LOGGER = logging.getLogger(__name__)

# Object kinds accepted by the 0xEE "read name" command.
KIND_PARTITION = 0
KIND_OUTPUT = 4
KIND_ZONE = 5

# Zone/output function 0 means "not used". Note this holds for zones and
# outputs only: real partitions come back with function 0 too.
FUNCTION_NOT_USED = 0

# Panel names are Windows-1250, not ISO-8859-2. Proof from the real panel: a
# zone named "Wejscie 23" comes back with 0x9C where the s-acute belongs, and
# 0x9C is s-acute in CP1250 while ISO-8859-2 puts it at 0xB6. The two agree on
# most Polish letters, which is why the old AppDaemon app appeared to work.
NAME_ENCODING = "cp1250"

# The panel answers 0xEF + code instead of the expected frame when it cannot
# satisfy a request. For a name query that means the object simply does not
# exist on this model - an Integra 128-WRL has onboard zones 1-2 and nothing
# again until the expanders start at 9.
RESPONSE_ERROR = 0xEF

# Panel type byte from the 0x7E command -> (model name, zone count).
PANEL_MODELS: dict[int, tuple[str, int]] = {
    0: ("Integra 24", 24),
    1: ("Integra 32", 32),
    2: ("Integra 64", 64),
    3: ("Integra 128", 128),
    4: ("Integra 128-WRL SIM300", 128),
    66: ("Integra 64 Plus", 64),
    67: ("Integra 128 Plus", 128),
    72: ("Integra 256 Plus", 256),
    132: ("Integra 128-WRL LEON", 128),
}
DEFAULT_MODEL = ("Integra", 128)


# Partition-status commands. Deliberately limited to the four that the previous
# AppDaemon app used, because those are the ones proven to work against this
# particular panel; the protocol defines more (entry time, mode 2/3, ...).
PARTITION_COMMANDS: dict[str, bytes] = {
    "ARMED_MODE0": b"\x0A",
    "EXIT_COUNTDOWN_OVER_10": b"\x0F",
    "EXIT_COUNTDOWN_UNDER_10": b"\x10",
    "TRIGGERED": b"\x13",
}


class SatelError(Exception):
    """Raised when the panel cannot be reached or answers nonsense."""


@unique
class AlarmState(Enum):
    """Partition status groups reported by the panel."""

    ARMED_MODE0 = 0
    ARMED_MODE1 = 1
    ARMED_MODE2 = 2
    ARMED_MODE3 = 3
    ARMED_SUPPRESSED = 4
    ENTRY_TIME = 5
    EXIT_COUNTDOWN_OVER_10 = 6
    EXIT_COUNTDOWN_UNDER_10 = 7
    TRIGGERED = 8
    DISARMED = 10


def checksum(command: bytes | bytearray) -> int:
    """Calculate the frame checksum as per the Satel manual."""
    crc = 0x147A
    for b in command:
        # rotate crc 1 bit left
        crc = ((crc << 1) & 0xFFFF) | (crc & 0x8000) >> 15
        crc = crc ^ 0xFFFF
        crc = (crc + (crc >> 8) + b) & 0xFFFF
    return crc


def generate_query(command: bytes) -> bytes:
    """Wrap command data in header, checksum and footer.

    0xFE inside the payload has to be escaped as 0xFE 0xF0 so it is not mistaken
    for a frame delimiter. The original AppDaemon code called bytearray.replace()
    without assigning the result, so the escaping silently never happened.
    """
    data = bytearray(command)
    c = checksum(data)
    data.append(c >> 8)
    data.append(c & 0xFF)
    data = bytearray(data.replace(b"\xFE", b"\xFE\xF0"))
    return bytes(b"\xFE\xFE" + data + b"\xFE\x0D")


def verify_and_strip(resp: bytes) -> bytes:
    """Verify the checksum of a received frame and strip header/footer."""
    if resp[0:2] != b"\xFE\xFE":
        raise SatelError(f"Wrong header - got {resp[0]:02X}{resp[1]:02X}")
    if resp[-2:] != b"\xFE\x0D":
        raise SatelError(f"Wrong footer - got {resp[-2]:02X}{resp[-1]:02X}")

    output = resp[2:-2].replace(b"\xFE\xF0", b"\xFE")
    expected = checksum(bytearray(output[0:-2]))
    received = 256 * output[-2] + output[-1]
    if received != expected:
        raise SatelError(f"Wrong checksum - got {received} expected {expected}")

    return output[0:-2]


def list_set_bits(response: bytes) -> set[int]:
    """Return the 1-based positions of bits set in a bitmap response.

    The first byte of the response is the echoed command, the rest is the
    bitmap. Unlike the original helper this does not assert a fixed length, so
    it copes with both the 16-byte (128 zone) and 32-byte (256 zone) variants.
    """
    result: set[int] = set()
    position = 1
    for b in response[1:]:
        for i in range(8):
            if (b >> i) & 1:
                result.add(position)
            position += 1
    return result


def partition_bytes(partitions: list[int]) -> bytes:
    """Encode a list of partition numbers as the panel's 4-byte bitmap."""
    value = 0
    for position in partitions:
        if not 1 <= position <= 32:
            raise ValueError(f"Partition out of range: {position}")
        value |= 1 << (position - 1)
    return value.to_bytes(4, "little")


def _format_firmware(raw: bytes) -> str:
    """Turn the panel's 11 version digits into something readable.

    The 0x7E response carries e.g. b"12020210901", meaning version 1.20 built
    on 2021-09-01. Anything unexpected is passed through untouched.
    """
    text = raw.decode("ascii", errors="replace").strip()
    if len(text) == 11 and text.isdigit():
        return f"{text[0]}.{text[1:3]} {text[3:7]}-{text[7:9]}-{text[9:11]}"
    return text


def output_bytes(output: int) -> bytes:
    """Encode a single output number as the panel's 32-byte bitmap."""
    if not 1 <= output <= 256:
        raise ValueError(f"Output out of range: {output}")
    return (1 << (output - 1)).to_bytes(32, "little")


def code_bytes(code: str) -> bytes:
    """Encode a user code as 8 BCD bytes padded with F."""
    return bytes.fromhex(code.ljust(16, "F"))


class AsyncSatel:
    """Talks the Satel Integra protocol over TCP."""

    def __init__(self, host: str, port: int) -> None:
        """Store connection details; nothing is opened until connect()."""
        self._host = host
        self._port = port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._name_cache: dict[tuple[int, int], tuple[int, str] | None] = {}

    @property
    def connected(self) -> bool:
        """Return True while both stream halves are usable."""
        return self._reader is not None and self._writer is not None

    async def connect(self) -> None:
        """Open the TCP connection, raising SatelError on failure."""
        _LOGGER.debug("Connecting to %s:%s", self._host, self._port)
        try:
            self._reader, self._writer = await asyncio.open_connection(
                self._host, self._port
            )
        except OSError as err:
            self._reader = self._writer = None
            raise SatelError(f"Cannot connect to {self._host}:{self._port}: {err}") from err

    async def close(self) -> None:
        """Close the connection, ignoring errors from an already dead socket."""
        writer, self._writer, self._reader = self._writer, None, None
        if writer is None:
            return
        writer.close()
        try:
            await writer.wait_closed()
        except OSError as err:
            _LOGGER.debug("Error while closing connection: %s", err)

    def _drop(self) -> None:
        """Mark the connection dead so the monitor loop reconnects."""
        self._reader = self._writer = None

    async def send_and_receive(self, command: bytes) -> bytes:
        """Send one command and return the verified, stripped response."""
        async with self._lock:
            if not self.connected:
                raise SatelError("Not connected")
            assert self._reader is not None and self._writer is not None
            try:
                self._writer.write(generate_query(command))
                await self._writer.drain()
                raw = await self._reader.readuntil(b"\xFE\x0D")
            except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as err:
                self._drop()
                raise SatelError(f"Connection lost: {err}") from err

            if not raw:
                self._drop()
                raise SatelError("Empty response - panel closed the connection")

            return verify_and_strip(raw)

    async def read_version(self) -> tuple[str, str]:
        """Return (model name, firmware version) reported by the panel."""
        resp = await self.send_and_receive(b"\x7E")
        if len(resp) < 13:
            raise SatelError(f"Short version response: {resp!r}")
        model, _zones = PANEL_MODELS.get(resp[1], DEFAULT_MODEL)
        return model, _format_firmware(resp[2:13])

    async def read_zone_count(self) -> int:
        """Return how many zones this panel model can have."""
        resp = await self.send_and_receive(b"\x7E")
        _model, zones = PANEL_MODELS.get(resp[1], DEFAULT_MODEL)
        return zones

    async def read_name(self, kind: int, number: int) -> tuple[int, str] | None:
        """Return (function byte, name) for one panel object, or None. Cached.

        None means the panel has no such object - it answers 0xEF for those
        rather than reporting an unused one, so gaps in the numbering are
        normal and not an error.
        """
        key = (kind, number)
        if key not in self._name_cache:
            resp = await self.send_and_receive(
                b"\xEE" + bytes([kind]) + bytes([number])
            )
            if resp[0] == RESPONSE_ERROR:
                _LOGGER.debug(
                    "Panel has no object %s/%s (answered %s)", kind, number, resp.hex()
                )
                self._name_cache[key] = None
            elif len(resp) < 20:
                raise SatelError(f"Short name response for {kind}/{number}: {resp!r}")
            else:
                self._name_cache[key] = (
                    resp[3],
                    resp[4:20].decode(NAME_ENCODING, errors="replace").strip(),
                )
        return self._name_cache[key]

    async def read_violated_zones(self) -> set[int]:
        """Return the set of currently violated zone numbers."""
        return list_set_bits(await self.send_and_receive(b"\x00"))

    async def read_outputs(self) -> set[int]:
        """Return the set of currently active output numbers."""
        return list_set_bits(await self.send_and_receive(b"\x17"))

    async def read_partitions(self, command: bytes) -> set[int]:
        """Return the set of partitions matching one of the status commands."""
        return list_set_bits(await self.send_and_receive(command))

    async def arm(self, code: str, partitions: list[int], mode: int = 0) -> None:
        """Arm the given partitions in mode 0-3."""
        if not 0 <= mode <= 3:
            raise ValueError(f"Invalid arm mode: {mode}")
        await self.send_and_receive(
            bytes([0x80 + mode]) + code_bytes(code) + partition_bytes(partitions)
        )

    async def disarm(self, code: str, partitions: list[int]) -> None:
        """Disarm the given partitions."""
        await self.send_and_receive(
            b"\x84" + code_bytes(code) + partition_bytes(partitions)
        )

    async def clear_alarm(self, code: str, partitions: list[int]) -> None:
        """Clear the alarm memory on the given partitions."""
        await self.send_and_receive(
            b"\x85" + code_bytes(code) + partition_bytes(partitions)
        )

    async def set_output(self, code: str, output: int, state: bool) -> None:
        """Turn one output on or off."""
        await self.send_and_receive(
            bytes([0x88 if state else 0x89]) + code_bytes(code) + output_bytes(output)
        )

    def has_name(self, kind: int, number: int) -> bool:
        """Return True if this object's name is already cached."""
        return (kind, number) in self._name_cache

    def export_names(self) -> dict[str, list | None]:
        """Serialise the name cache so it can outlive the process.

        Each name query costs a round trip and the ETHM takes roughly 300ms per
        one, so scanning 128 zones is a 40-second affair. Persisting the answers
        - including the "no such object" ones - turns every restart after the
        first into no queries at all.
        """
        return {
            f"{kind}:{number}": (list(value) if value is not None else None)
            for (kind, number), value in self._name_cache.items()
        }

    def import_names(self, data: dict[str, list | None]) -> None:
        """Reload a previously exported name cache."""
        for key, value in data.items():
            kind, _, number = key.partition(":")
            try:
                entry = (int(kind), int(number))
            except ValueError:
                _LOGGER.debug("Ignoring malformed name-cache key %r", key)
                continue
            self._name_cache[entry] = (
                (int(value[0]), str(value[1])) if value else None
            )

    async def poll_changes(self) -> bytes:
        """Ask the panel what changed since the last poll (0x7F)."""
        return await self.send_and_receive(b"\x7F\x00")
