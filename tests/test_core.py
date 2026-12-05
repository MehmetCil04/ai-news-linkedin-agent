import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.config import SourceCfg, get_settings
from agent.core.models import Item, Status, normalize_url
from agent.core.store import Store
from agent.llm.client import LLM, AllModelsFailed
from agent.llm.jsonparse import JSONExtractError, extract_json
from agent.pipeline.filter import run_filter
from agent.pipeline.score import ScoreRow
from agent.pipeline.write import add_link
from agent.sources import hackernews, hf_papers

FIX = Path(__file__).parent / "fixtures"


# ---- URL ----
@pytest.mark.parametrize("raw,expected", [
    ("https://www.Example.com/a/?utm_source=x&id=3#top", "https://example.com/a?id=3"),
    ("http://arxiv.org/abs/2609.39601v2", "https://arxiv.org/abs/2609.39601"),
    ("https://arxiv.org/pdf/2609.39601v1.pdf", "https://arxiv.org/abs/2609.39601"),
    ("https://example.com/", "https://example.com/"),
])
def test_normalize_url(raw, expected):
    assert normalize_url(raw) == expected


def test_same_paper_same_id():
    a = Item(source="x", url="https://arxiv.org/abs/2609.39601v1", title="t", published_at=datetime.now(UTC))
    b = Item(source="y", url="https://arxiv.org/pdf/2609.39601v3.pdf", title="t", published_at=datetime.now(UTC))
    assert a.id == b.id


# ---- kaynaklar ----
def test_hf_parse_fixture():
    items = hf_papers.parse(json.loads((FIX / "hf_daily_papers.json").read_text()), SourceCfg(reliability=8))
    assert len(items) > 10
    for it in items:
        assert it.title and it.summary and it.url.startswith("https://arxiv.org/abs/")
        assert it.kind == "paper" and it.reliability == 8
        # tarih = HF'te öne çıktığı gün, arXiv tarihi değil
        assert it.published_at.date().isoformat() == "2026-10-13"


def test_hn_parse_fixture():
    items = hackernews.parse(json.loads((FIX / "hn_search.json").read_text()), SourceCfg())
    assert items
    for it in items:
        assert it.title and it.url.startswith("https://") and it.signal >= 100
        assert it.extra["needs_ai_keyword"] and it.extra["hn_url"]


# ---- ön eleme ----
def _item(title, url, source="hackernews", signal=100, days=1, summary=""):
    return Item(source=source, url=url, title=title, summary=summary, signal=signal,
                published_at=datetime.now(UTC) - timedelta(days=days),
                extra={"needs_ai_keyword": source == "hackernews"})


def test_filter_rules():
    store = Store(":memory:")
    store.add_items([
        _item("New LLM beats GPT on reasoning", "https://a.com/1", signal=300),
        _item("New LLM beats GPT on reasoning!", "https://b.com/2", signal=100),   # tekrar
        _item("Show HN: my sourdough recipe", "https://c.com/3"),                  # anahtar kelime yok
        _item("Machine vision for defect inspection", "https://d.com/4", days=30),  # eski
        _item("Robot arm learns factory assembly", "https://e.com/5"),
    ])
    stats = run_filter(store, get_settings(), run_id=1)
    kept = {r["url"] for r in store.items(Status.FILTERED, 1)}
    assert kept == {"https://a.com/1", "https://e.com/5"}
    assert stats["tekrar"] == 1 and stats["anahtar_kelime_yok"] == 1 and stats["eski"] == 1


def test_filter_skips_previously_processed_titles():
    store = Store(":memory:")
    store.add_items([_item("Robot arm learns factory assembly", "https://e.com/5")])
    run_filter(store, get_settings(), run_id=1)
    store.add_items([_item("Robot arm learns factory assembly tasks", "https://other.com/x")])
    stats = run_filter(store, get_settings(), run_id=2)
    assert stats.get("daha_once_islendi") == 1 and not store.items(Status.FILTERED, 2)


