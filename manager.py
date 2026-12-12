#!/usr/bin/env python3
"""Brumesse entry point. The engine lives in the hm/ package; run `manager.py --help`.

Works with the macOS system Python (3.9+), standard library only.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True  # keep the synced project folder free of __pycache__

from hm.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
