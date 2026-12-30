"""Saver automation trigger platform (new class-based API).

Exposes ``Trigger`` subclasses via ``async_get_triggers``. Home Assistant's
automation engine instantiates the class with a :class:`TriggerConfig` and
invokes :meth:`async_attach_runner`, which schedules a point-in-time callback
based on the datetime stored in a Saver variable.

YAML usage::

    triggers:
      - trigger: saver.compare_time
        options:
          variable: my_var
          offset: 0
      - trigger: saver.timer_finished

Without a variable or name, the triggers use the storage of their automation.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.const import CONF_NAME, CONF_OPTIONS
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_track_point_in_time,
    async_track_state_change_event,
)
from homeassistant.helpers.trigger import Trigger, TriggerActionRunner, TriggerConfig
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_VARIABLES,
    CONF_VARIABLE,
    OPTIONAL_NAME,
    SAVER_ENTITY_ID,
    SIGNAL_TIMER_FINISHED,
    TIMER_PREFIX,
    TRIGGER_NAME_COMPARE_TIME,
    TRIGGER_NAME_TIMER_FINISHED,
)
from .scope import scope_for_entity, storage_key
from .utils import parse_datetime_with_kind

_LOGGER = logging.getLogger(__name__)

CONF_OFFSET = "offset"

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_VARIABLE): OPTIONAL_NAME,
        vol.Optional(CONF_OFFSET, default=0): vol.Coerce(float),
    }
)

TIMER_OPTIONS_SCHEMA = vol.Schema({vol.Optional(CONF_NAME): OPTIONAL_NAME})


class _AutomationAwareTrigger(Trigger):
    """Base for triggers that can use the storage of their automation."""

    _scope: str | None = None

    async def async_attach_action(self, action: Any, *args: Any, **kwargs: Any) -> CALLBACK_TYPE:
        """Find out which automation the trigger belongs to, then attach it.

        Home Assistant does not tell a trigger its automation, but the action to
        run is a method of the automation entity. If that ever changes, only the
        automatic names stop working, and ``_key`` asks for a name instead.
        """
        automation = getattr(action, "__self__", None)
        self._scope = scope_for_entity(
            self._hass,
            getattr(automation, "entity_id", None),
            getattr(automation, "unique_id", None),
        )
        return await super().async_attach_action(action, *args, **kwargs)

    def _key(self, prefix: str, name: Any) -> str:
        if (key := storage_key(prefix, name, self._scope)) is None:
            raise HomeAssistantError(
                "Saver: please enter a name. It can only be left empty inside an automation"
            )
        return key


class CompareTimeTrigger(_AutomationAwareTrigger):
    """Fires when the datetime stored in a Saver variable is reached."""

    def __init__(self, hass: HomeAssistant, config: TriggerConfig) -> None:
        super().__init__(hass, config)
        self._config = config

    @classmethod
    async def async_validate_config(
        cls, hass: HomeAssistant, config: ConfigType
    ) -> ConfigType:
        """Validate the specific (options/target) portion of the config."""
        config = dict(config)
        config[CONF_OPTIONS] = OPTIONS_SCHEMA(config.get(CONF_OPTIONS) or {})
        return config

    async def async_attach_runner(
        self,
        run_action: TriggerActionRunner,
        did_not_trigger: Any = None,
    ) -> CALLBACK_TYPE:
        """Schedule a point-in-time callback and re-arm on variable changes.

        Since HA 2026.7 Core passes ``did_not_trigger`` as second positional
        argument. It is optional here so older HA versions keep working.
        """
        hass = self._hass
        options: dict[str, Any] = dict(self._config.options or {})
        variable: str = self._key("", options.get(CONF_VARIABLE))
        offset: float = float(options.get(CONF_OFFSET, 0) or 0)
        saver_entity_id = SAVER_ENTITY_ID

        unsub_point: list[CALLBACK_TYPE | None] = [None]
        last_target: list[datetime | None] = [None]

        def _variable_value() -> Any:
            state = hass.states.get(saver_entity_id)
            if state is None:
                return None
            variables = state.attributes.get(ATTR_VARIABLES) or {}
            return variables.get(variable)

        def _next_target() -> tuple[datetime | None, str | None]:
            val = _variable_value()
            if val is None:
                return None, None
            dt, kind = parse_datetime_with_kind(str(val))
            if dt is None:
                return None, None
            target = dt + timedelta(seconds=offset)
            now = dt_util.now()
            if target > now:
                return target, kind
            # Only a bare time of day repeats daily. A date (YYYY-MM-DD) or a
            # full datetime is a single point in time and fires once.
            if kind == "time":
                while target <= now:
                    target += timedelta(days=1)
                return target, kind
            return None, kind

        @callback
        def _schedule(*_: Any) -> None:
            target, _kind = _next_target()
            if target is None:
                if unsub_point[0]:
                    unsub_point[0]()
                    unsub_point[0] = None
                last_target[0] = None
                _LOGGER.debug(
                    "saver.compare_time: no future target for variable %r", variable
                )
                return
            if last_target[0] == target and unsub_point[0] is not None:
                return
            if unsub_point[0]:
                unsub_point[0]()
                unsub_point[0] = None
            last_target[0] = target
            _LOGGER.debug(
                "saver.compare_time: scheduling variable %r at %s (offset=%s)",
                variable,
                target,
                offset,
            )
            unsub_point[0] = async_track_point_in_time(hass, _fire, target)

        @callback
        def _fire(now: datetime) -> None:
            unsub_point[0] = None
            _LOGGER.debug(
                "saver.compare_time: firing for variable %r at %s", variable, now
            )
            run_action(
                {
                    "variable": variable,
                    "offset": offset,
                    "fired_at": now,
                },
                f"Saver variable '{variable}' time reached",
            )
            _schedule()

        @callback
        def _state_listener(event: Any) -> None:
            _schedule()

        unsub_state = async_track_state_change_event(
            hass, [saver_entity_id], _state_listener
        )
        _schedule()

        @callback
        def _remove() -> None:
            unsub_state()
            if unsub_point[0]:
                unsub_point[0]()
                unsub_point[0] = None

        return _remove


class TimerFinishedTrigger(_AutomationAwareTrigger):
    """Fires when a timer started with ``saver.start_timer`` has run out."""

    def __init__(self, hass: HomeAssistant, config: TriggerConfig) -> None:
        super().__init__(hass, config)
        self._name = (config.options or {}).get(CONF_NAME)

    @classmethod
    async def async_validate_config(
        cls, hass: HomeAssistant, config: ConfigType
    ) -> ConfigType:
        """Validate the options, all of them are optional."""
        config = dict(config)
        config[CONF_OPTIONS] = TIMER_OPTIONS_SCHEMA(config.get(CONF_OPTIONS) or {})
        return config

    async def async_attach_runner(
        self,
        run_action: TriggerActionRunner,
        did_not_trigger: Any = None,
    ) -> CALLBACK_TYPE:
        """Run the automation when the Saver entity reports the end of the timer."""
        key = self._key(TIMER_PREFIX, self._name)

        @callback
        def _finished(name: str, now: datetime) -> None:
            run_action(
                {"timer": key, "name": name, "fired_at": now},
                f"Saver timer '{name}' finished",
            )

        return async_dispatcher_connect(
            self._hass, SIGNAL_TIMER_FINISHED.format(key), _finished
        )


async def async_get_triggers(hass: HomeAssistant) -> dict[str, type[Trigger]]:
    """Return the Saver trigger registry."""
    return {
        TRIGGER_NAME_COMPARE_TIME: CompareTimeTrigger,
        TRIGGER_NAME_TIMER_FINISHED: TimerFinishedTrigger,
    }