def test_ai_keyword_not_matching_inside_words():
    store = Store(":memory:")
    store.add_items([_item("Said the chairman about rain", "https://x.com/1")])  # "ai" kelime içinde
    run_filter(store, get_settings(), run_id=1)
    assert not store.items(Status.FILTERED, 1)


# ---- JSON ----
def test_extract_json_variants():
    assert extract_json('Tabii!\n```json\n[{"i": 1, "a": "x"},]\n```') == [{"i": 1, "a": "x"}]
    assert extract_json('<think>{bozuk</think> sonuç: {"post": "a } b", "claims": []} bitti') == {
        "post": "a } b", "claims": []}
    with pytest.raises(JSONExtractError):
        extract_json("JSON yok")


# ---- LLM yedek model ----
def _fake_llm(behaviour):
    s = get_settings()
    cfg = s.llm.model_copy(update={"roles": {"score": ["a/bad:free", "b/good:free"]}})
    llm = LLM(cfg, "test-key", Store(":memory:"))
    llm._free_checked = True  # testte OpenRouter'a gitme; yerel sayaç kullanılır

    def create(model, messages, **kw):
        out = behaviour(model, messages)
        if isinstance(out, Exception):
            raise out
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=out))],
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))

    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return llm


def test_llm_falls_back_to_next_model():
    llm = _fake_llm(lambda m, _: RuntimeError("down") if m.startswith("a/") else
                    '[{"i":1,"novelty":5,"impact":5,"relevance":5,"clarity":5}]')
    res = llm.complete("score", [{"role": "user", "content": "x"}], schema=list[ScoreRow])
    assert res.model == "b/good:free" and res.data[0].novelty == 5
    assert llm.store.llm_calls_since(datetime(2000, 1, 1, tzinfo=UTC)) == 2


def test_llm_repairs_bad_json_once():
    calls = []

    def behaviour(model, messages):
        calls.append(model)
        return "bozuk" if len(messages) == 1 else '[{"i":1,"novelty":1,"impact":1,"relevance":1,"clarity":1}]'

    res = _fake_llm(behaviour).complete("score", [{"role": "user", "content": "x"}], schema=list[ScoreRow])
    assert calls == ["a/bad:free", "a/bad:free"] and res.data[0].i == 1


def test_llm_all_models_fail():
    llm = _fake_llm(lambda m, _: RuntimeError("down"))
    with pytest.raises(AllModelsFailed):
        llm.complete("score", [{"role": "user", "content": "x"}])


# ---- Claude Code arka ucu ----
def _claude_llm(monkeypatch, outputs, roles):
    """subprocess.run'ı taklit eder; outputs sırayla (stdout dict | Exception) döner."""
    from agent.llm import client

    s = get_settings()
    llm = LLM(s.llm.model_copy(update={"roles": roles}), "test-key", Store(":memory:"))
    llm._free_checked = True
    calls = []

    def run(cmd, input, **kw):
        calls.append((cmd, input))
        out = outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")

    monkeypatch.setattr(client.subprocess, "run", run)
    return llm, calls


def test_claude_cli_returns_validated_json(monkeypatch):
    llm, calls = _claude_llm(monkeypatch, [{
        "is_error": False, "result": '[{"i":1,"novelty":7,"impact":5,"relevance":5,"clarity":5}]',
        "usage": {"input_tokens": 3, "cache_read_input_tokens": 10, "output_tokens": 20}}],
        {"score": ["claude/sonnet"]})
    res = llm.complete("score", [{"role": "user", "content": "puanla"}], schema=list[ScoreRow])
    assert res.model == "claude/sonnet" and res.data[0].novelty == 7
    cmd, prompt = calls[0]
    assert cmd[cmd.index("--model") + 1] == "sonnet" and cmd[cmd.index("--tools") + 1] == ""
    assert prompt == "puanla"


