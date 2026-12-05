"""Etkileşim geri bildirimi: CSV okuma, taslağa eşleme, ağırlık önerisi, settings.yaml'a yazma."""

from datetime import UTC, datetime

import pytest
import yaml

from agent.config import CONFIG_PATH
from agent.core.models import Item
from agent.core.store import Store
from agent.pipeline import feedback

W = {"novelty": 0.25, "impact": 0.25, "relevance": 0.25, "clarity": 0.15, "reliability": 0.10}


def aid(n: int) -> str:
    return f"7{n:018d}"


def link(n: int, style: int = 0) -> str:
    return (f"https://www.linkedin.com/feed/update/urn:li:activity:{aid(n)}/",
            f"https://www.linkedin.com/posts/ornek-sirket_yapay-zeka-activity-{aid(n)}-AbCd")[style]


# ---- bağlantı ----
@pytest.mark.parametrize("url", [link(1, 0), link(1, 1), f"urn:li:activity:{aid(1)}",
                                 f"https://www.linkedin.com/feed/update/urn:li:share:{aid(1)}"])
def test_activity_id_from_any_link_style(url):
    assert feedback.activity_id(url) == aid(1)


def test_activity_id_missing():
    assert feedback.activity_id("https://example.com/post/12") is None


# ---- CSV ----
def test_parse_linkedin_export_with_preamble_and_thousands():
    text = ("﻿Gönderi analitiği,,,,\n"
            "Post title,Post link,Impressions,Clicks,Reactions,Comments,Reposts,Engagement rate\n"
            f"Robot,{link(1)},\"1,250\",30,40,5,2,6.1%\n"
            f"Model,{link(2, 1)},800,10,12,1,0,2.9%\n"
            ",,,,,,,\n")
    rows = feedback.parse_csv(text)
    assert [(r.impressions, r.clicks, r.reactions, r.comments, r.reposts) for r in rows] == [
        (1250, 30, 40, 5, 2), (800, 10, 12, 1, 0)]
    assert rows[0].rate == pytest.approx(77 / 1250)


def test_parse_turkish_headers_semicolon():
    text = f"Gönderi bağlantısı;Gösterimler;Tıklamalar;Tepkiler;Yorumlar;Yeniden paylaşımlar\n{link(3)};100;1;2;3;4\n"
    (r,) = feedback.parse_csv(text)
    assert (r.impressions, r.reposts, r.rate) == (100, 4, 0.10)


def test_parse_rejects_unknown_file():
    with pytest.raises(ValueError):
        feedback.parse_csv("a,b\n1,2\n")


def test_zero_impressions_rate():
    assert feedback.Row("x").rate == 0.0


# ---- içe aktarma ve örnekler ----
def published_store(n_posts: int, scores, rates) -> Store:
    """n yayınlanmış post: kriter puanları ve etkileşim oranları verilen."""
    store = Store(":memory:")
    items = [Item(source="t", url=f"https://example.com/{i}", title=f"Haber {i}", reliability=6,
                  published_at=datetime.now(UTC)) for i in range(n_posts)]
    store.add_items(items)
    rows = []
    for i, it in enumerate(items):
        store.update_item(it.id, score_detail=scores(i) | {"reason": "", "model": "m"})
        d = store.add_draft(it.id, 1, "post", [], "m")
        store.update_draft(d, yayin_linki=link(i, i % 2))
        rows.append(feedback.Row(link(i, (i + 1) % 2), impressions=1000, reactions=round(rates(i) * 1000)))
    return store, rows


def test_import_matches_drafts_and_overwrites_same_month():
    store, rows = published_store(3, lambda i: dict(novelty=5, impact=5, relevance=5, clarity=5), lambda i: 0.01)
    rows.append(feedback.Row("https://www.linkedin.com/feed/update/urn:li:activity:7999999999999999999/", 10))
    rows.append(feedback.Row("bağlantı yok", 10))
    stats = feedback.import_rows(store, rows, "2026-11")
    assert stats == {"satir": 5, "eslesen": 3, "eslesmeyen": 1, "bagsiz": 1}
    feedback.import_rows(store, rows[:1], "2026-11")
    assert store.db.execute("SELECT COUNT(*) FROM engagement").fetchone()[0] == 4
    data = feedback.samples(store)
    assert len(data) == 3 and all(s.rate == pytest.approx(0.01) for s in data)
    assert data[0].scores["reliability"] == 6.0


