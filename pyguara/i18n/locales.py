"""Choosing a locale: from what the player's system or Steam asks for."""

from __future__ import annotations

import ctypes
import locale as _locale
import os
import sys
from collections.abc import Sequence

from pyguara.i18n.plurals import language_of

__all__ = ["best_locale", "locale_from_steam", "system_locale"]

# Steam's API language names (ISteamApps::GetCurrentGameLanguage) -> BCP 47.
_STEAM = {
    "arabic": "ar",
    "brazilian": "pt-BR",
    "bulgarian": "bg",
    "czech": "cs",
    "danish": "da",
    "dutch": "nl",
    "english": "en",
    "finnish": "fi",
    "french": "fr",
    "german": "de",
    "greek": "el",
    "hungarian": "hu",
    "indonesian": "id",
    "italian": "it",
    "japanese": "ja",
    "koreana": "ko",
    "latam": "es-419",
    "norwegian": "no",
    "polish": "pl",
    "portuguese": "pt-PT",
    "romanian": "ro",
    "russian": "ru",
    "schinese": "zh-Hans",
    "spanish": "es",
    "swedish": "sv",
    "tchinese": "zh-Hant",
    "thai": "th",
    "turkish": "tr",
    "ukrainian": "uk",
    "vietnamese": "vi",
}


# The C runtime's locale names on Windows, "Portuguese_Brazil", as far as
# telling two files of one language apart takes: language, then region.
_WINDOWS_LANGUAGES = {
    "chinese": "zh",
    "chinese (simplified)": "zh-Hans",
    "chinese (traditional)": "zh-Hant",
    "korean": "ko",
    "norwegian bokmål": "nb",
    "norwegian nynorsk": "nn",
    "norwegian-nynorsk": "nn",
    "portuguese": "pt",
} | {
    name: tag
    for name, tag in _STEAM.items()
    if name not in ("brazilian", "koreana", "latam", "portuguese")
    and not name.endswith("chinese")
}
_WINDOWS_REGIONS = {
    "brazil": "BR",
    "portugal": "PT",
    "china": "CN",
    "people's republic of china": "CN",
    "singapore": "SG",
    "taiwan": "TW",
    "hong kong": "HK",
    "hong kong sar": "HK",
    "macao sar": "MO",
}

# One language under three subtags: "no" covers both of its written forms.
_SAME_LANGUAGE = {"nb": "no", "nn": "no"}


def locale_from_steam(language: str) -> str | None:
    """Translate a Steam language name (`"schinese"`) into a locale tag.

    Returns:
        The BCP 47 tag, or None for a name Steam does not use.
    """
    return _STEAM.get(language.strip().lower())


def system_locale() -> str:
    """Return the operating system's locale, as `"de-DE"`, or `""`.

    Reads `LC_ALL`, `LC_MESSAGES` and `LANG` first, as POSIX does, then on
    Windows the user's display language, and elsewhere what Python knows.
    """
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        found = _clean(os.environ.get(variable, ""))
        if found:
            return found
    return _clean(_windows_display_language() or _locale.getlocale()[0] or "")


def _windows_display_language() -> str | None:
    if sys.platform == "win32":
        language = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        return _locale.windows_locale.get(language)
    else:
        return None


def _clean(tag: str) -> str:
    # "de_DE.UTF-8@euro" -> "de-DE", "Portuguese_Brazil.1252" -> "pt-BR"
    tag = tag.split(".", 1)[0].split("@", 1)[0]
    if tag in ("C", "POSIX"):
        return ""
    language, _, region = tag.partition("_")
    known = _WINDOWS_LANGUAGES.get(language.lower())
    if known is None:
        return tag.replace("_", "-")
    code = _WINDOWS_REGIONS.get(region.lower())
    return known if code is None else f"{known}-{code}"


def _script(tag: str) -> str | None:
    # Han script from a script subtag, or from the region that implies it.
    parts = [part.lower() for part in tag.split("-")[1:]]
    if "hans" in parts or any(part in ("cn", "sg", "my") for part in parts):
        return "hans"
    if "hant" in parts or any(part in ("tw", "hk", "mo") for part in parts):
        return "hant"
    return None


def best_locale(wanted: str, available: Sequence[str], *, source: str) -> str:
    """Pick the available locale closest to the one asked for.

    An exact match first (ignoring case and `_` versus `-`), then, for
    Chinese, the same script, then the same language in any region --
    `pt-PT` gets `pt-BR` rather than English -- and otherwise the source.

    Args:
        wanted: A locale as the system or a setting spells it, such as
            `"de_DE.UTF-8"`, `"zh-CN"` or `"Portuguese_Brazil"`. Empty asks
            for the source.
        available: The locales there are tables for.
        source: The locale the game is written in; the last resort.

    Returns:
        One of `available`, or `source`.
    """
    tag = _clean(wanted)
    if not tag:
        return source
    by_lower = {code.lower(): code for code in available}
    if tag.lower() in by_lower:
        return by_lower[tag.lower()]

    def language_family(code: str) -> str:
        language = language_of(code)
        return _SAME_LANGUAGE.get(language, language)

    language = language_family(tag)
    same_language = [code for code in available if language_family(code) == language]
    if language == "zh":
        script = _script(tag)
        for code in same_language:
            if script is not None and _script(code) == script:
                return code
    if same_language:
        return sorted(same_language)[0]
    return source
