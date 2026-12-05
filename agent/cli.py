"""Komut satırı: uv run agent <komut>"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from datetime import UTC, datetime

import httpx
import typer

from agent.config import DATA_DIR, LOGS_DIR, get_secrets, get_settings
from agent.core.store import Store, days_ago, utc_day_start
from agent.llm.client import LLM, LLMError, uses_openrouter
from agent import runner
from agent.pipeline.collect import collect as do_collect
from agent.pipeline.score import top_scored

app = typer.Typer(no_args_is_help=True, add_completion=False, help="LinkedIn yapay zekâ haber agent'ı")
models_app = typer.Typer(no_args_is_help=True, help="Model komutları")
app.add_typer(models_app, name="models")
sheets_app = typer.Typer(no_args_is_help=True, help="Google Sheets komutları")
app.add_typer(sheets_app, name="sheets")
telegram_app = typer.Typer(no_args_is_help=True, help="Telegram komutları")
app.add_typer(telegram_app, name="telegram")
engagement_app = typer.Typer(no_args_is_help=True, help="LinkedIn etkileşimi -> puanlama ağırlıkları (ayda bir)")
app.add_typer(engagement_app, name="engagement")

LOG_KEEP_DAYS = 56


def setup_logging(verbose: bool) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - LOG_KEEP_DAYS * 86400
    for old in LOGS_DIR.glob("agent-*.log"):
        if old.stat().st_mtime < cutoff:
            old.unlink()
    fmt = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    file_handler = logging.FileHandler(LOGS_DIR / f"agent-{datetime.now():%Y-%m-%d}.log", encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(fmt))
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers[:] = [file_handler, console]
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "openai", "trafilatura", "htmldate"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@app.callback()
def main(verbose: bool = typer.Option(False, "-v", "--verbose", help="Ayrıntılı günlük")) -> None:
    setup_logging(verbose)


def open_store() -> Store:
    return Store(DATA_DIR / "agent.db")


@app.command()
def run(
    force: bool = typer.Option(False, "--force", help="Bu hafta zaten çalışıldıysa da çalıştır"),
    dry: bool = typer.Option(False, "--dry", help="Sheets/Telegram yok; taslakları out/ klasörüne yaz"),
) -> None:
    """Haftalık tam çalışma."""
    if not dry:
        missing = missing_live_settings()
        if missing:
            typer.secho("Canlı çalışma için eksik ayarlar (.env): " + ", ".join(missing)
                        + "\nŞimdilik: agent run --dry", fg="yellow")
            raise typer.Exit(2)
    _run(force=force, dry=dry)


def missing_live_settings() -> list[str]:
    from pathlib import Path

    sec = get_secrets()
    needed = ["sheet_id"] + (["openrouter_api_key"] if uses_openrouter(get_settings().llm) else [])
    missing = [n for n in needed if not getattr(sec, n)]
    if not sec.google_sa_file or not Path(sec.google_sa_file).expanduser().is_file():
        missing.append("google_sa_file (dosya bulunamadı)")
    return [m.upper() for m in missing]


@app.command()
def score(force: bool = typer.Option(False, "--force", help="Bu hafta zaten çalışıldıysa da yeni çalışma başlat")) -> None:
    """Topla + ele + puanla, ilk 10'u göster. Çalışma açık kalır; 'run' kaldığı yerden devam eder."""
    run_id = _run(force=force, dry=True, until="score")
    if run_id is None:
        return
    store = open_store()
    rows = top_scored(store, run_id, 10)
    typer.echo(f"\nÇalışma #{run_id} — en yüksek puanlı {len(rows)} aday:")
    for n, r in enumerate(rows, 1):
        reason = json.loads(r["score_detail"] or "{}").get("reason", "")
        typer.echo(f"{n:>2}. [{r['score']:.2f}] {r['title'][:90]}\n     {r['source']} | {r['url']}\n     {reason}")


def _run(**kw) -> int | None:
    store = open_store()
    try:
        return runner.run(store, get_settings(), get_secrets(), **kw)
    except runner.AlreadyRunning as e:
        typer.secho(str(e), fg="yellow")
        return None
    except Exception as e:
        typer.secho(f"Hata: {e}", fg="red")
        raise typer.Exit(1)
    finally:
        store.close()