def test_claude_cli_flattens_repair_turns(monkeypatch):
    llm, calls = _claude_llm(monkeypatch, [
        {"is_error": False, "result": "bozuk"},
        {"is_error": False, "result": '[{"i":1,"novelty":1,"impact":1,"relevance":1,"clarity":1}]'}],
        {"score": ["claude/sonnet"]})
    llm.complete("score", [{"role": "user", "content": "puanla"}], schema=list[ScoreRow])
    repair = calls[1][1]
    assert "<kullanici>\npuanla" in repair and "<asistan>\nbozuk" in repair


def test_claude_limit_falls_back_and_skips_claude_afterwards(monkeypatch):
    llm, calls = _claude_llm(monkeypatch, [
        {"is_error": True, "result": "Claude AI usage limit reached|1760000000"}],
        {"score": ["claude/sonnet", "b/good:free"]})
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
                                            usage=None))))
    assert llm.complete("score", [{"role": "user", "content": "x"}]).model == "b/good:free"
    assert "claude/sonnet" in llm.unhealthy
    assert llm.complete("score", [{"role": "user", "content": "x"}]).model == "b/good:free"
    assert len(calls) == 1   # limit dolunca Claude bir daha çağrılmaz


def test_openrouter_key_required_only_for_openrouter_models():
    from agent.llm.client import LLMError

    s = get_settings()
    LLM(s.llm.model_copy(update={"roles": {"score": ["claude/sonnet"]}}), "", Store(":memory:"))
    with pytest.raises(LLMError):
        LLM(s.llm.model_copy(update={"roles": {"score": ["a/x:free"]}}), "", Store(":memory:"))


def test_health_check_first_ok_skips_fallbacks():
    calls = []

    def behaviour(model, messages):
        calls.append(model)
        return RuntimeError("down") if model.startswith("a/") else "OK"

    llm = _fake_llm(behaviour)   # score: a/bad → b/good
    llm.cfg = llm.cfg.model_copy(update={"roles": {"score": ["a/bad:free", "b/good:free", "c/slow:free"]}})
    report = llm.health_check(first_ok=True)
    assert [r["model"] for r in report] == ["a/bad:free", "b/good:free"]
    assert llm.unhealthy == {"a/bad:free"} and "c/slow:free" not in calls


