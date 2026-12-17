"""Privacy helpers for decision logs and captured diagnostic text."""

import hashlib
import re
from collections.abc import Mapping


_REDACTED = "[REDACTED]"
_AUTHORIZATION_NAME = r"(?:proxy[_-]?)?authorization"
_SECRET_FIELD_NAME = (
    r"(?:access|account|api)[_-]?key|shared[_-]?access[_-]?signature|"
    r"[\w-]*(?:credentials?|password|secret|token)"
)
_SECRET_KEY = re.compile(rf"(?:{_AUTHORIZATION_NAME}|{_SECRET_FIELD_NAME})")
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
_BEARER_TOKEN = re.compile(r"""(?i)\bBearer\s+[^\s"',;]+""")
_QUOTED_VALUE = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
# Unquoted authorization headers can contain a scheme and multiple credential tokens.
_SECRET_FIELD = re.compile(
    rf"""(?i)(?<![\w-])(?:"""
    rf"""(?P<header>["']?{_AUTHORIZATION_NAME}["']?[ \t]*[:=][ \t]*)"""
    rf"""(?:\s*{_QUOTED_VALUE}|[^ \t\r\n][^\r\n]*)|"""
    rf"""(?P<field>["']?(?:{_SECRET_FIELD_NAME})["']?\s*[:=]\s*)"""
    rf"""(?:{_QUOTED_VALUE}|(?:Bearer[ \t]+)?[^\s,;]+))"""
)
_SAS_QUERY_SIGNATURE = re.compile(r"""(?i)([?&](?:amp;)?sig=)[^&#\s"'<>]+""")
_RESOURCE_NAME_IN_PROSE = re.compile(
    r"(?i)(\b(?:resource(?:\s+group)?|virtual machine|storage account|deployment)"
    rf"\s+(?:named\s+)?){_QUOTED_VALUE}"
)
_COMMAND_IDENTIFIER_FIELD = re.compile(
    r"""(?i)(["']?(?:customer(?:[_-]?(?:id|name))?|id|name|resource[_-]?group"""
    r"""(?:[_-]?(?:id|name))?|resource[_-]?(?:id|name)|scope|subscription[_-]?id|"""
    r"""target|tenant(?:[_-]?(?:id|name))?|workload)["']?\s*[:=]\s*)"""
    rf"""(?:{_QUOTED_VALUE}|[^\s,;]+)"""
)
_ARM_RESOURCE_ID = re.compile(
    r"""(?i)/subscriptions/[^/\s"']+(?:/resourceGroups/[^/\s"']+)?"""
    r"""/providers/[^/\s"']+(?:/[^/\s"']+)*"""
)
_UUID = re.compile(
    r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b"
)


def subscription_hash(subscription_id: str) -> str:
    """Return a stable 16-character SHA-256 prefix for a subscription UUID."""
    digest = hashlib.sha256(subscription_id.casefold().encode("utf-8")).hexdigest()
    return digest[:16]


def sanitize_text(value: str) -> str:
    """Redact credential-shaped text without changing ordinary diagnostic text."""
    value = _SECRET_FIELD.sub(lambda match: (match["header"] or match["field"]) + _REDACTED, value)
    value = _SAS_QUERY_SIGNATURE.sub(lambda match: match.group(1) + _REDACTED, value)
    return _BEARER_TOKEN.sub("Bearer " + _REDACTED, value)


def sanitize_command_output(value: str, *, include_identifiers: bool = False) -> str:
    """Redact secrets always and child-process identifiers unless explicitly opted in."""
    value = sanitize_text(value)
    if include_identifiers:
        return value
    value = _ARM_RESOURCE_ID.sub(_REDACTED, value)
    value = _RESOURCE_NAME_IN_PROSE.sub(lambda match: match.group(1) + _REDACTED, value)
    value = _COMMAND_IDENTIFIER_FIELD.sub(
        lambda match: match.group(1) + _REDACTED,
        value,
    )
    return _UUID.sub(_REDACTED, value)


def sanitize_value(value: object, *, include_identifiers: bool = False, key: str = "") -> object:
    """Recursively redact identifier fields and always redact secret fields."""
    normalized_key = re.sub(r"[^a-z0-9]", "", key.casefold())
    if _SECRET_KEY.fullmatch(normalized_key):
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