@app.command()
def compare(
    items: str = typer.Option(..., help="Virgülle ayrılmış haber id'leri"),
    models: str = typer.Option("", help="Virgülle ayrılmış modeller (boşsa settings'teki yazım modelleri)"),
) -> None:
    """Model seçim testi: aynı haberleri birden çok modele yazdırıp yan yana koyar."""
    from agent.pipeline.compare import run_compare

    s, store = get_settings(), open_store()
    llm = LLM(s.llm, get_secrets().openrouter_api_key, store)
    model_list = [m.strip() for m in models.split(",") if m.strip()] or llm.models("write")
    path = run_compare(store, s, llm, [i.strip() for i in items.split(",")], model_list)
    typer.echo(f"Rapor: {path}")


@app.command()
def draft(
    item_id: str = typer.Argument(..., help="Haber id'si (agent status / out/ dosyalarından)"),
    model: str = typer.Option("", help="Yalnızca bu yazım modelini kullan"),
    no_verify: bool = typer.Option(False, "--no-verify", help="Doğrulamayı atla"),
) -> None:
    """Tek haber için yaz + kontrol + doğrula; sonucu ekrana basar (haberin durumu değişmez)."""
    from agent.pipeline.compare import ensure_content
    from agent.pipeline.verify import decide, issues, summary, verify_post
    from agent.pipeline.write import add_link, clean_post, post_link, write_checked

    s, store = get_settings(), open_store()
    if model:
        s = s.model_copy(update={"llm": s.llm.model_copy(
            update={"roles": {**s.llm.roles, "write": [model]}})})
    llm = LLM(s.llm, get_secrets().openrouter_api_key, store)
    try:
        row = ensure_content(store, s, [item_id])[0]
        out, writer, errors = write_checked(s, llm, row)
    except (LLMError, ValueError) as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1)
    post = clean_post(out.post)
    typer.echo(f"\n{row['title']}\nYazım modeli: {writer}\nBaşlık: {out.baslik}\n\n"
               f"{add_link(post, post_link(row))}\n")
    if errors:
        typer.secho("Kontrol hataları:\n- " + "\n- ".join(errors), fg="red")
        raise typer.Exit(1)
    typer.secho("Kod kontrollerinden geçti.", fg="green")
    if no_verify:
        return
    result, checker = verify_post(s, llm, row, post, writer)
    color = "green" if decide(result) == "GECTI" else "yellow"
    typer.secho(f"Doğrulama ({checker}): {decide(result)} — {summary(result)}", fg=color)
    for problem in issues(result):
        typer.echo(f"  - {problem}")


@app.command("eval")
def evaluate(
    item_ids: list[str] = typer.Argument(None, help="Haber id'leri (boşsa: son çalışmada tabloya gidenler)"),
) -> None:
    """Haberleri güncel prompt ve kurallarla yeniden yazar; eski ve yeni taslağı out/ altına yan yana yazar.
    Haberlerin durumu ve tablo değişmez."""
    from agent.pipeline.evaluate import last_pushed_ids, run_eval

    s, store = get_settings(), open_store()
    ids = item_ids or last_pushed_ids(store)
    if not ids:
        typer.secho("Değerlendirilecek haber yok.", fg="yellow")
        raise typer.Exit(1)
    llm = LLM(s.llm, get_secrets().openrouter_api_key, store)
    left = llm.prime_quota()
    typer.echo(f"{len(ids)} haber yeniden yazılacak (haber başına ~2–4 istek; kalan ücretsiz istek: {left}).")
    try:
        path = run_eval(store, s, llm, ids)
    except (LLMError, ValueError) as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1)
    typer.secho(f"Rapor: {path}", fg="green")


@app.command("check-example")
def check_example(
    path: str = typer.Argument(..., help="Örnek post dosyası (ilk satır 'Başlık: ...')"),
    item_id: str = typer.Option("", "--item", help="Sayıları bu haberin kaynak metniyle karşılaştır"),
) -> None:
    """Örnek postu kod kontrollerinden geçirir (prompts/examples/ için)."""
    from pathlib import Path

    from agent.pipeline.checks import check_post, split_hashtags, word_count

    text = Path(path).read_text(encoding="utf-8").strip()
    first, _, post = text.partition("\n\n")
    title = first.removeprefix("Başlık:").strip() if first.startswith("Başlık:") else None
    post = post if title is not None else text
    source = post
    if item_id:
        row = open_store().item(item_id)
        source = row["content"] if row and row["content"] else post
    errors = check_post(post.strip(), source, get_settings().writing, title=title)
    typer.echo(f"{word_count(split_hashtags(post)[0])} kelime")
    if errors:
        typer.secho("Kontrol hataları:\n- " + "\n- ".join(errors), fg="red")
        raise typer.Exit(1)
    typer.secho("Kontrollerden geçti.", fg="green")


