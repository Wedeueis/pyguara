"""Command line interface for PyGuara game engine.

Provides offline tools for asset processing, project management, and building
standalone executables.

Usage:
    pyguara --help
    pyguara new --help
    pyguara run --help
    pyguara doctor --help
    pyguara build --help
    pyguara dist --help
    pyguara atlas --help
    pyguara sounds --help
"""

import click

# Alias on import: a bare ``from ... import build`` would rebind the
# ``pyguara.cli.build`` *module* attribute to the command object, so
# ``import pyguara.cli.build`` would hand back a Click Command instead of the
# module. Keep the submodules reachable by dotted path.
from pyguara.cli.atlas_generator import atlas as atlas_command
from pyguara.cli.build import build as build_command
from pyguara.cli.dist import dist as dist_command
from pyguara.cli.doctor import doctor as doctor_command
from pyguara.cli.i18n import i18n as i18n_command
from pyguara.cli.new import new as new_command
from pyguara.cli.run import run_command
from pyguara.cli.sounds import sounds as sounds_command
from pyguara.cli.studio import studio as studio_command

__all__ = ["main"]


@click.group()
@click.version_option(package_name="pyguara")
def main() -> None:
    """Provide CLI tools for the PyGuara game engine."""
    pass


main.add_command(new_command)
main.add_command(run_command)
main.add_command(doctor_command)
main.add_command(build_command)
main.add_command(dist_command)
main.add_command(atlas_command)
main.add_command(studio_command)
main.add_command(sounds_command)
main.add_command(i18n_command)

# No `if __name__ == "__main__"` here: inside a package's `__init__`,
# `__name__` is `pyguara.cli` and the block could never run. `__main__.py`
# beside this file is what makes `python -m pyguara.cli` work.
