"""Input key constants to decouple game logic from backend (Pygame)."""

# Standard ASCII
SPACE = 32
RETURN = 13
ESCAPE = 27

# Arrows
UP = 1073741906
DOWN = 1073741905
RIGHT = 1073741903
LEFT = 1073741904

# Letters (KEY_ prefix for I and O to avoid ambiguity with numbers)
A = 97
B = 98
C = 99
D = 100
E = 101
F = 102
G = 103
H = 104
KEY_I = 105
J = 106
K = 107
L = 108
M = 109
N = 110
KEY_O = 111
P = 112
Q = 113
R = 114
S = 115
T = 116
U = 117
V = 118
W = 119
X = 120
Y = 121
Z = 122

# --- Common Control Keys ---
TAB = 9
BACKSPACE = 8
DELETE = 127
HOME = 1073741898
END = 1073741901
KP_ENTER = 1073741912  # Keypad Enter is different from Return

# --- Modifiers (Left/Right distinction) ---
L_SHIFT = 1073742049
R_SHIFT = 1073742053
L_CTRL = 1073742048
R_CTRL = 1073742052
L_ALT = 1073742050
R_ALT = 1073742054
L_GUI = 1073742051  # Command on macOS, the Windows key elsewhere
R_GUI = 1073742055

# What an event's `modifiers` holds: a flag for either key of each pair.
MOD_SHIFT = 0x0003
MOD_CTRL = 0x00C0
MOD_ALT = 0x0300
MOD_GUI = 0x0C00

# --- Top Row Numbers (0-9) ---
NUM_0 = 48
NUM_1 = 49
NUM_2 = 50
NUM_3 = 51
NUM_4 = 52
NUM_5 = 53
NUM_6 = 54
NUM_7 = 55
NUM_8 = 56
NUM_9 = 57

# --- Numpad (Keypad) ---
KP_0 = 1073741922
KP_1 = 1073741913
KP_2 = 1073741914
KP_3 = 1073741915
KP_4 = 1073741916
KP_5 = 1073741917
KP_6 = 1073741918
KP_7 = 1073741919
KP_8 = 1073741920
KP_9 = 1073741921

# --- Function Keys ---
F1 = 1073741882
F2 = 1073741883
F3 = 1073741884
F4 = 1073741885
F5 = 1073741886
F6 = 1073741887
F7 = 1073741888
F8 = 1073741889
F9 = 1073741890
F10 = 1073741891
F11 = 1073741892
F12 = 1073741893

# --- Punctuation / Misc ---
MINUS = 45
EQUALS = 61
L_BRACKET = 91
R_BRACKET = 93
BACKSLASH = 92
SEMICOLON = 59
QUOTE = 39
COMMA = 44
PERIOD = 46
SLASH = 47
TILDE = 96


# Reverse lookup: key code -> the constant's own name (e.g. 1073741882 -> "F1").
# Built from this module so it never drifts from the constants above. Used by
# the shortcuts panel instead of `pygame.key.name()`.
_NAMES: dict[int, str] = {
    value: name
    for name, value in list(globals().items())
    if name.isupper() and not name.startswith("_") and isinstance(value, int)
}


def key_name(code: int) -> str:
    """Return a display name for a key code, e.g. ``"F1"`` or ``"KEY_1073742000"``."""
    return _NAMES.get(code, f"KEY_{code}")
