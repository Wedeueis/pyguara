"""Boitatá: cross the night. WASD or the arrows, and space for the tongue.

uv run python -m examples.boitata.main                # 10,000 embers
uv run python -m examples.boitata.main --embers 30000
"""

import argparse

import pyguara
from examples.boitata.bootstrap import configure
from examples.boitata.scenes import DEFAULT_EMBERS, NightScene


def main() -> None:
    """Parse how many embers fly, and run the game."""
    parser = argparse.ArgumentParser(description="Boitatá: a serpent of fire.")
    parser.add_argument("--embers", type=int, default=DEFAULT_EMBERS)
    args = parser.parse_args()
    pyguara.run(NightScene(embers=args.embers), configure=configure, app_name="Boitata")


if __name__ == "__main__":
    main()
