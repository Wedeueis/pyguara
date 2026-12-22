"""Walk the crypt: WASD or the arrow keys."""

import pyguara
from examples.lantern.bootstrap import configure
from examples.lantern.scenes import CryptScene

if __name__ == "__main__":
    pyguara.run(CryptScene, configure=configure, app_name="Lantern")
