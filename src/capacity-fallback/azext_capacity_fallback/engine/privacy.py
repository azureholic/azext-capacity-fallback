"""Privacy helpers for decision logs and captured diagnostic text."""

import hashlib
import json
import re
from collections.abc import Mapping
from urllib.parse import unquote

from .json_objects import unique_object


_REDACTED = "[REDACTED]"
_SECRET_HEADER_NAME = r"(?:proxy[_-]?)?authorization|x[_-]?functions[_-]?key"
_CONNECTION_FIELD_NAME = r"[\w-]*connection[_ -]?strings?"
_SECRET_FIELD_NAME = (
    r"shared[_-]?access[_-]?signature|client[_-]?key[_-]?data|(?:function|system)[_-]?keys?|keys?|(?:user[_-]?)?pwd|"
    r"[\w-]*(?:(?:access|account|api|encryption|master|private|primary|secondary)[_-]?keys?|"
    r"credentials?|passwords?|secrets?|tokens?)"
)
_SECRET_KEY = re.compile(rf"(?:{_SECRET_HEADER_NAME}|{_CONNECTION_FIELD_NAME}|{_SECRET_FIELD_NAME})")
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
_QUOTE_START = re.compile(r"""\s*(?=["'])""")
# Keep doubled quotes inside the value, even after a backslash or if truncated.
_QUOTED_SECRET = re.compile(r"""(?:"(?:\\(?="")|\\.|""|[^"\\])*+"|'(?:\\(?='')|\\.|''|[^'\\])*+')""")
_YAML_BLOCK = re.compile(r"\s*[|>](?:[1-9][+-]?|[+-][1-9]?)?[ \t]*(?:#[^\r\n]*)?(?=\r?\n|\Z)")
_YAML_VALUE_FIELD = re.compile(r"""(?im)(?:^[ \t]*(?:-[ \t]+)?|[,{][ \t]*)["']?value["']?\s*:""")
_OPTION_SEPARATOR = r"(?:=[ \t]*|[ \t]+(?=\S))"
_COMMAND_IDENTIFIER_NAME = (
    r"""customer(?:[_-]?(?:id|name))?|id|name|resource[_-]?group"""
    r"""(?:[_-]?(?:id|name))?|resource[_-]?(?:id|name)|scope|subscription[_-]?id|"""
    r"""target|tenant(?:[_-]?(?:id|name))?|workload"""
)
_COMMAND_IDENTIFIER_KEY = re.compile(_COMMAND_IDENTIFIER_NAME)
_PRIVATE_KEY_HEADER = r"-----BEGIN (?P<private_key>(?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?)-----"
_FIELD_OR_JSON = re.compile(
    r"""(?i)(?<![\w-])(?:"""
    rf"""(?P<header>["']?(?:{_SECRET_HEADER_NAME})["']?[ \t]*[:=][ \t]*|"""
    rf"""--(?:{_SECRET_HEADER_NAME}){_OPTION_SEPARATOR})|"""
    rf"""["']?(?:{_CONNECTION_FIELD_NAME}|{_SECRET_FIELD_NAME})["']?\s*[:=]\s*|"""
    rf"""--(?:{_CONNECTION_FIELD_NAME}|{_SECRET_FIELD_NAME}){_OPTION_SEPARATOR}|"""
    rf"""(?P<identifier>(?P<yaml_name>["']?name["']?\s*:\s*)|"""
    rf"""["']?(?:{_COMMAND_IDENTIFIER_NAME})["']?\s*[:=]\s*|"""
    rf"""(?:--(?:{_COMMAND_IDENTIFIER_NAME}|subscription)|-[gn]){_OPTION_SEPARATOR}))"""
    rf"""|{_PRIVATE_KEY_HEADER}|(?P<json>[{{\["])"""
)
# Unquoted authorization headers can contain a scheme and multiple credential tokens.
_HEADER_VALUE = re.compile(r"[^ \t\r\n][^\r\n]*")
_IDENTIFIER_VALUE = re.compile(r"(?:Bearer[ \t]+)?[^\s,;]+", re.IGNORECASE)
_JSON = json.JSONDecoder(object_pairs_hook=unique_object)
_JSON_STRUCTURE_START = re.compile(
    r"""\{\s*(?:\\?["']|\Z)|\[\s*(?:[{\["'0-9-]|(?:true|false|null)\b|\Z)"""
)
_TERMINAL_STYLING = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c\r\n]*(?:\x07|\x1b\\|\x9c)"
)
_SAS_QUERY_SIGNATURE = re.compile(r"""(?i)([?&](?:amp;)?sig=)[^&#\s"'<>]+""")
_HTTP_URL_QUERY = re.compile(r"""(?i)(\bhttps?://[^/?#\s"'<>\\]+(?:/[^?#\s"'<>\\]*)?\?)([^#\s"'<>\\]*)""")
_QUERY_PARAMETER = re.compile(r"(?i)(^|&(?:amp;)?)([^&=]+)=([^&]+)")
_URI_USERINFO = re.compile(r"""(?i)(\b[a-z][a-z0-9+.-]*://)[^/?#\s"<>\\]+@(?=[^/?#\s"'<>\\])""")
_SECRET_BUNDLE_ID = re.compile(r"https?://[^/?#\s]+/secrets/[^/?#\s]+(?:/[^/?#\s]+)?/?", re.IGNORECASE)
_RESOURCE_NAME_IN_PROSE = re.compile(
    r"(?i)(\b(?:name|resource(?:\s+group)?|virtual machine|storage account|deployment)"
    rf"\s+(?:named\s+)?){_QUOTED_VALUE}"
)
_ARM_SCOPE_OR_RESOURCE_ID = re.compile(
    r"""(?i)/subscriptions/[^/\s"']+(?:/resourceGroups/[^/\s"']+)?"""
    r"""(?:/providers/[^/\s"']+(?:/[^/\s"']+)*)?"""
)
_UUID = re.compile(
    r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b"
)


