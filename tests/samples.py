"""Testlerde kullanılan, tüm kod kontrollerinden geçen örnek post."""

TITLE = "Kalite kontrolde kamera ve model birlikte çalışıyor"

PARAS = [
    "Üretim hattında hatayı gözle aramak hem yorucu hem de pahalı bir iş.",
    "Görüntü işleme ile kalite kontrolü üretimde yaygınlaşıyor. Kamera ve model birlikte çalışarak "
    "hatalı parçayı hattın sonunda değil, oluştuğu anda yakalıyor. Böylece hurda ve yeniden işleme "
    "maliyeti düşüyor.",
    "Yaklaşımın üç temel parçası var:\n"
    "• Görüntü toplama: hattın farklı noktalarına yerleştirilen kameralar\n"
    "• Model eğitimi: etiketlenmiş hatalı ve sağlam parça görüntüleri\n"
    "• Sahada çalışma: kararın hat üzerindeki cihazda anında verilmesi",
    "Bu yapı yalnızca büyük fabrikalar için değil. Orta ölçekli üreticiler de mevcut hatlarına "
    "küçük kamera kurulumlarıyla başlayıp sistemi adım adım büyütüyor. Kritik nokta, verinin "
    "düzenli toplanması ve modelin sahadan gelen örneklerle güncel tutulması.",
    "Ekiplerin en çok zorlandığı yer genellikle teknoloji değil, süreç. Hangi hatanın önemli "
    "olduğuna karar vermek, etiketleme kurallarını netleştirmek ve operatörleri sürece katmak "
    "projenin başarısını belirliyor.",
    "Bizce görüntü işlemede asıl fark, modeli seçmekten çok veriyi ve geri bildirimi "
    "yöneten düzenli bir döngü kurmaktan geliyor. Bu döngüyü erken kuran üreticiler, kaliteyi "
    "ölçülebilir ve tekrarlanabilir hale getiriyor.",
    "Sizin hattınızda kalite kontrolün en zor adımı hangisi: veri toplamak mı, modeli sahada "
    "güncel tutmak mı?",
]
BODY = "\n\n".join(PARAS)
TAGS = "#MachineVision #QualityControl #AI"
POST = f"{BODY}\n\n{TAGS}"


def post_with(extra: str = "", tags: str = TAGS) -> str:
    """Örnek posta, kanca paragrafının sonuna ek metin ekler."""
    paras = list(PARAS)
    paras[1] = paras[1] + extra
    body = "\n\n".join(paras)
    return f"{body}\n\n{tags}" if tags else body