@app.command()
def sync() -> None:
    """Sheets'teki durumları veritabanına çeker, süresi dolanları işaretler."""
    from zoneinfo import ZoneInfo

    from agent.pipeline.sheet_sync import run_sync

    s, store = get_settings(), open_store()
    today = datetime.now(ZoneInfo(s.schedule.timezone)).date()
    stats = run_sync(store, runner.open_sheet(get_secrets()), today)
    typer.echo(f"{stats['senkronize']} satır senkronize edildi, {stats['suresi_dolan']} satırın süresi doldu.")


@sheets_app.command("setup")
def sheets_setup() -> None:
    """Tabloyu hazırlar: başlık satırı, açılır listeler, metin biçimi (bir kez)."""
    sheet = runner.open_sheet(get_secrets())
    sheet.setup()
    typer.secho(f"Hazır: {sheet.url}", fg="green")


@telegram_app.command("test")
def telegram_test() -> None:
    """Telegram'a deneme mesajı gönderir."""
    from agent.integrations import telegram

    sec = get_secrets()
    if telegram.send(sec.telegram_bot_token, sec.telegram_chat_id, "LinkedIn agent: deneme mesajı ✓"):
        typer.secho("Gönderildi.", fg="green")
    else:
        typer.secho("Gönderilemedi; TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID'yi kontrol et.", fg="red")
        raise typer.Exit(1)


@telegram_app.command("chat-id")
def telegram_chat_id() -> None:
    """Bota son mesaj atanların sohbet id'lerini gösterir (önce bota bir mesaj yaz)."""
    token = get_secrets().telegram_bot_token
    if not token:
        typer.secho("Önce .env'ye TELEGRAM_BOT_TOKEN yaz.", fg="red")
        raise typer.Exit(1)
    updates = httpx.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20).json()
    chats = {u["message"]["chat"]["id"]: u["message"]["chat"].get("first_name") or u["message"]["chat"].get("title")
             for u in updates.get("result", []) if "message" in u}
    if not chats:
        typer.echo("Mesaj bulunamadı. Telegram'da bota bir mesaj yaz, sonra tekrar çalıştır.")
    for cid, name in chats.items():
        typer.echo(f"TELEGRAM_CHAT_ID={cid}   ({name})")


@telegram_app.command("send-drafts")
def telegram_send_drafts() -> None:
    """Bekleyen (süresi geçmemiş, yayınlanmamış) taslakları düğmeli mesajlar olarak gönderir."""
    from agent.bot import Bot

    sec = get_secrets()
    n = Bot(sec, get_settings(), open_store(), lambda: runner.open_sheet(sec)).send_pending()
    typer.echo(f"{n} taslak gönderildi." if n else "Bekleyen taslak yok.")


@app.command()
def bot() -> None:
    """Telegram onay botu: düğmeleri ve düzeltme yanıtlarını dinler (sürekli çalışır;
    zamanlayıcı kurulumu bunu arka plan servisi olarak başlatır)."""
    from agent.bot import Bot

    sec = get_secrets()
    if not sec.telegram_bot_token or not sec.telegram_chat_id:
        typer.secho("TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID gerekli (.env).", fg="red")
        raise typer.Exit(1)
    s, store = get_settings(), open_store()
    Bot(sec, s, store, lambda: runner.open_sheet(sec),
        llm_factory=lambda: LLM(s.llm, sec.openrouter_api_key, store)).run_forever()


@app.command()
def notlar(limit: int = typer.Option(30, help="Gösterilecek not sayısı")) -> None:
    """Telegram'dan verilen /revize notları (tekrar edenleri prompts/brand_guide.md'ye taşı)."""
    store = open_store()
    rows = store.notes(limit)
    if not rows:
        typer.echo("Henüz not yok.")
        return
    for r in rows:
        typer.echo(f"{r['created_at'][:10]}  {(r['title'] or r['item_id'])[:45]:45}  {r['note']}")


