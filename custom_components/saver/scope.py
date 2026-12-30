"""Automatic names: every automation or script gets its own Saver storage.

When the optional name is left empty, the value belongs to the automation (or
script) that uses it. It is stored under a key derived from the unique id, so
renaming the automation keeps the value and duplicating it does not share it.
"""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall, callback, split_entity_id
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.trace import trace_id_get

from .const import AUTO_PREFIX, DATA_RUNS, DOMAIN, SCOPE_DOMAINS


def clean_name(name: Any) -> str | None:
    """Return the name, or None if it was left empty."""
    if name is None:
        return None
    return str(name).strip() or None


@callback
def scope_for_entity(
    hass: HomeAssistant, entity_id: str | None, unique_id: str | None = None
) -> str | None:
    """Return the stable storage scope of an automation or script entity."""
    if not isinstance(entity_id, str) or "." not in entity_id:
        return None
    domain, _ = split_entity_id(entity_id)
    if domain not in SCOPE_DOMAINS:
        return None
    if unique_id is None:
        entry = er.async_get(hass).async_get(entity_id)
        unique_id = entry.unique_id if entry is not None else None
    # Automations written in YAML without an id only have their entity_id
    return f"{domain}.{unique_id}" if unique_id else entity_id


@callback
def scope_for_variables(hass: HomeAssistant, variables: Any) -> str | None:
    """Return the scope from the variables a condition is checked with."""
    this = variables.get("this") if variables else None
    return scope_for_entity(hass, this.get("entity_id")) if this else None


@callback
def scope_for_call(hass: HomeAssistant, call: ServiceCall) -> str | None:
    """Return the scope of the automation or script that runs this action."""
    if (trace_id := trace_id_get()) is None:
        return None
    domain, _, item_id = trace_id[0].partition(".")
    if domain not in SCOPE_DOMAINS:
        return None
    if item_id and item_id != "None":
        return trace_id[0]
    return hass.data.get(DOMAIN, {}).get(DATA_RUNS, {}).get(call.context.id)


def storage_key(prefix: str, name: Any, scope: str | None) -> str | None:
    """Return the key of a value: the given name, otherwise the automatic one."""
    if (name := clean_name(name)) is not None:
        return f"{prefix}{name}"
    return f"{prefix}{AUTO_PREFIX}{scope}" if scope else None


@callback
def key_for_call(
    hass: HomeAssistant, call: ServiceCall, prefix: str, name: Any, *, automation_only: bool = False
) -> str:
    """Return the key an action works on, or raise a readable error."""
    scope = scope_for_call(hass, call)
    if automation_only and scope is not None and not scope.startswith("automation."):
        scope = None
    if (key := storage_key(prefix, name, scope)) is None:
        raise ServiceValidationError(
            "Saver: please enter a name. It can only be left empty inside an automation",
            translation_domain=DOMAIN,
            translation_key="name_required",
        )
    return key


@callback
def display_name(hass: HomeAssistant, key: str, prefix: str = "") -> str:
    """Return a readable name for a key, e.g. the name of the automation."""
    name = key.removeprefix(prefix)
    if not name.startswith(AUTO_PREFIX):
        return name
    scope = name.removeprefix(AUTO_PREFIX)
    state = hass.states.get(_entity_id_for_scope(hass, scope) or scope)
    return state.name if state is not None else scope


@callback
def is_orphaned(hass: HomeAssistant, key: str, prefixes: tuple[str, ...]) -> bool:
    """Return True if the automation or script an automatic key belongs to is gone."""
    for prefix in prefixes:
        key = key.removeprefix(prefix)
    if not key.startswith(AUTO_PREFIX):
        return False
    scope = key.removeprefix(AUTO_PREFIX)
    return _entity_id_for_scope(hass, scope) is None and hass.states.get(scope) is None


@callback
def _entity_id_for_scope(hass: HomeAssistant, scope: str) -> str | None:
    domain, _, unique_id = scope.partition(".")
    return er.async_get(hass).async_get_entity_id(domain, domain, unique_id)
