"""Taslak için kod kontrolleri (model kullanmaz).

Her hata Türkçe bir cümle olarak döner; aynı cümleler yeniden yazım isteğinde
modele geri verilir.
"""

from __future__ import annotations

import re

from agent.config import WritingCfg

_HASHTAG = re.compile(r"#[\wçğıöşüÇĞİÖŞÜ]+", re.U)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# Çince/Japonca/Korece, Kiril, Arap, Yunan, Tay, Devanagari
_FOREIGN = re.compile(r"[\u0370-\u03ff\u0400-\u04ff\u0600-\u06ff\u0900-\u097f\u0e00-\u0e7f"
                      r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef]+")
SMALL_INT = 10  # "four tasks" → "4 görev" gibi yazıyla geçen küçük sayılar serbest
# Türkçe metne sızan İngilizce: işlev kelimeleri ve -ly zarfları (terimler serbest).
_ENGLISH = re.compile(r"(?<![\w#-])(the|and|of|with|for|is|are|was|were|this|that|which|possible|"
                      r"[a-z]{3,}ly)(?![\w'’-])", re.I)
_PAREN = re.compile(r"\([^()]*\)")    # "uç cihazlar (edge deployment)": parantez içi terim serbest
# Büyük harfle yazılmış adlar ("Pack the Ball" görevi, "Physical AI Toolchain for Robotics") serbest
_NAME = re.compile(r"\b[A-Z][\w-]*(?:\s+(?:the|of|and|for|with|[A-Z0-9][\w-]*))*\s+[A-Z0-9][\w-]*")
_QUOTED = re.compile(r"[\"“][^\"”]*[\"”]")
BULLET = "•"
_BULLET_LINE = re.compile(r"^\s*[•\-–▪*]\s+")
_SENTENCE_END = re.compile(r"[.!?…](?=[\s\"”’)]|$)")
# Cümle sonundaki "-abilir/-ebilir" yüklemi (Türkçede yüklem sonda); "ölçülebilir ve" gibi sıfatlar sayılmaz.
_HEDGE = re.compile(r"\w+[ae]bil(?:ir|ecek)(?:ler)?(?:dir)?(?=\s*(?:[.!?;:]|$))", re.U)
COMMENT_START = "bizce"            # yorum paragrafı böyle başlar
OLD_COMMENT_LABEL = "bizim yorumumuz"  # eski etiket; artık yazılmıyor


def split_hashtags(post: str) -> tuple[str, str]:
    """(gövde, son satırdaki hashtag'ler) — son satır yalnızca hashtag'lerden oluşuyorsa."""
    lines = post.strip().splitlines()
    if lines and _HASHTAG.sub("", lines[-1]).strip() == "" and _HASHTAG.search(lines[-1]):
        return "\n".join(lines[:-1]).strip(), lines[-1].strip()
    return post.strip(), ""


def tr_lower(text: str) -> str:
    return text.replace("I", "ı").replace("İ", "i").lower()