def test_llm_total_deadline_despite_keepalive_whitespace():
    """OpenRouter'ın canlı tutma boşlukları okuma timeout'unu sıfırlar; toplam sınır yine keser
    ve aynı model tekrar denenmeden sıradakine geçilir."""
    import time

    import httpx
    import openai

    from agent.llm.client import _DeadlineTransport

    class Keepalive(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(50):
                time.sleep(0.05)
                yield b" "

    answer = {"choices": [{"index": 0, "finish_reason": "stop", "message": {
        "role": "assistant", "content": '[{"i":1,"novelty":2,"impact":2,"relevance":2,"clarity":2}]'}}],
        "id": "x", "object": "chat.completion", "created": 0, "model": "b/good:free"}
    tried = []

    def handler(request):
        assert "x-agent-deadline" not in request.headers   # OpenRouter'a gitmez
        model = json.loads(request.content)["model"]
        tried.append(model)
        if model.startswith("a/"):
            return httpx.Response(200, headers={"content-type": "application/json"}, stream=Keepalive())
        return httpx.Response(200, json=answer)

    llm = _fake_llm(lambda m, _: "")
    # genel sınır uzun, puanlama rolünün sınırı kısa: rol sınırı başlıkla taşınıp uygulanmalı
    llm.cfg = llm.cfg.model_copy(update={"max_call_seconds": 99, "max_call_seconds_by_role": {"score": 0.3}})
    llm.client = openai.OpenAI(base_url="http://test/v1", api_key="k", max_retries=0, http_client=httpx.Client(
        transport=_DeadlineTransport(99, inner=httpx.MockTransport(handler)), timeout=5))
    res = llm.complete("score", [{"role": "user", "content": "x"}], schema=list[ScoreRow])
    assert res.model == "b/good:free" and tried == ["a/bad:free", "b/good:free"]
    err = llm.store.db.execute("SELECT error FROM llm_calls WHERE model='a/bad:free'").fetchone()["error"]
    assert "yanıt gelmedi" in err


# ---- link ----
def test_add_link_before_hashtags():
    post = add_link("Metin.\n\n#YapayZeka #MakineGörüsü", "https://x.com")
    assert post == "Metin.\n\nKaynak: https://x.com\n\n#YapayZeka #MakineGörüsü"
    assert add_link("Metin.", "https://x.com") == "Metin.\n\nKaynak: https://x.com"


def test_arxiv_parse_fixture():
    from agent.sources import arxiv
    cfg = SourceCfg(reliability=7, categories=["cs.CV"], keywords=["machine vision"])
    items = arxiv.parse((FIX / "arxiv_query.xml").read_bytes(), cfg)
    assert len(items) == 28
    for it in items:
        assert it.kind == "paper" and it.summary and it.reliability == 7
        assert it.url == f"https://arxiv.org/abs/{it.extra['arxiv_id']}" and "v" not in it.extra["arxiv_id"]
    q = arxiv.build_query(cfg, datetime(2026, 10, 7, tzinfo=UTC), datetime(2026, 10, 14, tzinfo=UTC))
    assert q == '(cat:cs.CV) AND (abs:"machine vision") AND submittedDate:[202610070000 TO 202610140000]'


def test_hf_and_arxiv_same_paper_dedupes():
    from agent.sources import arxiv
    store = Store(":memory:")
    hf = hf_papers.parse(json.loads((FIX / "hf_daily_papers.json").read_text()), SourceCfg())
    ax = arxiv.parse((FIX / "arxiv_query.xml").read_bytes(), SourceCfg())
    fake_dup = ax[0].model_copy(update={"source": "hf_papers", "id": ""})
    assert store.add_items(ax) == len(ax)
    assert store.add_items([Item(**fake_dup.model_dump(exclude={"id"}))]) == 0


@pytest.mark.parametrize("fixture,feed", [("rss_imveurope.xml", "imveurope"), ("rss_techcrunch.xml", "techcrunch-ai")])
def test_rss_parse_fixture(fixture, feed):
    from agent.config import FeedCfg
    from agent.sources import rss
    items = rss.parse((FIX / fixture).read_bytes(), FeedCfg(name=feed, url="x", reliability=6), SourceCfg())
    assert len(items) >= 5
    for it in items:
        assert it.title and it.url.startswith("https://") and it.extra["feed"] == feed
        assert "<" not in it.summary and len(it.summary) <= 1500


def test_expiry_date_always_covers_publish_slots():
    from datetime import date
    from agent.pipeline.sheet_sync import expiry_date
    days = [1, 3]
    assert expiry_date(date(2026, 10, 19), days) == date(2026, 10, 26)   # Pzt çalışması → o haftanın Salı/Perş.
    assert expiry_date(date(2026, 10, 15), days) == date(2026, 10, 26)   # Perşembe → gelecek hafta
    assert expiry_date(date(2026, 10, 21), days) == date(2026, 10, 26)   # Çarşamba → aynı haftanın Perşembesi


def test_next_monday():
    from datetime import date
    from agent.pipeline.sheet_sync import next_monday
    assert next_monday(date(2026, 10, 12)) == date(2026, 10, 19)   # pazartesi → sonraki pazartesi
    assert next_monday(date(2026, 10, 14)) == date(2026, 10, 19)   # çarşamba
    assert next_monday(date(2026, 10, 18)) == date(2026, 10, 19)   # pazar


def test_sheet_columns_match_make_scenario():
    from agent.integrations.sheets import col
    # Make senaryosu bu harflere bağlı (docs/make-senaryosu.md)
    assert (col("sira"), col("son_tarih"), col("post_metni"), col("durum"), col("yayin_tarihi"),
            col("yayin_linki")) == ("C", "D", "H", "J", "L", "M")
