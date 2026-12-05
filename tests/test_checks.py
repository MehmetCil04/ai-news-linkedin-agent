from agent.config import get_settings
from agent.pipeline.checks import check_post, number_values, split_hashtags, unsupported_numbers
from agent.pipeline.enrich import topic_bigrams

W = get_settings().writing
SOURCE = ("Across 42 tasks it yields 62.00% success, compared with 47.17% for the reference. "
          "On RTX 5090 each chunk takes 107.4 ms. Performance rose from 63.3% to 78.7%.")
from tests.samples import POST, TITLE, post_with


def _post(extra="", tags="#MachineVision #QualityControl #AI"):
    return post_with(extra, tags)


def test_clean_post_passes():
    assert check_post(_post(), SOURCE, W) == []


def test_numbers():
    assert number_values("1.000") == {1.0, 1000.0} and number_values("62,5") == {62.5}
    # kaynakta olanlar (biçim farkıyla), küçük tam sayılar serbest; hesaplanmış fark yakalanır
    assert unsupported_numbers("%62 başarı, 107,4 ms, 4 görev, 63.3'ten 78.7'ye", SOURCE) == []
    assert unsupported_numbers("en iyiye göre %14.83 daha iyi, 42 görev", SOURCE) == ["14.83"]


def test_detects_real_failures_from_first_run():
    errors = check_post(_post(" başarı %93.5成功率 ve [endüstriyel otomasyon] deployment possible"),
                        SOURCE, W)
    text = " ".join(errors)
    assert "Türkçe olmayan karakterler" in text and "成功率" in text
    assert "Köşeli parantez" in text and "possible" in text and "93.5" in text


def test_hashtags_must_be_on_last_line():
    assert split_hashtags("Metin.\n\n#A #B") == ("Metin.", "#A #B")
    errors = check_post(_post(" #AI #Robotik", tags=""), SOURCE, W)
    assert any("Hashtag'ler metnin içinde" in e for e in errors)
    errors = check_post(_post(tags="#AI #LLM #Robotics #EdgeAI #Automation"), SOURCE, W)
    assert any("5 hashtag" in e for e in errors)


def test_length_banned_link_and_terms():
    errors = " ".join(check_post("Kısa ama inanılmaz bir gelişme: https://x.com\n\n#AI #LLM #Robotics", SOURCE, W))
    assert "kelime" in errors and "inanılmaz" in errors and "link" in errors
    # tireli terimler İngilizce sızıntısı sayılmaz
    assert check_post(_post(" state-of-the-art"), SOURCE, W) == []


def test_topic_bigrams_same_topic():
    a = topic_bigrams("Long-WAM: Scaling the Context of World-Action Models")
    b = topic_bigrams("UniWAM: Unified World-Action Model")
    c = topic_bigrams("PhysEvo: Astra Can Act, Let It")
    assert a & b and not a & c


def test_verify_decision_rules():
    from agent.pipeline.verify import Decision, VerifyOut, decide, summary

    def v(*verdicts, attribution=True):
        return VerifyOut(claims=[{"claim": "c", "verdict": x} for x in verdicts], attribution_ok=attribution)

    assert decide(v("destekleniyor", "destekleniyor")) == Decision.PASS
    assert decide(v("destekleniyor", "kismen", "destekleniyor")) == Decision.FIX
    assert decide(v("destekleniyor", "destekleniyor", attribution=False)) == Decision.FIX
    assert decide(v("desteklenmiyor", "destekleniyor")) == Decision.REJECT
    assert decide(v("desteklenmiyor", "destekleniyor", "destekleniyor")) == Decision.FIX
    assert summary(v("destekleniyor", "kismen", attribution=False)) == "2 iddia, 1 destekli, 1 sorunlu, atıf sorunu"


def test_verify_decision_after_fix():
    from agent.pipeline.verify import Decision, VerifyOut, decide_after_fix, editor_warnings

    def v(*verdicts, attribution=True):
        return VerifyOut(claims=[{"claim": f"c{i}", "verdict": x, "note": "not"} for i, x in enumerate(verdicts)],
                         attribution_ok=attribution)

    assert decide_after_fix(v("destekleniyor", "kismen", "kismen")) == Decision.PASS
    assert decide_after_fix(v("kismen", "kismen", "kismen")) == Decision.REJECT
    assert decide_after_fix(v("destekleniyor", "desteklenmiyor")) == Decision.REJECT
    assert decide_after_fix(v("destekleniyor", attribution=False)) == Decision.REJECT
    assert editor_warnings(v("destekleniyor", "kismen")) == '⚠ editör baksın: "c1" — not'
    assert editor_warnings(v("destekleniyor")) == ""