def paragraphs(body: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


def bullet_lines(body: str) -> list[str]:
    return [ln for ln in body.splitlines() if _BULLET_LINE.match(ln)]


def english_words(text: str) -> list[str]:
    text = _NAME.sub("", _QUOTED.sub("", _PAREN.sub("", text)))
    return list(dict.fromkeys(m.lower() for m in _ENGLISH.findall(text)))


def tag_allowed(tag: str, body: str, pool: list[str]) -> bool:
    """Havuzdaki etiketler ya da postta adı geçen şirket/ürün etiketleri (#NVIDIA)."""
    name = tag.lstrip("#")
    if tr_lower(name) in {tr_lower(t.lstrip("#")) for t in pool}:
        return True
    squashed = re.sub(r"[\s\-.']", "", tr_lower(body))
    return len(name) >= 3 and tr_lower(name) in squashed


def word_count(text: str) -> int:
    return len(re.findall(r"\w[\w'’.,%-]*", text, re.U))


def number_values(token: str) -> set[float]:
    """'1.000' → {1.0, 1000.0}; '62,5' → {62.5}; ayraç belirsizliğinde iki yorum da.
    Binlik ayraç yorumu yalnızca 3 haneli gruplarda geçerli."""
    out = set()
    for dec in (".", ","):
        thou = "," if dec == "." else "."
        whole, _, frac = token.partition(dec)
        groups = whole.split(thou)
        if frac and dec in frac:
            continue
        if len(groups) > 1 and not all(len(g) == 3 for g in groups[1:]):
            continue
        try:
            out.add(float("".join(groups) + ("." + frac if frac else "")))
        except ValueError:
            pass
    return out


def unsupported_numbers(text: str, source: str) -> list[str]:
    source_values: set[float] = set()
    for tok in _NUMBER.findall(source):
        source_values |= number_values(tok)
    missing = []
    for tok in _NUMBER.findall(text):
        values = number_values(tok)
        if any(v.is_integer() and 0 <= v <= SMALL_INT for v in values):
            continue
        if not values & source_values and tok not in missing:
            missing.append(tok)
    return missing


def check_title(title: str, w: WritingCfg) -> list[str]:
    errors = []
    title = title.strip()
    if not title:
        return ["Türkçe başlık (baslik) boş; kısa bir Türkçe başlık yaz."]
    if len(title) > w.max_title_chars:
        errors.append(f"Başlık {len(title)} karakter; en fazla {w.max_title_chars} olmalı.")
    english = english_words(title)
    if english:
        errors.append(f"Başlık Türkçe olmalı; İngilizce kelimeler var: {', '.join(english)}.")
    if "#" in title or re.search(r"https?://", title):
        errors.append("Başlıkta hashtag ya da link olmamalı.")
    return errors


def check_structure(body: str, w: WritingCfg) -> list[str]:
    """Post iskeleti: kanca satırı, madde listesi, kısa paragraflar, 'Bizce' yorumu, kapanış sorusu."""
    errors = []
    lines = [ln for ln in body.splitlines() if ln.strip()]
    if lines and len(lines[0]) > w.max_first_line_chars:
        errors.append(f"İlk satır (kanca) {len(lines[0])} karakter; en fazla {w.max_first_line_chars} "
                      "karakterlik tek, çarpıcı bir cümle olmalı.")

    lo, hi = w.list_items
    items = bullet_lines(body)
    if not lo <= len(items) <= hi:
        errors.append(f"Madde listesi {len(items)} madde; {lo}–{hi} madde olmalı. Ana bileşenleri ya da "
                      f"öne çıkan noktaları her biri ayrı satırda, '{BULLET} ' ile başlayan maddeler olarak yaz.")
    elif any(not ln.lstrip().startswith(BULLET) for ln in items):
        errors.append(f"Maddeler '{BULLET} ' işaretiyle başlamalı.")

    for para in paragraphs(body):
        text = " ".join(ln for ln in para.splitlines() if not _BULLET_LINE.match(ln))
        n = len(_SENTENCE_END.findall(text))
        if n > w.max_paragraph_sentences:
            errors.append(f"Bir paragraf {n} cümle (\"{text[:40]}…\"); paragraflar en fazla "
                          f"{w.max_paragraph_sentences} cümle olmalı, böl ya da maddeye çevir.")

    if any(tr_lower(p).startswith(OLD_COMMENT_LABEL) for p in paragraphs(body)):
        errors.append("\"Bizim yorumumuz:\" etiketi yazma; yorum paragrafı doğrudan \"Bizce\" ile başlasın.")
    comment = next((p for p in paragraphs(body) if tr_lower(p).startswith(COMMENT_START)), None)
    if comment is None:
        errors.append("\"Bizce\" ile başlayan bir yorum paragrafı yok (şirketin net görüşü, 1–2 cümle).")
    else:
        hedges = _HEDGE.findall(comment)
        if len(hedges) > w.max_hedges_in_comment:
            errors.append(f"Yorum paragrafı çekingen ({', '.join(hedges)}); net bir görüş bildir, "
                          f"en fazla {w.max_hedges_in_comment} kez '-abilir/-ebilir' kullan.")

    last = paragraphs(body)[-1] if body.strip() else ""
    if not last.rstrip().endswith("?"):
        errors.append("Post, okuru tartışmaya davet eden tek bir soruyla bitmeli (hashtag'lerden önceki son satır).")
    return errors


def check_post(post: str, source: str, w: WritingCfg, title: str | None = None) -> list[str]:
    errors: list[str] = []
    body, tags_line = split_hashtags(post)

    n = word_count(body)
    if not w.min_words <= n <= w.max_words:
        errors.append(f"Uzunluk {n} kelime; {w.min_words}–{w.max_words} kelime arasında olmalı.")

    all_tags = _HASHTAG.findall(post)
    if not w.min_hashtags <= len(all_tags) <= w.max_hashtags:
        errors.append(f"{len(all_tags)} hashtag var; {w.min_hashtags}–{w.max_hashtags} hashtag olmalı.")
    if _HASHTAG.search(body):
        errors.append("Hashtag'ler metnin içinde; hepsi yalnızca son satırda olmalı.")
    if w.hashtags:
        bad = [t for t in _HASHTAG.findall(tags_line) if not tag_allowed(t, body, w.hashtags)]
        if bad:
            errors.append(f"Havuzda olmayan hashtag: {' '.join(bad)}. Yalnızca listedeki etiketleri ya da "
                          "postta adı geçen şirket/ürün adlarını kullan.")

    low = tr_lower(body)
    banned = [b for b in w.banned_words if re.search(rf"(?<!\w){re.escape(tr_lower(b))}", low)]
    if banned:
        errors.append(f"Yasaklı ifade kullanılmış: {', '.join(banned)}.")

    calques = [(k, v) for k, v in w.calques.items() if re.search(rf"(?<!\w){re.escape(tr_lower(k))}", low)]
    if calques:
        errors.append("Yanlış ya da çeviri kokan ifade: " + "; ".join(f"\"{k}\" → {v}" for k, v in calques) + ".")

    # Kaynakta da geçen semboller (π0.5, µm gibi model/birim adları) serbest.
    foreign = [f for f in _FOREIGN.findall(post) if f not in source]
    if foreign:
        errors.append(f"Türkçe olmayan karakterler var: {' '.join(dict.fromkeys(foreign))}. Yalnızca Türkçe yaz.")

    english = english_words(body)
    if english:
        errors.append(f"Türkçe metne İngilizce kelimeler karışmış: {', '.join(english)}. İngilizce terimi "
                      "gerekirse yalnızca Türkçe karşılığından sonra parantez içinde ver.")

    if "[" in body or "]" in body:
        errors.append("Köşeli parantez kalıntısı var; köşeli parantez kullanma.")

    if re.search(r"https?://", body):
        errors.append("Metinde link var; link yazma, otomatik eklenecek.")

    missing = unsupported_numbers(body, source)
    if missing:
        errors.append(f"Kaynakta geçmeyen sayılar: {', '.join(missing)}. Kaynakta olmayan ya da "
                      "senin hesapladığın sayıları kullanma.")

    errors += check_structure(body, w)
    if title is not None:
        errors += check_title(title, w)
    return errors
