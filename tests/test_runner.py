"""Uçtan uca çalışma: sahte model ve sahte kaynaklarla (ağ yok)."""

import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from agent import runner
from agent.config import Secrets, get_settings
from agent.core.models import Item, Status
from agent.core.store import Store
from agent.llm.client import LLM, AllModelsFailed

from tests import samples

# Model satır sonlarını bazen kaçışlı "\\n" olarak döndürüyor; clean_post bunu düzeltmeli.
POST = samples.POST.replace("\n", "\\n")
NAMES = ["sıfır", "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel"]
BAD_POST = "Kısa ve 成功率 içeren bozuk taslak %13.83.\\n\\n#YapayZeka"


class FakeLLMFactory:
    """runner.LLM yerine geçer; 'write' rolü istenirse bir kez çökebilir."""

    def __init__(self, fail_write_once=False, bad_first_draft=False, verify_verdicts=None,
                 fail_score_after=None):
        self.fail_write_once = fail_write_once
        self.fail_score_after = fail_score_after   # bu kadar puanlama çağrısından sonra çök
        self.score_calls = 0
        self.bad_first_draft = bad_first_draft
        self.write_prompts: list[list[dict]] = []
        # Sırayla verilecek doğrulama hükümleri; bitince hep "destekleniyor"
        self.verify_verdicts = list(verify_verdicts or [])
        self.verify_models: list[str] = []

    def __call__(self, cfg, api_key, store, run_id=None):
        llm = LLM(cfg, "test", store, run_id)
        llm._free_checked = True
        llm.key_info = lambda: None   # testte OpenRouter'a gitme
        factory = self

        def create(model, messages, **kw):
            prompt = messages[0]["content"]
            if "Sadece OK yaz" in prompt:
                content = "OK"
            elif "doğruluk kontrolcüsüsün" in prompt:
                factory.verify_models.append(model)
                verdicts = factory.verify_verdicts.pop(0) if factory.verify_verdicts else ["destekleniyor"] * 2
                content = json.dumps({"claims": [{"claim": f"iddia {n}", "verdict": v, "note": "kaynakta yok"}
                                                 for n, v in enumerate(verdicts)], "attribution_ok": True})
            elif "LinkedIn postu" in prompt:
                if factory.fail_write_once:
                    raise RuntimeError("model düştü")
                factory.write_prompts.append(messages)
                post = BAD_POST if factory.bad_first_draft and len(messages) == 1 else POST
                content = json.dumps({"baslik": samples.TITLE, "post": post,
                                      "claims": [{"claim": "c", "evidence": "e"}]})
            else:
                factory.score_calls += 1
                if factory.fail_score_after is not None and factory.score_calls > factory.fail_score_after:
                    raise RuntimeError("model düştü")
                n = len(re.findall(r"^\[\d+\]", prompt, re.M))
                content = json.dumps([{"i": i, "novelty": i, "impact": 5, "relevance": 5, "clarity": 5}
                                      for i in range(1, n + 1)])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                                   usage=None)

        llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        return llm


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runner, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(runner, "online", lambda: True)

    def fake_collect(store, s):
        store.add_items([
            Item(source="hackernews", url=f"https://news{i}.com/a", title=f"{NAMES[i]} robot {NAMES[-i]}",
                 published_at=datetime.now(UTC) - timedelta(days=1), signal=100 + i,
                 extra={"needs_ai_keyword": True})
            for i in range(1, 8)
        ])
        return {"fetched": {"hackernews": 7}}

    monkeypatch.setattr(runner, "collect", fake_collect)
    monkeypatch.setattr("agent.pipeline.enrich.source_text", lambda client, row: "kaynak metni " * 200)
    monkeypatch.setattr("agent.pipeline.enrich.fetch_text", lambda client, url: "sayfanın ilk paragrafı " * 10)
    s = get_settings()
    s = s.model_copy(update={
        "llm": s.llm.model_copy(update={"roles": {"score": ["a/x:free"], "write": ["b/y:free"],
                                                 "verify": ["b/y:free", "c/z:free"]}}),
        "scoring": s.scoring.model_copy(update={"top_n": 3, "batch_size": 4}),
        "filter": s.filter.model_copy(update={"title_similarity": 99}),
    })
    return Store(tmp_path / "t.db"), s, Secrets(openrouter_api_key="test")


def test_full_dry_run(env, monkeypatch):
    store, s, secrets = env
    monkeypatch.setattr(runner, "LLM", FakeLLMFactory())
    run_id = runner.run(store, s, secrets, dry=True)
    r = store.run(run_id)
    assert r["status"] == "done"
    drafted = store.items(Status.VERIFIED, run_id)
    assert len(drafted) == 3
    assert drafted[0]["summary"].startswith("sayfanın ilk paragrafı")   # HN özetsiz gelir, sayfadan dolar
    d = store.latest_draft(drafted[0]["id"])
    assert "Kaynak: https://" in d["post"] and d["post"].endswith(samples.TAGS)
    assert d["baslik"] == samples.TITLE
    out = json.loads(r["stats"])["output"]["dosya"]
    assert "golf robot" in open(out, encoding="utf-8").read()

    # her aday iki kez (karışık sırayla) puanlandı, ortalaması alındı
    detail = json.loads(drafted[0]["score_detail"])
    assert len(detail["turlar"]) == 2
    assert detail["novelty"] == sum(r["novelty"] for r in detail["turlar"]) / 2

    # 7 gün dolmadan ikinci çalışma başlamaz
    assert runner.run(store, s, secrets, dry=True) is None


