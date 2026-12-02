"""Allow running via `python3 -m rules_builder`."""

import sys

from rules_builder.cli import main

if __name__ == "__main__":
    sys.exit(main())
