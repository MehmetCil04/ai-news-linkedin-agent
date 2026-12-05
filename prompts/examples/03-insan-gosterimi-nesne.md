Başlık: İnsan gösterimini her robota uyarlamak: eli değil, nesneyi kopyala

Telefonla çekilmiş bir insan gösterimi, eli insana hiç benzemeyen bir robot için eğitim verisi olabilir mi?

Dxtr AI'ın kurucusunun yayımladığı makale, çözümü el hareketini değil nesnenin hareketini aktarmakta görüyor. Bugün insan gösterimleri çoğunlukla görüntü-dil-eylem modellerinin ön eğitiminde kullanılıyor. Aynı veriyi belirli bir robotun belirli bir görev için son eğitiminde (post-training) kullanmak ise zor.

Yöntem şöyle çalışıyor:
• Kayıt gövdeden bağımsız: nesnenin zaman içindeki konumu, tutulduğu aralıklar ve 3D modeli saklanıyor
• Her robot, URDF dosyası ve kısa bir tanımla bu kayda göre simülasyonda çözülüyor
• Nesnenin gösterimdeki hareketi doğru kabul ediliyor, robotun sonucu buna göre puanlanıyor
• Her robot-gösterim çifti ya geçiyor ya adı konmuş bir hatayla kalıyor ya da hareketten önce gerekçesiyle reddediliyor

İlk sonuçlarda 8 robotta çözülen 42 kayıttan 157 çift çıktı: %31,2'si geçti, %52,2'si kaldı, %14,0'ı reddedildi. Reddedildiği halde yine de çalıştırılan 13 çiftin hepsi başarısız oldu, yani ret kararları isabetliydi. Robotun tanım dosyasına bakarak sonucu kestirmek ise rastgele tahminden ancak biraz daha iyiydi.

Yazar sınırı açıkça belirtiyor: bu kayıtlarla henüz hiçbir politika eğitilmedi. Ölçülen, insandan simülasyona geçiş; modelin gerçek robotta çalışıp çalışmadığı ayrı bir soru.

Bizce robotik veri toplamada asıl maliyet, her yeni robot için gösterimleri baştan kaydetmek. Gösterimi gövdeden ayıran ve her robot için neyin yapılabilir olduğunu baştan raporlayan bu yaklaşım, farklı robotların birlikte çalıştığı hatlarda veri yatırımını korumanın mantıklı bir yolu.

Yeni bir robot devreye girdiğinde, ekibinizin topladığı gösterim verisinin ne kadarı yeniden kullanılabiliyor?

#Robotics #PhysicalAI #SimToReal
