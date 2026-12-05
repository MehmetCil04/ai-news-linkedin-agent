"""Model yanıtından JSON ayıklama.

Ücretsiz modeller JSON'u sık sık ```json bloğu, açıklama metni, <think> bölümü
ya da sondaki virgülle birlikte döndürür; burada bunlar temizlenir.
"""

from __future__ import annotations

import json
import re
from typing import Any

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


class JSONExtractError(ValueError):
    pass


def extract_json(text: str) -> Any:
    text = _THINK.sub("", text or "").strip()
    candidates = [m.group(1) for m in _FENCE.finditer(text)] + [text]
    for cand in candidates:
        block = _first_balanced(cand)
        if block is None:
            continue
        for attempt in (block, _TRAILING_COMMA.sub(r"\1", block)):
            try:
                return json.loads(attempt)
            except json.JSONDecodeError:
                pass
    raise JSONExtractError("yanıtta geçerli JSON bulunamadı")


def _first_balanced(s: str) -> str | None:
    """İlk { veya [ ile başlayan, dengeli kapanan bloğu döner (string içlerini sayar)."""
    start = next((i for i, c in enumerate(s) if c in "{["), None)
    if start is None:
        return None
    stack: list[str] = []
    in_str = esc = False
    for i in range(start, len(s)):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c in "{[":
            stack.append("}" if c == "{" else "]")
        elif c in "}]":
            if not stack or stack.pop() != c:
                return None
            if not stack:
                return s[start:i + 1]
    return None
