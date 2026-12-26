# Localisation

Player-visible text lives in one file per language, not in the code. Code
names a **key**; the engine finds the text for it in the player's language.

```python
class Hud(Scene):
    def on_enter(self) -> None:
        self.title.text = self.tr("title")
        self.waiting.text = self.tr("room.waiting", player=host_name)

    def update(self, dt: float) -> None:
        self.scrap.text = self.tr("hud.salvage", count=self.salvage)
```

## The files

`locales/<locale>.json`, one per language, UTF-8, named by BCP 47 tag:
`en.json`, `zh-Hans.json`, `pt-BR.json`. Each is a flat object of keys:

```json
{
  "_meta": {"reviewed": false, "translator": "machine draft"},
  "title": "Рекламатор",
  "room.waiting": "Ожидание {player}...",
  "hud.salvage": {
    "one": "{count} обломок",
    "few": "{count} обломка",
    "many": "{count} обломков"
  }
}
```

- **The source locale (`en` by default) is the reference.** Every key the
  game uses must be there.
- **A placeholder is `{name}`**, optionally with a format spec:
  `{ratio:.0%}`, or `{day:%d/%m}` for a date. A translator may move it
  anywhere in the sentence. Nothing else is allowed (`{0}`,
  `{player.name}`, `{x!r}`, or a width over 99), because a translation file
  is data from outside the code and `str.format` could otherwise walk the
  attributes of what is passed in, or fill the memory with spaces. A file
  that tries is refused when it loads.
- **A plural entry is an object of CLDR forms**: `zero`, `one`, `two`,
  `few`, `many`, `other`. Pass `count=`, an int, and the form is picked by
  the language's rule. A form that is left out is served by `other`, so an
  entry needs either `other` or every form its language uses. A language
  without plurals (Chinese, Japanese, Korean) may give a plain string.
- **A form for a single number may leave `{count}` out**: "a scrap" for
  English `one`, which is always 1. Russian `one` is 21 as well and may not.
- **`_meta.reviewed: false`** marks a translation no native speaker has
  signed off yet. A file without it counts as reviewed.

### Plural forms by language

| Languages | Forms a translation must give | Notes |
| --- | --- | --- |
| `en`, `de`, `nl`, `da`, `sv`, `no` (`nb`, `nn`), `fi`, `el`, `bg`, `hu`, `tr` | `one`, `other` | `one` is exactly 1 |
| `es`, `it`, `pt-PT` | `one`, `other` | `many` is optional, for exact millions |
| `fr`, `pt` (Brazil's) | `one`, `other` | 0 is singular too; `many` optional, as above |
| `ru`, `uk` | `one`, `few`, `many` | 1, 21: `one`. 2-4, 22: `few`. 5-20, 25: `many` |
| `pl` | `one`, `few`, `many` | As Russian, but 21 is `many` |
| `cs` | `one`, `few`, `other` | 2-4: `few` |
| `ro` | `one`, `few`, `other` | 0, 2-19, 101-119: `few` |
| `ar` | all six | 0, 1 and 2 have a form each |
| `zh`, `ja`, `ko`, `th`, `vi`, `id` | `other` | No plural forms |

These are the languages a Steam client can be set to. Another is refused
rather than given English's rules. Add it before the files are loaded:

```python
from pyguara.i18n import register_plural_rule

register_plural_rule("ca", lambda n: "one" if n == 1 else "other", ("one", "other"))
```

## What a lookup does

| Situation | Result |
| --- | --- |
| The key is in the current locale | Its text |
| Only the source has the key | The source's text, and one warning in the log per key and locale |
| The source lacks the key | `MissingStringError`: code asking for text nobody wrote |
| A plural form the entry lacks | The `other` form |
| A placeholder with no value | `KeyError` |

## Choosing the language

The `i18n` config section:

| Setting | Default | |
| --- | --- | --- |
| `locale` | `""` | A tag such as `"pt-BR"`. Empty uses the operating system's |
| `directory` | `"locales"` | The folder of locale files. Without it, nothing is loaded |
| `source` | `"en"` | The language the game is written in |

`directory` is read through `pyguara.assets`, so `locales/` can ship in a
pack. A relative path is relative to the working directory, which a
player's shortcut decides, so a built game should set it from where its own
files are, as it does for any other asset. `pyguara build` bundles a `locales`
folder beside the script or the package by itself.

The locale asked for is narrowed to the closest one there is a file for:
an exact match, then (for Chinese) the same script, then the same language
in another region (`pt-PT` gets `pt-BR`), and otherwise the source. Names
as Windows' C runtime writes them, `Portuguese_Brazil`, are understood too.

A game on Steam should use the language the player chose there for it,
which Steam knows once it is open. Startup has already chosen from
`locale` or the system's; switch after opening Steam, unless the player
picked a language in the game's own settings:

```python
network = SteamNetwork.open()
if not config.i18n.locale and network.game_locale is not None:
    translator.choose(network.game_locale)        # "schinese" -> "zh-Hans"
```

`game_locale` is None when Steam does not say, or names a language with no
locale. `Translator.choose` narrows a locale as startup does and switches
to it, so a settings menu can use it too.

Setting `translator.locale` while the game runs dispatches `LocaleChanged`;
a screen built from keys rebuilds its text when it hears it. What listens
through `translator.on_change()` instead must call `off_change()` when it
goes: the translator outlives every scene. Case changes
in `pyguara.ui.text_case` follow the locale from startup and on every
change, so `upper("i")` is `"İ"` in Turkish.

Outside a scene, take the `Translator` from the container,
`app.container.get(Translator)`, and pass it to what needs it.

## Longer translations

German and Russian often run a third longer than English. Text that can
wrap does so through `pyguara.ui.text_layout.wrap_text`. A line with
nowhere to wrap to, such as a HUD label, shrinks instead:

```python
from pyguara.ui.text_layout import fitted_size

size = fitted_size(
    label, 24, 180, lambda text, s: ui.get_text_size(text, s)[0], minimum=12
)
ui.draw_text(label, position, color, size)
```

It returns the largest size up to 24 at which the line fits 180 px, and
stops at `minimum`, where the text may overflow rather than become
unreadable.

## Checking the files

```bash
pyguara i18n check locales/
pyguara i18n check locales/ --require-reviewed     # for a release build
```

It compares every locale with the source and reports keys that are missing
or stray, placeholders that differ, plural forms the language needs and the
entry lacks, and files that will not load. The source is held to its own
language's forms too: `--source pt-BR` names it when it is not `en`. A
translation not yet reviewed is a warning, or a failure with
`--require-reviewed`. The exit status is 1 on any error.
