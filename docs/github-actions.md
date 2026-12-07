# GitHub Actions'ta çalıştırma

Haftalık çalışma ve günlük iş, bilgisayar açık olmadan GitHub Actions'ta çalışabilir
(`.github/workflows/agent.yml`). systemd zamanlayıcılarının ([kurulum.md](kurulum.md#3-zamanlayıcı-systemd))
yerine geçer; ikisini birlikte açma, yoksa durum iki yerde ayrı ayrı ilerler.

| Tetik | Zaman | Komut |
|---|---|---|
| `schedule` | Pazartesi 07:17 UTC (10:17 İstanbul) | `agent run` (bu hafta zaten çalışıldıysa hemen çıkar) |
| `schedule` | Her gün 06:23 UTC (09:23 İstanbul) | `agent daily` |
| `workflow_dispatch` | Elle (Actions → agent → Run workflow) | `run`, `run --dry`, `daily`, `status` ya da `telegram test` |

GitHub, zamanlanmış işleri yoğun saatlerde saatlerce geciktirebilir ya da hiç başlatmayabilir; en yoğun an
tam saat başı olduğu için dakikalar bilerek kaydırıldı. Bir koşu gelmezse Actions → agent → Run workflow ile
elle başlatılır (`run` bu hafta zaten çalışıldıysa hemen çıkar, iki kez çalıştırmak zararsızdır). Repoda 60 gün
hiç etkinlik olmazsa zamanlanmış iş kendiliğinden durur; Actions sekmesinden yeniden açılır.

## Durum nerede saklanıyor

Agent'ın durumu tek bir SQLite dosyası (`agent.db`: haberler, taslaklar, çalışmalar). Actions'ta her iş
boş bir makinede başlar, bu yüzden dosya iki çalışma arasında repoda saklanır:

- `deploy/actions-state.sh pull` dosyayı `agent-state` dalından alır ve çözer; dal yoksa (ilk çalışma)
  boş veritabanıyla başlar.
- `deploy/actions-state.sh push` dosyayı `gpg` ile şifreler (AES256, parola `STATE_PASSPHRASE`) ve
  `agent-state` dalına yeni bir commit olarak yazar. Her çalışma bir commit: eski bir duruma dönmek için
  o committeki `agent.db.gpg` alınır.
- Dosya taslakları içerdiği için **hiçbir zaman düz metin olarak** repoya ya da artifact'e yazılmaz. Repo
  public olduğu için yalnızca `logs/` artifact olarak yüklenir (14 gün); `out/` yüklenmez.
- Çalışma yarıda kalsa da durum kaydedilir: `runs` tablosu sayesinde sonraki çalışma kaldığı adımdan
  devam eder. İki iş aynı anda çalışmaz (`concurrency: agent-state`).

Kod tarafında tek değişiklik: veri klasörü `AGENT_DATA_DIR` ortam değişkeniyle değiştirilebilir
(`agent/config.py`). `Store` aynı kalır; durumu başka bir yere (ör. Sheets) taşımak istenirse yalnızca
`pull`/`push` adımları değişir.

## Kurulum (bir kez)

Repo → **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Değer | Gerekli mi |
|---|---|---|
| `STATE_PASSPHRASE` | Uzun, rastgele bir parola (ör. `openssl rand -base64 32`). Kaybolursa eski durum açılamaz; bir parola yöneticisinde sakla. | Evet |
| `OPENROUTER_API_KEY` | OpenRouter anahtarı | Evet |
| `SHEET_ID` | Tablonun id'si | Canlı çalışma için |
| `GOOGLE_SA_JSON` | Servis hesabı JSON dosyasının **tüm içeriği** | Canlı çalışma için |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram botu | Bildirim için |

Notlar:

- Actions'ta Claude Code yok. `claude/...` modelleri hata verir ve her rol sıradaki OpenRouter modeline
  geçer (`config/settings.yaml` → `llm.roles`). Ücretsiz modellerin günlük sınırı (`daily_request_limit`)
  bir haftalık çalışmaya yeter; kredi yüklendiyse sınırı yükselt.
- `SHEET_ID` ya da `GOOGLE_SA_JSON` yoksa `agent run` "eksik ayarlar" diyerek çıkar (kod 2). Önce
  `run --dry` ile dene: taslaklar yalnızca makinedeki `out/` klasörüne yazılır ve iş bitince silinir;
  sonuç `logs/` artifact'inde ve `agent-state` durumunda görünür.
- Telegram onay botu (`agent bot`) sürekli çalışan bir servis olduğu için Actions'a taşınmadı. Onaylar
  tablodan (`durum` sütunu) da verilebilir; günlük iş tabloyu senkronize eder.

## İlk çalışma

1. Secret'ları ekle.
2. Actions → **agent** → **Run workflow** → `run --dry`.
3. İş yeşilse `agent-state` dalı oluşur (içinde yalnızca `agent.db.gpg` ve `README.md`).
4. Ardından `status` ile durumun bir sonraki çalışmaya taşındığını kontrol et: son çalışma listede görünmeli.
   `run --dry` Telegram'a ve tabloya hiçbir şey göndermez; bot ayarını `telegram test` ile dene (deneme
   mesajı gelmeli).
5. Canlı çalışma için `SHEET_ID` ve `GOOGLE_SA_JSON` ekleyip yerel systemd zamanlayıcılarını kapat:
   `./deploy/install.sh --remove`.

## Yerel durumu Actions'a taşımak

Bilgisayardaki geçmişle devam etmek için yerel veritabanını bir kez itebilirsin (repo klasöründe):

```bash
STATE_PASSPHRASE='<secret ile aynı parola>' bash deploy/actions-state.sh push data
```
