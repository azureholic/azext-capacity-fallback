"""Privacy helpers for decision logs and captured diagnostic text."""

import hashlib
import re
from collections.abc import Mapping


_REDACTED = "[REDACTED]"
_SECRET_KEYS = {
    "accesskey",
    "apikey",
    "authorization",
    "clientsecret",
    "credential",
    "password",
    "secret",
    "sharedaccesssignature",
    "token",
}
_IDENTIFIER_KEYS = {
    "customer",
    "customerid",
    "customername",
    "resourcegroup",
    "resourcegroupid",
    "resourcegroupname",
    "resourceid",
    "resourcename",
    "subscriptionid",
    "tenant",
    "tenantid",
    "tenantname",
    "workload",
}
_BEARER_TOKEN = re.compile(r"(?i)\bBearer\s+\S+")
_SECRET_VALUE = re.compile(
    r"(?i)\b(client[_-]?secret|access[_-]?token|refresh[_-]?token|"
    r"password|authorization|api[_-]?key)\b(\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)


def subscription_hash(subscription_id: str) -> str:
    """Return a stable 16-character SHA-256 prefix for a subscription UUID."""
    digest = hashlib.sha256(subscription_id.casefold().encode("utf-8")).hexdigest()
    return digest[:16]


def sanitize_text(value: str) -> str:
    """Redact credential-shaped text without changing ordinary diagnostic text."""
    value = _BEARER_TOKEN.sub("Bearer " + _REDACTED, value)
    return _SECRET_VALUE.sub(lambda match: match.group(1) + match.group(2) + _REDACTED, value)


def sanitize_value(value: object, *, include_identifiers: bool = False, key: str = "") -> object:
    """Recursively redact identifier fields and always redact secret fields."""
    normalized_key = re.sub(r"[^a-z0-9]", "", key.casefold())
    if normalized_key in _SECRET_KEYS or normalized_key.endswith(("secret", "token")):
        return _REDACTED
    if normalized_key in _IDENTIFIER_KEYS and not include_identifiers:
        return _REDACTED
    if isinstance(value, Mapping):
        return {
            str(child_key): sanitize_value(
                child_value,
                include_identifiers=include_identifiers,
                key=str(child_key),
            )
            for child_key, child_value in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            sanitize_value(item, include_identifiers=include_identifiers)
            for item in value
        ]
    if isinstance(value, str):
        return sanitize_text(value)
    return value
