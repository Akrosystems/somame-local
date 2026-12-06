"""``python -m somame_local``, and the entry the standalone builds run."""

import sys

from somame_local.cli import main

if __name__ == "__main__":
    sys.exit(main())
