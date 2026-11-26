"""Domain-cartridge protocol shared by the runtime and optional cartridges.

The runtime depends on these small data objects, never on a concrete domain.
Cartridges are loaded lazily and may contribute tools, views, commands and
lifecycle hooks without adding conditionals to the general harness.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


ToolHandler = Callable[[Any, dict], Awaitable[dict]]
ActivationHook = Callable[[Any, str], Any]
InitializeHook = Callable[..., None]
InspectorHook = Callable[[Any, str, str | None], Any]


@dataclass(frozen=True)
class DomainTool:
    name: str
    description: str
    handler: ToolHandler
    read_only: bool = True
    # Native function-call schema. Keeping schemas beside their handlers avoids
    # generic mega-tool objects and gives every provider the same strict shape.
    parameters_schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class CommandSpec:
    name: str
    summary: str
    view: str | None = None


@dataclass(frozen=True)
class Cartridge:
    name: str
    guidance: str
    verification: str
    tools: tuple[DomainTool, ...] = ()
    aliases: tuple[str, ...] = ()
    capabilities: frozenset[str] = field(default_factory=frozenset)
    commands: tuple[CommandSpec, ...] = ()
    views: tuple[str, ...] = ()
    activate_hook: ActivationHook | None = None
    initialize_hook: InitializeHook | None = None
    inspector_hook: InspectorHook | None = None

    def has(self, capability: str) -> bool:
        return capability in self.capabilities

    def activate(self, config: Any, purpose: str = "selected") -> Any:
        return self.activate_hook(config, purpose) if self.activate_hook else config

    def initialize(self, *args: Any, **kwargs: Any) -> None:
        if self.initialize_hook:
            self.initialize_hook(*args, **kwargs)

    def inspect(self, store: Any, kind: str, identifier: str | None = None) -> Any:
        if not self.inspector_hook or kind not in self.views:
            raise ValueError(f"unknown {self.name} cartridge view {kind}")
        return self.inspector_hook(store, kind, identifier)


def validate_cartridge(value: Cartridge) -> Cartridge:
    if not isinstance(value, Cartridge):
        raise TypeError("cartridge must return Cartridge")
    reserved = {"list", "read", "search", "artifact", "write", "delete", "run",
                "scout", "import_changes", "skill_list", "skill_read"}
    names = [tool.name for tool in value.tools]
    if len(names) != len(set(names)) or reserved.intersection(names):
        raise ValueError("duplicate or reserved domain tool name")
    command_names = [command.name for command in value.commands]
    if len(command_names) != len(set(command_names)):
        raise ValueError("duplicate cartridge command")
    def strict(schema,path):
        if "anyOf" in schema:
            if not isinstance(schema["anyOf"],list) or not schema["anyOf"]:raise ValueError(f"invalid anyOf at {path}")
            for i,item in enumerate(schema["anyOf"]):strict(item,f"{path}.anyOf[{i}]")
            return
        kind=schema.get("type")
        if kind=="object":
            props=schema.get("properties")
            if not isinstance(props,dict) or schema.get("additionalProperties") is not False or set(schema.get("required",[]))!=set(props):
                raise ValueError(f"strict object schema must require every property at {path}")
            for name,item in props.items():strict(item,f"{path}.{name}")
        elif kind=="array":strict(schema.get("items",{}),path+"[]")
        elif kind not in {"string","integer","number","boolean","null"}:raise ValueError(f"unsupported schema type at {path}")
    for tool in value.tools:
        schema=tool.parameters_schema
        if schema is not None and (not isinstance(schema,dict) or schema.get("type")!="object" or schema.get("additionalProperties") is not False or not isinstance(schema.get("properties"),dict)):
            raise ValueError(f"invalid strict parameter schema for {tool.name}")
        if schema is not None:strict(schema,tool.name)
    return value


def command_map(cartridge: Cartridge) -> dict[str, str]:
    return {command.name: command.summary for command in cartridge.commands}

