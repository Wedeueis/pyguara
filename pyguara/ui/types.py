"""UI domain definitions and constants."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from enum import Enum, IntEnum, auto
from typing import TypedDict

from pyguara.common.types import Color
from pyguara.resources.font import Font

# --- Enums ---


class UIElementState(Enum):
    """Visual state of a UI component."""

    NORMAL = auto()
    HOVERED = auto()
    PRESSED = auto()
    DISABLED = auto()
    FOCUSED = auto()


class UILayer(IntEnum):
    """Which band of the screen an element belongs to.

    The manager sorts roots by layer and then by the order they were added,
    so a HUD stays under an overlay no matter which was built first -- the
    thing a flat list cannot express. Values are spaced by 100 so a game can
    slot its own band between two of these without renumbering.
    """

    BACKDROP = 0
    """Behind everything: a menu's backing plate, a vignette."""

    CONTENT = 100
    """The default. A menu, a screen's own widgets."""

    HUD = 200
    """In-world readouts that stay up while the game runs.

    Reached by the pointer only: the arrow keys, Space and a pad belong to the
    game while no menu is open."""

    OVERLAY = 300
    """Modals: a pause menu, an options panel, a dialog.

    While this band, or one above it, shows something that takes the focus,
    whatever is below it can be neither pointed at nor typed into."""


class UIAnchor(Enum):
    """Positioning anchor point."""

    TOP_LEFT = auto()
    TOP_CENTER = auto()
    TOP_RIGHT = auto()
    CENTER_LEFT = auto()
    CENTER = auto()
    CENTER_RIGHT = auto()
    BOTTOM_LEFT = auto()
    BOTTOM_CENTER = auto()
    BOTTOM_RIGHT = auto()


class TextAlign(Enum):
    """Where a `Label` positions its text within its own width.

    Only meaningful when the label has an explicit `width` -- an
    auto-sizing label's rect is exactly the text's width, so there is
    nowhere for alignment to move it.
    """

    LEFT = auto()
    CENTER = auto()
    RIGHT = auto()


class LayoutDirection(Enum):
    """Direction for container stacking."""

    HORIZONTAL = auto()
    VERTICAL = auto()


class LayoutAlignment(Enum):
    """Child alignment within containers."""

    START = auto()
    CENTER = auto()
    END = auto()
    STRETCH = auto()


class UIEventType(Enum):
    """UI interaction event types.

    Type-safe enumeration for UI events to prevent typos and enable
    IDE autocomplete. Each event represents a specific user interaction
    with UI elements.

    Example:
        >>> # Type-safe event handling
        >>> if event_type == UIEventType.MOUSE_DOWN:
        ...     element.handle_click()
        >>>
        >>> # IDE provides autocomplete
        >>> element.handle_event(UIEventType.MOUSE_MOVE, position)
    """

    MOUSE_DOWN = "mouse_down"
    """Mouse button pressed within element bounds."""

    MOUSE_UP = "mouse_up"
    """Mouse button released (may be outside element)."""

    MOUSE_MOVE = "mouse_move"
    """Mouse cursor moved (used for hover detection)."""

    MOUSE_ENTER = "mouse_enter"
    """Mouse cursor entered element bounds."""

    MOUSE_LEAVE = "mouse_leave"
    """Mouse cursor left element bounds."""

    FOCUS_GAINED = "focus_gained"
    """Element received input focus (keyboard/gamepad)."""

    FOCUS_LOST = "focus_lost"
    """Element lost input focus."""

    KEY_DOWN = "key_down"
    """Keyboard key was pressed."""

    KEY_UP = "key_up"
    """Keyboard key was released."""

    TEXT_INPUT = "text_input"
    """Unicode text input (for printable characters)."""


# --- Theme Structures ---


# The five colours every other role is derived from, and the two state
# overlays. A theme that sets only these still gets a coherent full palette.
_BASE_PRIMARY = Color(70, 130, 180)
_BASE_SECONDARY = Color(100, 149, 237)
_BASE_BACKGROUND = Color(32, 32, 32)
_BASE_TEXT = Color(255, 255, 255)
_BASE_BORDER = Color(96, 96, 96)


