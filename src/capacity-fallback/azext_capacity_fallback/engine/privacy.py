"""Privacy helpers for decision logs and captured diagnostic text."""

import hashlib
import json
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
_FIELD_OR_JSON = re.compile(
    rf"""(?i)(?<![\w-])(?:["']?(?P<header>{_AUTHORIZATION_NAME})["']?[ \t]*[:=][ \t]*|"""
    rf"""["']?(?:{_SECRET_FIELD_NAME})["']?\s*[:=]\s*)|(?P<json>[{{\["])"""
)
# Unquoted authorization headers can contain a scheme and multiple credential tokens.
_HEADER_VALUE = re.compile(rf"""(?:\s*{_QUOTED_VALUE}|[^ \t\r\n][^\r\n]*)""")
_FIELD_VALUE = re.compile(rf"""(?:{_QUOTED_VALUE}|(?:Bearer[ \t]+)?[^\s,;]+)""", re.IGNORECASE)
_JSON = json.JSONDecoder()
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


def _secret_end(text: str, offset: int, *, header: bool) -> int:
    if text.startswith(_REDACTED, offset):
        return offset + len(_REDACTED)
    if text[offset:offset + 1] in ("[", "{"):
        try:
            return _JSON.raw_decode(text, offset)[1]
        except json.JSONDecodeError:
            # A malformed structured secret has no reliable closing boundary.
            return len(text)
    matcher = _HEADER_VALUE if header else _FIELD_VALUE
    match = matcher.match(text, offset)
    return match.end() if match else offset


def _redact_fields(text: str, *, include_identifiers: bool) -> str:
    parts = []
    cursor = 0
    for marker in _FIELD_OR_JSON.finditer(text):
        if marker.start() < cursor:
            continue
        if marker["json"]:
            try:
                parsed, end = _JSON.raw_decode(text, marker.start())
            except json.JSONDecodeError:
                continue
            safe = sanitize_value(parsed, include_identifiers=include_identifiers)
            parts.extend((text[cursor:marker.start()], json.dumps(safe)))
        else:
            value_start = marker.end()
            end = _secret_end(text, value_start, header=bool(marker["header"]))
            if end == value_start:
                continue
            parts.extend((text[cursor:value_start], _REDACTED))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _sanitize_text(value: str, *, include_identifiers: bool) -> str:
    try:
        value = _redact_fields(value, include_identifiers=include_identifiers)
    except (RecursionError, ValueError):
        # If decoding exceeds Python's nesting or integer limits, do not log the input.
        return _REDACTED
    value = _SAS_QUERY_SIGNATURE.sub(lambda match: match.group(1) + _REDACTED, value)
    return _BEARER_TOKEN.sub("Bearer " + _REDACTED, value)


def sanitize_text(value: str) -> str:
    """Redact credential-shaped text without removing identifiers."""
    return _sanitize_text(value, include_identifiers=True)


def sanitize_command_output(value: str, *, include_identifiers: bool = False) -> str:
    """Redact secrets always and child-process identifiers unless explicitly opted in."""
    value = _sanitize_text(value, include_identifiers=include_identifiers)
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
        return _sanitize_text(value, include_identifiers=include_identifiers)
    return value