def subscription_hash(subscription_id: str) -> str:
    """Return a stable 16-character SHA-256 prefix for a subscription UUID."""
    digest = hashlib.sha256(subscription_id.casefold().encode("utf-8")).hexdigest()
    return digest[:16]


def strip_terminal_styling(text: str) -> str:
    """Remove ANSI CSI and OSC sequences before parsing diagnostic text."""
    return _TERMINAL_STYLING.sub("", text)


def _unquoted_value_end(text: str, offset: int, marker: re.Match[str]) -> int:
    if marker[0].startswith("-") or _YAML_BLOCK.match(text, offset):
        return len(text)
    if marker["header"] or marker["identifier"]:
        matcher = _HEADER_VALUE if marker["header"] else _IDENTIFIER_VALUE
        match = matcher.match(text, offset)
        return match.end() if match else offset
    # A semicolon or a JSON-looking prefix can be part of an unquoted credential.
    return len(text)


def _secret_end(text: str, offset: int, marker: re.Match[str]) -> int:
    quote_start = _QUOTE_START.match(text, offset)
    if quote_start:
        quoted = _QUOTED_SECRET.match(text, quote_start.end())
        return quoted.end() if quoted else len(text)
    return _unquoted_value_end(text, offset, marker)


def _redact_fields(text: str, *, include_identifiers: bool, command_diagnostics: bool) -> str:
    parts = []
    cursor = 0
    has_yaml_value = _YAML_VALUE_FIELD.search(text) is not None
    for marker in _FIELD_OR_JSON.finditer(text):
        if marker.start() < cursor:
            continue
        if marker["json"]:
            try:
                parsed, end = _JSON.raw_decode(text, marker.start())
            except json.JSONDecodeError:
                # Do not scan failed object/array fragments as if they were plain text.
                if _JSON_STRUCTURE_START.match(text, marker.start()):
                    return _REDACTED
                continue
            safe = _sanitize_value(
                parsed, key="", include_identifiers=include_identifiers,
                command_diagnostics=command_diagnostics,
            )
            parts.extend((text[cursor:marker.start()], json.dumps(safe)))
        elif marker["yaml_name"] and has_yaml_value:
            # Outside parsed JSON, there is no reliable association between names and values.
            return _REDACTED
        elif marker["private_key"]:
            boundary = f"-----END {marker['private_key']}-----"
            closing = text.find(boundary, marker.end())
            end = closing + len(boundary) if closing >= 0 else len(text)
            parts.extend((text[cursor:marker.start()], _REDACTED))
        else:
            if marker["identifier"] and (include_identifiers or not command_diagnostics):
                continue
            value_start = marker.end()
            end = _secret_end(text, value_start, marker)
            if end == value_start:
                continue
            parts.extend((text[cursor:value_start], _REDACTED))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _redact_function_query(match: re.Match[str]) -> str:
    query = _QUERY_PARAMETER.sub(
        lambda parameter: f"{parameter[1]}{parameter[2]}={_REDACTED}"
        if unquote(parameter[2]).casefold() == "code" else parameter[0],
        match[2],
    )
    return match[1] + query