def _relative_luminance(color: Color) -> float:
    """Perceived brightness of `color`, 0.0-255.0.

    Args:
        color: The colour to weigh.

    Returns:
        The luminance, weighting green far above blue the way an eye does.
    """
    return 0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b


def _readable_on(color: Color) -> Color:
    """Black or white, whichever stays legible on `color`.

    Args:
        color: The background the text sits on.

    Returns:
        `Color.BLACK` over a light background, `Color.WHITE` over a dark one.
    """
    return Color.BLACK if _relative_luminance(color) > 140 else Color.WHITE


def _toward_text(background: Color, text: Color, amount: float) -> Color:
    """Shift `background` towards `text` by `amount`.

    Lifting a surface means lightening it in a dark theme and darkening it
    in a light one. Interpolating towards the *text* colour does both,
    because a theme's text is always the far end of its own contrast range.

    Args:
        background: The surface colour to shift.
        text: The theme's text colour, standing in for "away from the
            background".
        amount: How far to move, 0.0-1.0.

    Returns:
        The shifted colour.
    """
    return background.lerp(text, amount)


# Conventional status colours. Unlike every other role these are *not*
# derivable from a theme's five base colours -- "danger" is red because of
# what red means, not because of what the theme's primary is -- so they have
# fixed defaults that a theme overrides when its palette has its own.
_BASE_STATE_OK = Color.from_hex("#4caf50")
_BASE_STATE_WARN = Color.from_hex("#ff9800")
_BASE_STATE_DANGER = Color.from_hex("#f44336")

SCRIM_ALPHA = 190
"""How opaque a scrim is: enough to push a frozen scene back, not hide it."""

OVERLAY_ALPHA = 240
"""A modal surface is nearly solid -- a hint of the scene, not a view of it."""


def _scrim_from(background: Color) -> Color:
    """Return the translucent ink a modal is laid over.

    Args:
        background: The theme's canvas colour.

    Returns:
        A darkened, part-transparent version of it.
    """
    dark = background.lerp(Color.BLACK, 0.3)
    return Color(dark.r, dark.g, dark.b, SCRIM_ALPHA)


_DERIVE = Color(0, 0, 0, 0)
"""Marks a role nobody named. Compared by identity, so it is no real colour."""


def _derive_from_base() -> Color:
    """Return the marker `ColorScheme.__post_init__` replaces with a role."""
    return _DERIVE


def _derived_roles(
    base_primary: Color,
    base_secondary: Color,
    base_background: Color,
    base_text: Color,
    base_border: Color,
) -> dict[str, Color]:
    """Compute every semantic role from a theme's five base colours.

    Args:
        base_primary: The brand/action colour.
        base_secondary: The supporting accent.
        base_background: The canvas the UI sits on.
        base_text: The body text colour.
        base_border: The default edge colour.

    Returns:
        Each derived role's colour, by field name.
    """
    return {
        "surface_canvas": base_background,
        "surface_card": _toward_text(base_background, base_text, 0.06),
        "surface_raised": _toward_text(base_background, base_text, 0.12),
        "surface_inset": base_background.lerp(Color.BLACK, 0.12),
        "text_heading": base_text,
        "text_body": base_text,
        "text_muted": base_text.lerp(base_background, 0.35),
        "text_faint": base_text.lerp(base_background, 0.55),
        "text_on_primary": _readable_on(base_primary),
        "text_on_disabled": base_text.lerp(base_background, 0.55),
        "edge": base_border,
        "edge_strong": base_border.lerp(base_text, 0.3),
        "focus_ring": base_secondary,
        "action_primary": base_primary,
        "action_primary_hover": base_primary.lerp(Color.WHITE, 0.15),
        "action_primary_press": base_primary.lerp(Color.BLACK, 0.15),
        "action_secondary": base_secondary,
        "action_disabled": _toward_text(base_background, base_text, 0.1),
        "surface_scrim": _scrim_from(base_background),
        "surface_overlay": Color(
            base_background.lerp(Color.BLACK, 0.12).r,
            base_background.lerp(Color.BLACK, 0.12).g,
            base_background.lerp(Color.BLACK, 0.12).b,
            OVERLAY_ALPHA,
        ),
        "edge_subtle": base_background.lerp(base_border, 0.5),
    }


