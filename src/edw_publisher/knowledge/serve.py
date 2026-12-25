"""Re-export of `edw.knowledge.serve` (`python -m edw_publisher.knowledge.serve`)."""
from __future__ import annotations

import sys

from edw.knowledge.serve import build_handler, main, start_background_server

__all__ = ["build_handler", "main", "start_background_server"]

if __name__ == "__main__":
    sys.exit(main())
