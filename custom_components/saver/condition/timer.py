"""Saver conditions that work without variables: timers and "done today"."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.const import CONF_NAME, CONF_OPTIONS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.condition import Condition, ConditionConfig
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from ..const import (
    ATTR_VARIABLES,
    DOMAIN,
    DONE_PREFIX,
    OPTIONAL_NAME,
    SAVER_ENTITY_ID,
    TIMER_PREFIX,
    TRIGGER_NAME_TIMER_FINISHED,
)
from ..scope import clean_name, scope_for_variables, storage_key
from ..utils import parse_datetime

_LOGGER = logging.getLogger(__name__)

CONDITION_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_OPTIONS, default=dict): vol.Any(
            vol.Schema({vol.Optional(CONF_NAME): OPTIONAL_NAME}),
            vol.All(None, lambda _: {}),
        )
    }
)


class _NamedCondition(Condition):
    """Base for conditions whose only option is the optional name."""

    _prefix: str

    def __init__(self, hass: HomeAssistant, config: ConditionConfig) -> None:
        super().__init__(hass, config)
        self._name = clean_name((config.options or {}).get(CONF_NAME))

    @classmethod
    async def async_validate_config(
        cls, hass: HomeAssistant, config: ConfigType
    ) -> ConfigType:
        return CONDITION_SCHEMA(config)

    def _stored_value(self, variables: Any) -> Any:
        key = storage_key(
            self._prefix, self._name, scope_for_variables(self._hass, variables)
        )
        if key is None:
            _LOGGER.warning(
                "Please enter a name: it can only be left empty inside an automation"
            )
            return None
        state = self._hass.states.get(SAVER_ENTITY_ID)
        if state is None:
            return None
        return (state.attributes.get(ATTR_VARIABLES) or {}).get(key)


class TimerFinishedCondition(_NamedCondition):
    """True if this run was started by the trigger "timer finished"."""

    _prefix = TIMER_PREFIX

    def _async_check(self, **kwargs: Any) -> bool:
        trigger = (kwargs.get("variables") or {}).get("trigger") or {}
        if trigger.get("platform") != f"{DOMAIN}.{TRIGGER_NAME_TIMER_FINISHED}":
            return False
        # Without a name, any finished Saver timer of this automation matches
        return self._name is None or trigger.get("timer") == f"{TIMER_PREFIX}{self._name}"


class TimerRunningCondition(_NamedCondition):
    """True while the timer is running."""

    _prefix = TIMER_PREFIX

    def _async_check(self, **kwargs: Any) -> bool:
        return self._stored_value(kwargs.get("variables")) is not None


class DoneTodayCondition(_NamedCondition):
    """True if "mark as done" already ran today."""

    _prefix = DONE_PREFIX

    def _async_check(self, **kwargs: Any) -> bool:
        value = self._stored_value(kwargs.get("variables"))
        done_at = parse_datetime(str(value)) if value is not None else None
        return done_at is not None and dt_util.as_local(done_at).date() == dt_util.now().date()