def _sanitize_text(
    value: str, *, include_identifiers: bool, command_diagnostics: bool = False
) -> str:
    value = strip_terminal_styling(value)
    value = _URI_USERINFO.sub(lambda match: match[1] + _REDACTED + "@", value)
    try:
        value = _redact_fields(
            value, include_identifiers=include_identifiers, command_diagnostics=command_diagnostics
        )
    except (RecursionError, ValueError):
        # Do not log ambiguous JSON or text that exceeds Python's decoding limits.
        return _REDACTED
    value = _HTTP_URL_QUERY.sub(_redact_function_query, value)
    value = _SAS_QUERY_SIGNATURE.sub(lambda match: match.group(1) + _REDACTED, value)
    return _BEARER_TOKEN.sub("Bearer " + _REDACTED, value)


def sanitize_text(value: str) -> str:
    """Redact credential-shaped text without removing identifiers."""
    return _sanitize_text(value, include_identifiers=True)


def sanitize_command_output(value: str, *, include_identifiers: bool = False) -> str:
    """Redact secrets always and child-process identifiers unless explicitly opted in."""
    value = _sanitize_text(
        value, include_identifiers=include_identifiers, command_diagnostics=True
    )
    if include_identifiers:
        return value
    value = _ARM_SCOPE_OR_RESOURCE_ID.sub(_REDACTED, value)
    value = _RESOURCE_NAME_IN_PROSE.sub(lambda match: match.group(1) + _REDACTED, value)
    return _UUID.sub(_REDACTED, value)


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", strip_terminal_styling(key).casefold())


def _is_secret_setting_name(value: object) -> bool:
    if not isinstance(value, str):
        return False
    name = _normalize_key(value)
    return name.endswith(("key", "keys")) or _SECRET_KEY.fullmatch(name) is not None


def _sanitize_value(
    value: object, *, key: str, include_identifiers: bool, command_diagnostics: bool
) -> object:
    normalized_key = _normalize_key(key)
    redact_identifier = not include_identifiers and (
        normalized_key in _IDENTIFIER_KEYS
        or (command_diagnostics and _COMMAND_IDENTIFIER_KEY.fullmatch(normalized_key))
    )
    if _SECRET_KEY.fullmatch(normalized_key) or redact_identifier:
        return _REDACTED
    if isinstance(value, Mapping):
        identifier = value.get("id")
        sensitive = (
            value.get("sensitive") is True
            or isinstance(value.get("keyName"), str)
            or (isinstance(identifier, str) and _SECRET_BUNDLE_ID.fullmatch(identifier))
            or _is_secret_setting_name(value.get("name"))
        )
        return {
            str(child_key): _REDACTED if sensitive and child_key == "value" else _sanitize_value(
                child_value,
                key=str(child_key),
                include_identifiers=include_identifiers,
                command_diagnostics=command_diagnostics,
            )
            for child_key, child_value in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            _sanitize_value(
                item, key="", include_identifiers=include_identifiers,
                command_diagnostics=command_diagnostics,
            )
            for item in value
        ]
    if isinstance(value, str):
        if command_diagnostics:
            return sanitize_command_output(value, include_identifiers=include_identifiers)
        return _sanitize_text(value, include_identifiers=include_identifiers)
    return value


def sanitize_value(value: object, *, include_identifiers: bool = False, key: str = "") -> object:
    """Recursively redact identifier fields and always redact secret fields."""
    return _sanitize_value(
        value, key=key, include_identifiers=include_identifiers, command_diagnostics=False
    )
