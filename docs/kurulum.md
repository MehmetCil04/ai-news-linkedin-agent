# Kurulum: Google Sheets, Telegram, zamanlayıcı

Bu adımlar bir kez yapılır. Sıra önemli değil; her adımın sonunda bir kontrol komutu var.

## 1. Google Sheets (servis hesabı)

1. https://console.cloud.google.com → yeni proje oluştur (ör. `linkedin-agent`).
2. **APIs & Services → Library** → "Google Sheets API" → **Enable**.
3. **APIs & Services → Credentials → Create credentials → Service account**. Ad ver, rol verme, bitir.
4. Oluşan servis hesabına gir → **Keys → Add key → Create new key → JSON**. Dosya iner.
5. Anahtarı proje klasörünün **dışına** taşı ve yalnızca sana okunur yap:
   ```bash
   mkdir -p ~/.config/linkedin-agent
   mv ~/İndirilenler/<indirilen-dosya>.json ~/.config/linkedin-agent/sa.json
   chmod 600 ~/.config/linkedin-agent/sa.json
   ```
6. Google Sheets'te boş bir tablo oluştur. Adres çubuğundaki `/d/` ile `/edit` arasındaki kısım **SHEET_ID**.
7. Tabloyu **Paylaş** → servis hesabının e-postası (`...@...iam.gserviceaccount.com`, JSON içinde `client_email`) → **Düzenleyici**.
8. `.env`:
   ```
   SHEET_ID=<6. adımdaki id>
   GOOGLE_SA_FILE=~/.config/linkedin-agent/sa.json
   ```
9. Kontrol ve hazırlık (başlık satırı, açılır listeler, son_tarih metin biçimi):
   ```bash
   uv run agent sheets setup
   ```

## 2. Telegram botu

1. Telegram'da **@BotFather** → `/newbot` → ad ve kullanıcı adı ver → **token**'ı al.
2. `.env` → `TELEGRAM_BOT_TOKEN=<token>`
3. Telegram'da yeni botunu bul ve ona herhangi bir mesaj yaz.
4. Sohbet id'sini öğren ve `.env`'ye yaz:
   ```bash
   uv run agent telegram chat-id      # TELEGRAM_CHAT_ID=... satırını yazdırır
   ```
5. Kontrol: `uv run agent telegram test`

## 3. Zamanlayıcı (systemd)

```bash
./deploy/install.sh            # kuru mod: Aşama 7 (2 hafta), taslaklar yalnızca out/ klasörüne
./deploy/install.sh --live     # canlı mod: taslaklar Sheets'e, bildirim Telegram'a
./deploy/install.sh --remove   # kaldır
systemctl --user list-timers 'linkedin-*'     # sonraki çalışma zamanları
journalctl --user -u linkedin-agent -n 50     # son çalışmanın çıktısı (ayrıca logs/)
```

İki zamanlayıcı ve (canlı modda) bir servis kurulur:

| Zamanlayıcı | Ne zaman | Ne yapar |
|---|---|---|
| `linkedin-agent` | Pazartesi 10:00; kaçırılırsa ilk açılışta; ayrıca her oturum açılışından 5 dk sonra | `agent run` — bu hafta zaten çalışıldıysa hemen çıkar |
| `linkedin-bot` | Sürekli (servis; yalnızca `--live`) | `agent bot` — Telegram'daki ✅/❌ düğmelerini ve düzeltme yanıtlarını işleyip tabloya yazar |
| `linkedin-daily` | Her gün 09:00; kaçırılırsa ilk açılışta | `agent daily` — RSS toplama (haftanın başındaki haberler kaçmasın), Sheets senkronizasyonu, süresi dolanları işaretleme, Salı onay hatırlatması |

Oturum açmadan da çalışsın istersen bir kez: `loginctl enable-linger $USER`

Proje klasörü harici bir sürücüde (`/media/...`). Sürücü bağlı değilken tetiklenen çalışma başarısız olur ve bir sonraki tetiklemede tekrar denenir.

## 4. Make (yayınlama)

Ayrı rehber: [make-senaryosu.md](make-senaryosu.md)
