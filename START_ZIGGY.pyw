"""Double-click me on Windows to wake Ziggy up.

Needs only Python 3 (already on Cat's PC). No installs, no pip.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ziggy_pc.app import main

if __name__ == "__main__":
    main()
