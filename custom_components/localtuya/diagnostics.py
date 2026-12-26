"""Read-only, secret-redacted diagnostics support for LocalTuya."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_DEVICES
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import DATA_CLOUD, DOMAIN

CLOUD_DEVICES = "cloud_devices"
DEVICE_CONFIG = "device_config"
DEVICE_CLOUD_INFO = "device_cloud_info"

SENSITIVE_KEYS = {
    "local_key", "localkey", "client_id", "client_secret", "user_id",
    "access_token", "refresh_token", "accesskey", "secret", "password",
    "token", "uid", "clientid", "clientsecret", "userid", "accesstoken", "refreshtoken",
}


def _redacted_copy(data):
    """Recursively construct an independent copy without disclosing credentials."""
    if isinstance(data, Mapping):
        return {
            k: "**REDACTED**" if str(k).lower() in SENSITIVE_KEYS
            else _redacted_copy(v)
            for k, v in data.items()
        }
    if isinstance(data, (list, tuple)):
        return [_redacted_copy(v) for v in data]
    return deepcopy(data)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics without mutating config or live cloud cache."""
    data = _redacted_copy(entry.data)
    tuya_api = hass.data[DOMAIN][DATA_CLOUD]
    data[CLOUD_DEVICES] = _redacted_copy(tuya_api.device_list)
    return data


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for an integration-owned device."""
    dev_id = next(
        (identifier.removeprefix("local_") for domain, identifier in device.identifiers
         if domain == DOMAIN and identifier.startswith("local_")),
        None,
    )
    if dev_id is None or dev_id not in entry.data[CONF_DEVICES]:
        return {}
    data = {DEVICE_CONFIG: _redacted_copy(entry.data[CONF_DEVICES][dev_id])}
    tuya_api = hass.data[DOMAIN][DATA_CLOUD]
    if dev_id in tuya_api.device_list:
        data[DEVICE_CLOUD_INFO] = _redacted_copy(tuya_api.device_list[dev_id])
    return data