def test_resume_after_model_failure(env, monkeypatch):
    store, s, secrets = env
    factory = FakeLLMFactory(fail_write_once=True)
    monkeypatch.setattr(runner, "LLM", factory)
    with pytest.raises(AllModelsFailed):
        runner.run(store, s, secrets, dry=True)
    failed = store.unfinished_run()
    assert failed["status"] == "failed" and failed["step"] == "write"
    scored_before = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE role='score'").fetchone()[0]

    factory.fail_write_once = False
    run_id = runner.run(store, s, secrets, dry=True)
    assert run_id == failed["id"] and store.run(run_id)["status"] == "done"
    assert len(store.items(Status.VERIFIED, run_id)) == 3
    # puanlama tekrarlanmadı
    assert store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE role='score'").fetchone()[0] == scored_before


def test_second_scoring_pass_failure_keeps_first_pass(env, monkeypatch):
    store, s, secrets = env
    factory = FakeLLMFactory(fail_score_after=1)   # filtreden 4 aday geçer: 1. tur tek grup
    monkeypatch.setattr(runner, "LLM", factory)
    run_id = runner.run(store, s, secrets, dry=True)
    assert store.run(run_id)["status"] == "done"
    stats = json.loads(store.run(run_id)["stats"])["score"]
    assert stats["puanlanan"] == 4 and stats["ek_tur_puani"] == 0
    assert len(store.items(Status.VERIFIED, run_id)) == 3
    assert all("turlar" not in json.loads(r["score_detail"]) for r in
               store.db.execute("SELECT score_detail FROM items WHERE score IS NOT NULL"))


def test_failed_check_gets_fixed_with_error_list(env, monkeypatch):
    store, s, secrets = env
    factory = FakeLLMFactory(bad_first_draft=True)
    monkeypatch.setattr(runner, "LLM", factory)
    run_id = runner.run(store, s, secrets, dry=True)
    assert len(store.items(Status.VERIFIED, run_id)) == 3
    fix_request = factory.write_prompts[1][-1]["content"]   # ilk taslaktan sonraki düzeltme isteği
    assert "Türkçe olmayan karakterler" in fix_request and "13.83" in fix_request


def test_selection_diversity(env, monkeypatch):
    store, s, secrets = env
    s = s.model_copy(update={"scoring": s.scoring.model_copy(update={"max_per_source_selected": 2})})
    monkeypatch.setattr(runner, "LLM", FakeLLMFactory())
    run_id = runner.run(store, s, secrets, dry=True)
    assert len(store.items(Status.VERIFIED, run_id)) == 2   # top_n=3 ama kaynak başına en fazla 2


def test_verify_fix_then_reject(env, monkeypatch):
    store, s, secrets = env
    # 1. haber: sorunlu → düzeltilir → geçer; 2. haber: yarısı desteksiz → reddedilir;
    # 3. haber: düzeltme sonrası yine sorunlu → reddedilir
    factory = FakeLLMFactory(verify_verdicts=[
        ["destekleniyor", "kismen", "destekleniyor"], ["destekleniyor"] * 2,
        ["desteklenmiyor", "destekleniyor"],
        ["destekleniyor", "desteklenmiyor", "destekleniyor"], ["desteklenmiyor", "destekleniyor", "destekleniyor"],
    ])
    monkeypatch.setattr(runner, "LLM", factory)
    run_id = runner.run(store, s, secrets, dry=True)
    assert len(store.items(Status.VERIFIED, run_id)) == 1
    rejected = [r for r in store.items(Status.REJECTED, run_id) if r["reject_reason"].startswith(("doğrulama", "düzeltme"))]
    assert len(rejected) == 2
    # doğrulama hep yazım modelinden farklı bir modelle yapıldı
    assert set(factory.verify_models) == {"c/z:free"}
    # düzeltme isteği doğrulama sorunlarını içeriyor
    assert any("Kısmen doğru" in m[-1]["content"] for m in factory.write_prompts)


# ---- canlı çalışma: Sheets + Telegram (sahte) ----

@pytest.fixture
def live(env, monkeypatch):
    from agent.integrations.sheets import FakeSheet
    sheet, messages = FakeSheet(), []
    monkeypatch.setattr(runner, "open_sheet", lambda secrets: sheet)
    monkeypatch.setattr(runner.telegram, "send",
                        lambda token, chat, text, *a, **kw: messages.append(text) or len(messages))
    monkeypatch.setattr(runner, "LLM", FakeLLMFactory())
    return env, sheet, messages


