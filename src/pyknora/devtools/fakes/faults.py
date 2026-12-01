"""Deterministic fault injection contract shared by all devtools fakes."""

from __future__ import annotations

from dataclasses import dataclass

from pyknora.devtools.compat.errors import DomainError


@dataclass(slots=True)
class FaultRule:
    """Declarative deterministic fault rule triggered by port, method, and call number."""

    port: str
    method: str
    error_code: str
    message: str = "Injected deterministic fault."
    on_call: int | None = None
    remaining_hits: int | None = None
    retryable: bool = False
    http_status: int | None = None
    override_dimension: int | None = None


class FaultInjector:
    """Tracks sanitized call counts per (port, method) and fires deterministic faults."""

    def __init__(self) -> None:
        self._rules: list[FaultRule] = []
        self._counts: dict[tuple[str, str], int] = {}

    def add_rule(self, rule: FaultRule) -> None:
        """Register a deterministic fault rule."""
        self._rules.append(rule)

    def reset(self) -> None:
        """Clear all registered rules and call counters."""
        self._rules.clear()
        self._counts.clear()

    def call_count(self, port: str, method: str) -> int:
        """Return total observed invocations for a (port, method) pair."""
        return self._counts.get((port, method), 0)

    def maybe_trigger(self, port: str, method: str) -> FaultRule | None:
        """Increment call count, raise DomainError on regular fault, or return special rule."""
        key = (port, method)
        call_no = self._counts.get(key, 0) + 1
        self._counts[key] = call_no

        for rule in self._rules:
            if rule.port != port or rule.method != method:
                continue
            if rule.on_call is not None and rule.on_call != call_no:
                continue
            if rule.remaining_hits is not None and rule.remaining_hits <= 0:
                continue
            if rule.remaining_hits is not None:
                rule.remaining_hits -= 1
            if rule.error_code == "DIM_MISMATCH":
                return rule
            raise DomainError(
                rule.error_code,
                rule.message,
                http_status=rule.http_status,
                retryable=rule.retryable,
            )
        return None
