"""Settings that describe one particular installation, kept out of the code.

What the panel cannot tell us - which partitions "arm away" means, which
outputs drive a shutter or a gate remote - lives in a YAML file in the Home
Assistant config directory, `satel_integra_wrl.yaml`, so none of it needs to be
in the repository. A missing file is fine: the integration then offers the
alarm panel, zones and outputs, and just no shutters or buttons.

See `satel_integra_wrl.yaml.example` in the repository for the format.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util.yaml import load_yaml_dict
import voluptuous as vol

_LOGGER = logging.getLogger(__name__)

FILENAME = "satel_integra_wrl.yaml"


@dataclass(frozen=True, slots=True)
class CoverConfig:
    """A roller shutter driven by two momentary outputs."""

    key: str
    name: str
    open_output: int
    close_output: int


@dataclass(frozen=True, slots=True)
class ButtonConfig:
    """A momentary output pressed like a remote-control button."""

    key: str
    name: str
    output: int


@dataclass(frozen=True, slots=True)
class Installation:
    """Everything the panel itself does not know about this installation."""

    arm: tuple[int, ...] = ()
    arm_home: tuple[int, ...] = ()
    arm_night: tuple[int, ...] = ()
    disarm: tuple[int, ...] = ()
    covers: tuple[CoverConfig, ...] = ()
    buttons: tuple[ButtonConfig, ...] = ()


class InstallationError(HomeAssistantError):
    """The settings file exists but cannot be used."""


_PARTITIONS = vol.All(cv.ensure_list, [vol.All(vol.Coerce(int), vol.Range(min=1, max=32))])
_OUTPUT = vol.All(vol.Coerce(int), vol.Range(min=1, max=256))

_SCHEMA = vol.Schema(
    {
        vol.Optional("partitions", default=dict): vol.Schema(
            {
                vol.Optional("arm", default=list): _PARTITIONS,
                vol.Optional("arm_home", default=list): _PARTITIONS,
                vol.Optional("arm_night", default=list): _PARTITIONS,
                vol.Optional("disarm", default=list): _PARTITIONS,
            }
        ),
        vol.Optional("covers", default=list): [
            vol.Schema(
                {
                    vol.Required("key"): cv.slug,
                    vol.Required("name"): cv.string,
                    vol.Required("open_output"): _OUTPUT,
                    vol.Required("close_output"): _OUTPUT,
                }
            )
        ],
        vol.Optional("buttons", default=list): [
            vol.Schema(
                {
                    vol.Required("key"): cv.slug,
                    vol.Required("name"): cv.string,
                    vol.Required("output"): _OUTPUT,
                }
            )
        ],
    }
)


def load_installation(config_dir: str) -> Installation:
    """Read the settings file. Blocking: run it in the executor.

    Returns an empty Installation if the file does not exist and raises
    InstallationError if it does but is not valid.
    """
    path = Path(config_dir) / FILENAME
    if not path.is_file():
        _LOGGER.info("No %s found, shutters, buttons and arm modes are off", FILENAME)
        return Installation()
    try:
        data = _SCHEMA(load_yaml_dict(str(path)))
    except (HomeAssistantError, vol.Invalid) as err:
        raise InstallationError(f"{FILENAME}: {err}") from err

    partitions = data["partitions"]
    return Installation(
        arm=tuple(partitions["arm"]),
        arm_home=tuple(partitions["arm_home"]),
        arm_night=tuple(partitions["arm_night"]),
        disarm=tuple(partitions["disarm"]),
        covers=tuple(CoverConfig(**item) for item in data["covers"]),
        buttons=tuple(ButtonConfig(**item) for item in data["buttons"]),
    )