@dataclass
class ColorScheme:
    """Standardized color palette using Color objects.

    Two layers. The base five colours plus two overlays are the shorthand
    a theme is written in. The semantic roles below them (surfaces, a text
    hierarchy, edges, action states) are what components read.

    Every semantic role the caller does not name is derived from the base
    colours. `derive()` also refuses an unknown role by name; the presets
    and `pyguara.ui.design_system` build theirs with it.
    """

    # --- Base ---
    primary: Color = field(default_factory=lambda: _BASE_PRIMARY)
    secondary: Color = field(default_factory=lambda: _BASE_SECONDARY)
    background: Color = field(default_factory=lambda: _BASE_BACKGROUND)
    text: Color = field(default_factory=lambda: _BASE_TEXT)
    border: Color = field(default_factory=lambda: _BASE_BORDER)

    # State overlays
    hover_overlay: Color = field(default_factory=lambda: Color(255, 255, 255))
    press_overlay: Color = field(default_factory=lambda: Color(0, 0, 0))

    # --- Surfaces, in depth order: the page, a card on it, something
    # raised off the card, and something cut into it. ---
    surface_canvas: Color = field(default_factory=_derive_from_base)
    surface_card: Color = field(default_factory=_derive_from_base)
    surface_raised: Color = field(default_factory=_derive_from_base)
    surface_inset: Color = field(default_factory=_derive_from_base)

    # --- Text, in descending emphasis. ---
    text_heading: Color = field(default_factory=_derive_from_base)
    text_body: Color = field(default_factory=_derive_from_base)
    text_muted: Color = field(default_factory=_derive_from_base)
    text_faint: Color = field(default_factory=_derive_from_base)
    text_on_primary: Color = field(default_factory=_derive_from_base)
    text_on_disabled: Color = field(default_factory=_derive_from_base)

    # --- Edges. ---
    edge: Color = field(default_factory=_derive_from_base)
    edge_strong: Color = field(default_factory=_derive_from_base)
    focus_ring: Color = field(default_factory=_derive_from_base)

    # --- Actions, by state. ---
    action_primary: Color = field(default_factory=_derive_from_base)
    action_primary_hover: Color = field(default_factory=_derive_from_base)
    action_primary_press: Color = field(default_factory=_derive_from_base)
    action_secondary: Color = field(default_factory=_derive_from_base)
    action_disabled: Color = field(default_factory=_derive_from_base)

    # --- Modal surfaces. Both carry alpha, so both need a renderer that
    # blends rather than replaces -- see the UI renderers' draw_rect. ---
    surface_scrim: Color = field(default_factory=_derive_from_base)
    surface_overlay: Color = field(default_factory=_derive_from_base)
    edge_subtle: Color = field(default_factory=_derive_from_base)

    # --- Status. What a meter means, not what the brand looks like. ---
    state_ok: Color = field(default_factory=lambda: _BASE_STATE_OK)
    state_warn: Color = field(default_factory=lambda: _BASE_STATE_WARN)
    state_danger: Color = field(default_factory=lambda: _BASE_STATE_DANGER)

    def __post_init__(self) -> None:
        """Fill every role the caller did not name from the base colours."""
        roles = _derived_roles(
            self.primary, self.secondary, self.background, self.text, self.border
        )
        for name, color in roles.items():
            if getattr(self, name) is _DERIVE:
                setattr(self, name, color)

    @classmethod
    def derive(
        cls,
        *,
        primary: Color | None = None,
        secondary: Color | None = None,
        background: Color | None = None,
        text: Color | None = None,
        border: Color | None = None,
        **overrides: Color,
    ) -> ColorScheme:
        """Build a full scheme from the base colours, then apply `overrides`.

        This is the difference between a preset that only names five
        colours and one whose surfaces, edges and action states all belong
        to the same palette. Pass a role in `overrides` to state it
        outright -- which is what a design system does, having chosen every
        value deliberately rather than by rule.

        Args:
            primary: The brand/action colour.
            secondary: The supporting accent, also the default focus ring.
            background: The canvas the UI sits on.
            text: The body text colour, and the far end of the contrast
                range every surface is lifted towards.
            border: The default edge colour.
            **overrides: Any role named here wins over the derived value.

        Returns:
            A scheme with every role populated.

        Raises:
            TypeError: If `overrides` names something that is not a role.
        """
        known = {f.name for f in fields(cls)}
        unknown = set(overrides) - known
        if unknown:
            raise TypeError(
                f"ColorScheme has no role(s) {sorted(unknown)}. "
                f"Known roles: {sorted(known)}"
            )

        return cls(
            primary=primary if primary is not None else _BASE_PRIMARY,
            secondary=secondary if secondary is not None else _BASE_SECONDARY,
            background=background if background is not None else _BASE_BACKGROUND,
            text=text if text is not None else _BASE_TEXT,
            border=border if border is not None else _BASE_BORDER,
            **overrides,
        )


