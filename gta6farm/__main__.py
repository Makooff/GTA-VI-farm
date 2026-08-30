"""Permet `python -m gta6farm`.

La garde `__name__` est indispensable : sans elle, un simple
`import gta6farm.__main__` (collecte de tests, verification d'imports en CI)
lance le CLI et coupe le processus.
"""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
