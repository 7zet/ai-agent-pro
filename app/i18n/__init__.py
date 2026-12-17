from app.i18n import en, ru, uz

LANGS = {"uz": uz.TEXTS, "ru": ru.TEXTS, "en": en.TEXTS}
DEFAULT = "uz"


def t(lang: str | None, key: str, **params: object) -> str:
    text = LANGS.get(lang or DEFAULT, {}).get(key) or LANGS[DEFAULT].get(key) or key
    return text.format(**params) if params else text


class Translator:
    def __init__(self, lang: str) -> None:
        self.lang = lang if lang in LANGS else DEFAULT

    def __call__(self, key: str, **params: object) -> str:
        return t(self.lang, key, **params)