def test_live_run_pushes_to_sheet_and_notifies(live):
    (store, s, secrets), sheet, messages = live
    run_id = runner.run(store, s, secrets)
    rows = sheet.rows()
    assert len(rows) == 3 and [r["sira"] for r in rows] == ["1", "2", "3"]
    assert all(r["durum"] == "taslak" and r["son_tarih"] and "Kaynak: https://" in r["post_metni"] for r in rows)
    assert all(r["dogrulama"].startswith("2 iddia, 2 destekli") for r in rows)
    assert len(store.items(Status.PUSHED, run_id)) == 3
    # özet + her taslak ayrı, düğmeli mesaj
    assert len(messages) == 4 and "3 taslak hazır" in messages[0]
    assert all(m.startswith("📝 Taslak") for m in messages[1:])


def test_sync_reads_decisions_and_expires_old_rows(live):
    from datetime import date
    from agent.pipeline.sheet_sync import run_sync, scoring_context
    (store, s, secrets), sheet, messages = live
    runner.run(store, s, secrets)
    rows = sheet.rows()
    sheet.set_cells([(rows[0]["_row"], "durum", "yayinlandi"), (rows[0]["_row"], "post_metni", "elle düzeltildi"),
                     (rows[1]["_row"], "durum", "red"), (rows[1]["_row"], "red_sebebi", "cok_teknik")])
    far_future = date.fromisoformat(rows[2]["son_tarih"]) + __import__("datetime").timedelta(days=1)
    stats = run_sync(store, sheet, far_future)
    assert stats == {"senkronize": 3, "suresi_dolan": 1}
    assert sheet.rows()[2]["durum"] == "suresi_doldu"
    assert store.latest_draft(rows[0]["id"])["final_text"] == "elle düzeltildi"
    ctx = scoring_context(store)
    assert rows[0]["baslik"] == samples.TITLE
    assert rows[0]["kaynak_basligi"] in ctx and "cok_teknik: " + rows[1]["kaynak_basligi"] in ctx


def test_push_is_idempotent_on_resume(live):
    from agent.pipeline.sheet_sync import run_push
    (store, s, secrets), sheet, messages = live
    run_id = runner.run(store, s, secrets)
    # aynı taslaklar tekrar 'verified' olsa bile tabloya ikinci kez eklenmez
    store.db.execute("UPDATE items SET status='verified' WHERE run_id=? AND status='pushed'", (run_id,))
    run_push(store, s, sheet, run_id, store.run(run_id)["week"], __import__("datetime").date.today())
    assert len(sheet.rows()) == 3


def test_failure_sends_telegram(live, monkeypatch):
    (store, s, secrets), sheet, messages = live
    monkeypatch.setattr(runner, "LLM", FakeLLMFactory(fail_write_once=True))
    with pytest.raises(AllModelsFailed):
        runner.run(store, s, secrets)
    assert len(messages) == 1 and "'write' adımında durdu" in messages[0]


def test_offline_skips_without_creating_run(env, monkeypatch):
    store, s, secrets = env
    monkeypatch.setattr(runner, "online", lambda: False)
    assert runner.run(store, s, secrets, dry=True) is None
    assert store.recent_runs() == []


def test_eval_rewrites_without_changing_state(live, tmp_path, monkeypatch):
    from agent.pipeline import evaluate
    (store, s, secrets), sheet, messages = live
    runner.run(store, s, secrets)
    monkeypatch.setattr(evaluate, "OUT_DIR", tmp_path / "out")
    ids = evaluate.last_pushed_ids(store)
    before = {i: (store.item(i)["status"], store.latest_draft(i)["version"]) for i in ids}
    path = evaluate.run_eval(store, s, runner.LLM(s.llm, "test", store), ids)
    report = path.read_text(encoding="utf-8")
    assert report.count("### Yeni") == len(ids) == 3 and "✓ kontrollerden geçti" in report
    assert samples.TITLE in report and "### Eski" in report
    assert before == {i: (store.item(i)["status"], store.latest_draft(i)["version"]) for i in ids}


def test_link_placement_comment(env):
    from agent.pipeline.write import attach_link
    _, s, _ = env
    assert "Kaynak: https://x.com" in attach_link(s, samples.POST, "https://x.com")
    s = s.model_copy(update={"writing": s.writing.model_copy(update={"link_placement": "yorum"})})
    assert attach_link(s, samples.POST, "https://x.com") == samples.POST


def test_revise_pipeline_uses_note(live):
    from agent.pipeline.revise import revise
    (store, s, secrets), sheet, messages = live
    factory = runner.LLM
    runner.run(store, s, secrets)
    item_id = sheet.rows()[0]["id"]
    rev = revise(s, factory(s.llm, "test", store), store.item(item_id), "Eski başlık", samples.BODY,
                 "kancayı soruyla aç")
    assert rev.clean and rev.title == samples.TITLE and rev.verification.endswith("destekli")
    last = factory.write_prompts[-1]
    assert "kancayı soruyla aç" in last[-1]["content"] and "Eski başlık" in last[1]["content"]
