# ai-news-linkedin-agent

> **English summary.** A weekly agent that collects ~650 AI news items (Hugging Face Papers, arXiv, Hacker News, 13 RSS feeds), filters them in code, scores them with an LLM, reads the best sources and writes Turkish LinkedIn posts. Every draft passes deterministic checks (length, structure, hashtags, banned phrases, **every number must appear in the source**), then a **different model** checks each claim against the source; code, not the model, decides whether the draft survives. Approved drafts go to Google Sheets and Telegram for **human approval**, and Make publishes them to LinkedIn (auto-publishing was kept off during the trial).
>
> Python 3.12 · uv · SQLite · systemd timers · Claude Code CLI as the primary model with OpenRouter fallbacks · Google Sheets API · Telegram Bot API · Make. Resumable runs, per-role model fallback, every LLM call logged. Running cost: $0/month. Tested offline (66 tests, no network or model calls). Runs on Linux. The rest of this README is in Turkish.

## Status and roadmap

This project is still being developed. Planned work is tracked in [issues](https://github.com/MehmetCil04/ai-news-linkedin-agent/issues):

- [#1](https://github.com/MehmetCil04/ai-news-linkedin-agent/issues/1) CI: run the test suite on Ubuntu
- [#2](https://github.com/MehmetCil04/ai-news-linkedin-agent/issues/2) Run the weekly job on GitHub Actions instead of a local machine (done: [docs/github-actions.md](docs/github-actions.md))
- [#3](https://github.com/MehmetCil04/ai-news-linkedin-agent/issues/3) Feed monthly LinkedIn engagement back into the scoring weights (done: [docs/etkilesim-geri-bildirimi.md](docs/etkilesim-geri-bildirimi.md))

---

# LinkedIn Yapay Zekâ Haber Agent'ı

Her hafta yapay zekâ haberlerini tarar, ayarlarda tanımlanan alana (varsayılan:
yapay zeka uygulamaları ve robotik) göre puanlar, en iyilerini okuyup Türkçe LinkedIn taslakları yazar, taslakları
kaynakla doğrular ve Google Sheets'e koyar. Editör tabloda onaylar; onaylı taslakları Make,
şirket sayfasında Salı ve Perşembe sabahı yayınlar.

- Tasarım ve yapım sırası: [PLAN.md](PLAN.md)
- Hesap kurulumları: [docs/kurulum.md](docs/kurulum.md)
- Make senaryosu: [docs/make-senaryosu.md](docs/make-senaryosu.md)
- GitHub Actions'ta çalıştırma (bilgisayar kapalıyken): [docs/github-actions.md](docs/github-actions.md)
- Etkileşim verisiyle puanlama ağırlıklarını ayarlama (ayda bir): [docs/etkilesim-geri-bildirimi.md](docs/etkilesim-geri-bildirimi.md)

**Durum (2026-10-15):** Aşama 1–6 tamam ve canlıda denendi (5 taslak tabloya geldi, Telegram
bildirimi geldi). Zamanlayıcılar canlı modda kurulu. Make senaryosu LinkedIn adımı olmadan test
edildi ve **kapalı**: hiçbir şey otomatik yayınlanmıyor (Aşama 7, deneme dönemi).

---

## İçindekiler

1. [Nasıl çalışır](#1-nasıl-çalışır)
2. [Kullanılan teknolojiler](#2-kullanılan-teknolojiler)
3. [Sıfırdan kurulum](#3-sıfırdan-kurulum)
4. [Haftalık kullanım (editör için)](#4-haftalık-kullanım-editör-için)
5. [Komutlar](#5-komutlar)
6. [Ayarlar](#6-ayarlar)
7. [Veriler nerede](#7-veriler-nerede)
8. [Klasör yapısı](#8-klasör-yapısı)
9. [Testler](#9-testler)
10. [Sorun giderme](#10-sorun-giderme)
11. [Güvenlik](#11-güvenlik)
12. [Maliyet](#12-maliyet)

---

## 1. Nasıl çalışır

```
HER GÜN 09:00 (bilgisayarda, agent daily)
  RSS topla → Sheets'ten kararları çek → süresi geçenleri işaretle → Salı: onay yoksa Telegram hatırlatması

PAZARTESİ 10:00 (bilgisayarda, agent run; kapalıysa ilk açılışta)
  sync      Sheets'teki onay/red kararlarını ve düzeltilmiş metinleri veritabanına çek
  collect   HF Papers, arXiv, Hacker News, 13 RSS beslemesi (~650 haber/hafta)
  filter    tarih, anahtar kelime, tekrar elemesi → ~60 aday            (model yok)
  score     adayları 10'arlı gruplarla puanla                            (model)
  enrich    en iyilerin kaynak sayfasını oku; metni yetersizse ele       (model yok)
  write     Türkçe post yaz → kod kontrolleri → gerekirse düzelttir      (model)
  verify    farklı bir model iddiaları kaynakla karşılaştırır            (model)
  output    geçen taslakları Sheets'e ekle (sira, son_tarih)
  notify    Telegram'a özet + her taslak ayrı, düğmeli mesaj

PAZARTESİ–SALI (editör, telefondan)
  Telegram'da ✅ Onayla / ❌ Reddet (+ sebep); düzeltme = taslak mesajına yanıt olarak yeni metin
  (ya da aynısı Sheets'te: durum = onay / red, post_metni düzelt)

SÜREKLİ (bilgisayarda, agent bot)
  Telegram düğmelerini ve yanıtları dinler, kararları Sheets'e yazar

SALI ve PERŞEMBE 09:30 (Make, bulutta — şu an kapalı)
  onaylı + süresi geçmemiş, sırası en küçük satırı LinkedIn'de yayınla → yayinlandi
```

Önemli kurallar:
- **Haftada bir çalışma:** Aynı ISO haftasında ikinci kez tetiklenirse agent hemen çıkar.
- **Kaldığı yerden devam:** Çalışma yarıda kalırsa (model hatası, kota, internet) bir sonraki tetiklemede kaldığı adımdan devam eder.
- **Post iskeleti:** kanca satırı → haber → `•` ile 3–6 maddelik liste → bağlam/örnekler → "Bizce …" ile başlayan yorum paragrafı (etiketsiz) → tartışma sorusu → hashtag'ler. Ayrıca kısa bir **Türkçe başlık** yazılır (tablonun E sütunu).
- **Kod kontrolleri:** Taslaklar şunlara göre kontrol edilir: uzunluk (150–250 kelime), iskelet (kanca en fazla 140 karakter, madde listesi, paragraf başına en fazla 3 cümle, yorum paragrafı ve çekingen "-abilir" sayısı, soruyla bitiş), Türkçe başlık, 3–4 hashtag ve **hashtag havuzu**, yasaklı kelimeler, **yanlış/çeviri kokan kalıplar** ([config/glossary.yaml](config/glossary.yaml)), yabancı alfabe karakteri, İngilizce kelime sızıntısı (parantez içi terimler serbest), **kaynakta geçmeyen sayı**. Hata varsa model hata listesiyle düzeltir.
- **Yazım şüphesi (uyarı):** Sözlükte bulunmayan kelimeler ("kısamesafe", "politica") tablodaki `dogrulama` sütununa ve Telegram mesajına "yazım şüphesi: …" olarak yazılır; taslağı engellemez. Doğru olduğu halde işaretlenen kelimeleri [config/spell_allow.txt](config/spell_allow.txt)'ye ekle.
- **Doğrulama:** İddialar kaynakla karşılaştırılır; kaynakta geçse bile **yanıltıcı** kullanım (ör. "açık kaynak" ifadesini ücretli servislere genellemek, örnek olarak anılan şirketi kullanıcı gibi göstermek) da sorun sayılır. Sorunlu iddia varsa taslak bir kez düzelttirilir, iddiaların yarısı ya da fazlası kaynakta yoksa elenir. Kararı model değil kod verir.
- **Red sebepleri:** Tabloda yazdığın red sebepleri (`ilgisiz`, `cok_teknik`…) sonraki haftaların puanlamasına bağlam olarak gider.

---

## 2. Kullanılan teknolojiler

### Dil ve ortam

| Teknoloji | Ne için | Not |
|---|---|---|
| **Python 3.12** | Agent'ın tamamı | Sistemdeki Python 3.10'a dokunulmaz; 3.12'yi uv kurar |
| **uv** (0.13) | Python sürümü, sanal ortam (`.venv`), bağımlılıklar | `pyproject.toml` + `uv.lock` |
| **Linux + systemd** | Zamanlama (kullanıcı zamanlayıcıları) | `deploy/` |

### Python kütüphaneleri

| Kütüphane | Ne için |
|---|---|
| `sqlite3` (Python'la gelir) | Veritabanı (aşağıya bak) |
| `httpx` | Tüm HTTP istekleri (kaynaklar, Telegram, OpenRouter kota sorgusu) |
| `feedparser` | RSS/Atom beslemeleri ve arXiv API yanıtlarını okuma |
| `trafilatura` | Haber sayfasından ana metni çıkarma (reklam, menü vb. olmadan) |
| `openai` | Model çağrıları. OpenRouter OpenAI uyumlu olduğu için standart istemci kullanılıyor |
| `pydantic`, `pydantic-settings` | Ayar dosyası ve `.env` doğrulama; model yanıtlarının şemaya uygunluğu |
| `pyyaml` | `config/settings.yaml` okuma |
| `rapidfuzz` | Benzer başlıkların tekrar sayılması |
| `spylls` | Türkçe yazım şüphesi (hunspell `tr_TR` sözlüğüyle; uyarı olarak tabloya ve Telegram'a yazılır) |
| `tenacity` | Hız sınırı (429) ve geçici hatalarda bekleyerek yeniden deneme |
| `typer` | Komut satırı (`agent ...` komutları) |
| `gspread`, `google-auth` | Google Sheets okuma/yazma (servis hesabıyla) |
| `pytest` (geliştirme) | Testler |

### Veritabanı: SQLite

- Tek dosya, sunucusu yok: `data/agent.db`. Python'un yerleşik `sqlite3` modülüyle kullanılıyor.
- Şema ve tüm işlemler: [agent/core/store.py](agent/core/store.py). Yeni sütunlar eski veritabanlarına otomatik eklenir.
- Tablolar:

| Tablo | İçerik |
|---|---|
| `items` | Toplanan her haber: kaynak, link, başlık, özet, **durum** (`collected → filtered → scored → selected → enriched → checked → verified → pushed`, ya da `rejected` + sebep), puan, kaynak metni, doğrulama sonucu |
| `drafts` | Her taslak sürümü: metin, iddia listesi, yazan model; Sheets'ten geri çekilen karar, düzeltilmiş son metin, red sebebi, yayın linki |
| `runs` | Her haftalık çalışma: hafta, adım, istatistikler, hata (kaldığı yerden devam bunun üzerinden) |
| `llm_calls` | Her model isteği: rol, model, başarı, süre, token |
| `meta` | Kaynak başına son toplama zamanı, son hatırlatma tarihi |

- İçine bakmak için: **DB Browser for SQLite** (`sudo apt install sqlitebrowser`), VS Code'da
  "SQLite Viewer" eklentisi ya da `sqlite3 data/agent.db`.

### Dış servisler

| Servis | Ne için | Hesap / anahtar |
|---|---|---|
| **Claude Code** | Birincil model (puanlama, yazım, doğrulama), `claude -p` ile | Kullanıcının kendi Claude Pro/Max girişi; anahtar yok |
| **OpenRouter** | Yedek modeller (tek anahtarla birçok model) | `OPENROUTER_API_KEY` |
| **Google Sheets API** | Taslak ve onay tablosu | Google Cloud servis hesabı (JSON anahtar) + `SHEET_ID` |
| **Telegram Bot API** | Bildirimler, düğmeli taslak mesajları, onay/red ve metin düzeltme (uzun sorgulama; dışarıya açık adres gerekmez) | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| **Make** (make.com, ücretsiz plan) | Onaylı taslağı LinkedIn'de yayınlama | Make hesabı; Google Sheets ve LinkedIn bağlantıları Make içinde |
| **LinkedIn** | Şirket sayfası | Make'e bağlanan hesap sayfada Süper admin / İçerik admini olmalı |

### Modeller (Claude Code + OpenRouter yedek)

Rol başına sıralı liste [config/settings.yaml](config/settings.yaml)'da. İlk yanıt veren kullanılır.
`claude/` ile başlayan modeller (ör. `claude/sonnet`) bu bilgisayardaki Claude Code'a gider ve
kullanıcının kendi abonelik limitinden düşer. Limit dolarsa ya da giriş yoksa o çalışmada Claude
bir daha denenmez, sıradaki OpenRouter modeline geçilir. Diğer satırların hepsi OpenRouter modelidir.

| Rol | Şu anki sıra | Not |
|---|---|---|
| Puanlama | **Claude Haiku** → OpenRouter listesi | Basit sınıflandırma; hızlı, limiti az kullanır |
| Yazım | **Claude Sonnet** → OpenRouter listesi | |
| Doğrulama | **Claude Haiku** → OpenRouter listesi | Yazımdan **farklı model** olmak zorunda (kodda zorlanır): Sonnet yazar, Haiku denetler |

OpenRouter yedeklerinin sırası:

| Rol | Şu anki sıra | Not |
|---|---|---|
| Puanlama | Nemotron 3 Super → Nemotron 3.5 Lightning → Gemma 4 26B | |
| Yazım | **Nemotron 3 Ultra** → Gemma 4 31B → Laguna S 2.1 → Nemotron 3 Super | 14.10 karşılaştırmasında en iyi Türkçe Ultra'da |
| Doğrulama | Gemma 4 31B → North Mini Code → Laguna S 2.1 | |

Ücretsiz modeller sık değişir; `agent models list` güncel listeyi, `agent models check` ayardaki
modellerin yanıt verip vermediğini gösterir. Ücretli modele geçiş yalnızca ayar değişikliğidir.

### Haber kaynakları

| Kaynak | Erişim | Haftalık |
|---|---|---|
| Hugging Face Daily Papers | `huggingface.co/api/daily_papers?date=…` (gün gün) | ~220 makale |
| arXiv (cs.CV, cs.RO) | arXiv API, alan anahtar kelimeleriyle | ~30 makale |
| Hacker News | Algolia API, 100+ puanlı hikâyeler | ~270 (yapay zekâ kelimesi elemesinden önce) |
| RSS (13 besleme) | DeepMind, Google AI, OpenAI, NVIDIA ×2, Hugging Face, MIT Tech Review, The Verge, TechCrunch, IEEE Spectrum ×2, The Robot Report, IMVE | ~150 |

---

## 3. Sıfırdan kurulum

Yeni bir Linux bilgisayarda baştan kurmak için. (Bu bilgisayarda hepsi yapıldı.)

### 3.1 Ön koşullar

```bash
python3 -m pip install --user uv     # uv (ya da: curl -LsSf https://astral.sh/uv/install.sh | sh)
uv --version
sudo apt install hunspell-tr         # Türkçe yazım sözlüğü (isteğe bağlı; yoksa yazım uyarısı atlanır)
```

### 3.2 Proje ve bağımlılıklar

```bash
cd <proje klasörü>
uv sync                    # Python 3.12'yi indirir, .venv'i kurar, bağımlılıkları yükler
cp .env.example .env       # anahtarlar buraya
uv run pytest              # her şey yerinde mi (ağ ve model kullanmaz)
```

### 3.3 Claude Code (birincil model)

1. Claude Code'u kur (https://claude.com/claude-code) ya da VS Code'daki Claude Code eklentisini kullan.
2. Terminalde bir kez `claude` yaz, kendi Claude Pro/Max hesabınla giriş yap, çık.
3. Kontrol: `uv run agent models check`. `claude/sonnet` satırı OK olmalı.

`claude` PATH'te yoksa `~/.local/bin`, `~/.claude/local` ve VS Code eklentisinin klasörüne bakılır.
Yine de bulunamazsa `settings.yaml` → `llm.claude_command`'a tam yolunu yaz.
Agent yalnızca metin üretir: Claude araçsız, oturum kaydı ve MCP olmadan çalıştırılır.

### 3.4 OpenRouter (yedek)

1. https://openrouter.ai → hesap aç → **Keys → Create key**.
2. `.env` → `OPENROUTER_API_KEY=sk-or-...`
3. Kontrol: `uv run agent models check` ve `uv run agent status` (kalan ücretsiz istek, anahtarın bitiş tarihi).
4. İsteğe bağlı: bir kerelik 10 $ kredi yüklemek ücretsiz modellerin günlük sınırını ~50'den ~1.000'e çıkarır (ücretsiz modeller krediyi harcamaz).

### 3.5 Google Sheets

Ayrıntılı adımlar: [docs/kurulum.md](docs/kurulum.md#1-google-sheets-servis-hesabı). Özet:

1. Google Cloud'da proje → **Google Sheets API**'yi etkinleştir → **servis hesabı** → JSON anahtar indir.
2. Anahtarı proje klasörünün **dışına** koy:
   ```bash
   mkdir -p ~/.config/linkedin-agent
   mv <indirilen>.json ~/.config/linkedin-agent/sa.json
   chmod 600 ~/.config/linkedin-agent/sa.json
   ```
3. https://sheets.new ile boş bir tablo aç → **Paylaş** → servis hesabının e-postası (JSON'daki `client_email`) → **Düzenleyici**.
4. `.env`:
   ```
   SHEET_ID=<linkteki /d/ ile /edit arası>
   GOOGLE_SA_FILE=~/.config/linkedin-agent/sa.json
   ```
5. Tabloyu hazırla (başlık satırı, açılır listeler, son_tarih için metin biçimi):
   ```bash
   uv run agent sheets setup
   ```

### 3.6 Telegram

1. Telegram'da **@BotFather** → `/newbot` → token'ı `.env`'ye: `TELEGRAM_BOT_TOKEN=...`
2. Botu aç (`t.me/<bot_adı>`) → **Başlat** → bir mesaj yaz.
3. ```bash
   uv run agent telegram chat-id     # TELEGRAM_CHAT_ID=... satırını .env'ye yaz
   uv run agent telegram test        # deneme mesajı
   ```

### 3.7 Şirkete göre ayarlar

- [config/settings.yaml](config/settings.yaml) → `company.name`, `company.domain`, anahtar kelimeler, kaynaklar.
- [prompts/brand_guide.md](prompts/brand_guide.md) → şirketin sesi.
- [config/glossary.yaml](config/glossary.yaml) → terim sözlüğü (İngilizce → Türkçe) ve kodla yakalanan yasaklı kalıplar. Taslakta yeni bir yanlış ifade görünce buraya ekle.
- `settings.yaml` → `writing.hashtags` → kullanılabilecek hashtag havuzu.
- [prompts/examples/](prompts/examples/) → 3–5 örnek post. **Yazım kalitesini en çok bu etkiler.** Biçim: ilk satır `Başlık: ...`, sonra post. Eklemeden önce: `uv run agent check-example prompts/examples/<dosya>.md`

### 3.8 İlk deneme

```bash
uv run agent run --dry --force    # Sheets/Telegram'a yazmaz; taslaklar out/<hafta>-calismaN.md
uv run agent run --force          # canlı: taslaklar tabloya, özet Telegram'a
```

Bir çalışma ücretsiz modellerle ~20–25 dakika sürer ve ~20–25 model isteği harcar.

### 3.9 Zamanlayıcılar (systemd)

```bash
./deploy/install.sh               # kuru mod (agent run --dry)
./deploy/install.sh --live        # canlı mod (agent run)  ← şu an kurulu olan
./deploy/install.sh --remove      # kaldır
systemctl --user list-timers 'linkedin-*'
loginctl enable-linger $USER      # isteğe bağlı: oturum açılmadan da çalışsın
```

| Zamanlayıcı | Ne zaman | Komut |
|---|---|---|
| `linkedin-agent` | Pazartesi 10:00; kaçırılırsa ilk açılışta; oturum açılışından 5 dk sonra da dener | `agent run` |
| `linkedin-daily` | Her gün 09:00; kaçırılırsa ilk açılışta | `agent daily` |
| `linkedin-bot` (servis) | Sürekli (yalnızca canlı modda kurulur; çökerse 30 sn sonra yeniden başlar) | `agent bot` |

The Verge ve TechCrunch beslemeleri yalnızca son 1–2 günü gösterdiği için günlük toplama gerekli.

### 3.10 Make (yayınlama)

Adım adım: [docs/make-senaryosu.md](docs/make-senaryosu.md). Özet: Zamanlama (Salı/Perşembe 09:30)
→ Google Sheets *Search Rows* (durum = onay, son_tarih ≥ bugün, sira'ya göre, limit 1) →
**filtre: Row number Exists** → LinkedIn *Create a Company Text Post* → Google Sheets *Update a Row*
(durum = yayinlandi). Make profilinde saat dilimi **Europe/Istanbul** olmalı.

---

## 4. Haftalık kullanım (editör için)

1. **Pazartesi:** Telegram'a "Haftalık tarama bitti: … X taslak hazır" mesajı, ardından her taslak ayrı bir mesaj olarak gelir.
2. **Telegram'dan karar:**
   - **✅ Onayla** → tabloda `onay`.
   - **❌ Reddet** → sebep düğmeleri açılır (İlgisiz, Çok teknik, Zaten paylaşıldı, Zayıf kaynak, Kötü Türkçe) → tabloda `red` + sebep.
   - **↩️ Geri al** → karar geri alınır (`taslak`).
   - **Modele düzelttirmek:** taslak mesajına **yanıt** olarak `/revize <not>` yaz (ör. `/revize kancayı soruyla aç, ikinci paragrafı kısalt`). Model notla yeniden yazar, kod kontrolleri ve doğrulama çalışır (1–5 dk, 2–6 ücretsiz istek). Yeni sürüm tabloya yazılır, durum `taslak`'a döner (onaylıysa yeniden onaylaman gerekir) ve yeni bir mesaj olarak gelir; eski mesaj "ESKİ SÜRÜM" diye işaretlenir. Kalan sorun varsa listelenir, `dogrulama` sütununda ⚠️ görünür. Notların hepsi saklanır: `uv run agent notlar` ile bak, tekrar edenleri [prompts/brand_guide.md](prompts/brand_guide.md)'ye taşı.
   - **Metni kendin düzeltmek:** taslak mesajına **yanıt** olarak düzeltilmiş metnin tamamını gönder (en az 100 karakter). Tablodaki `post_metni` değişir; kaynak linkini silersen geri eklenir; kod kontrolleri uyarı verirse bildirir.
   - Mesajları kaybettiysen bota `/taslaklar` yaz ya da `uv run agent telegram send-drafts`.
   - Bilgisayar kapalıyken basılan düğmeler Telegram'da 24 saat bekler; bilgisayar o süre içinde açılırsa işlenir.
3. **Ya da tablodan:** `taslaklar` sayfasında her satır bir taslak; `sira` küçük olan önce yayınlanır. `durum` sütunundan seç:
   - **onay** → yayınlanabilir. Metni düzeltmek istersen `post_metni`'ni düzenle; **Make tablodaki son hali yayınlar.**
   - **red** → `red_sebebi`'ne bir sebep seç: `ilgisiz`, `cok_teknik`, `zaten_paylasildi`, `zayif_kaynak`, `kotu_turkce` (ya da kendin yaz). Sebepler gelecek haftaların puanlamasını etkiler; `kotu_turkce` yalnızca yazım sorunudur, konuyu etkilemez.
4. Haftada 2 yayın günü var (Salı, Perşembe): en fazla 2 taslak onaylamak yeterli. Fazlası bir sonraki slota kalır.
5. `son_tarih` geçen onaysız taslaklar otomatik `suresi_doldu` olur.
6. Ara sıra: `uv run agent review-examples` → düzelterek yayınladığın postları örnek havuzuna ekle (yazım kalitesi zamanla artar).

Taslaklar yapay zekâ modeli tarafından yazılır; bilgiler kaynağa aittir (her postun sonunda kaynak
linki var). Yayından önce metni okumak editörün sorumluluğundadır.

---

## 5. Komutlar

Hepsi proje klasöründe `uv run agent <komut>` ile çalışır. `--help` her komutun seçeneklerini gösterir.

| Komut | Ne yapar |
|---|---|
| `run` | Haftalık tam çalışma (bu hafta çalışıldıysa çıkar; yarım kaldıysa devam eder) |
| `run --force` | Bu hafta çalışıldıysa da yeni çalışma başlatır |
| `run --dry` | Sheets ve Telegram yok; taslaklar `out/` klasörüne Markdown olarak |
| `daily` | Günlük iş: topla + senkronize et + Salı hatırlatması (model yok) |
| `collect` | Yalnızca topla (model yok) |
| `score --force` | Topla + ele + puanla, ilk 10'u göster; çalışma açık kalır, `run` devam ettirir |
| `draft <id>` | Tek haber için yaz + kontrol + doğrula, ekrana bas (prompt denemeleri; durum değişmez) |
| `compare --items a,b --models m1,m2` | Model seçim testi → `out/karsilastirma-*.md` |
| `eval [id…]` | Prompt değerlendirmesi: haberleri güncel kurallarla yeniden yazar, eski/yeni taslak yan yana → `out/degerlendirme-*.md` (durum ve tablo değişmez; id verilmezse son çalışmanın taslakları) |
| `check-example <dosya> [--item id]` | Örnek postu kod kontrollerinden geçirir |
| `sync` | Sheets'teki kararları veritabanına çek |
| `review-examples` | Düzeltilerek yayınlanan postları örnek havuzuna ekle |
| `status` | Son çalışmalar, haber durumları, kalan ücretsiz istek, API anahtarının bitiş tarihi |
| `models list` / `models check` | Güncel ücretsiz modeller / ayardaki modeller yanıt veriyor mu |
| `sheets setup` | Tabloyu hazırla (bir kez) |
| `telegram chat-id` / `telegram test` | Sohbet id'sini bul / deneme mesajı (`chat-id` bot servisi çalışırken boş döner: güncellemeleri bot alır) |
| `telegram send-drafts` | Bekleyen taslakları düğmeli mesajlar olarak (yeniden) gönder |
| `bot` | Telegram onay botu (normalde `linkedin-bot` servisi çalıştırır; `/revize` dahil) |
| `notlar` | Telegram'dan verilen `/revize` notları |

---

## 6. Ayarlar

### `.env` (gizli, git'e eklenmez)

| Değişken | Açıklama |
|---|---|
| `OPENROUTER_API_KEY` | OpenRouter anahtarı (süresi var: `agent status` gösterir, 30 günden az kalınca Telegram'da uyarı) |
| `SHEET_ID` | Google Sheets tablosunun id'si |
| `GOOGLE_SA_FILE` | Servis hesabı anahtarının yolu (`~/.config/linkedin-agent/sa.json`) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Bildirimler |

### `config/settings.yaml`

| Bölüm | İçerik |
|---|---|
| `company` | Şirket adı ve alanı (puanlama ve yazım buna göre) |
| `schedule` | Saat dilimi, yayın günleri (`publish_weekdays`, son_tarih buna göre), hatırlatma günü, tarama penceresi |
| `sources` | Kaynakları aç/kapat, güvenilirlik puanları, arXiv kategorileri ve kelimeleri, RSS beslemeleri |
| `filter` | Yapay zekâ ve alan anahtar kelimeleri, başlık benzerlik eşiği, aday sayısı, kaynak başına sınır |
| `scoring` | Grup boyutu, seçilecek haber sayısı (`top_n`), kaynak başına seçim sınırı, kriter ağırlıkları |
| `enrich` | Kaynak metni için en az/en çok karakter |
| `writing` | Kelime aralığı, hashtag sınırı ve **havuzu**, yasaklı kelimeler, iskelet kuralları (kanca uzunluğu, madde sayısı, paragraf cümle sınırı), `link_placement` (`metin`: link postun sonunda; `yorum`: post linksiz, Make linki ilk yoruma yazar — yalnızca Make'e yorum adımı eklendikten sonra) |
| `llm` | OpenRouter adresi, zaman aşımı, yeniden deneme, yedek kota sınırı, **rol başına model listeleri** |

### `prompts/`

`score.md` (puanlama), `write.md` (yazım), `fix.md` (düzeltme isteği), `verify.md` (doğrulama),
`brand_guide.md` (marka sesi), `examples/` (örnek postlar). `$değişken` alanlarını kod doldurur.

---

## 7. Veriler nerede

| Yol | İçerik | Git'te |
|---|---|---|
| `data/agent.db` | SQLite veritabanı | Hayır |
| `data/agent-deneme-20261014.db` | İlk deneme günlerinin yedeği | Hayır |
| `logs/agent-YYYY-MM-DD.log` | Günlükler (8 hafta tutulur) | Hayır |
| `out/` | Kuru çalışma taslakları, model karşılaştırma raporları | Hayır |
| `~/.config/linkedin-agent/sa.json` | Google servis hesabı anahtarı (izin 600) | Proje dışında |
| `~/.config/systemd/user/linkedin-*` | Kurulu zamanlayıcılar | Proje dışında |
| Google Sheets `taslaklar` sayfası | Taslaklar ve editör kararları | – |

Baştan başlamak için `data/agent.db`'yi silmek (ya da yeniden adlandırmak) yeterli; toplanan
haberler ve çalışma geçmişi de gider.

---

## 8. Klasör yapısı

```
agent/
  cli.py              komut satırı
  config.py           settings.yaml + .env okuma
  runner.py           adımlar, haftalık kontrol, kilit, kaldığı yerden devam, bildirim
  bot.py              Telegram onay botu (düğmeler, yanıtla düzeltme)
  core/models.py      haber kaydı, durumlar, URL normalleştirme
  core/store.py       SQLite katmanı
  sources/            hf_papers, hackernews, arxiv, rss
  pipeline/           collect, filter, score, enrich, write, checks, verify, sheet_sync, compare, evaluate, prompts
  llm/                OpenRouter istemcisi (rol → modeller, yeniden deneme, yedek, JSON ayıklama, kota), jsonparse
  integrations/       sheets (Google Sheets), telegram
config/settings.yaml, glossary.yaml
prompts/              score, write, fix, verify, brand_guide, examples/ (örnek postlar)
deploy/               systemd servis/zamanlayıcı dosyaları, install.sh
docs/                 kurulum.md, make-senaryosu.md
tests/                test_core, test_checks, test_runner, test_bot, samples (geçerli örnek post), fixtures/ (kaynakların kayıtlı yanıtları)
PLAN.md               yapım planı ve kararlar
```

---

## 9. Testler

```bash
uv run pytest
```

62 test; ağa ve modele gitmez. Kapsam: kaynakların kayıtlı yanıtlarla ayrıştırılması, URL
normalleştirme ve tekrar elemesi, ön eleme kuralları, JSON ayıklama, yedek modele geçiş, kod
kontrolleri (gerçek taslak hatalarıyla; ilk AWS taslağındaki editör eleştirileri dahil), iskelet/hashtag havuzu/çeviri kalıbı kuralları, prompt değerlendirmesi, doğrulama karar kuralları, sahte model ve sahte tabloyla
uçtan uca çalışma (kaldığı yerden devam, tabloya tekrar eklememe, hata bildirimi, internet yokken
çıkma), son tarih hesabı, Telegram botu (onay, red + sebep, geri alma, yayınlanmışın kilidi,
yetkisiz sohbet, yanıtla düzeltme, `/revize` akışı ve korumaları).

---

## 10. Sorun giderme

| Belirti | Neden / çözüm |
|---|---|
| Telegram: "'write' adımında durdu: modellerin hiçbiri yanıt vermedi" | Ücretsiz modeller geçici olarak kapalı/sınırda. Bir sonraki tetiklemede kaldığı yerden devam eder. Sürerse `agent models check` → çalışmayanları `settings.yaml`'dan çıkar ya da `agent models list`'ten yenilerini ekle |
| "günlük ücretsiz model kotası doldu" | OpenRouter günlük sınırı (kredisiz ~50). Ertesi gün (03:00 TR) sıfırlanır; devam eder |
| Gemma hep 429 | Google'ın ücretsiz Gemma'sı yoğun; yedek modeller devreye girer |
| Taslak çıkmadı | `out/` (kuru) ya da `agent status` + günlük: elenme sebepleri (`kontrol:`, `doğrulama:`, `yetersiz kaynak metni`) |
| Pazartesi çalışmadı | Bilgisayar kapalıydı → ilk açılışta çalışır. `systemctl --user list-timers 'linkedin-*'`, `journalctl --user -u linkedin-agent -n 50` |
| Make "Validation failed for 1 parameter" | Search Rows'tan sonraki filtre (Row number → Exists) eksik |
| Make "used all your credits" | Organization → Subscription sayfasında plan/kredi durumu |
| Sheets hatası | Tablo servis hesabıyla **Düzenleyici** olarak paylaşılmış mı; `GOOGLE_SA_FILE` yolu doğru mu |
| Telegram düğmeleri tepki vermiyor | Bot servisi çalışıyor mu: `systemctl --user status linkedin-bot`, `journalctl --user -u linkedin-bot -n 30`. Yeniden başlat: `systemctl --user restart linkedin-bot` |
| "başka bir çalışma sürüyor" | Haftalık çalışma ile günlük iş/elle komut çakıştı; biri bitince tekrar dene |

---

## 11. Güvenlik

- `.env`, `data/`, `logs/`, `out/` ve proje kökündeki tüm `.json` dosyaları git'e eklenmez (`.gitignore`).
- Google servis hesabı anahtarı proje dışında (`~/.config/linkedin-agent/sa.json`, izin `600`).
- Agent tabloya yalnızca satır ekler ve `durum`'a `suresi_doldu` yazar; editörün düzelttiği metne dokunmaz.
- Telegram botu yalnızca `TELEGRAM_CHAT_ID`'den gelen düğme ve mesajları kabul eder; yalnızca editörün isteğiyle `durum`, `red_sebebi`, `post_metni` yazar.
- LinkedIn'e yalnızca Make'in resmi bağlantısıyla erişilir; tarayıcı otomasyonu yok.
- Ücretsiz modellere yalnızca herkese açık haber metinleri gönderilir.

---

## 12. Maliyet

| Kalem | Aylık |
|---|---|
| Python, uv, kütüphaneler, SQLite | 0 $ |
| Claude Code (kullanıcının mevcut Pro/Max aboneliği, limitinden düşer) | 0 $ ek |
| OpenRouter ücretsiz modeller (yedek) | 0 $ |
| Google Sheets + servis hesabı | 0 $ |
| Telegram | 0 $ |
| Make ücretsiz plan (~40 kredi/ay, sınır 1.000) | 0 $ |
| **Toplam** | **0 $** |

Claude çağrıları abonelik limitinden düşer; haftalık bir çalışma birkaç düzine kısa istektir.
Limit dolarsa o çalışma OpenRouter yedekleriyle tamamlanır.
