"""Minimal contracts for first-party tool bundles.

The runtime owns Agent construction. This module only describes a per-Run
collection of tools and a small static catalog for first-party capabilities.
It deliberately does not load plugins or configuration from user directories.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from threading import Lock
from typing import Any


BUILTIN_TOOL_SOURCE = "builtin"
BuiltinToolFactory = Callable[..., "ToolBundle"]


@dataclass(frozen=True)
class ToolBinding:
    """A tool together with the information HyperAgent needs around it."""

    tool: Any
    source: str = BUILTIN_TOOL_SOURCE
    requires_approval: bool = True
    capability_ref: str | None = None

    def __post_init__(self) -> None:
        name = getattr(self.tool, "name", None)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("A bound tool must have a non-empty name")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("A tool source must be non-empty")

    @property
    def name(self) -> str:
        return self.tool.name


@dataclass
class ToolBundle:
    """Per-Run tools plus their source, approval, base-chat, and cleanup metadata."""

    bindings: tuple[ToolBinding, ...] = ()
    base_chat_tool_names: frozenset[str] = field(default_factory=frozenset)
    system_prompt_instructions: tuple[str, ...] = ()
    close_callback: Callable[[], None] | None = field(default=None, repr=False, compare=False)
    _closed: bool = field(default=False, init=False, repr=False, compare=False)
    _close_lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        names = [binding.name for binding in self.bindings]
        if len(names) != len(set(names)):
            raise ValueError("A tool bundle cannot contain duplicate tool names")
        if not all(isinstance(name, str) and name.strip() for name in self.base_chat_tool_names):
            raise ValueError("Base-chat tool names must be non-empty strings")
        self.base_chat_tool_names = frozenset(name.strip() for name in self.base_chat_tool_names)
        if not self.base_chat_tool_names.issubset(names):
            raise ValueError("Base-chat tools must belong to the same tool bundle")
        if not all(isinstance(instruction, str) and instruction.strip() for instruction in self.system_prompt_instructions):
            raise ValueError("Tool instructions must be non-empty strings")
        self.system_prompt_instructions = tuple(
            dict.fromkeys(instruction.strip() for instruction in self.system_prompt_instructions)
        )

    @property
    def tools(self) -> list[Any]:
        return [binding.tool for binding in self.bindings]

    @property
    def tool_sources(self) -> dict[str, str]:
        return {binding.name: binding.source for binding in self.bindings}

    @property
    def approval_tool_names(self) -> set[str]:
        return {binding.name for binding in self.bindings if binding.requires_approval}

    def add_tools(self, tools: Iterable[Any], *, source: str, requires_approval: bool) -> None:
        """Add tools discovered during Run startup before Agent construction."""

        new_bindings = tuple(
            ToolBinding(tool=tool, source=source, requires_approval=requires_approval)
            for tool in tools
        )
        with self._close_lock:
            if self._closed:
                raise RuntimeError("Cannot add tools to a closed tool bundle")
            names = [binding.name for binding in (*self.bindings, *new_bindings)]
            if len(names) != len(set(names)):
                raise ValueError("A tool bundle cannot contain duplicate tool names")
            self.bindings = (*self.bindings, *new_bindings)

    @classmethod
    def from_tools(
        cls,
        tools: Iterable[Any],
        *,
        source: str,
        requires_approval: bool,
        base_chat_tool_names: Iterable[str] = (),
        system_prompt_instructions: Iterable[str] = (),
        close_callback: Callable[[], None] | None = None,
        capability_ref: str | None = None,
    ) -> "ToolBundle":
        return cls(
            bindings=tuple(
                ToolBinding(tool=tool, source=source, requires_approval=requires_approval, capability_ref=capability_ref)
                for tool in tools
            ),
            base_chat_tool_names=frozenset(base_chat_tool_names),
            system_prompt_instructions=tuple(system_prompt_instructions),
            close_callback=close_callback,
        )

    @classmethod
    def combine(cls, *bundles: "ToolBundle") -> "ToolBundle":
        """Merge registrations, sharing identical MCP bindings across Agent views."""

        unique: dict[str, ToolBinding] = {}
        for bundle in bundles:
            for binding in bundle.bindings:
                previous = unique.get(binding.name)
                if previous is not None:
                    if (
                        previous.source == binding.source == "mcp"
                        and previous.tool is binding.tool
                        and previous.requires_approval == binding.requires_approval
                        and previous.capability_ref == binding.capability_ref
                    ):
                        continue
                    if (
                        previous.source == binding.source == BUILTIN_TOOL_SOURCE
                        and previous.capability_ref is not None
                        and previous.capability_ref == binding.capability_ref
                        and previous.requires_approval == binding.requires_approval
                        and getattr(previous.tool, "args_schema", None) is not None
                        and getattr(previous.tool, "args_schema", None)
                        is getattr(binding.tool, "args_schema", None)
                    ):
                        continue
                    raise ValueError(
                        f"Conflicting tool registration '{binding.name}' "
                        f"from '{previous.source}' and '{binding.source}'"
                    )
                unique[binding.name] = binding
        bindings = tuple(unique.values())

        def close_all() -> None:
            first_error: Exception | None = None
            for bundle in reversed(bundles):
                try:
                    bundle.close()
                except Exception as exc:
                    if first_error is None:
                        first_error = exc
            if first_error is not None:
                raise first_error

        return cls(
            bindings=bindings,
            base_chat_tool_names=frozenset(
                name for bundle in bundles for name in bundle.base_chat_tool_names
            ),
            system_prompt_instructions=tuple(
                instruction for bundle in bundles for instruction in bundle.system_prompt_instructions
            ),
            close_callback=close_all if bundles else None,
        )

    def close(self) -> None:
        """Run the optional cleanup callback at most once, including on cancellation."""

        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            close_callback = self.close_callback
        if close_callback is not None:
            close_callback()


class BuiltinToolCatalog:
    """Static first-party capability registry.

    Factories are registered during application composition and create a fresh
    bundle for a Run. This intentionally has no plugin discovery mechanism.
    """

    def __init__(self) -> None:
        self._factories: dict[str, BuiltinToolFactory] = {}

    @property
    def capabilities(self) -> tuple[str, ...]:
        return tuple(self._factories)

    def register(self, capability: str, factory: BuiltinToolFactory) -> None:
        normalized = capability.strip()
        if not normalized.startswith("builtin:"):
            raise ValueError("Built-in capability names must start with 'builtin:'")
        if normalized in self._factories:
            raise ValueError(f"Built-in capability '{normalized}' is already registered")
        self._factories[normalized] = factory

    def resolve(self, capabilities: Iterable[str], **kwargs: Any) -> ToolBundle:
        enabled_capabilities = kwargs.pop("enabled_capabilities", None)
        tool_filter = kwargs.pop("tool_filter", None)
        enabled_capability_set = set(enabled_capabilities) if enabled_capabilities is not None else None
        bundles: list[ToolBundle] = []
        try:
            for capability in capabilities:
                if enabled_capability_set is not None and capability not in enabled_capability_set:
                    continue
                try:
                    factory = self._factories[capability]
                except KeyError as exc:
                    raise ValueError(f"Unknown built-in capability '{capability}'") from exc
                bundle = factory(**kwargs)
                if tool_filter is not None:
                    bindings = tuple(
                        binding for binding in bundle.bindings
                        if tool_filter(capability, binding.name)
                    )
                    if not bindings:
                        bundle.close()
                        continue
                    bundle = ToolBundle(
                        bindings=bindings,
                        base_chat_tool_names={
                            name for name in bundle.base_chat_tool_names
                            if any(binding.name == name for binding in bindings)
                        },
                        system_prompt_instructions=bundle.system_prompt_instructions,
                        close_callback=bundle.close,
                    )
                bundles.append(
                    ToolBundle(
                        bindings=tuple(
                            ToolBinding(
                                tool=binding.tool,
                                source=binding.source,
                                requires_approval=binding.requires_approval,
                                capability_ref=capability,
                            )
                            for binding in bundle.bindings
                        ),
                        base_chat_tool_names=bundle.base_chat_tool_names,
                        system_prompt_instructions=bundle.system_prompt_instructions,
                        close_callback=bundle.close,
                    )
                )
            return ToolBundle.combine(*bundles)
        except Exception:
            for bundle in reversed(bundles):
                try:
                    bundle.close()
                except Exception:
                    pass
            raise
