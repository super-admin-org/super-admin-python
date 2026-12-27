"""Keeps passwords and other secrets out of the operation log and the change history."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from .source import is_secret

MASK = "*****-filtered-out-*****"


class Mask:
    """``more`` are words that make a field secret, besides the usual ones."""

    def __init__(self, more: Iterable[str] = ()) -> None:
        self.more = tuple(word.lower() for word in more)

    def secret(self, name: str) -> bool:
        return is_secret(name) or any(word in name.lower() for word in self.more)

    def clean(self, name: str, value: Any) -> Any:
        """The value without secrets, also inside of lists, objects and JSON text."""
        if value in (None, "") or isinstance(value, bool):
            return value
        if self.secret(name):
            return MASK
        if isinstance(value, dict):
            return {key: MASK if key == "value" and value[key] and self.names_secret(value) else self.clean(str(key), one)
                    for key, one in value.items()}
        if isinstance(value, list):
            return [self.clean("", one) for one in value]
        if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
            try:
                found = json.loads(value)
            except (ValueError, RecursionError):
                return value
            cleaned = self.clean("", found)
            return value if cleaned == found else json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
        return value

    def names_secret(self, row: dict[str, Any]) -> bool:
        """Whether the row's ``value`` is a secret, as in a table of settings with a row for ``api_token``."""
        return any(isinstance(row.get(key), str) and self.secret(row[key]) for key in ("name", "key", "slug"))


def masked(value: Any) -> bool:
    """Whether a value is, or holds, a secret that was left out."""
    return MASK in json.dumps(value)


_KEY = r"[\w-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)[\w-]*"
_VALUE = r"(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&\"'}\])]+)"
_SECRETS = (
    (re.compile(rf"([\"']{_KEY}[\"']\s*:\s*){_VALUE}", re.IGNORECASE), rf"\g<1>{MASK}"),
    (re.compile(rf"(\b{_KEY}\s*=\s*){_VALUE}", re.IGNORECASE), rf"\g<1>{MASK}"),
    (re.compile(r"(\bauthorization[\"']?\s*[:=]\s*[\"']?(?:bearer |basic )?)[^\s\"',;]+", re.IGNORECASE), rf"\g<1>{MASK}"),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]*:)[^\s/@]+(?=@)", re.IGNORECASE), rf"\g<1>{MASK}"),
)


def hidden_in(text: str) -> str:
    """Masks the secrets that a text such as a log entry or a statement gives away."""
    for pattern, shown in _SECRETS:
        text = pattern.sub(shown, text)
    return text
