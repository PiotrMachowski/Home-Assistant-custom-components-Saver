"""Saver compare_time automation condition."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.const import CONF_OPTIONS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.condition import Condition, ConditionConfig
from homeassistant.helpers.typing import ConfigType

from ..const import (
    CONF_VARIABLE,
    CONF_COMPARISON,
    CONF_COMPARE_TO,
    CMP_TIME_AFTER,
    CMP_TIME_BEFORE,
    CMP_TIME_AFTER_NOW,
    OPTIONAL_NAME,
    SAVER_ENTITY_ID,
)
from ..scope import scope_for_variables, storage_key

_LOGGER = logging.getLogger(__name__)


def _validate_compare_to_options(options: dict) -> dict:
    """Ensure compare_to is present when comparison is not after_now."""
    comparison = options.get(CONF_COMPARISON)
    if comparison != CMP_TIME_AFTER_NOW and CONF_COMPARE_TO not in options:
        raise vol.Invalid(f"'compare_to' is required when comparison is '{comparison}'")
    return options


CONDITION_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_OPTIONS): vol.All(
            vol.Schema(
                {
                    vol.Optional(CONF_VARIABLE): OPTIONAL_NAME,
                    vol.Required(CONF_COMPARISON): vol.In(
                        [CMP_TIME_AFTER, CMP_TIME_BEFORE, CMP_TIME_AFTER_NOW]
                    ),
                    vol.Optional(CONF_COMPARE_TO): cv.string,
                }
            ),
            _validate_compare_to_options,
        ),
    }
)


class CompareTimeCondition(Condition):
    """Compare a stored datetime variable against another time or the current time."""

    def __init__(self, hass: HomeAssistant, config: ConditionConfig) -> None:
        super().__init__(hass, config)
        self._config = config

    @classmethod
    async def async_validate_config(
        cls, hass: HomeAssistant, config: ConfigType
    ) -> ConfigType:
        return CONDITION_SCHEMA(config)

    def _options(self) -> dict[str, Any]:
        if isinstance(self._config, dict):
            return self._config.get(CONF_OPTIONS, {}) or {}
        return getattr(self._config, "options", None) or {}

    def _async_check(self, **kwargs: Any) -> bool | None:
        try:
            from .. import SaverNamespace

            ns = SaverNamespace(self._hass, SAVER_ENTITY_ID)
            options = self._options()
            variable = storage_key(
                "",
                options.get(CONF_VARIABLE),
                scope_for_variables(self._hass, kwargs.get("variables")),
            )
            comparison = options.get(CONF_COMPARISON)
            compare_to = options.get(CONF_COMPARE_TO)

            if comparison == CMP_TIME_AFTER_NOW:
                result = ns.cmp_time_after_now(variable)
            elif comparison == CMP_TIME_AFTER:
                result = ns.cmp_time_after(variable, compare_to)
            elif comparison == CMP_TIME_BEFORE:
                result = ns.cmp_time_before(variable, compare_to)
            else:
                return False
            return bool(result) if result is not None else False
        except Exception as e:
            _LOGGER.error("Error evaluating compare_time: %s", e, exc_info=True)
            return False
