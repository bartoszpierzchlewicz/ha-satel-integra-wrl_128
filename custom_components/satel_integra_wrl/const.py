"""Constants for the Satel Integra integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass

DOMAIN = "satel_integra_wrl"

# Storage keys of the pre-rename install ("satel_integra"). Kept as is so the
# stored panel names survive the domain change without moving files.
LEGACY_STORAGE_PREFIX = "satel_integra"

CONF_CODE = "code"

SERVICE_RESCAN_NAMES = "rescan_names"

# The four words a partition sensor reports. Plain lowercase, the way Home
# Assistant expects enum sensor options to look.
PARTITION_DISARMED = "disarmed"
PARTITION_ARMING = "arming"
PARTITION_ARMED = "armed"
PARTITION_TRIGGERED = "triggered"
PARTITION_STATES = (
    PARTITION_DISARMED,
    PARTITION_ARMING,
    PARTITION_ARMED,
    PARTITION_TRIGGERED,
)

DEFAULT_PORT = 7094
DEFAULT_NAME = "Alarm Satel"

# How often to ask the panel whether anything changed. The panel answers a
# single-byte-ish frame, so this is cheap; 0.2 s is what the previous AppDaemon
# app used and it kept up with PIR triggers fine.
POLL_INTERVAL = 0.2

# How long to wait before retrying a dropped connection.
RECONNECT_INTERVAL = 10.0

# Zone names are the only clue the panel gives us about what a zone physically
# is - the zone "function" byte only says how the alarm reacts to it, not
# whether it is a PIR or a reed switch. These keywords are matched against the
# name with diacritics stripped and lowercased; first match wins, in order.
# Edit freely: a wrong guess only affects the icon and the on/off wording.
DEVICE_CLASS_KEYWORDS: tuple[tuple[tuple[str, ...], BinarySensorDeviceClass], ...] = (
    (("sabotaz", "tamper"), BinarySensorDeviceClass.TAMPER),
    (("dym", "pozar", "smoke"), BinarySensorDeviceClass.SMOKE),
    (("czad", "gaz", "gas"), BinarySensorDeviceClass.GAS),
    (("zalanie", "wyciek", "woda", "wilgot"), BinarySensorDeviceClass.MOISTURE),
    (("tluczenie", "stlucz", "wibr", "szyba"), BinarySensorDeviceClass.VIBRATION),
    (("garaz",), BinarySensorDeviceClass.GARAGE_DOOR),
    (("brama", "furtka"), BinarySensorDeviceClass.OPENING),
    (("drzwi", "kontaktron"), BinarySensorDeviceClass.DOOR),
    (("okno", "okna", "balkon", "taras"), BinarySensorDeviceClass.WINDOW),
    (("roleta", "rol.", "shutter"), BinarySensorDeviceClass.OPENING),
    (("pir", "ruch", "dual"), BinarySensorDeviceClass.MOTION),
)

# Polish diacritics -> ASCII, so "Wejście" matches the "wejscie" keyword.
DIACRITICS = str.maketrans(
    "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ",
    "acelnoszzACELNOSZZ",
)


def guess_device_class(name: str) -> BinarySensorDeviceClass | None:
    """Guess a binary sensor device class from a Satel zone name."""
    haystack = name.translate(DIACRITICS).lower()
    for keywords, device_class in DEVICE_CLASS_KEYWORDS:
        if any(keyword in haystack for keyword in keywords):
            return device_class
    return None


# --- Compatibility with the AppDaemon app this integration replaces ---------
# The old AppDaemon app listened for these events, fired from scripts and
# template entities in configuration.yaml. Keeping them means none of that has
# to change on the day you switch over. Remove once those are gone.
EVENT_TOGGLE_OUTPUT = "toggle_Satel_output"
EVENT_ARM = "satel_arm"
EVENT_ARM_HOME = "satel_arm_home"
EVENT_DISARM = "satel_disarm"

ATTR_SATEL_OUTPUT = "satel_output"

# Outputs are the panel talking about itself - power supplies, battery warnings,
# trouble flags, siren drivers. Same idea as the zone table: matched against the
# name with diacritics stripped, first hit wins, order matters.
#
# "Awaria" (fault) is checked before the battery and power keywords on purpose,
# so "Awaria AKU" and "Awaria zasilania" read as problems rather than as a
# battery level or a power feed.
OUTPUT_DEVICE_CLASS_KEYWORDS: tuple[tuple[tuple[str, ...], BinarySensorDeviceClass], ...] = (
    (("sabotaz",), BinarySensorDeviceClass.TAMPER),
    (("awari", "blad", "usterka", "brak", "zaglusz"), BinarySensorDeviceClass.PROBLEM),
    (("bateri", "aku"), BinarySensorDeviceClass.BATTERY),
    (("zasilanie", "zasilaj"), BinarySensorDeviceClass.POWER),
    (("sygn", "syg."), BinarySensorDeviceClass.SOUND),
)


def guess_output_device_class(name: str) -> BinarySensorDeviceClass | None:
    """Guess a device class from a Satel output name."""
    haystack = name.translate(DIACRITICS).lower()
    for keywords, device_class in OUTPUT_DEVICE_CLASS_KEYWORDS:
        if any(keyword in haystack for keyword in keywords):
            return device_class
    return None


# --- Zones that are controls, not detectors ------------------------------------
# Satel numbers zone functions from 80 up for control inputs (arm, disarm, clear
# alarm and friends). Those, plus tamper loops, belong in the device page's
# Diagnostic section rather than mixed in with the actual detectors. A few
# installations name control zones without giving them a control function, so
# names are checked too.
CONTROL_ZONE_MIN_FUNCTION = 80
CONTROL_ZONE_KEYWORDS = ("czuwanie", "kasuj", "pilot", "diody")


def is_control_zone(function: int, name: str) -> bool:
    """Return True for zones that control the alarm rather than sense anything."""
    if function >= CONTROL_ZONE_MIN_FUNCTION:
        return True
    haystack = name.translate(DIACRITICS).lower()
    return any(keyword in haystack for keyword in CONTROL_ZONE_KEYWORDS)


def is_diagnostic_zone(function: int, name: str) -> bool:
    """Return True for zones that belong in the device page's Diagnostic list.

    Control inputs plus tamper loops: neither tells you anything about the house,
    only about the alarm system itself.
    """
    return is_control_zone(function, name) or (
        guess_device_class(name) is BinarySensorDeviceClass.TAMPER
    )