def test_foreign_symbols_allowed_when_in_source():
    source = SOURCE + " Policies adapted from π0.5 reach 0.5 µm precision."
    assert check_post(_post(" π0.5 tabanlı"), source, W) == []
    assert any("Türkçe olmayan" in e for e in check_post(_post(" 成功率"), source, W))


def test_sample_and_title_pass():
    assert check_post(POST, SOURCE, W, title=TITLE) == []
    errors = " ".join(check_post(POST, SOURCE, W, title="AWS launches open-source toolchain for robotics"))
    assert "Başlık Türkçe olmalı" in errors
    assert "boş" in " ".join(check_post(POST, SOURCE, W, title=""))


def test_parenthesized_english_terms_allowed():
    assert check_post(_post(" Uç cihazlara dağıtım (edge deployment of the model) da var"), SOURCE, W) == []


def test_hashtag_pool_and_named_tags():
    assert check_post(_post(" NVIDIA da destek veriyor", tags="#AI #NVIDIA #EdgeAI"), SOURCE, W) == []
    errors = " ".join(check_post(_post(tags="#FizikselYapayZeka #UçBilişim #AI"), SOURCE, W))
    assert "Havuzda olmayan hashtag: #FizikselYapayZeka #UçBilişim" in errors


def test_calques_from_glossary():
    errors = " ".join(check_post(_post(" Sistem donanım tarafsı tasarlanmış ve humanoid dağıtımı yapılıyor"),
                                 SOURCE, W))
    assert "donanım tarafsı" in errors and "humanoid dağıtım" in errors and "donanımdan bağımsız" in errors


def test_structure_rules():
    from agent.pipeline.checks import check_structure

    wall = "Uzun bir ilk paragraf. " * 4 + "\n\nBize göre bu artırabilir."
    errors = " ".join(check_structure(wall, W))
    assert "Madde listesi 0 madde" in errors and "paragraflar en fazla" in errors
    assert "\"Bizce\" ile başlayan" in errors and "soruyla bitmeli" in errors
    hedgy = "Kanca.\n\n• a\n• b\n• c\n\nBizce bu süreyi kısaltabilir. Maliyeti düşürebilir.\n\nNe dersiniz?"
    assert any("çekingen" in e for e in check_structure(hedgy, W))
    long_hook = "Bu " * 80 + "\n\n• a\n• b\n• c\n\nBizce net.\n\nNe dersiniz?"
    assert any("İlk satır" in e for e in check_structure(long_hook, W))
    old_label = "Kanca.\n\n• a\n• b\n• c\n\nBizim yorumumuz: Net.\n\nNe dersiniz?"
    assert any("etiketi yazma" in e for e in check_structure(old_label, W))


def test_old_aws_draft_is_caught():
    """İlk canlı çalışmanın AWS taslağı: editör eleştirisindeki sorunlar kodla yakalanıyor."""
    old = ("AWS, robotik geliştiricilerin süreci tek bir iş akışında birleştiren açık kaynaklı bir araç yayınladı.\n\n"
           "Araç zinciri beş bileşeni kapsıyor: sentetik veri üretimi, model eğitimi, simülasyon ve doğrulama, "
           "uç dağıtım ve sürekli iyileştirme.\n\n"
           "Telexistence'in marketlerde humanoid dağıtımı gibi örnekler var. Araç zinciri donanım tarafsı "
           "(hardware-neutral) tasarlandı.\n\n"
           "Bize göre bu tür birleşik iş akışları model güncelleme süresini kısaltıp dayanıklılığı artırabilir.\n\n"
           "#FizikselYapayZeka #RobotikOtomasyon #SentetikVeri #UçBilişim")
    errors = " ".join(check_post(old, SOURCE, W, title="AWS launches open-source Physical AI Toolchain for robotics"))
    for expected in ("Havuzda olmayan", "donanım tarafsı", "humanoid dağıtım", "uç dağıtım", "Madde listesi",
                     "\"Bizce\" ile başlayan", "soruyla bitmeli", "Başlık Türkçe olmalı"):
        assert expected in errors, expected


def test_english_check_ignores_names():
    from agent.pipeline.checks import english_words
    assert english_words('Gerçek robotta Pack the Ball görevinde %65 başarı; "state of the art" ifadesi') == []
    assert english_words("GreenWAM adlı bir dünya modeli for robotics sundular") == ["for"]


def test_spelling_suspects():
    import pytest
    from agent.pipeline import spelling
    if spelling.dictionary() is None:
        pytest.skip("hunspell-tr sözlüğü yok")
    found = spelling.suspicious_words("Şirket kısamesafe denetimde rasgele değil, sensörden gelen veriyi "
                                      "kullanıyor. Retargeting yöntemi", source="retargeting method")
    assert found == ["kısamesafe", "rasgele"]
    assert spelling.suspicious_words(POST) == []
