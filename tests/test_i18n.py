import re

from app.i18n import LANGS, duration, t


def test_all_languages_have_same_keys():
    base = set(LANGS["uz"])
    for lang, texts in LANGS.items():
        assert set(texts) == base, f"{lang}: {set(texts) ^ base}"


def test_placeholders_match():
    for key, text in LANGS["uz"].items():
        expected = set(re.findall(r"{(\w+)}", text))
        for lang in ("ru", "en"):
            assert set(re.findall(r"{(\w+)}", LANGS[lang][key])) == expected, (lang, key)


def test_fallback_and_duration():
    assert t("de", "btn.yes") == LANGS["uz"]["btn.yes"]
    assert t("en", "missing.key") == "missing.key"
    assert duration("ru", 60 * 22) == "22 минуты"
    assert duration("ru", 60 * 25) == "25 минут"
    assert duration("en", 3600 * 2) == "2 hours"
