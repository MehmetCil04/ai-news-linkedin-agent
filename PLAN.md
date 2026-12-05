# LinkedIn Yapay Zekâ Haber Agent'ı: Python Yapım Planı (Revize)

**Seçilen yapı:** Agent Python ile yazılır ve kendi Linux bilgisayarımda çalışır. Haftada bir kez son taramadan bu yana çıkan içeriği tarar. Modeller OpenRouter'ın ücretsiz katmanından kullanılır. Onay Google Sheets'te verilir, yayınlamayı da Make Free bulutta yapar.

**Bu belge bir yapım planıdır; kod içermez.**

## 0. Önceki sürüme göre değişenler

| # | Değişiklik | Neden |
|---|---|---|
| 1 | **Sabit yayın tarihi yerine onay kuyruğu.** Agent her taslağa bir `sira` ve bir `son_tarih` verir. Make, sıradaki ilk onaylı ve süresi dolmamış satırı yayınlar. | Eski yapıda Salı taslağı reddedilirse Salı boş kalıyordu. Ayrıca Pazartesi çalışma gecikince Salı slotu zaten kaçıyordu. |
| 2 | **Windows yerine systemd user timer**, Python için de **uv** | Makine Linux, sistem Python'u 3.10. uv, sistemi bozmadan Python 3.12'yi ve sanal ortamı kurar. |
| 3 | **Tarama penceresi dinamik:** son başarılı toplamadan bu yana (−1 gün pay), en fazla 14 gün | Çalışma 10 gün gecikirse 3 günlük haber kaybolmasın. |
| 4 | **Durum değerleri küçük harf ve ASCII:** `taslak`, `onay`, `red`, `yayinlandi`, `suresi_doldu` | "Onay"/"onay" ya da "ı"/"i" farkı Make filtresini sessizce bozar. |
| 5 | **Deterministik kontroller koda taşındı:** tarih penceresi, kelime sayısı, hashtag sayısı, link, yasaklı kelimeler, **posttaki her sayının kaynakta geçmesi** | Ücretsiz modeller bu işleri tutarsız yapar. Kodla yapmak bedava ve kesin. |
| 6 | **Ücretsiz model gerçekleri:** günlük istek kotası, bozuk JSON, kaybolan modeller için başlangıç kontrolü (`models check`) ve toleranslı JSON ayrıştırma | Tamamen ücretsiz kullanımın asıl riski bunlar. |
| 7 | **Kaynak metni yetersizse haber elenir** (paywall, JS sitesi). Haber yalnızca başlıktan yazılmaz. | Uydurmanın en büyük kaynağı bu. |
| 8 | **Öğrenme döngüsü:** Sheets'te düzelttiğin son metin veritabanına geri çekilir. Düzeltilerek yayınlanan postlar zamanla örnek post havuzuna girer. | Elle yaptığın düzeltmeler ücretsiz modeli en ucuza iyileştiren veri. |
| 9 | **"Onay yok" hatırlatmasını agent'ın günlük işi gönderir** (`agent daily`, her gün çalışan zamanlayıcı) | Make'te "satır yoksa" dalı kurmak zor ve hataya açık; günlük iş zaten RSS toplama için gerekli. Make senaryosu yalnızca ara → yayınla → işaretle. |
| 11 | **Telegram'dan onay** (2026-10-15'te eklendi): her taslak düğmeli mesaj (✅/❌ + sebep, ↩️ geri al); taslağa yanıtla metin düzeltme. `agent bot` uzun sorgulama ile çalışan bir systemd servisi; kararlar Sheets'e yazılır, Sheets ana kayıt olarak kalır | Telefondan tek dokunuşla onay; tabloyu açma zorunluluğu kalkar |
| 12 | **Yazım kalitesi paketi** (2026-10-15, AWS taslağına gelen editör eleştirisinden): zorunlu post iskeleti (kanca → haber → • maddeler → örnekler → "Bizim yorumumuz:" → soru), Türkçe başlık (E sütunu; kaynak başlığı yeni N sütununda), terim sözlüğü ve yasaklı çeviri kalıpları (`config/glossary.yaml`), hashtag havuzu, yanıltıcı ifade kontrolü (doğrulamada), örnek post, `eval` komutu, `link_placement` ayarı. Ayrıntı: 9.4 | Sorunların yarısı eski kurallardan geliyordu: yorumu "tek cümle, kalite kontrol/makine görüsü" ile sınırlamak, "her şey Türkçe" kuralının etiketleri ve terimleri zorla çevirtmesi, liste ve soru kuralının olmaması |
| 10 | **Yapım sırası ince dikey dilimle başlar:** önce 2 kaynak → puanla → yaz → ekrana bas, sonra genişlet | Ücretsiz modellerin Türkçesinin yeterli olup olmadığı en erken öğrenilmeli. |

---

## 1. Genel Bakış

### 1.1 Akış

