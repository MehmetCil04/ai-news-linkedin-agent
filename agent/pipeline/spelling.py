"""Türkçe yazım şüphesi (hunspell tr_TR sözlüğü, saf Python 'spylls' ile).

Engelleyici değil, uyarıdır: sözlük teknik terimleri ve bazı ekli biçimleri tanımaz. Sonuç tablodaki
'dogrulama' sütununa ve Telegram mesajına "yazım şüphesi: ..." olarak yazılır; karar editörün.
Sözlük yoksa (apt: hunspell-tr) sessizce atlanır. Bilinen yanlış alarmlar config/spell_allow.txt'de.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

from agent.config import ROOT
from agent.pipeline.checks import split_hashtags, tr_lower

log = logging.getLogger(__name__)
DICT_PATH = Path("/usr/share/hunspell/tr_TR")
ALLOW_PATH = ROOT / "config" / "spell_allow.txt"
# Küçük harfle başlayan, kesme işaretsiz Türkçe kelimeler (özel adlar ve ekli özel adlar denetlenmez)
_WORD = re.compile(r"(?<![\w#'’@./-])[a-zçğıöşüâî]{3,}(?![\w'’@/-])")


@lru_cache
def dictionary():
    if not DICT_PATH.with_suffix(".dic").is_file():
        log.info("Türkçe hunspell sözlüğü yok (%s); yazım denetimi atlandı", DICT_PATH)
        return None
    from spylls.hunspell import Dictionary
    return Dictionary.from_files(str(DICT_PATH))


@lru_cache
def allowlist() -> tuple[set[str], tuple[str, ...]]:
    words, prefixes = set(), []
    if ALLOW_PATH.is_file():
        for line in ALLOW_PATH.read_text(encoding="utf-8").splitlines():
            line = tr_lower(line.split("#", 1)[0].strip())
            if line.endswith("*"):
                prefixes.append(line[:-1])
            elif line:
                words.add(line)
    return words, tuple(prefixes)


def suspicious_words(post: str, source: str = "") -> list[str]:
    d = dictionary()
    if d is None:
        return []
    body, _ = split_hashtags(post)
    body = "\n".join(ln for ln in body.splitlines() if not ln.startswith("Kaynak: "))
    in_source = set(_WORD.findall(tr_lower(source)))
    words, prefixes = allowlist()
    out = []
    for w in dict.fromkeys(_WORD.findall(body)):
        if w in in_source or w in words or w.startswith(prefixes):
            continue
        if not d.lookup(w):
            out.append(w)
    return out
