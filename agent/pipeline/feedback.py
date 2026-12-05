"""Performans geri bildirimi: yayınlanan postların LinkedIn etkileşimi puanlama ağırlıklarına yansır.

Akış (ayda bir, elle; ayrıntı: docs/etkilesim-geri-bildirimi.md):
  1. LinkedIn sayfa analitiğinden gönderi verisini CSV olarak dışa aktar.
  2. `agent engagement import dosya.csv`  -> postlar yayin_linki ile taslaklara eşlenir, tabloya yazılır.
  3. `agent engagement weights`           -> öneri raporu (out/agirlik-onerisi-YYYY-MM.md), ayar değişmez.
  4. Rapor incelenir; uygunsa `agent engagement weights --apply` settings.yaml'daki ağırlıkları yazar,
     değişiklik git diff ile görülür ve commit edilir.

Kural (bilerek basit ve sınırlı): her kriterin puanı ile etkileşim oranı arasındaki Spearman sıra
korelasyonu r hesaplanır. Yeni ağırlık = eski × (1 + ADIM × r), kriter başına en çok ±MAKS_DEGISIM, sonra
toplam 1'e normalize edilir. En az MIN_POST eşleşen post yoksa öneri yapılmaz. Az veriyle büyük
salınım olmasın diye adım küçük tutuldu; birkaç ayda bir yön belirginleşir.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from agent.core.store import Store, iso, now

CRITERIA = ("novelty", "impact", "relevance", "clarity", "reliability")
ADIM = 0.2
MAKS_DEGISIM = 0.05
MIN_POST = 8

# LinkedIn dışa aktarma başlıkları (İngilizce / Türkçe arayüz) -> alan
COLUMNS = {
    "link": ("post link", "gönderi bağlantısı", "gönderi linki", "yayin_linki", "url", "link"),
    "impressions": ("impressions", "gösterimler", "gösterim"),
    "clicks": ("clicks", "tıklamalar", "tıklama"),
    "reactions": ("reactions", "likes", "tepkiler", "beğeniler"),
    "comments": ("comments", "yorumlar"),
    "reposts": ("reposts", "shares", "yeniden paylaşımlar", "paylaşımlar"),
}

ENGAGEMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS engagement (
    activity_id  TEXT NOT NULL,
    month        TEXT NOT NULL,          -- ölçümün ayı, YYYY-MM
    draft_id     INTEGER,
    link         TEXT NOT NULL,
    impressions  INTEGER NOT NULL DEFAULT 0,
    clicks       INTEGER NOT NULL DEFAULT 0,
    reactions    INTEGER NOT NULL DEFAULT 0,
    comments     INTEGER NOT NULL DEFAULT 0,
    reposts      INTEGER NOT NULL DEFAULT 0,
    imported_at  TEXT NOT NULL,
    PRIMARY KEY (activity_id, month)
);
"""


def ensure_table(store: Store) -> None:
    with store.db:
        store.db.executescript(ENGAGEMENT_SCHEMA)


def activity_id(url: str) -> str | None:
    """LinkedIn gönderi bağlantısındaki 19 haneli etkinlik numarası (urn:li:activity:..., /posts/...-activity-...,
    /feed/update/urn:li:share:...). Aynı post farklı biçimlerde yazılsa da eşleşir."""
    m = re.search(r"(?:activity|share|ugcPost)[:\-](\d{15,20})", url or "")
    return m.group(1) if m else None


def _num(v: str) -> int:
    v = (v or "").strip().replace(".", "").replace(",", "").replace(" ", "").replace(" ", "")
    try:
        return int(float(v))
    except ValueError:
        return 0


@dataclass
class Row:
    link: str
    impressions: int = 0
    clicks: int = 0
    reactions: int = 0
    comments: int = 0
    reposts: int = 0

    @property
    def rate(self) -> float:
        """LinkedIn'in tanımına yakın etkileşim oranı: (tıklama + tepki + yorum + paylaşım) / gösterim."""
        if self.impressions <= 0:
            return 0.0
        return (self.clicks + self.reactions + self.comments + self.reposts) / self.impressions