def test_samples_use_latest_month():
    store, rows = published_store(1, lambda i: dict(novelty=5, impact=5, relevance=5, clarity=5), lambda i: 0.01)
    feedback.import_rows(store, rows, "2026-10")
    rows[0].reactions = 50
    feedback.import_rows(store, rows, "2026-11")
    (s,) = feedback.samples(store)
    assert s.rate == pytest.approx(0.05)


# ---- korelasyon ve öneri ----
def test_spearman():
    assert feedback.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1)
    assert feedback.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1)
    assert feedback.spearman([5, 5, 5], [1, 2, 3]) == 0
    assert feedback.spearman([1, 2, 2, 3], [1, 2, 3, 4]) == pytest.approx(0.9487, abs=1e-3)


def novelty_drives_engagement(n=10):
    """Etkileşim yeniliği izliyor, netlikle ters gidiyor, diğerleri sabit."""
    return published_store(
        n, lambda i: dict(novelty=i, impact=5, relevance=5, clarity=10 - i), lambda i: 0.01 + i * 0.002)


def test_propose_moves_weights_in_bounded_steps():
    store, rows = novelty_drives_engagement()
    feedback.import_rows(store, rows, "2026-11")
    p = feedback.propose(W, feedback.samples(store))
    assert p.enough and p.n == 10
    assert p.corr["novelty"] == pytest.approx(1) and p.corr["clarity"] == pytest.approx(-1)
    assert p.new["novelty"] > W["novelty"] and p.new["clarity"] < W["clarity"]
    assert sum(p.new.values()) == pytest.approx(1, abs=1e-9)
    # normalize sonrası bile kriter başına değişim sınırlı kalır
    assert all(abs(p.new[k] - W[k]) <= feedback.MAKS_DEGISIM + 0.01 for k in W)


def test_propose_needs_enough_posts():
    store, rows = novelty_drives_engagement(5)
    feedback.import_rows(store, rows, "2026-11")
    p = feedback.propose(W, feedback.samples(store))
    assert not p.enough and p.new == p.old


def test_report_lists_table_and_posts():
    store, rows = novelty_drives_engagement()
    feedback.import_rows(store, rows, "2026-11")
    data = feedback.samples(store)
    text = feedback.report(feedback.propose(W, data), data, "2026-11")
    assert "| novelty | 0.250 | +1.00 |" in text
    assert text.count("Haber ") == 10


# ---- settings.yaml ----
def test_apply_to_settings_changes_only_weights():
    original = CONFIG_PATH.read_text(encoding="utf-8")
    new = {"novelty": 0.3, "impact": 0.24, "relevance": 0.22, "clarity": 0.14, "reliability": 0.1}
    text = feedback.apply_to_settings(original, new)
    assert yaml.safe_load(text)["scoring"]["weights"] == new
    changed = [(a, b) for a, b in zip(original.splitlines(), text.splitlines()) if a != b]
    assert len(changed) == 4 and len(text.splitlines()) == len(original.splitlines())
    assert "seçilen haberlerde kaynak başına üst sınır" in text  # yorumlar korunur


def test_apply_to_settings_missing_key():
    with pytest.raises(ValueError):
        feedback.apply_to_settings("scoring:\n  weights:\n    novelty: 0.5\n", {"impact": 0.5})


def test_history_is_recorded():
    store = Store(":memory:")
    p = feedback.Proposal(W, W, {k: 0.0 for k in W}, 9, True)
    feedback.record_history(store, "2026-11", p)
    feedback.record_history(store, "2026-12", p)
    import json
    assert [h["month"] for h in json.loads(store.get_meta("weights_history"))] == ["2026-11", "2026-12"]