@app.command("review-examples")
def review_examples() -> None:
    """Düzeltilerek yayınlanan postları gösterir; seçtiklerini örnek post havuzuna ekler."""
    from rapidfuzz import fuzz

    from agent.config import PROMPTS_DIR

    store = open_store()
    rows = store.db.execute(
        "SELECT d.item_id, d.final_text, i.title, (SELECT post FROM drafts f WHERE f.item_id = d.item_id"
        " ORDER BY version LIMIT 1) AS first_post FROM drafts d JOIN items i ON i.id = d.item_id"
        " WHERE d.sheet_status = 'yayinlandi' AND d.final_text != '' GROUP BY d.item_id"
    ).fetchall()
    folder = PROMPTS_DIR / "examples"
    existing = " ".join(p.read_text(encoding="utf-8") for p in folder.glob("*.md"))
    candidates = [r for r in rows if r["final_text"].strip()[:200] not in existing]
    if not candidates:
        typer.echo("Örnek havuzuna eklenecek yeni yayınlanmış post yok.")
        return
    for r in candidates:
        similarity = fuzz.ratio(r["first_post"] or "", r["final_text"])
        typer.echo(f"\n=== {r['title']}\nİlk taslağa benzerlik: %{similarity:.0f}"
                   f" ({'çok düzeltilmiş' if similarity < 80 else 'az düzeltilmiş'})\n\n{r['final_text']}\n")
        if typer.confirm("Örnek havuzuna eklensin mi?", default=similarity < 90):
            n = len(list(folder.glob("[0-9]*.md"))) + 1
            path = folder / f"{n:02d}.md"
            path.write_text(r["final_text"].strip() + "\n", encoding="utf-8")
            typer.secho(f"Eklendi: {path.name}", fg="green")


@app.command()
def daily() -> None:
    """Günlük hafif iş (model yok): topla; Sheets ayarlıysa senkronize et ve gerekirse
    'onay bekliyor' hatırlatması gönder. Günlük zamanlayıcı bunu çalıştırır."""
    from zoneinfo import ZoneInfo

    from agent.integrations import telegram
    from agent.pipeline.sheet_sync import run_sync

    s, sec, store = get_settings(), get_secrets(), open_store()
    try:
        with runner.run_lock():
            if not runner.online():
                typer.echo("İnternet yok; atlandı.")
                return
            do_collect(store, s)
            if missing_live_settings():
                return
            today = datetime.now(ZoneInfo(s.schedule.timezone)).date()
            sheet = runner.open_sheet(sec)
            run_sync(store, sheet, today)
            if today.weekday() == s.schedule.reminder_weekday and store.get_meta("reminded") != today.isoformat():
                waiting = [r for r in sheet.rows() if r.get("durum") == "taslak"
                           and r.get("son_tarih", "") >= today.isoformat()]
                approved = [r for r in sheet.rows() if r.get("durum") == "onay"
                            and r.get("son_tarih", "") >= today.isoformat()]
                if waiting and not approved:
                    telegram.send(sec.telegram_bot_token, sec.telegram_chat_id,
                                  f"Bu haftanın {len(waiting)} taslağı onay bekliyor; onaylı taslak yok.\n"
                                  f"Tablo: https://docs.google.com/spreadsheets/d/{sec.sheet_id}")
                    store.set_meta("reminded", today.isoformat())
    except runner.AlreadyRunning:
        typer.echo("Haftalık çalışma sürüyor; günlük iş atlandı.")


@app.command()
def collect() -> None:
    """Yalnızca topla (model kullanmaz)."""
    store = open_store()
    try:
        with runner.run_lock():
            stats = do_collect(store, get_settings())
    except runner.AlreadyRunning as e:
        typer.secho(str(e), fg="yellow")
        return
    for name, n in stats["fetched"].items():
        typer.echo(f"{name}: {n} haber, {stats['new'][name]} yeni")
    for name, err in stats["errors"].items():
        typer.secho(f"{name}: HATA {err}", fg="red")


@app.command()
def status() -> None:
    """Son çalışmalar, haber durumları ve model kullanımı."""
    store = open_store()
    typer.echo("Son çalışmalar:")
    for r in store.recent_runs(5):
        extra = f" — {r['error']}" if r["error"] else ""
        typer.echo(f"  #{r['id']} {r['week']} {'kuru ' if r['dry'] else ''}{r['status']}"
                   f" (adım: {r['step']}) {r['started_at']}{extra}")
    counts = Counter(row["status"] for row in store.db.execute("SELECT status FROM items"))
    typer.echo("Haberler: " + (", ".join(f"{k}={v}" for k, v in counts.most_common()) or "yok"))
    typer.echo(f"Bugünkü başarılı model isteği: {store.llm_calls_since(utc_day_start(), ok_only=True)}")
    secrets = get_secrets()
    if secrets.openrouter_api_key:
        info = LLM(get_settings().llm, secrets.openrouter_api_key, store).key_info()
        if info:
            free = info.get("free_model_daily_requests") or {}
            typer.echo(f"OpenRouter: ücretsiz istek {free.get('used', '?')}/{free.get('limit', '?')} "
                       f"(kalan {free.get('remaining', '?')}), harcama {info.get('usage', 0)} $"
                       f" / sınır {info.get('limit') or 'yok'} $")
            expires = info.get("expires_at")
            if expires:
                left = (datetime.fromisoformat(expires.replace("Z", "+00:00")) - datetime.now(UTC)).days
                color = "red" if left < 30 else None
                typer.secho(f"API anahtarının bitişi: {expires[:10]} ({left} gün)", fg=color)
    typer.echo("Son 7 gün model kullanımı:")
    for u in store.llm_usage(days_ago(7)):
        typer.echo(f"  {u['role']:<7} {u['model']:<45} {u['n']} istek, {u['ok']} başarılı")