```
PAZARTESİ 10:00 (bilgisayarda; kapalıysa ilk açılışta)
  Python agent
    → Başlangıç kontrolü (son çalışma, model sağlığı)
    → Sheets'ten durumları senkronize et
    → Kaynakları tara (son toplamadan bu yana)
    → Ele, tekrarları çıkar
    → OpenRouter: puanla → derin oku → yaz → kod kontrolleri → doğrula
    → Google Sheets'e taslakları sıralı ekle (sira, son_tarih)
    → Telegram: "taslaklar hazır"

PAZARTESİ–SALI (sen, telefondan da olur)
  Sheets'te durum = onay / red, gerekirse metni düzelt

SALI ve PERŞEMBE 09:30 (Make Free, bulutta)
  durum = onay ve son_tarih >= bugün olan, sırası en küçük satırı yayınla → yayinlandi
  Satır yoksa: Telegram'a "onay bekleyen taslak var" hatırlatması (yalnızca Salı)
```

### 1.2 Neden bu yapı?

| Karar | Gerekçe |
|---|---|
| Agent bilgisayarda | Sunucu maliyeti yok. systemd'nin `Persistent=true` ayarı kaçırılan çalışmayı ilk açılışta yapar. |
| Yayınlama Make'te | Bilgisayar kapalıyken de yayın yapılır. Resmi LinkedIn bağlantısı kullanılır. |
| Onay Sheets'te | Webhook ya da tünel gerekmez, telefondan kullanılır. |
| Yayın kuyruğu | Reddedilen taslak slotu boşaltmaz, onaylanan bir sonraki taslak yayınlanır. |
| OpenRouter | Tek anahtar, OpenAI uyumlu. Ücretliye geçiş yalnızca ayar değişikliği. |

### 1.3 Maliyet

| Kalem | Aylık |
|---|---|
| Python, uv, kütüphaneler | 0 $ |
| OpenRouter ücretsiz modeller | 0 $ (bkz. 4.3; bir kerelik 10 $ yükleme günlük kotayı büyük ölçüde artırır, kredi harcanmaz) |
| Google Sheets + servis hesabı | 0 $ |
| Make Free | 0 $ (~60–80 kredi/ay; sınır 1.000) |
| Telegram botu | 0 $ |
| **Toplam** | **0 $** |

---

## 2. Haftalık Akış

### 2.1 Zaman çizelgesi

| Gün / saat | Ne olur | Kim |
|---|---|---|
| Pazartesi 10:00 (kapalıysa ilk açılışta) | Tarama ve taslak üretimi | Agent |
| Pazartesi–Salı sabahı | Onay / red / düzeltme | Sen |
| Salı 09:30 | Kuyruktaki 1. onaylı post | Make |
| Perşembe 09:30 | Kuyruktaki sıradaki onaylı post | Make |
| (İsteğe bağlı) Cuma 09:30 | 3. post | Make |

**Gecikme durumu:** Agent Salı öğleden sonra çalışırsa Salı slotu boş geçer, onaylanan ilk post Perşembe çıkar. Kuyruk yapısı sayesinde ek bir şey yapmaya gerek kalmaz.

### 2.2 Bir çalışmanın adımları

| # | Adım | Ne yapar | Model? |
|---|---|---|---|
| 0 | **Başlangıç kontrolü** | Bu ISO haftasında bitmiş bir çalışma varsa çıkar (gün saymak yerine hafta: elle yapılan bir çalışma Pazartesi döngüsünü kaydırmaz). Yarım kalmış bir çalışma varsa kaldığı adımdan devam eder. | Hayır |
| 0b | **Model sağlığı** | Ayardaki her rol için listedeki modellere 1 token'lık deneme isteği atar. Yanıt vermeyeni o çalışmada atlar. Hiçbiri yanıt vermezse durur ve Telegram'a yazar. | Minimal |
| 1 | **Senkronizasyon** | Sheets'ten `durum`, `red_sebebi`, son `post_metni` ve `yayin_linki` alanlarını DB'ye çeker. `son_tarih`'i geçmiş onaysız satırları `suresi_doldu` yapar. | Hayır |
| 2 | **Topla** | Pencere: son başarılı toplama − 1 gün → şimdi (en fazla 14 gün) | Hayır |
| 3 | **Normalleştir** | Ortak alanlar; URL temizleme (utm, arXiv sürüm eki `v2`, `www`) | Hayır |
| 4 | **Ön eleme** | Tarih, URL tekrarı, başlık benzerliği (rapidfuzz), anahtar kelime, daha önce işlenmişler. Hedef 40–60 aday. | Hayır |
| 5 | **Puanla** | 10'arlı gruplar, rubrik, JSON. En iyi 5'i seçer (yazım ve doğrulamadan elenenler için pay). | Evet |
| 6 | **Derin oku** | trafilatura ile ana metin. **Kaynak metni 1.500 karakterin altındaysa** önce RSS özetiyle tamamlar, yine yetmezse adayı eler ve sıradakine geçer. | Hayır |
| 7 | **Yaz** | Türkçe post ve iddia listesi (iddia + destekleyen kaynak cümlesi). Kaynak linkini model yazmaz, kod ekler. | Evet |
| 8 | **Kod kontrolleri** | 120–220 kelime, en fazla 4 hashtag, yasaklı kelime yok, **posttaki her sayı kaynak metinde geçiyor**. Geçemezse hata listesiyle bir kez yeniden yazdırır. | Hayır |
| 9 | **Doğrula** | Farklı aileden bir model iddiaları yeniden çıkarır, kaynakla karşılaştırır: GEÇTİ / DÜZELT / REDDET | Evet |
| 10 | **Düzelt** | DÜZELT kararı alan taslak bir kez yeniden yazılır ve 8 ile 9 tekrar çalışır. İkinci kez geçemezse elenir. | Evet |
| 11 | **Sheets'e yaz** | Geçenleri puan sırasına göre `sira` ve `son_tarih` (bir sonraki Pazartesi) ile ekler. **Tekrar ekleme yapmaz:** id tabloda varsa atlar. | Hayır |
| 12 | **Bildir** | Telegram özeti | Hayır |
| 13 | **Kaydet** | Çalışma kaydı, model başına istek sayıları, hatalar | Hayır |

