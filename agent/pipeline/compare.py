"""Model seçim testi (PLAN.md 9.2): aynı haberleri birden çok modele yazdırır,
kod kontrollerinden geçirir ve sonuçları yan yana bir dosyaya yazar.

Düzeltme döngüsü çalıştırılmaz; modelin ilk denemedeki ham kalitesi ölçülür.
Her model kendi iş parçacığında çalışır (farklı sağlayıcıların hız sınırları ayrı).
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from agent.config import OUT_DIR, Settings
from agent.core.store import Store
from agent.llm.client import LLM, QuotaExceeded
from agent.pipeline.checks import check_post, word_count, split_hashtags
from agent.pipeline.enrich import source_text
from agent.pipeline.write import DraftOut, add_link, clean_post, post_link, write_prompt
from agent.sources.base import http_client

log = logging.getLogger(__name__)


@dataclass
class Sample:
    item_id: str
    model: str
    title: str = ""
    post: str = ""
    errors: list[str] = field(default_factory=list)
    failure: str = ""
    seconds: float = 0


def ensure_content(store: Store, s: Settings, item_ids: list[str]) -> list:
    rows = []
    with http_client(timeout=s.enrich.timeout) as client:
        for item_id in item_ids:
            row = store.item(item_id)
            if row is None:
                raise ValueError(f"haber bulunamadı: {item_id}")
            if not row["content"]:
                text = source_text(client, row)
                store.update_item(item_id, content=text[: s.enrich.max_chars])
                row = store.item(item_id)
            rows.append(row)
    return rows


def run_compare(store: Store, s: Settings, llm: LLM, item_ids: list[str], models: list[str]) -> Path:
    rows = ensure_content(store, s, item_ids)
    prompts = {r["id"]: write_prompt(s, r) for r in rows}
    left = llm.prime_quota()
    need = len(rows) * len([m for m in models if m.endswith(":free")])
    if left is not None and left < need:
        log.warning("kalan ücretsiz istek (%d) gereken sayıdan (%d) az; son denemeler yapılamayabilir", left, need)

    def one_model(model: str) -> list[Sample]:
        out = []
        for row in rows:
            sample = Sample(row["id"], model)
            t0 = time.monotonic()
            try:
                res = llm.complete("write", [{"role": "user", "content": prompts[row["id"]]}],
                                   schema=DraftOut, temperature=0.6, only=model)
                body = clean_post(res.data.post)
                sample.title = res.data.baslik.strip()
                sample.errors = check_post(body, row["content"], s.writing, title=sample.title)
                sample.post = add_link(body, post_link(row))
            except QuotaExceeded as e:
                sample.failure = f"kota: {e}"
                out.append(sample)
                break
            except Exception as e:
                sample.failure = str(e)[:300]
            sample.seconds = time.monotonic() - t0
            out.append(sample)
            log.info("%s · %s → %s", model, row["title"][:40],
                     sample.failure[:60] or (f"{len(sample.errors)} hata" if sample.errors else "geçti"))
        return out

    with ThreadPoolExecutor(max_workers=len(models)) as pool:
        results = [smp for batch in pool.map(one_model, models) for smp in batch]
    return write_report(rows, models, results)


def write_report(rows, models: list[str], results: list[Sample]) -> Path:
    by = {(r.item_id, r.model): r for r in results}
    lines = [f"# Model karşılaştırması — {datetime.now():%Y-%m-%d %H:%M}", "",
             "Düzeltme döngüsü yok: modelin ilk denemesi. Türkçe kalitesini sen puanla (1–5).", "",
             "| Model | Yazılan | Kontrolden geçen | Ort. süre | Türkçe (1–5) |", "|---|---|---|---|---|"]
    for m in models:
        mine = [by[(r["id"], m)] for r in rows if (r["id"], m) in by]
        ok = [x for x in mine if not x.failure]
        clean = [x for x in ok if not x.errors]
        avg = sum(x.seconds for x in ok) / len(ok) if ok else 0
        lines.append(f"| {m} | {len(ok)}/{len(rows)} | {len(clean)}/{len(rows)} | {avg:.0f} sn | |")
    for r in rows:
        lines += ["", f"## {r['title']}", f"{r['url']}", ""]
        for m in models:
            smp = by.get((r["id"], m))
            lines += [f"### {m}", ""]
            if smp is None or smp.failure:
                lines += [f"**Yazamadı:** {smp.failure if smp else 'denenmedi'}", ""]
                continue
            body, _ = split_hashtags(smp.post)
            status = "✓ kontrolden geçti" if not smp.errors else "✗ " + " | ".join(smp.errors)
            lines += [f"{status} · {word_count(body)} kelime · {smp.seconds:.0f} sn", "",
                      f"**Başlık:** {smp.title}", "", "```text", smp.post, "```", ""]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"karsilastirma-{datetime.now():%Y%m%d-%H%M}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
