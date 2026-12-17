"""Classify captured deployment failures without exposing child output."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Literal

from .json_objects import DuplicateJsonKey, unique_object
from .privacy import strip_terminal_styling


FailureClass = Literal["CAPACITY", "ACCESS", "QUOTA", "STOP"]
_STOP = "STOP"
_JSON = json.JSONDecoder(object_pairs_hook=unique_object)
_JSON_START = re.compile(
    r"(?im)^[ \t]*(?:ERROR:[ \t]*)?(?=[\[{])"
    r"|\b(?P<response>response(?: body)?|statusMessage)\s*[:=]\s*(?=[\[{])",
)
_JSON_ERROR_DOCUMENT = re.compile(r"""\{|\[\s*(?:[\[{"]|\Z)""")
_TERRAFORM_BOX = re.compile(r"(?m)^\u2577[ \t]*\r?\n(.*?)^\u2575[ \t]*\r?$", re.DOTALL)
_TERRAFORM_GUTTER = re.compile(r"(?m)^\u2502 ?")
_TERRAFORM_OPERATION_PREFIX = re.compile(
    r"^(?:error:[ \t]*)?(?:creating|updating|deleting|waiting for (?:creation|update|deletion))"
    r"\b.*?:[ \t]*(?=code[ \t]*=|unexpected status [0-9]{3}\b)",
    re.IGNORECASE,
)
_TEXT_CODE = re.compile(
    r"^(?:error:\s*)?(?:"
    r"\((?P<cli>[A-Za-z][A-Za-z0-9_]*)\)(?:\s|$)|"
    r"(?:error\s*code|code|status)\s*[:=]\s*[\"']?(?P<field>[A-Za-z][A-Za-z0-9_]*)\b|"
    r"unexpected status \d{3}(?: \([^)]*\))? with error:\s*(?P<provider>[A-Za-z][A-Za-z0-9_]*):)",
    re.IGNORECASE,
)
_MESSAGE_FIELD = re.compile(r"^message\s*[:=]\s*", re.IGNORECASE)
_CLI_INLINE_DETAILS = re.compile(r"(?im)^([ \t]*)Exception Details:(?=[ \t]+\()")
_CLI_CODE_METADATA = re.compile(r"^code:[ \t]*([A-Za-z][A-Za-z0-9_]*)$", re.IGNORECASE)
_CLI_MESSAGE_METADATA = re.compile(r"^(?:message|target):", re.IGNORECASE)
_ERROR_DIAGNOSTIC = re.compile(r"^error:\s*\S", re.IGNORECASE)
_PYTHON_TRACEBACK = re.compile(r"(?:\+[ \t]*)?(?:Exception Group )?Traceback \(most recent call last\):")


@dataclass(frozen=True)
class DeploymentFailure:
    """A failure class and, if recognized, its canonical Azure error code."""

    category: FailureClass
    error_code: str | None = None


@dataclass(frozen=True)
class _Rules:
    codes: dict[str, DeploymentFailure]
    wrappers: frozenset[str]
    conditional_quota_code: str
    quota_message: re.Pattern[str]


@lru_cache(maxsize=1)
def _rules() -> _Rules:
    path = files("azext_capacity_fallback").joinpath("data", "error-classes.json")
    table = json.loads(path.read_text(encoding="utf-8"))
    return _Rules(
        codes={
            code.casefold(): DeploymentFailure(category, code)
            for category, codes in table["classes"].items()
            for code in codes
        },
        wrappers=frozenset(code.casefold() for code in table["wrappers"]),
        conditional_quota_code=table["conditionalQuota"]["code"],
        quota_message=re.compile(table["conditionalQuota"]["messagePattern"], re.IGNORECASE),
    )


def _classify_code(code: str, message: str, rules: _Rules) -> DeploymentFailure:
    key = code.casefold()
    if key == rules.conditional_quota_code.casefold():
        return DeploymentFailure("QUOTA" if rules.quota_message.search(message) else _STOP,
                                 rules.conditional_quota_code)
    return rules.codes.get(key, DeploymentFailure(_STOP))


def _explicit_errors(value: object, rules: _Rules) -> Iterator[DeploymentFailure]:
    if isinstance(value, list) and value:
        for item in value:
            yield from _explicit_errors(item, rules)
        return
    if isinstance(value, dict) and value.get("type") == "diagnostic":
        diagnostic = value.get("diagnostic")
        if isinstance(diagnostic, dict) and diagnostic.get("severity") in ("info", "warning"):
            return
    evidence = list(_output_errors(value, rules) if isinstance(value, str) else _structured_errors(value, rules))
    yield from evidence or [DeploymentFailure(_STOP)]


def _nested_errors(value: dict[str, object], rules: _Rules) -> Iterator[DeploymentFailure]:
    for key in ("error", "details", "innererror", "innerError", "properties", "statusMessage"):
        child = value.get(key)
        if child is None or (key == "details" and child == []):
            continue
        if key == "properties":
            yield from _structured_errors(child, rules)
        else:
            yield from _explicit_errors(child, rules)


def _structured_errors(value: object, rules: _Rules) -> Iterator[DeploymentFailure]:
    if isinstance(value, list):
        for item in value:
            yield from _explicit_errors(item, rules)
        return
    if not isinstance(value, dict):
        return

    if value.get("type") == "diagnostic":
        diagnostic = value.get("diagnostic")
        if isinstance(diagnostic, dict) and diagnostic.get("severity") == "error":
            parts = (diagnostic.get("summary"), diagnostic.get("detail"))
            diagnostic_text = "\n".join(part for part in parts if isinstance(part, str))
            evidence = list(_output_errors(diagnostic_text, rules, terraform=True))
            yield from evidence or [DeploymentFailure(_STOP)]
        return

    code = value.get("code")
    message = value.get("message")
    nested = list(_nested_errors(value, rules))
    if isinstance(code, str):
        if code.casefold() not in rules.wrappers:
            yield _classify_code(code, message if isinstance(message, str) else "", rules)
        elif not nested:
            if isinstance(message, str):
                nested.extend(_output_errors(message, rules))
            if not nested:
                yield DeploymentFailure(_STOP)
    yield from nested


def _has_text_details(lines: list[str], index: int, code: str, *, cli_heading: bool) -> bool:
    parent = lines[index]
    parent_indent = len(parent) - len(parent.lstrip())
    for next_index in range(index + 1, len(lines) - 1):
        raw_line = lines[next_index]
        if len(raw_line) - len(raw_line.lstrip()) != parent_indent:
            break
        line = raw_line.strip()
        if line.casefold() == "exception details:":
            child = lines[next_index + 1]
            detail = child.lstrip()
            return len(child) - len(detail) > parent_indent and _TEXT_CODE.match(detail) is not None
        if cli_heading and next_index == index + 1:
            metadata = _CLI_CODE_METADATA.fullmatch(line)
            if metadata and metadata[1].casefold() == code.casefold():
                continue
        if not _CLI_MESSAGE_METADATA.match(line):
            break
    return False


def _text_errors(
    text: str, rules: _Rules, *, before_structured_error: bool = False, terraform: bool = False
) -> Iterator[DeploymentFailure]:
    # AAZ can put its first tab-indented child on the details header line.
    lines = _CLI_INLINE_DETAILS.sub(r"\g<0>\n\1", text).splitlines()
    for index, raw_line in enumerate(lines):
        line = raw_line.strip()
        if _PYTHON_TRACEBACK.fullmatch(line):
            yield DeploymentFailure(_STOP)
            continue
        if terraform:
            line = _TERRAFORM_OPERATION_PREFIX.sub("", line, count=1)
        match = _TEXT_CODE.match(line)
        is_json_prefix = (
            before_structured_error
            and index == len(lines) - 1
            and not text.endswith(("\n", "\r"))
        )
        if not match:
            if not is_json_prefix and _ERROR_DIAGNOSTIC.match(raw_line.lstrip()):
                yield DeploymentFailure(_STOP)
            continue
        code = match["cli"] or match["field"] or match["provider"]
        if code.casefold() in rules.wrappers:
            if not (is_json_prefix or _has_text_details(lines, index, code, cli_heading=match["cli"] is not None)):
                yield DeploymentFailure(_STOP)
            continue
        message = line[match.end():].lstrip("\"' :")
        if not message and index + 1 < len(lines):
            next_line = lines[index + 1].lstrip()
            if _MESSAGE_FIELD.match(next_line):
                message = _MESSAGE_FIELD.sub("", next_line)
        yield _classify_code(code, message, rules)


def _unboxed_errors(output: str, rules: _Rules, *, terraform: bool = False) -> Iterator[DeploymentFailure]:
    end = 0
    for match in _JSON_START.finditer(output):
        start = match.end()
        if start < end:
            continue
        try:
            payload, next_end = _JSON.raw_decode(output, start)
        except DuplicateJsonKey:
            yield DeploymentFailure(_STOP)
            continue
        except (json.JSONDecodeError, RecursionError):
            if match["response"] or _JSON_ERROR_DOCUMENT.match(output, start):
                yield DeploymentFailure(_STOP)
            continue
        evidence = list(_structured_errors(payload, rules))
        yield from _text_errors(
            output[end:start], rules, before_structured_error=bool(evidence), terraform=terraform,
        )
        yield from evidence
        end = next_end
    yield from _text_errors(output[end:], rules, terraform=terraform)


def _output_errors(output: str, rules: _Rules, *, terraform: bool = False) -> Iterator[DeploymentFailure]:
    output = strip_terminal_styling(output)
    end = 0
    for box in _TERRAFORM_BOX.finditer(output):
        yield from _unboxed_errors(output[end:box.start()], rules, terraform=terraform)
        detail = _TERRAFORM_GUTTER.sub("", box[1])
        if detail.startswith("Error:"):
            evidence = list(_unboxed_errors(detail.removeprefix("Error:"), rules, terraform=True))
            yield from evidence or [DeploymentFailure(_STOP)]
        end = box.end()
    yield from _unboxed_errors(_TERRAFORM_GUTTER.sub("", output[end:]), rules, terraform=terraform)


def classify_failure(*, stdout: str = "", stderr: str = "", executable: str = "") -> DeploymentFailure:
    """Classify a failed command; an unknown or conflicting failure stops fallback."""
    rules = _rules()
    terraform = Path(executable).name.casefold() in ("terraform", "terraform.exe")
    evidence = list(_output_errors(stderr, rules, terraform=terraform))
    evidence.extend(_output_errors(stdout, rules, terraform=terraform))
    stop = next((item for item in evidence if item.category == _STOP), None)
    if stop is not None:
        return stop
    if evidence and all(item.category == evidence[0].category for item in evidence):
        return evidence[0]
    return DeploymentFailure(_STOP)