def parse_csv(text: str) -> list[Row]:
    """LinkedIn dışa aktarmasından (CSV) satırlar. Başlık satırı ilk satırda olmak zorunda değil:
    LinkedIn dosyanın başına açıklama satırı koyabiliyor, bağlantı sütunu olan ilk satır başlık sayılır."""
    text = text.lstrip(chr(0xFEFF))  # Excel'in kaydettiği BOM
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    head_i, mapping = None, {}
    for i, r in enumerate(rows[:20]):
        names = [c.strip().lower() for c in r]
        found = {f: names.index(a) for f, alts in COLUMNS.items() for a in alts if a in names}
        if "link" in found and "impressions" in found:
            head_i, mapping = i, found
            break
    if head_i is None:
        raise ValueError("CSV'de gönderi bağlantısı ve gösterim sütunları bulunamadı")
    out = []
    for r in rows[head_i + 1:]:
        if len(r) <= mapping["link"] or not r[mapping["link"]].strip():
            continue
        vals = {f: _num(r[i]) for f, i in mapping.items() if f != "link" and i < len(r)}
        out.append(Row(link=r[mapping["link"]].strip(), **vals))
    return out


def import_rows(store: Store, rows: list[Row], month: str | None = None) -> dict:
    """Satırları kaydeder; yayin_linki aynı LinkedIn gönderisine işaret eden taslağa bağlar.
    Aynı ay için tekrar içe aktarma eski değerlerin üstüne yazar."""
    ensure_table(store)
    month = month or date.today().strftime("%Y-%m")
    drafts = {}
    for d in store.db.execute("SELECT id, yayin_linki FROM drafts WHERE yayin_linki IS NOT NULL AND yayin_linki != ''"):
        aid = activity_id(d["yayin_linki"])
        if aid:
            drafts[aid] = d["id"]
    stats = {"satir": len(rows), "eslesen": 0, "eslesmeyen": 0, "bagsiz": 0}
    ts = iso(now())
    with store.db:
        for r in rows:
            aid = activity_id(r.link)
            if not aid:
                stats["bagsiz"] += 1
                continue
            did = drafts.get(aid)
            stats["eslesen" if did else "eslesmeyen"] += 1
            store.db.execute(
                "INSERT INTO engagement(activity_id, month, draft_id, link, impressions, clicks, reactions, comments,"
                " reposts, imported_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(activity_id, month) DO UPDATE SET"
                " draft_id=excluded.draft_id, link=excluded.link, impressions=excluded.impressions,"
                " clicks=excluded.clicks, reactions=excluded.reactions, comments=excluded.comments,"
                " reposts=excluded.reposts, imported_at=excluded.imported_at",
                (aid, month, did, r.link, r.impressions, r.clicks, r.reactions, r.comments, r.reposts, ts),
            )
    return stats


@dataclass
class Sample:
    draft_id: int
    title: str
    scores: dict[str, float]
    rate: float
    impressions: int


def samples(store: Store) -> list[Sample]:
    """Eşleşmiş her post için: kriter puanları (taslağın haberinden) ve en son ayın etkileşim oranı."""
    ensure_table(store)
    q = """
    SELECT e.*, d.item_id, i.title, i.score_detail, i.reliability FROM engagement e
    JOIN drafts d ON d.id = e.draft_id JOIN items i ON i.id = d.item_id
    WHERE e.month = (SELECT MAX(month) FROM engagement e2 WHERE e2.activity_id = e.activity_id)
    """
    out = []
    for r in store.db.execute(q):
        detail = json.loads(r["score_detail"] or "{}")
        if not all(k in detail for k in CRITERIA[:-1]):
            continue
        scores = {k: float(detail[k]) for k in CRITERIA[:-1]} | {"reliability": float(r["reliability"])}
        row = Row(r["link"], r["impressions"], r["clicks"], r["reactions"], r["comments"], r["reposts"])
        if row.impressions <= 0:
            continue
        out.append(Sample(r["draft_id"], r["title"], scores, row.rate, row.impressions))
    return out


def _ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1  # eşit değerlere ortalama sıra
        i = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float:
    """Sıra korelasyonu (-1..1). Bir taraf sabitse 0."""
    if len(xs) < 2:
        return 0.0
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    return 0.0 if vx == 0 or vy == 0 else cov / (vx * vy) ** 0.5


@dataclass
class Proposal:
    old: dict[str, float]
    new: dict[str, float]
    corr: dict[str, float]
    n: int
    enough: bool