**Haftalık istek tahmini:** 5 puanlama + 5 yazım + ~2 yeniden yazım + 5 doğrulama + ~2 düzeltme + 6–9 sağlık kontrolü ≈ **25–30 istek**.

---

## 3. Kaynaklar

| Kaynak | Erişim | Not |
|---|---|---|
| **HF Daily Papers** | `huggingface.co/api/daily_papers?date=YYYY-MM-DD`, pencere içindeki her gün için | Makalelerde ana kaynak. Beğeni sayısı ilgi sinyali, özet JSON'da hazır. |
| **arXiv** (cs.AI, cs.CV, cs.LG, cs.RO) | arXiv API, `submittedDate` aralığı + anahtar kelime sorgusu | API kuralı: istekler arasında en az 3 sn. Tam metin için önce `arxiv.org/html/<id>`, yoksa özet. |
| **Hacker News** | Algolia `search_by_date`, `created_at_i` aralığı + puan eşiği | Yalnızca harici linki olan hikâyeler |
| **Lab blogları** (DeepMind, Anthropic, OpenAI, Meta AI, NVIDIA) | RSS | Haftalık çekim yeterli |
| **Teknoloji haberleri** (MIT TR, The Verge AI, TechCrunch AI, IEEE Spectrum) | Kategori RSS beslemeleri | Paywall'lu sitelerde derin okuma başarısız olabilir, 2.2/6'daki kural uygulanır. |
| **Sektör yayınları** (şirketin alanı) | RSS | Alanla ilgi puanını taşıyan kaynak |

- **RSS'te kaçan haberler:** Önce kategori beslemelerini kullan. Yine kaçıyorsa, model kullanmayan `collect` komutunu ikinci bir timer'la hafta içi her gün çalıştır. Toplanan haberler DB'de birikir, haftalık çalışma onları da kullanır.
- **Her besleme `settings.yaml`'da** ad, URL, tür, güvenilirlik puanı (0–10) ve açık/kapalı bilgisiyle tutulur.
- İlk çalışmada bir beslemenin URL'si hata verirse çalışma durmaz; o kaynak atlanır ve Telegram özetinde "kaynak hatası" olarak geçer.

---

## 4. Modeller: OpenRouter (ücretsiz)

### 4.1 Rol bazlı seçim

| Rol | Ne arıyoruz | Not |
|---|---|---|
| Puanlama | JSON'u düzgün veren hızlı model | Orta kalite yeterli |
| Yazım | Türkçesi en iyi ücretsiz model | En kritik seçim, 9.2'deki testle belirlenir |
| Doğrulama | Yazım modelinden **farklı aileden** | Aynı aile kendi hatasını görmeyebilir |
| Yedek | Her rol için 2–3 alternatif, sıralı | Ücretsiz modeller sık değiştiği için en az 2 |

### 4.2 Kurallar
- **Model adları ayar dosyasında**, rol başına sıralı bir liste olarak.
- **OpenAI Python kütüphanesi**, `base_url` OpenRouter'a ayarlanır.
- **Hata yönetimi:** 429 ve 5xx hatalarında artan beklemeyle 3 deneme, sonra listedeki bir sonraki model. Hepsi başarısızsa durum DB'ye yazılır, Telegram'a bildirilir ve çalışma yarım olarak işaretlenir. Bir sonraki tetiklemede kaldığı yerden devam eder.
- **Zaman aşımı:** Ücretsiz modeller yavaş olabilir, istek başına 120 sn.
- **JSON:** `response_format` desteğine güvenme. Yanıttaki ilk JSON bloğunu toleranslı biçimde ayıkla ve pydantic ile doğrula. Bozuksa hata mesajıyla bir kez "düzelt" isteği at, yine bozuksa sıradaki modele geç.
- **İstek sayacı:** model ve gün bazında DB'de tutulur. Günlük kota yaklaşınca yeni istek atılmaz, çalışma ertesi tetiklemeye bırakılır.
- **Gizlilik:** Ücretsiz modellerde bazı sağlayıcılar veriyi eğitimde kullanabilir. Gönderilen veri herkese açık haber olduğu için sorun değil. Ancak OpenRouter gizlilik ayarı çok kısıtlıysa bazı ücretsiz modeller hiç görünmez; ayarı buna göre yap.

