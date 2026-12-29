"""Tool discovery and unsigned mandate drafting.

This module answers "what can the agent do, and what limits do I want?"
without granting anything. It normalizes heterogeneous tool descriptions
(plain dicts, callables, or objects) into :class:`ToolInfo`, then builds
an *unsigned draft* proposing the narrowest sensible root mandate: every
discovered tool as a candidate action, every tool as a candidate
resource ``tool:<name>``.

A draft is not a mandate. It carries no signature, no id, and no expiry.
A human reviews and edits it, then converts it with
:func:`draft_to_issue_kwargs` and issues the real mandate with
``mandate_chain.issue``. Discovery never signs and never persists.

Pure Python standard library. No framework dependencies.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, cast


@dataclass(frozen=True)
class ToolInfo:
    """A normalized description of one tool an agent can use."""

    name: str
    description: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)
    source: str = "function"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("tool name must be a non-empty string")
        if not isinstance(self.parameters, dict):
            raise ValueError(f"{self.name}: parameters must be a dict")
        if not isinstance(self.description, str):
            raise ValueError(f"{self.name}: description must be a string")
        if not isinstance(self.source, str) or not self.source:
            raise ValueError(f"{self.name}: source must be a non-empty string")
        # Copy so later mutation of the caller's dict cannot change us.
        object.__setattr__(self, "parameters", copy.deepcopy(self.parameters))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": copy.deepcopy(self.parameters),
            "source": self.source,
        }


def _first_docstring_line(obj: object) -> str:
    doc = getattr(obj, "__doc__", None) or ""
    for line in str(doc).splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _parameters_from_mapping(mapping: Mapping[str, Any]) -> dict[str, Any]:
    """Extract a parameters dict from a mapping, honoring aliases."""
    for key in ("parameters", "input_schema", "inputSchema", "schema"):
        if key in mapping and mapping[key] is not None:
            params = mapping[key]
            if not isinstance(params, dict):
                raise ValueError(
                    f"parameters must be a dict, got {type(params).__name__}"
                )
            return params
    return {}


def _parameters_from_object(obj: object) -> dict[str, Any]:
    for attr in ("parameters", "input_schema", "inputSchema", "schema"):
        if hasattr(obj, attr):
            params = getattr(obj, attr)
            if params is not None:
                if not isinstance(params, dict):
                    raise ValueError(
                        f"{attr} must be a dict, got {type(params).__name__}"
                    )
                return params
    return {}


def _normalize_dict(tool: dict[str, Any]) -> ToolInfo:
    name = tool.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("tool dict requires a non-empty 'name'")
    description = tool.get("description") or ""
    if not isinstance(description, str):
        raise ValueError(f"{name}: description must be a string")
    source = tool.get("source") or "function"
    if not isinstance(source, str) or not source:
        raise ValueError(f"{name}: source must be a non-empty string")
    return ToolInfo(
        name=name,
        description=description,
        parameters=_parameters_from_mapping(tool),
        source=source,
    )


def _normalize_callable(tool: Callable[..., Any]) -> ToolInfo:
    name = getattr(tool, "__name__", None)
    if not isinstance(name, str) or not name.strip():
        raise ValueError("callable tool requires a non-empty __name__")
    return ToolInfo(
        name=name,
        description=_first_docstring_line(tool),
        parameters={},
        source="function",
    )


class _NamedTool(Protocol):
    """Duck-typed tool object: only a ``name`` attribute is required."""

    name: object


def _normalize_object(tool: _NamedTool) -> ToolInfo:
    name = tool.name
    if not isinstance(name, str) or not name.strip():
        raise ValueError("tool object requires a non-empty 'name' attribute")
    description = getattr(tool, "description", "") or ""
    if not isinstance(description, str):
        raise ValueError(f"{name}: description must be a string")
    source = getattr(tool, "source", None) or "function"
    if not isinstance(source, str) or not source:
        raise ValueError(f"{name}: source must be a non-empty string")
    return ToolInfo(
        name=name,
        description=description,
        parameters=_parameters_from_object(tool),
        source=source,
    )


def _normalize_one(tool: object) -> ToolInfo:
    if isinstance(tool, ToolInfo):
        return tool
    if isinstance(tool, dict):
        return _normalize_dict(tool)
    # Objects exposing name/description take precedence over callables:
    # a callable object with .name is described by its attributes.
    if hasattr(tool, "name"):
        return _normalize_object(cast(_NamedTool, tool))
    if callable(tool):
        return _normalize_callable(tool)
    raise TypeError(
        f"unsupported tool type: {type(tool).__name__}; "
        "expected a dict, callable, ToolInfo, or object with name/description"
    )


def discover_tools(tools: Iterable[object]) -> list[ToolInfo]:
    """Normalize plain dicts, callables, or name/description objects.

    Returns a list of :class:`ToolInfo` in input order. Raises
    :class:`TypeError` for an unsupported input container or tool type,
    and :class:`ValueError` for a missing/empty name or duplicate name.
    An empty iterable returns an empty list; ``draft_mandate`` is the
    layer that rejects empty discovery.
    """
    if tools is None or isinstance(tools, (str, bytes, dict)):
        raise TypeError(
            "tools must be an iterable of tool descriptions, not a single tool"
        )
    try:
        items = list(tools)
    except TypeError:
        raise TypeError("tools must be an iterable of tool descriptions") from None
    infos = [_normalize_one(tool) for tool in items]
    seen: set[str] = set()
    for info in infos:
        if info.name in seen:
            raise ValueError(f"duplicate tool name: {info.name!r}")
        seen.add(info.name)
    return infos


def draft_mandate(
    tools: Iterable[object],
    *,
    issuer: str,
    subject: str,
    intent: str,
    max_depth: int = 1,
    allow_redelegation: bool = False,
    ttl: float = 3600,
    max_amount: float | None = None,
    scopes: Iterable[str] = (),
) -> dict[str, Any]:
    """Draft an unsigned root mandate from discovered tools.

    Every discovered tool becomes a candidate action and a candidate
    resource ``tool:<name>``. This is a proposal for human review only:
    no signing, no persistence, and the returned dict has no
    ``signature``, ``id``, or ``expires_at``. Edit the draft, then pass
    it to :func:`draft_to_issue_kwargs` and ``issue()``.

    Raises :class:`ValueError` if no tools are discovered, if
    ``issuer``/``subject``/``intent`` is empty, or if ``max_depth < 1``.
    """
    infos = discover_tools(tools)
    if not infos:
        raise ValueError("cannot draft a mandate from an empty tool list")
    for label, value in (("issuer", issuer), ("subject", subject), ("intent", intent)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be non-empty")
    if max_depth < 1:
        raise ValueError("max_depth must be >= 1")
    return {
        "status": "draft",
        "issuer": issuer,
        "subject": subject,
        "intent": intent,
        "actions": [info.name for info in infos],
        "resources": [f"tool:{info.name}" for info in infos],
        "scopes": list(scopes or ()),
        "max_amount": max_amount,
        "ttl": ttl,
        "max_depth": max_depth,
        "allow_redelegation": bool(allow_redelegation),
        "tools": [info.to_dict() for info in infos],
    }


_ISSUE_KEYS = (
    "issuer",
    "subject",
    "intent",
    "actions",
    "resources",
    "scopes",
    "max_amount",
    "ttl",
    "max_depth",
    "allow_redelegation",
)


def draft_to_issue_kwargs(draft: dict[str, Any]) -> dict[str, Any]:
    """Convert an (edited) draft back to ``issue()`` arguments, minus key.

    Only ``issue()`` parameters are returned — never ``key``, ``status``,
    or ``tools``. ``actions``/``resources`` are taken from the draft's
    own fields, so human edits to the draft survive the conversion.
    """
    if not isinstance(draft, dict):
        raise TypeError("draft must be a dict")
    for required in ("issuer", "subject", "intent", "actions", "resources"):
        if required not in draft or draft[required] in (None, ""):
            raise ValueError(f"draft is missing required field: {required!r}")
    actions = list(draft["actions"] or ())
    resources = list(draft["resources"] or ())
    if not actions or not resources:
        raise ValueError("draft actions and resources must be non-empty")
    return {
        "issuer": draft["issuer"],
        "subject": draft["subject"],
        "intent": draft["intent"],
        "actions": actions,
        "resources": resources,
        "scopes": list(draft.get("scopes") or ()),
        "max_amount": draft.get("max_amount"),
        "ttl": draft.get("ttl", 3600),
        "max_depth": draft.get("max_depth", 1),
        "allow_redelegation": bool(draft.get("allow_redelegation", False)),
    }


__all__ = [
    "ToolInfo",
    "discover_tools",
    "draft_mandate",
    "draft_to_issue_kwargs",
]