def propose(weights: dict[str, float], data: list[Sample], *, step: float = ADIM,
            max_change: float = MAKS_DEGISIM, min_posts: int = MIN_POST) -> Proposal:
    rates = [s.rate for s in data]
    corr = {k: round(spearman([s.scores[k] for s in data], rates), 3) for k in CRITERIA}
    old = {k: float(weights.get(k, 0)) for k in CRITERIA}
    if len(data) < min_posts:
        return Proposal(old, dict(old), corr, len(data), False)
    raw = {}
    for k in CRITERIA:
        target = old[k] * (1 + step * corr[k])
        raw[k] = max(0.0, min(old[k] + max_change, max(old[k] - max_change, target)))
    total = sum(raw.values()) or 1.0
    new = {k: round(v / total, 3) for k, v in raw.items()}
    # yuvarlama farkını en büyük ağırlığa ekle: toplam tam 1 olsun
    diff = round(1 - sum(new.values()), 3)
    if diff:
        top = max(new, key=new.get)
        new[top] = round(new[top] + diff, 3)
    return Proposal(old, new, corr, len(data), True)


def report(p: Proposal, data: list[Sample], month: str) -> str:
    lines = [f"# Puanlama ağırlığı önerisi — {month}", "",
             f"Eşleşen yayınlanmış post: **{p.n}** (öneri için en az {MIN_POST}).", ""]
    if not p.enough:
        lines += ["Veri yetersiz: ağırlıklar değişmeden kalır. Sonraki aylarda veri biriktikçe öneri yapılır.", ""]
    lines += ["| kriter | şimdiki | etkileşimle sıra korelasyonu | önerilen | fark |", "|---|---|---|---|---|"]
    for k in CRITERIA:
        d = p.new[k] - p.old[k]
        lines.append(f"| {k} | {p.old[k]:.3f} | {p.corr[k]:+.2f} | {p.new[k]:.3f} | {d:+.3f} |")
    lines += ["", f"Kural: yeni = eski × (1 + {ADIM} × r), kriter başına en çok ±{MAKS_DEGISIM}, toplam 1'e normalize.",
              "Korelasyon nedensellik değildir: az postla tek bir viral gönderi sonucu çeker. Uygulamadan önce",
              "aşağıdaki listeye bak; uygunsa `agent engagement weights --apply` ile settings.yaml'a yaz.", "",
              "## Postlar (etkileşim oranına göre)", "",
              "| oran | gösterim | " + " | ".join(CRITERIA) + " | başlık |",
              "|---|---|" + "---|" * len(CRITERIA) + "---|"]
    for s in sorted(data, key=lambda s: s.rate, reverse=True):
        lines.append(f"| {s.rate:.2%} | {s.impressions} | " + " | ".join(f"{s.scores[k]:.1f}" for k in CRITERIA)
                     + f" | {s.title[:70]} |")
    return "\n".join(lines) + "\n"


def apply_to_settings(text: str, new: dict[str, float]) -> str:
    """settings.yaml metninde yalnızca scoring.weights altındaki değerleri değiştirir (yorumlar kalır)."""
    lines = text.splitlines(keepends=True)
    in_scoring = in_weights = False
    indent = None
    done = set()
    for i, ln in enumerate(lines):
        if re.match(r"^\S", ln):
            in_scoring = ln.startswith("scoring:")
            in_weights = False
            continue
        if in_scoring and re.match(r"^\s+weights:\s*(#.*)?$", ln):
            in_weights = True
            indent = None
            continue
        if in_weights:
            m = re.match(r"^(\s+)(\w+):(\s*)([0-9.]+)(.*)$", ln.rstrip("\r\n"))
            if not m:
                if ln.strip() and not ln.strip().startswith("#"):
                    in_weights = False
                continue
            if indent is None:
                indent = m.group(1)
            if m.group(1) != indent:
                in_weights = False
                continue
            key = m.group(2)
            if key in new and abs(float(m.group(4)) - new[key]) < 5e-4:
                done.add(key)  # değer aynı: satırın yazımı korunur
            elif key in new:
                end = ln[len(ln.rstrip("\r\n")):]
                value = f"{new[key]:.3f}".rstrip("0").rstrip(".") or "0"
                lines[i] = f"{m.group(1)}{key}:{m.group(3) or ' '}{value}{m.group(5)}{end}"
                done.add(key)
    missing = set(new) - done
    if missing:
        raise ValueError("settings.yaml'da scoring.weights altında bulunamadı: " + ", ".join(sorted(missing)))
    return "".join(lines)


def record_history(store: Store, month: str, p: Proposal) -> None:
    hist = json.loads(store.get_meta("weights_history") or "[]")
    hist.append({"month": month, "n": p.n, "old": p.old, "new": p.new, "corr": p.corr, "applied_at": iso(now())})
    store.set_meta("weights_history", json.dumps(hist))


def write_report(out_dir: Path, month: str, text: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"agirlik-onerisi-{month}.md"
    path.write_text(text, encoding="utf-8")
    return path
