"""Strict object decoding shared by plans, decision logs and diagnostics."""

from collections.abc import Iterable


class DuplicateJsonKey(ValueError):
    """A decoded object contains an ambiguous duplicate member."""


def unique_object(pairs: Iterable[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate keys without exposing them in diagnostics."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJsonKey
        result[key] = value
    return result