@models_app.command("check")
def models_check() -> None:
    """Ayardaki modelleri kısa bir istekle dener."""
    store = open_store()
    try:
        llm = LLM(get_settings().llm, get_secrets().openrouter_api_key, store)
        report = llm.health_check()
    except LLMError as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1)
    for r in report:
        mark = typer.style("OK  ", fg="green") if r["ok"] else typer.style("YOK ", fg="red")
        typer.echo(f"{r['role']:<7} {mark} {r['latency']:5.1f} sn  {r['model']}  {r['error']}")


@models_app.command("list")
def models_list() -> None:
    """OpenRouter'daki güncel ücretsiz modelleri listeler."""
    data = httpx.get("https://openrouter.ai/api/v1/models", timeout=30).json()["data"]
    free = sorted((m for m in data if m["id"].endswith(":free")), key=lambda m: m["id"])
    for m in free:
        typer.echo(f"{m['id']:<55} bağlam {m.get('context_length') or '?'}")


if __name__ == "__main__":
    app()


@engagement_app.command("import")
def engagement_import(
    path: str = typer.Argument(..., help="LinkedIn sayfa analitiğinden dışa aktarılan gönderi CSV'si"),
    month: str = typer.Option("", help="Ölçüm ayı YYYY-MM (boşsa bu ay)"),
) -> None:
    """Yayınlanan postların etkileşimini içe aktarır; postlar yayin_linki ile taslaklara eşlenir."""
    from pathlib import Path

    from agent.pipeline import feedback

    rows = feedback.parse_csv(Path(path).read_text(encoding="utf-8-sig", errors="replace"))
    stats = feedback.import_rows(open_store(), rows, month or None)
    typer.echo(f"{stats['satir']} satır: {stats['eslesen']} taslakla eşleşti, {stats['eslesmeyen']} eşleşmedi"
               f" (yayin_linki boş ya da farklı), {stats['bagsiz']} satırda gönderi bağlantısı okunamadı.")


@engagement_app.command("weights")
def engagement_weights(
    apply: bool = typer.Option(False, "--apply", help="Öneriyi config/settings.yaml'a yaz (git diff ile incele)"),
    min_posts: int = typer.Option(0, help="Öneri için gereken en az post (0: varsayılan)"),
) -> None:
    """Etkileşim ile kriter puanları arasındaki ilişkiden ağırlık önerisi çıkarır (rapor: out/)."""
    from agent.config import CONFIG_PATH, OUT_DIR
    from agent.pipeline import feedback

    store, s = open_store(), get_settings()
    data = feedback.samples(store)
    p = feedback.propose(s.scoring.weights, data, min_posts=min_posts or feedback.MIN_POST)
    month = datetime.now().strftime("%Y-%m")
    path = feedback.write_report(OUT_DIR, month, feedback.report(p, data, month))
    typer.echo(f"Rapor: {path}")
    for k in feedback.CRITERIA:
        typer.echo(f"  {k:<12} {p.old[k]:.3f} -> {p.new[k]:.3f}  (r={p.corr[k]:+.2f})")
    if not p.enough:
        typer.secho(f"Veri yetersiz ({p.n} post); ağırlıklar değişmedi.", fg="yellow")
        return
    if apply:
        CONFIG_PATH.write_text(feedback.apply_to_settings(CONFIG_PATH.read_text(encoding="utf-8"), p.new),
                               encoding="utf-8")
        feedback.record_history(store, month, p)
        typer.secho("settings.yaml güncellendi; `git diff config/settings.yaml` ile bakıp commit et.", fg="green")
    else:
        typer.echo("Uygulamak için: agent engagement weights --apply")
