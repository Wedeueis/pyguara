"""Which plural form a count takes, per language: CLDR's rules, for integers.

A game counts things -- scrap, players, seconds -- so only integer counts
are handled, and a form CLDR keeps for fractions is never asked for. Each
rule is transcribed from the Unicode CLDR plural rules
(https://www.unicode.org/cldr/charts/latest/supplemental/language_plural_rules.html).
A language with no rule here is refused rather than given English's, which
would be a plausible wrong answer; `register_plural_rule` adds one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

__all__ = [
    "PLURAL_FORMS",
    "language_of",
    "plural_category",
    "register_plural_rule",
    "required_plural_forms",
    "supported_languages",
]

PLURAL_FORMS = ("zero", "one", "two", "few", "many", "other")
"""Every CLDR plural category, in CLDR's order."""


def _one_other(n: int) -> str:
    return "one" if n == 1 else "other"


def _millions(n: int) -> bool:
    # CLDR's `e = 0 and i != 0 and i % 1000000 = 0 and v = 0`: "1 millón de".
    return n != 0 and n % 1_000_000 == 0


def _one_many_other(n: int) -> str:
    # Italian, Spanish and European Portuguese.
    if n == 1:
        return "one"
    return "many" if _millions(n) else "other"


def _zero_one_singular(n: int) -> str:
    # French and Brazilian Portuguese: 0 and 1 are both singular ("0 point").
    if n in (0, 1):
        return "one"
    return "many" if _millions(n) else "other"


def _few(n: int) -> bool:
    # The Slavic "few": 2-4, 22-24, 102-104, but not 12-14.
    return 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14


def _east_slavic(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "one"
    return "few" if _few(n) else "many"


def _polish(n: int) -> str:
    if n == 1:
        return "one"
    return "few" if _few(n) else "many"


def _czech(n: int) -> str:
    if n == 1:
        return "one"
    return "few" if 2 <= n <= 4 else "other"


def _romanian(n: int) -> str:
    if n == 1:
        return "one"
    return "few" if n == 0 or 1 <= n % 100 <= 19 else "other"


def _arabic(n: int) -> str:
    if n <= 2:
        return ("zero", "one", "two")[n]
    if 3 <= n % 100 <= 10:
        return "few"
    return "many" if n % 100 >= 11 else "other"


def _no_plural(n: int) -> str:
    return "other"


_Rule = tuple[Callable[[int], str], frozenset[str]]

_ONE_OTHER: _Rule = (_one_other, frozenset({"one", "other"}))
_NO_PLURAL: _Rule = (_no_plural, frozenset({"other"}))
_EAST_SLAVIC: _Rule = (_east_slavic, frozenset({"one", "few", "many"}))

# Locale -> (rule, the forms a translation must give). A whole tag comes
# before its language: European Portuguese is not Brazilian.
#
# `many` for exact millions in es/fr/pt/it is optional: without it a lookup
# uses `other`, which reads correctly ("1000000 de puntos").
_RULES: dict[str, _Rule] = {
    "ar": (_arabic, frozenset(PLURAL_FORMS)),
    "bg": _ONE_OTHER,
    "cs": (_czech, frozenset({"one", "few", "other"})),
    "da": _ONE_OTHER,
    "de": _ONE_OTHER,
    "el": _ONE_OTHER,
    "en": _ONE_OTHER,
    "es": (_one_many_other, frozenset({"one", "other"})),
    "fi": _ONE_OTHER,
    "fr": (_zero_one_singular, frozenset({"one", "other"})),
    "hu": _ONE_OTHER,
    "id": _NO_PLURAL,
    "it": (_one_many_other, frozenset({"one", "other"})),
    "ja": _NO_PLURAL,
    "ko": _NO_PLURAL,
    "nb": _ONE_OTHER,
    "nl": _ONE_OTHER,
    "nn": _ONE_OTHER,
    "no": _ONE_OTHER,
    "pl": (_polish, frozenset({"one", "few", "many"})),
    "pt": (_zero_one_singular, frozenset({"one", "other"})),
    "pt-pt": (_one_many_other, frozenset({"one", "other"})),
    "ro": (_romanian, frozenset({"one", "few", "other"})),
    "ru": _EAST_SLAVIC,
    "sv": _ONE_OTHER,
    "th": _NO_PLURAL,
    "tr": _ONE_OTHER,
    "uk": _EAST_SLAVIC,
    "vi": _NO_PLURAL,
    "zh": _NO_PLURAL,
}


def language_of(locale: str) -> str:
    """Return a locale's language subtag, lower case: `"pt-BR"` -> `"pt"`."""
    return locale.replace("_", "-").split("-", 1)[0].lower()


def supported_languages() -> tuple[str, ...]:
    """Return the language subtags that have plural rules, sorted."""
    return tuple(sorted({language_of(locale) for locale in _RULES}))


def register_plural_rule(
    locale: str, rule: Callable[[int], str], required: Iterable[str]
) -> None:
    """Add the plural rule of a language the engine does not have.

    Call it before the locale files are loaded. It applies to the whole
    process, and replaces a rule already there.

    Args:
        locale: A language (`"ca"`), or a tag whose rule differs from its
            language's (`"pt-PT"`).
        rule: Takes a count, never negative, to one of `PLURAL_FORMS`.
        required: The forms a translation must give: every one `rule`
            returns, less any that `other` may stand in for.

    Raises:
        ValueError: If `required` is empty or names a form there is not.
    """
    forms = frozenset(required)
    unknown = sorted(forms - set(PLURAL_FORMS))
    if unknown or not forms:
        raise ValueError(
            f"{locale!r} must require some of {', '.join(PLURAL_FORMS)}, "
            f"not {', '.join(unknown) or 'none'}"
        )
    _RULES[_key(locale)] = (rule, forms)


def _key(locale: str) -> str:
    return locale.replace("_", "-").lower()


def _rule(locale: str) -> _Rule:
    language = language_of(locale)
    rule = _RULES.get(_key(locale)) or _RULES.get(language)
    if rule is None:
        raise ValueError(
            f"no plural rules for {language!r} (from locale {locale!r}); "
            f"supported: {', '.join(supported_languages())}"
        )
    return rule


def plural_category(locale: str, count: int) -> str:
    """Return the CLDR plural category `count` takes in `locale`.

    Args:
        locale: A BCP 47 tag such as `"ru"` or `"pt-BR"`.
        count: The number being counted. Negative counts follow their
            magnitude.

    Returns:
        One of `PLURAL_FORMS`.

    Raises:
        ValueError: If the language has no rules here.
        TypeError: If `count` is not an integer.
    """
    if isinstance(count, bool) or not isinstance(count, int):
        raise TypeError(f"a plural count must be an int, not {count!r}")
    rule, _ = _rule(locale)
    return rule(abs(count))


def required_plural_forms(locale: str) -> set[str]:
    """Return the plural forms a translation into `locale` must provide.

    Raises:
        ValueError: If the language has no rules here.
    """
    _, required = _rule(locale)
    return set(required)


def names_one_number(locale: str, form: str) -> bool:
    """Whether a form is only ever used for a single number.

    English `one` is always 1, so it may say "a scrap" and leave the number
    out. Russian `one` is 21 and 31 as well, and may not.

    Raises:
        ValueError: If the language has no rules here.
    """
    rule, _ = _rule(locale)
    # Every rule but the one for millions repeats each hundred.
    return sum(rule(n) == form for n in range(201)) == 1
