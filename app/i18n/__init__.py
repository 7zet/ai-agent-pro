from app.i18n import en, ru, uz

LANGS = {"uz": uz.TEXTS, "ru": ru.TEXTS, "en": en.TEXTS}
DEFAULT = "uz"


def t(lang: str | None, key: str, /, **params: object) -> str:
    text = LANGS.get(lang or DEFAULT, {}).get(key) or LANGS[DEFAULT].get(key) or key
    return text.format(**params) if params else text


class Translator:
    def __init__(self, lang: str) -> None:
        self.lang = lang if lang in LANGS else DEFAULT

    def __call__(self, key: str, /, **params: object) -> str:
        return t(self.lang, key, **params)


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


UNITS = {
    "uz": {"m": ("daqiqa",) * 3, "h": ("soat",) * 3, "d": ("kun",) * 3},
    "ru": {"m": ("минуту", "минуты", "минут"), "h": ("час", "часа", "часов"), "d": ("день", "дня", "дней")},
    "en": {"m": ("minute", "minutes", "minutes"), "h": ("hour", "hours", "hours"), "d": ("day", "days", "days")},
}


def duration(lang: str | None, seconds: float) -> str:
    lang = lang if lang in UNITS else DEFAULT
    minutes = max(1, round(abs(seconds) / 60))
    if minutes < 60:
        n, unit = minutes, "m"
    elif minutes < 60 * 24:
        n, unit = round(minutes / 60), "h"
    else:
        n, unit = round(minutes / 1440), "d"
    one, few, many = UNITS[lang][unit]
    if lang == "ru":
        word = _ru_plural(n, one, few, many)
    elif lang == "en":
        word = one if n == 1 else many
    else:
        word = one
    return f"{n} {word}"
