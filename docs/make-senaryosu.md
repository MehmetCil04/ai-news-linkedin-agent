# Make senaryosu: onaylı taslağı LinkedIn'de yayınla

Senaryo Salı ve Perşembe 09:30'da çalışır. Tabloda **onaylı ve süresi dolmamış** satırlar arasından
sırası en küçük olanı şirket sayfasında yayınlar, satırı `yayinlandi` yapar. Uygun satır yoksa hiçbir
şey yapmaz. "Onay bekliyor" hatırlatmasını Make değil, agent'ın günlük işi gönderir.

> 2026-10-15'te 1, 2 ve 4. kutularla (LinkedIn hariç) test edildi: onaylı + bugünkü satır yayınlandı
> olarak işaretlendi, süresi geçmiş satıra dokunulmadı, saat dilimi İstanbul. LinkedIn kutusunun
> adları henüz arayüzde kontrol edilmedi.

## Tablonun sütunları (sabit; agent bu sırayla yazar)

| Harf | Sütun | Make'te kullanımı |
|---|---|---|
| A | id | – |
| C | sira | sıralama (küçük olan önce) |
| D | son_tarih | `YYYY-MM-DD` metin; bugünden küçükse yayınlanmaz |
| E | baslik | Türkçe başlık (yalnızca editör için; yayınlanmaz) |
| F | kaynak_linki | `link_placement: yorum` seçilirse ilk yoruma yazılacak link |
| H | post_metni | **yayınlanan metin** (`link_placement: metin` iken kaynak linki ve hashtag'ler içinde) |
| J | durum | `onay` aranır; yayından sonra `yayinlandi` yazılır |
| L | yayin_tarihi | Make doldurur |
| M | yayin_linki | Make doldurur |
| N | kaynak_basligi | Kaynağın özgün başlığı (Make kullanmaz) |

> **Link yorumda (isteğe bağlı, 8. aşamada):** LinkedIn gövdedeki linkli postların erişimini düşürebilir.
> `settings.yaml` → `writing.link_placement: yorum` yapılırsa `post_metni` linksiz yazılır. Bu durumda
> LinkedIn kutusundan sonra, oluşan posta F sütunundaki linki yorum olarak ekleyen bir kutu gerekir.
> Make'in LinkedIn uygulamasının şirket sayfası postuna yorum yazabildiği henüz denenmedi; denenene kadar
> ayar `metin` kalmalı, aksi halde link hiç yayınlanmaz.

## Hazırlık

1. **Saat dilimi:** Make profilinde (ve organizasyon ayarlarında) saat dilimini **Europe/Istanbul** yap.
   Zamanlama ve `now` buna göre çalışır.
2. **Bağlantılar:**
   - Google Sheets: tabloyu görebilen Google hesabınla.
   - LinkedIn: şirket sayfasında **Süper admin** ya da **İçerik admini** olan hesapla.

## Senaryo (4 modül)

1. **Zamanlama** (senaryonun saat simgesi): *Days of the week* → Salı, Perşembe · 09:30.
   (İstersen Cuma da.) Sürekli kontrol eden bir tetikleyici **kullanma**; kredi tüketir.

2. **Google Sheets → Search Rows**
   - Spreadsheet: tablon · Sheet: `taslaklar` · *Table contains headers*: Evet
   - Filter: `durum` (J) **Text operators: Equal to** `onay`
     **AND** `son_tarih` (D) **Time operators: Greater than or equal to** `{{formatDate(now; "YYYY-MM-DD")}}`
   - Order by: `sira` (C) · Field Type: **Number** · Sort order: **Ascending**
   - Limit: **1**

   **Filtre (zorunlu):** 2. kutudan sonraki bağlantı çizgisine tıkla → *Set up a filter* →
   Label `Satır var mı` · Condition: 2. kutunun **Row number** · **Basic operators: Exists**.
   Bu olmadan, uygun satır bulunamayan günlerde sonraki kutu boş satır numarasıyla çalışıp
   "Validation failed for 1 parameter(s)" hatası verir (2026-10-15'te görüldü); art arda hata
   veren senaryoyu Make kapatabilir.

3. **LinkedIn → Create a Company Text Post** (adı "Create a Text Post (Organization)" gibi de görünebilir)
   - Organization: şirket sayfası
   - Content / Text: 2. modülün `post_metni` (H) alanı
   - Visibility: Public

4. **Google Sheets → Update a Row**
   - Row number: 2. modülün `Row number` çıktısı
   - `durum` (J): `yayinlandi`
   - `yayin_tarihi` (L): `{{formatDate(now; "YYYY-MM-DD HH:mm")}}`
   - `yayin_linki` (M): 3. modülün çıktısındaki gönderi kimliği (URN) ile
     `https://www.linkedin.com/feed/update/{{URN}}`

## Test sırası (Aşama 6)

1. Önce **yalnızca 1, 2 ve 4. modüllerle** kur (LinkedIn yok). Tabloya elle bir deneme satırı ekle:
   `durum = onay`, `son_tarih` = bugün, `sira = 1`. **Run once** → satır `yayinlandi` olmalı.
2. `son_tarih`'i dün yap, `durum`'u tekrar `onay` yap → Run once → satır **değişmemeli**.
3. 3. modülü (LinkedIn) ekle. İlk gerçek denemeyi kısa ve zararsız bir metinle yap ve
   yayından sonra LinkedIn'den sil; ya da test için ayrı bir sayfa kullan.
4. Aşama 7 (kuru çalıştırma) boyunca senaryoyu **kapalı** tut. Aşama 8'de aç.

## Kredi

Çalışma başına ~4 işlem × ayda ~9 çalışma (Salı + Perşembe) ≈ **40 kredi/ay**
(ücretsiz plan: 1.000 kredi, en fazla 2 aktif senaryo; bu kurulum 1 senaryo kullanır).
Satır bulunamayan günlerde yalnızca 1–2 işlem harcanır.

## Hata olursa

- Make'in hata e-postalarını açık bırak.
- LinkedIn bağlantısının yetkisi zamanla düşebilir: hata gelince **Connections** → LinkedIn → *Reauthorize*.
- Make, art arda hata veren senaryoyu durdurabilir; hatayı giderdikten sonra senaryoyu tekrar aç.