@dataclass
class SpacingScheme:
    """Standardized layout spacing."""

    padding: int = 8
    margin: int = 4
    gap: int = 8


@dataclass
class FontScheme:
    """Font configuration for UI elements.

    `regular`, `bold`, `italic` and `bold_italic` are the faces every widget
    draws in, each a `Font` from `ResourceManager`. With none set, widgets
    use the engine's default face. With any set, a widget asking for a
    style whose face is missing raises (see `text_style`). `family` is a
    label for tools and is not drawn with.
    """

    family: str = "Arial"
    size_small: int = 12
    size_normal: int = 16
    size_large: int = 24
    size_title: int = 32
    regular: Font | None = None
    bold: Font | None = None
    italic: Font | None = None
    bold_italic: Font | None = None


FONT_FACES = ("regular", "bold", "italic", "bold_italic")
"""`FontScheme`'s face fields, in the order a theme file lists them."""


class TextStyle(TypedDict, total=False):
    """The keyword arguments a renderer's text calls take for one style.

    Only those that differ from the default are present, so an unthemed
    widget calls a renderer exactly as one that knows no fonts expects.
    """

    bold: bool
    italic: bool
    font: Font


class LineStyle(TypedDict, total=False):
    """The keyword arguments `get_line_height` takes: a face, where set."""

    font: Font


def line_style(style: TextStyle) -> LineStyle:
    """Return the part of a text style `get_line_height` takes."""
    return {"font": style["font"]} if "font" in style else {}


def text_style(
    fonts: FontScheme, bold: bool = False, italic: bool = False
) -> TextStyle:
    """Return how to ask a renderer for a style in a theme's fonts.

    Spread into `draw_text` or `get_text_size`'s keyword arguments. Without
    theme faces, the default face in that style.

    Args:
        fonts: The theme's font configuration.
        bold: Whether the text is bold.
        italic: Whether the text is italic.

    Returns:
        `font`, or `bold` and `italic` where set, for the renderer.

    Raises:
        ValueError: If the theme sets some faces but not this style's.
    """
    name = FONT_FACES[int(bold) | (int(italic) << 1)]
    face: Font | None = getattr(fonts, name)
    if face is not None:
        return {"font": face}
    if any(getattr(fonts, other) is not None for other in FONT_FACES):
        raise ValueError(
            f"the theme's fonts have no {name} face; set fonts.{name} to the "
            f"Font for that style"
        )
    style: TextStyle = {}
    if bold:
        style["bold"] = True
    if italic:
        style["italic"] = True
    return style


@dataclass
class BorderScheme:
    """Border styling configuration."""

    width: int = 2
    radius: int = 0
    color: Color = field(default_factory=lambda: Color(96, 96, 96))


@dataclass
class ShadowScheme:
    """Shadow effect configuration.

    `enabled`, `offset_x`, `offset_y` and `color` are consumed by
    `Widget.draw_shadow()` (and so by `Button` and `Panel`) and by the
    design system's `BevelButton`.

    `blur` is not honoured: shadows are hard-edged rectangles. The field
    stays because themes serialize it.

    Attributes:
        enabled: Whether widgets draw a shadow at all. Off in every preset.
        offset_x: Shadow offset to the right, in pixels.
        offset_y: Shadow offset downwards, in pixels.
        blur: Declared but unconsumed; see above.
        color: The shadow colour, usually translucent black.
    """

    enabled: bool = False
    offset_x: int = 2
    offset_y: int = 2
    blur: int = 4
    color: Color = field(default_factory=lambda: Color(0, 0, 0, 128))
