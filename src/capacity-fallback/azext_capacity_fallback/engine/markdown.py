"""Shared safe Markdown formatting helpers."""

import html
import re


_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>])")


def escape_markdown(value: object) -> str:
    """Escape one-line text for insertion into Markdown content or table cells."""
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    text = html.escape(text, quote=False)
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)
