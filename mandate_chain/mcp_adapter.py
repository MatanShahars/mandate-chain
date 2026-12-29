"""Thin, stdlib-only adapter between MCP JSON shapes and mandate-chain.

MCP is the dominant tool protocol for agents, but mandate-chain speaks
its own shapes. This module removes the hand-conversion glue without
adding an MCP SDK dependency:

- :func:`mcp_tools_to_discovery` turns MCP ``tools/list`` dicts
  (``name``, ``description``, ``inputSchema``) into the same
  :class:`~mandate_chain.discovery.ToolInfo` list
  :func:`~mandate_chain.discovery.discover_tools` produces, by
  delegating to it.
- :func:`mcp_draft_mandate` turns MCP tools into an unsigned draft via
  :func:`~mandate_chain.discovery.draft_mandate`, for human review.
- :class:`McpGuard` wraps an existing :class:`~mandate_chain.guard.Guard`:
  an MCP ``tools/call`` (tool name + JSON arguments) becomes
  ``Guard.call(action=<name>, resource=resource_of(name, arguments), ...)``.

This module adds no gate logic of its own. Authorization, receipts,
the irreversible hold, and compensation all come from ``Guard`` /
``Executor``, and denials raise the same exceptions (``IntentMismatch``,
``MandateError``, ``IrreversibleHold``, ...). The resource is never
guessed: the caller supplies ``resource_of``, and the amount is never
read out of the arguments implicitly — pass ``amount=`` explicitly.

Arguments are *not* injected into ``ctx``: ``ActionSpec.execute``
receives only ``ctx``, as everywhere else in mandate-chain. Arguments
feed ``resource_of`` (and, explicitly, ``amount=``); specs read state
from ``ctx[resource]``.

Pure Python standard library. No framework or MCP SDK dependencies.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from .discovery import ToolInfo, discover_tools, draft_mandate
from .guard import Guard

if TYPE_CHECKING:
    from .mandate import Keys, Mandate


def mcp_tools_to_discovery(mcp_tools: Iterable[object]) -> list[ToolInfo]:
    """Convert MCP ``tools/list`` dicts to :class:`ToolInfo` list.

    Delegates to :func:`~mandate_chain.discovery.discover_tools`, so
    ``inputSchema`` is preserved as ``ToolInfo.parameters`` (deep-copied),
    missing ``description``/``inputSchema`` default to ``""``/``{}``,
    duplicate names raise :class:`ValueError`, and non-iterable or
    single-tool inputs raise :class:`TypeError`.

    Dict inputs are shallow-copied before tagging: a dict without an
    explicit ``source`` is tagged ``source="mcp"`` (an explicit
    ``source`` is preserved), and the caller's dicts are never mutated.
    Non-dict inputs (callables, objects, ``ToolInfo``) pass through
    unchanged, exactly as ``discover_tools`` accepts them.
    """
    if mcp_tools is None or isinstance(mcp_tools, (str, bytes, dict)):
        raise TypeError(
            "mcp_tools must be an iterable of MCP tool descriptions, not a single tool"
        )
    try:
        items = list(mcp_tools)
    except TypeError:
        raise TypeError(
            "mcp_tools must be an iterable of MCP tool descriptions"
        ) from None
    tagged: list[object] = []
    for tool in items:
        if isinstance(tool, dict):
            # Shallow copy: tag without mutating the caller's dict.
            # Truthy explicit source wins; falsy/missing becomes "mcp"
            # (discover_tools would otherwise fall back to "function").
            tagged.append({**tool, "source": tool.get("source") or "mcp"})
        else:
            tagged.append(tool)
    return discover_tools(tagged)


def mcp_draft_mandate(
    mcp_tools: Iterable[object],
    *,
    issuer: str,
    subject: str,
    intent: str,
    **draft_kwargs: Any,
) -> dict[str, Any]:
    """Draft an unsigned root mandate from MCP tools, for human review.

    Converts via :func:`mcp_tools_to_discovery` and forwards to
    :func:`~mandate_chain.discovery.draft_mandate` (``max_depth``,
    ``allow_redelegation``, ``ttl``, ``max_amount``, ``scopes`` may be
    passed as ``draft_kwargs``). The result is a proposal only: no
    signature, no id, no expiry. Edit it, then convert with
    :func:`~mandate_chain.discovery.draft_to_issue_kwargs` and ``issue()``.
    """
    return draft_mandate(
        mcp_tools_to_discovery(mcp_tools),
        issuer=issuer,
        subject=subject,
        intent=intent,
        **draft_kwargs,
    )


def _wrap_result(result: object) -> dict[str, Any]:
    """Wrap a raw Guard result in the MCP ``{"content": [...]}`` shape.

    Strings pass through as text; anything else is JSON-encoded with
    ``default=str`` so non-JSON-native results never raise after the
    action has already executed and been receipted.
    """
    text = result if isinstance(result, str) else json.dumps(result, default=str)
    return {"content": [{"type": "text", "text": text}], "isError": False}


class McpGuard:
    """Gate MCP ``tools/call`` invocations through an existing ``Guard``.

    ``resource_of`` is required (keyword-only) and maps a call to its
    mandate resource: ``resource_of(tool, arguments) -> str``, where
    ``tool`` is the tool name and ``arguments`` is the validated
    arguments dict. It must return a non-empty string; it is called
    exactly once per call, before the guard. Exceptions it raises
    propagate unchanged.

    ``call`` / ``call_async`` return the MCP-style
    ``{"content": [{"type": "text", "text": ...}], "isError": False}``
    shape on success; denials and holds propagate as the underlying
    ``Guard`` exceptions. ``ctx`` is per-call state, as with ``Guard``.
    Register the tools as ``ActionSpec``\\ s on ``guard.registry`` under
    their MCP names before calling.
    """

    def __init__(
        self, guard: Guard, *, resource_of: Callable[[str, dict[str, Any]], str]
    ) -> None:
        if not callable(resource_of):
            raise TypeError("resource_of must be callable")
        if not all(
            hasattr(guard, method)
            for method in ("call", "call_async", "rollback", "rollback_async")
        ):
            raise TypeError(
                "guard must provide call/call_async/rollback/rollback_async"
            )
        self.guard = guard
        self.resource_of = resource_of

    def _resolve(self, name: str, arguments: dict[str, Any] | None) -> str:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("tool name must be a non-empty string")
        if arguments is None:
            arguments = {}
        elif not isinstance(arguments, dict):
            raise TypeError("arguments must be a dict")
        resource = self.resource_of(name, arguments)
        if not isinstance(resource, str) or not resource.strip():
            raise ValueError(
                f"resource_of returned an invalid resource for {name!r}: "
                f"{resource!r}; expected a non-empty string"
            )
        return resource

    def call(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        ctx: dict[str, Any],
        amount: float | None = None,
        confirm: bool = False,
        run_id: str | None = None,
        chain: Iterable[Mandate] | None = None,
        now: float | None = None,
        revoked: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Gate one MCP call through ``guard.call``; return MCP content."""
        resource = self._resolve(name, arguments)
        result = self.guard.call(
            action=name,
            resource=resource,
            ctx=ctx,
            amount=amount,
            confirm=confirm,
            run_id=run_id,
            chain=chain,
            now=now,
            revoked=revoked,
        )
        return _wrap_result(result)

    async def call_async(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        ctx: dict[str, Any],
        amount: float | None = None,
        confirm: bool = False,
        run_id: str | None = None,
        chain: Iterable[Mandate] | None = None,
        now: float | None = None,
        revoked: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Async counterpart of :meth:`call`, via ``guard.call_async``.

        ``resource_of`` is a sync callable in both paths; gating,
        receipts, and result wrapping match ``call``. Roll back with
        :meth:`rollback_async`.
        """
        resource = self._resolve(name, arguments)
        result = await self.guard.call_async(
            action=name,
            resource=resource,
            ctx=ctx,
            amount=amount,
            confirm=confirm,
            run_id=run_id,
            chain=chain,
            now=now,
            revoked=revoked,
        )
        return _wrap_result(result)

    def rollback(
        self, run_id: str, ctx: dict[str, Any], keys: Keys | None = None
    ) -> list[str]:
        """Compensate a run via the held ``Guard``; returns action names."""
        return self.guard.rollback(run_id, ctx, keys=keys)

    async def rollback_async(
        self, run_id: str, ctx: dict[str, Any], keys: Keys | None = None
    ) -> list[str]:
        """Async counterpart of :meth:`rollback`."""
        return await self.guard.rollback_async(run_id, ctx, keys=keys)


__all__ = ["McpGuard", "mcp_draft_mandate", "mcp_tools_to_discovery"]