### 4.3 Ücretsiz katman sınırları
- Ücretsiz modellerin dakika ve gün bazında istek sınırı var. Günlük sınır, hesaba hiç kredi yüklenmemişse düşük, en az 10 $ yüklenmişse yüksek (yazım tarihinde yaklaşık 50'ye karşı 1.000 istek/gün). **Güncel değerleri OpenRouter dokümanından teyit et.**
- Normal haftalık kullanım (~30 istek) düşük sınıra da sığar. **Model seçim testi (9.2) ve prompt ayarlama dönemi sığmaz.** Bu yüzden bir kerelik 10 $ yükleme yine öneriliyor: ücretsiz modeller kredi harcamaz, yalnızca kota açılır.
- Ücretliye geçiş: `settings.yaml`'da yazım rolünün ilk modelini değiştirmek yeterli.

---

## 5. Google Sheets: Taslak ve Onay Tablosu

### 5.1 Sütunlar (sıra sabit; Make sütun harfine bağlı)

| Sütun | Kim | Açıklama |
|---|---|---|
| A id | Agent | Haberin benzersiz kimliği (normalize URL'nin hash'i) |
| B hafta | Agent | ISO hafta, ör. `2026-W42` |
| C sira | Agent | Yayın önceliği (1 = ilk). İstersen elle değiştirebilirsin. |
| D son_tarih | Agent | `YYYY-MM-DD` metin; çalışmadan sonraki ilk yayın gününün haftasının ertesi Pazartesisi (Pazartesi çalışmasında o haftanın Salı+Perşembesi kapsanır). Bu tarihten sonra yayınlanmaz. |
| E baslik | Agent | |
| F kaynak_linki | Agent | |
| G puan | Agent | Toplam puan + tek cümle gerekçe |
| H post_metni | Agent, sen düzeltirsin | Make bu sütunun son halini yayınlar |
| I dogrulama | Agent | ör. "6 iddia, 6 destekli" |
| J durum | Sen ve Make | `taslak` / `onay` / `red` / `yayinlandi` / `suresi_doldu` |
| K red_sebebi | Sen | Açılır liste + serbest metin: `ilgisiz`, `cok_teknik`, `zaten_paylasildi`, `zayif_kaynak`, `kotu_turkce` |
| L yayin_tarihi | Make | |
| M yayin_linki | Make | |

### 5.2 Kurallar
- **J ve K sütunlarında veri doğrulama (açılır liste)** kullan; serbest yazım olmasın.
- **D sütununu "düz metin" biçiminde tut.** Agent değerleri `RAW` modunda yazar. Böylece Sheets bunları tarihe çevirmez ve Make'teki metin karşılaştırması çalışır.
- **Sahiplik:** Agent yalnızca **satır ekler** ve süresi dolanları `suresi_doldu` yapar. `post_metni`'ne ve senin değiştirdiğin hiçbir alana yazmaz. Eşleştirme satır numarasıyla değil, `id` ile yapılır.
- **Öğrenme:** Senkronizasyonda yayınlanan postun son metni ile agent'ın ilk taslağı DB'de birlikte saklanır. Çok düzeltilmiş ve yayınlanmış postlar `prompts/examples/` havuzuna aday olur. Havuza alma kararını `review-examples` komutuyla sen verirsin.
- **Red sebepleri** son 8 haftadan özetlenip puanlama prompt'una bağlam olarak eklenir.

### 5.3 Python'dan erişim
- Google Cloud'da proje aç, Sheets API'yi etkinleştir, servis hesabı oluştur.
- JSON anahtarını **proje klasörünün dışında** tut (ör. `~/.config/linkedin-agent/sa.json`, izinler `600`). `.env` yalnızca bu dosyanın yolunu içerir.
- Tabloyu servis hesabının e-postasıyla **düzenleyici** olarak paylaş.

---

## 6. Make Free: Yayınlama Senaryosu

### 6.1 Senaryo (tek senaryo)
1. **Zamanlama:** Salı ve Perşembe (isteğe bağlı Cuma) 09:30. **Make profilindeki saat dilimini Europe/Istanbul yap.**
2. **Google Sheets → Search Rows (Advanced):** sorgu mantığı: `J = 'onay' AND D >= bugün (YYYY-MM-DD) ORDER BY C ASC LIMIT 1`. "Bugün", Make'te `formatDate(now; "YYYY-MM-DD")` ile üretilir.
3. **LinkedIn → Create a Company Text Post:** yalnızca `post_metni` (kaynak linkini agent metne kendisi ekler: `Kaynak: <link>`, hashtag satırının üstüne). Ardından **Google Sheets → Update a Row** (J = `yayinlandi`, L, M doldurulur). Satır bulunamazsa senaryo hiçbir şey yapmadan biter. Adım adım kurulum: [docs/make-senaryosu.md](docs/make-senaryosu.md).
4. **Hata bildirimi:** Make'in hata e-postasını açık bırak. LinkedIn bağlantısının yetkisi zamanla düşebilir; böyle bir hata gelince bağlantıyı yeniden yetkilendir.

### 6.2 Gereksinimler
- Bağlantıyı kuran LinkedIn hesabı şirket sayfasında **Süper admin veya İçerik admini** olmalı.
- Free planda en fazla 2 aktif senaryo var; bu kurulum 1 senaryo kullanır.

### 6.3 Kredi tahmini
Ayda ~13 çalışma × ~5 işlem ≈ **65 kredi** (sınır 1.000).

### 6.4 Test sırası
Önce LinkedIn modülünü devre dışı bırakıp yalnızca Sheets güncellemesiyle ve "Run once" ile dene. Sonra test için kişisel bir sayfaya ya da tek bir gizli posta yayınla. En son şirket sayfasına aç.

---

## 7. Telegram Bildirimleri

Agent yalnızca mesaj gönderir (Bot API `sendMessage`), komut dinlemez.

| Ne zaman | Kim gönderir | Mesaj |
|---|---|---|
| Çalışma bitti | Agent | "Tarama bitti: 214 haber, 47 aday, 3 taslak hazır. Kaynak hatası: The Verge. Tablo: [link]" |
| Taslak çıkmadı | Agent | "Bu hafta doğrulamadan geçen taslak yok. Sebepler: 2 yetersiz kaynak, 1 reddedildi." |
| Hata | Agent | "Çalışma 'yazım' adımında durdu: yazım modellerinin hiçbiri yanıt vermedi. Bir sonraki açılışta devam edecek." |
| Salı, onay yok | Agent (`daily`) | "Bu haftanın 3 taslağı onay bekliyor; onaylı taslak yok." |

---

## 8. Proje Yapısı

### 8.1 Klasörler

| Yol | Sorumluluk |
|---|---|
| `pyproject.toml` + `uv.lock` | Bağımlılıklar (uv ile yönetilir) |
| `config/settings.yaml` | Kaynaklar, model rolleri ve sıralı yedekleri, eşikler, yayın günleri, anahtar kelimeler, yasaklı kelimeler |
| `.env` | OpenRouter anahtarı, Telegram token ve sohbet ID'si, Sheet ID, servis hesabı dosyasının yolu |
| `prompts/` | score, write, verify, fix prompt'ları; `brand_guide.md`; `examples/` (örnek postlar) |
| `agent/sources/` | `hf_papers`, `arxiv`, `hackernews`, `rss` (hepsi aynı arayüzle) |
| `agent/core/models.py` | Ortak haber kaydı + durum makinesi: `collected → filtered → scored → selected → enriched → drafted → checked → verified → pushed` (`rejected` her adımdan) |
| `agent/core/store.py` | SQLite: `items`, `drafts`, `runs`, `llm_calls`, `feedback` tabloları |
| `agent/pipeline/` | `collect`, `filter`, `score`, `enrich`, `write`, `checks` (kod kontrolleri), `verify` |
| `agent/llm/` | OpenRouter istemcisi: rol → sıralı modeller, yeniden deneme, yedek, JSON ayıklama, sayaç, sağlık kontrolü |
| `agent/integrations/` | `sheets`, `telegram` |
| `agent/cli.py` | Komutlar (8.3) |
| `deploy/` | systemd `.service` ve `.timer` dosyaları |
| `data/`, `logs/` | SQLite ve günlükler (git dışı). Günlükler 8 hafta tutulur. |
| `tests/` | `fixtures/` (kaynakların kaydedilmiş örnek yanıtları) + birim testleri + `eval/` setleri |

### 8.2 Kütüphaneler

| İhtiyaç | Kütüphane |
|---|---|
| Ortam ve Python sürümü | **uv** (Python 3.12) |
| RSS | feedparser |
| HTTP | httpx |
| Ana metin | trafilatura |
| Model | openai |
| Veri doğrulama | pydantic |
| Ayarlar | pydantic-settings + PyYAML |
| DB | sqlite3 (standart kütüphane) |
| Başlık benzerliği | rapidfuzz |
| Yeniden deneme | tenacity |
| Sheets | gspread + google-auth |
| CLI | typer (ya da argparse) |
| Test | pytest |

### 8.3 Komutlar

| Komut | Ne yapar |
|---|---|
| `run` | Haftalık tam çalışma (haftalık kontrol ve yarım kalan çalışmadan devam dahil) |
| `run --force` | Bu hafta çalışıldıysa da çalışır |
| `run --dry` | Sheets ve Telegram yok; taslaklar `out/<hafta>.md` dosyasına yazılır |
| `collect` | Yalnızca toplar (model yok) |
| `score` | Toplanmış adayları puanlar ve ilk 10'u listeler |
| `draft <id>` | Tek bir haber için yaz + kontrol + doğrula; prompt denemeleri için |
| `sync` | Sheets durumlarını DB'ye çeker |
| `models check` | Ayardaki tüm modelleri dener, yanıt verip vermediklerini ve gecikmelerini tablo olarak basar |
| `status` | Son çalışma, adım durumları, bu haftaki istek sayıları |
| `review-examples` | Düzeltilerek yayınlanan postları gösterir, örnek havuzuna eklemeyi sorar |

---

## 9. Kalite: Prompt'lar ve Testler

### 9.1 Prompt kuralları

**Puanlama:** Rubrik: Yenilik %25, Etki %25, Şirket alanıyla ilgi %25, Anlaşılırlık %15, Kaynak güvenilirliği %10. Kaynak güvenilirliği ayardaki puandan gelir, modele sorulmaz. Her kriter için kalibrasyon örneği verilir. Son 60 günde paylaşılan konular ve son 8 haftanın red özeti bağlam olarak eklenir. Çıktı yalnızca JSON.

**Yazma:** Marka rehberi ve 3–5 örnek post (ücretsiz modellerde bağlam kısa tutulmalı). Yalnızca kaynak metindeki bilgiler kullanılır. İddia listesi her iddia için destekleyen kaynak cümlesiyle birlikte verilir. Yorum "Bizim yorumumuz:" paragrafında, net bir görüşle verilir; uydurma rakam ya da kesin vaat içermez. Biçim: 150–250 kelime, 9.4'teki iskelet, link, 3–4 hashtag (havuzdan), abartılı ifade yok, kaynaktan kopya cümle yok. *Bu biçim kuralları ayrıca kodla da kontrol edilir (2.2/8).*

**Doğrulama:** İddialar yeniden çıkarılır, yazım modelinin listesine güvenilmez. Her iddia için destekleniyor / desteklenmiyor / kısmen kararı verilir. Olgu gibi sunulmuş yorumlar ve kaynakta geçse bile yanıltıcı kullanılan bilgiler ("açık kaynak" genellemesi, örnek şirketi kullanıcı gibi göstermek) işaretlenir. *Tarih kontrolü kodda yapıldığı için buradan çıkarıldı.*

### 9.2 Model seçim testi (yazım prompt'unu kesinleştirmeden önce)
- 5 haberlik bir set hazırla: 2 makale, 2 haber, 1 sektör haberi.
- `models check` ile o gün çalışan ücretsiz modellerden 3–4 aday seç; her biri aynı haberler için post yazsın.
- Her postu 1–5 arası puanla: Türkçe doğallık, doğruluk, marka diline uyum. Ayrıca kod kontrollerinden ilk denemede geçme oranına bak.
- **Karar eşiği:** En iyi ücretsiz modelin Türkçe doğallık ortalaması 3,5'in altındaysa ücretli yazım modeline geçmeyi yeniden değerlendir (ayda 1–2 $).
- En iyisi yazım rolüne, farklı aileden en iyisi doğrulama rolüne; diğerleri yedek olur.

### 9.3 Testler

| Test | Amaç | Ölçüt |
|---|---|---|
| Kaynak testleri | `fixtures/` içindeki kayıtlı yanıtlar doğru normalize ediliyor mu? (ağ yok) | Zorunlu alanlar dolu |
| Eleme testi | Bilinen tekrarlar (aynı URL, `v1`/`v2`, benzer başlık) yakalanıyor mu? | %100 |
| Kod kontrolleri testi | Kelime sayısı, hashtag, yasaklı kelime, kaynakta olmayan sayı | %100 |
| Puanlama değerlendirmesi | Elle puanlanmış 30 haber; modelin ilk 5'i ile senin ilk 5'in örtüşmesi | En az 3/5 |
| Doğrulama değerlendirmesi | Bilerek hata eklenmiş 10 post | En az 9/10 (sayı hataları kodda yakalandığı için ölçüt biraz gevşetildi) |
| Kuru çalıştırma | 2 hafta `run --dry` | Taslakların çoğu küçük düzeltmeyle yayınlanabilir |

---

### 9.4 Yazım kalitesi (2026-10-15)

| Sorun (editör eleştirisi) | Önlem | Nerede |
|---|---|---|
| Yazım hatası, çeviri kokan ifade ("donanım tarafsı", "humanoid dağıtımı", "uç dağıtım") | Terim sözlüğü prompt'a girer; yasaklı kalıplar kodla yakalanır, model önerilen karşılıkla düzeltir | `config/glossary.yaml`, `checks.py` |
| Başlık İngilizce | Model Türkçe `baslik` da yazar, kodla kontrol edilir; E sütunu Türkçe başlık, N kaynak başlığı | `write.md`, `checks.check_title`, `sheets.py` |
| Kanca yok, metin duvar gibi | İskelet zorunlu; ilk satır ≤140 karakter, 3–6 madde (•), paragraf ≤3 cümle | `write.md`, `checks.check_structure` |
| "Açık kaynak" belirsiz | Yazımda kesinlik kuralı; doğrulamada "yanıltıcı ifade" → kısmen → düzeltme | `write.md`, `verify.md` |
| Yorum zayıf ve dar | "Bizim yorumumuz:" paragrafı zorunlu, konuya bağlı, alana köprü zorunlu değil, en fazla 1 "-abilir" | `write.md`, `checks.py` |
| Etkileşim sorusu yok | Post soruyla bitmek zorunda | `checks.py` |
| Türkçeye çevrilmiş hashtag'ler | Hashtag havuzu (+ postta adı geçen şirket/ürün) | `settings.yaml` → `writing.hashtags` |
| Gövdedeki link erişimi düşürür | `link_placement: yorum` seçeneği; Make'e yorum kutusu eklenip denenince açılacak | `settings.yaml`, `docs/make-senaryosu.md` |

Eleştirideki örnek kapanış ("OTA sürelerini haftalardan saatlere indirecektir") kaynakta olmayan sayısal bir tahmin olduğu için kural dışı; yorum cesur olabilir ama rakam/vaat uydurmaz. Sim-to-Real gibi bir kanca da ancak kaynakta o sorun geçiyorsa kullanılır.

**Ölçme:** `agent eval` aynı haberleri güncel kurallarla yeniden yazar ve eski taslakla yan yana koyar (durum ve tablo değişmez). Prompt ya da sözlük değiştikçe çalıştırılır.

**Sonraki adımlar (henüz yapılmadı):**
- ✅ *Telegram'dan revize notu* (yapıldı): taslağa yanıt olarak "/revize <not>" → model notla yeniden yazar, kontrol + doğrulama (her biri en fazla bir düzeltme), yeni sürüm tabloya ve yeni mesaj olarak gelir; durum `taslak`'a döner. Haftalık akıştan farkı: elenmez, kalan sorunlar uyarı olarak gösterilir. Notlar `notes` tablosunda; `agent notlar` ile görülür, tekrar edenler marka rehberine taşınır.
- *Editör adımı:* doğrulamadan sonra başka bir model rubrikle puanlar ve somut düzeltme ister. Haftada +10–15 istek; ücretsiz günlük kota (50) sınıra gelir. `eval` sonuçlarına göre karar verilecek; sürekli açılacaksa 10 $ yükleme.
- ✅ *Örnek havuzu:* 3 örnek (AWS haberi, photonicSENS makine görüsü haberi, insan gösterimi makalesi). Not: `eval` bu üç haberde örneği kopyalayacağı için yanıltıcı olur; değerlendirmeyi yeni haftaların haberleriyle yap.

## 10. Zamanlama: Linux

### 10.1 Kurulum
- **uv** ile Python 3.12 ve proje ortamı kurulur; sistem Python'una (3.10) dokunulmaz.
- **systemd user timer** (`deploy/` altında):
  - `linkedin-agent.timer`: `OnCalendar=Mon 10:00`, `Persistent=true` (bilgisayar o saatte kapalıysa ilk açılışta çalışır). Ek olarak açılıştan 5 dakika sonra tetiklenir; ağ bağlantısının gelmesi için bekleme payı.
  - `linkedin-agent.service`: `Type=oneshot`, proje ortamındaki Python ile `run`. Çıktı journald'ye gider.
  - User timer'lar normalde yalnızca oturum açıkken çalışır. Oturum açmadan da çalışsın istiyorsan `loginctl enable-linger` komutunu bir kez çalıştır.
  - Etkinleştirme: `systemctl --user enable --now linkedin-agent.timer`; kontrol: `systemctl --user list-timers`.
- `linkedin-daily.timer`: her gün 09:00 `agent daily` → RSS toplama (Verge/TechCrunch beslemeleri yalnızca son 1–2 günü gösteriyor; 14.10'da doğrulandı), Sheets senkronizasyonu, süre dolumu, Salı onay hatırlatması. Kurulum: `./deploy/install.sh` (varsayılan kuru mod), ayrıntılar [docs/kurulum.md](docs/kurulum.md).

### 10.2 Güvenlik ağı: agent'ın kendi kontrolü
- Çalışma başında DB'ye bakılır: bu ISO haftasında bitmiş bir çalışma varsa agent sessizce çıkar.
- **Kilit dosyası:** Aynı anda iki çalışma başlarsa (timer + elle), ikincisi çıkar.
- **Yarım kalan çalışma:** Her haber kendi durumunu taşıdığı için bir sonraki tetiklemede yalnızca eksik adımlar yapılır. Sheets'e ekleme `id` kontrolüyle yapıldığı için tekrar yazılmaz.
- Ağ yoksa (ilk istekte DNS hatası) Telegram'a yazmadan çıkar; bir sonraki tetiklemeye bırakır.

---

## 11. Yapım Sırası

| Aşama | Hedef | Çıktı | Süre (yarı zamanlı) |
|---|---|---|---|
| **0. Hazırlık** | Marka rehberi, rubrik, 3–5 örnek post. OpenRouter (+ isteğe bağlı 10 $), Google Cloud servis hesabı, Telegram botu, Make hesabı. `git init` ve `.gitignore`. | Hesaplar ve anahtarlar hazır | 1–2 gün |
| **1. İnce dilim** ✅ | uv projesi, ayarlar, veri modeli, SQLite, **HF Papers + HN** toplayıcıları, eleme, LLM istemcisi (yedek + JSON ayıklama), puanlama, derin okuma (yetersiz kaynak kuralıyla; HN'de başlıktan yazmamak için öne alındı), yazım, `run --dry`, `models check` | Gerçek haberlerden ilk Türkçe taslaklar dosyada | 3–4 gün |
| **2. Model seçimi** (ilk tur ✅) | 9.2'deki test (`agent compare`). 14.10: 8 ücretsiz model × 3 haber → yazımda Nemotron 3 Ultra önde; Gemma 429 nedeniyle denenemedi, tekrar denenecek | Roller belirlendi, ücretsiz kalma kararı teyit edildi | 1 gün |
| **3. Kalite** ✅ | kod kontrolleri (+ yabancı karakter, İngilizce sızıntısı, köşeli parantez), düzeltme döngüsü, seçimde çeşitlilik, farklı aileden doğrulama (karar kodda: GEÇTİ/DÜZELT/REDDET, atıf kontrolü dahil), `draft <id>` | Doğrulanmış taslaklar | 3 gün |
| **4. Kaynakları tamamla** ✅ | arXiv (cs.CV + cs.RO, alan kelimeleri; ~30 makale/hafta) + 13 RSS beslemesi, fixture testleri | Tüm kaynaklar | 1–2 gün |
| **5. Sheets ve Telegram** ✅ (kod) | Ekleme (id kontrolüyle), senkronizasyon, süre dolumu, puanlamaya red/paylaşım bağlamı, bildirimler, `sheets setup`, `telegram test/chat-id`, `review-examples` — canlı deneme hesaplar kurulunca | Taslaklar tabloda, bildirim geliyor | 1–2 gün |
| **6. Make ve zamanlama** ✅ (dosyalar) | systemd zamanlayıcıları + `deploy/install.sh`, `daily` komutu, Make rehberi ([docs/make-senaryosu.md](docs/make-senaryosu.md)); kurulumu ve Make senaryosunu sen yaparsın | Uçtan uca çalışıyor (yayın kapalı) | 1 gün |
| **7. Kuru çalıştırma** | 2 hafta; prompt ve eşik ayarı, red sebeplerinin puanlamaya etkisi | Taslak kalitesi yeterli | 2 hafta |
| **8. Canlıya geçiş** | LinkedIn modülünü aç; önce haftada 1 post, sonra 2–3. `review-examples` ile örnek havuzunu büyüt. | İlk postlar yayında | – |

Toplam: yaklaşık **2–3 hafta geliştirme + 2 hafta kuru çalıştırma**.

---

## 12. Riskler ve Önlemler

| Risk | Önlem |
|---|---|
| Bilgisayar Pazartesi kapalı | `Persistent=true` + açılış tetikleyicisi + haftalık kontrol + yayın kuyruğu (Salı kaçarsa Perşembe yayınlanır) |
| Ücretsiz model kalktı veya yavaşladı | Rol başına sıralı 2–3 yedek, `models check`, çalışma başında sağlık kontrolü |
| Ücretsiz modelin Türkçesi zayıf | 9.2'deki karar eşiği, kod kontrolleri, insan onayı, düzeltilmiş postlardan öğrenme |
| Günlük kota | İstek sayacı, kota dolunca ertesi tetiklemeye bırakma, isteğe bağlı 10 $ yükleme |
| Bozuk JSON | Toleranslı ayıklama + pydantic + 1 düzeltme isteği + yedek model |
| Model uydurur | Kaynakla sınırlı yazım, yetersiz kaynakta eleme, sayı kontrolü kodda, farklı aileden doğrulama, insan onayı |
| Reddedilen taslak slotu boşaltır | Kuyruk: sıradaki onaylı post yayınlanır |
| Eski taslak yayınlanır | `son_tarih` filtresi Make'te; agent süresi geçenleri `suresi_doldu` yapar |
| Sheets'te elle değişiklik ezilir | Agent yalnızca ekler; eşleştirme `id` ile; `post_metni`'ne yazmaz |
| Durum yazım hatası Make'i bozar | Küçük harf ASCII değerler + açılır liste |
| Tarih biçimi kayar | `son_tarih` düz metin, `RAW` modunda yazılır |
| Make LinkedIn bağlantısı düşer | Make hata e-postası açık; aşama 6'daki kapalı modülle test |
| Gizli bilgi sızıntısı | `.env` ve servis hesabı anahtarı git dışında (anahtar proje klasörünün dışında, izin `600`) |
| LinkedIn hesap riski | Yalnızca Make'in resmi bağlantısı, tarayıcı otomasyonu yok |

---

## 13. Sonraki Adımlar
- **Kalite:** Yazım rolüne ücretli model (yalnızca ayar değişikliği; ayda 1–2 $).
- **Bilgisayardan bağımsızlık:** Aynı kodu GitHub Actions'ta haftalık çalıştırmak. Bunun için SQLite'ın ya repoya yazılması ya da durumun Sheets'e taşınması gerekir; bu yüzden `store` katmanını arayüz arkasında tut.
- **Görsel:** Canva şablonuna otomatik başlık.
- **Performans geri bildirimi:** Aylık LinkedIn etkileşim verisini puanlama ağırlıklarına yansıtmak.
- **Genel agent sistemi:** `llm/` modülü (rol → sıralı modeller, yedekleme, sayaç, sağlık kontrolü) genel yönlendiricinin çekirdeği olabilir.
