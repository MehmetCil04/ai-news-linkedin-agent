# Etkileşim geri bildirimi: LinkedIn verisi → puanlama ağırlıkları

Puanlama, her haberi dört kritere göre (yenilik, etki, alanla ilgi, netlik) ve kaynak güvenilirliğine
göre tartar (`config/settings.yaml` → `scoring.weights`). Bu ağırlıklar başlangıçta tahmindi. Ayda bir,
yayınlanan postların gerçek etkileşimi ağırlıklara geri beslenir. Değişiklik otomatik değildir: önce
bir öneri raporu çıkar, uygulamak senin kararın.

## Neden CSV

LinkedIn'in sayfa analitiği API'si (Community Management API) ortaklık onayı istiyor. Bu yüzden veri,
sayfa yöneticisinin her ay tek tıkla alabildiği dışa aktarmadan okunur: sayfa → **Analytics → Posts
(İçerik) → Export**. Dosya Excel ise CSV olarak kaydet. İngilizce ve Türkçe başlıklar, `,` `;` ve sekme
ayraçları, dosya başındaki açıklama satırları desteklenir. Gerekli sütunlar: gönderi bağlantısı ve
gösterim; tıklama, tepki, yorum ve yeniden paylaşım varsa kullanılır.

## Aylık adımlar

```bash
uv run agent engagement import ~/İndirilenler/linkedin-posts.csv   # ay: bugünün ayı (--month 2026-11)
uv run agent engagement weights                                    # öneri: out/agirlik-onerisi-YYYY-MM.md
uv run agent engagement weights --apply                            # öneriyi settings.yaml'a yaz
git diff config/settings.yaml                                      # incele, uygunsa commit et
```

- **Eşleme:** her satır, taslağın `yayin_linki` alanıyla (tablodaki `yayin_linki` sütunundan senkronize
  edilir) aynı LinkedIn gönderisine işaret ediyorsa o taslağa bağlanır. Bağlantı biçimi farklı olsa da
  (`/feed/update/urn:li:activity:…`, `/posts/…-activity-…`) gönderi numarası eşleşir. `import` kaç
  satırın eşleşmediğini yazar; eşleşmeyenler için tablodaki `yayin_linki`'ni doldur.
- **Aynı ayı yeniden içe aktarmak** eski değerlerin üstüne yazar. Bir post birden çok ayda ölçülürse
  en son ayın değeri kullanılır (gösterimler zamanla birikir).

## Kural

1. Etkileşim oranı = (tıklama + tepki + yorum + yeniden paylaşım) / gösterim (LinkedIn'in tanımına yakın).
2. Her kriter için, postların o kriterdeki puanı ile etkileşim oranı arasındaki **Spearman sıra
   korelasyonu** `r` hesaplanır (-1..1). Puanlar, taslağın yazıldığı haberin puanlama ayrıntısından gelir.
3. Yeni ağırlık = eski × (1 + 0,2 × r); kriter başına değişim en çok ±0,05; sonra toplam 1'e normalize.
4. En az **8** eşleşen post yoksa öneri yapılmaz, ağırlıklar aynı kalır.

Sabitler `agent/pipeline/feedback.py`'nin başında (`ADIM`, `MAKS_DEGISIM`, `MIN_POST`). Adım bilerek küçük:
haftada iki postla ayda ~8 veri noktası çıkar ve tek bir viral post korelasyonu kolayca çeker. Rapor bu
yüzden her postu oranı ve kriter puanlarıyla listeler; uygulamadan önce bu listeye bak. Korelasyon
nedensellik değildir: "netliği yüksek haberler daha çok etkileşim aldı" ile "netlik etkileşimi artırır"
aynı şey değil.

Uygulanan her öneri veritabanında saklanır (`meta.weights_history`: ay, post sayısı, eski/yeni ağırlıklar,
korelasyonlar), böylece ağırlıkların nasıl değiştiği sonradan izlenebilir.
