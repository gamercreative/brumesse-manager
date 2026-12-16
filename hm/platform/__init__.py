"""The one place that knows which OS this is. Everything else asks `P` what it can do.

A new OS is one more file next to darwin.py and one more line below.
"""
import sys

from .base import NotSupported, Platform

if sys.platform == "darwin":
    from .darwin import Darwin as _Backend
elif sys.platform.startswith("linux"):
    from .linux import Linux as _Backend
else:
    _Backend = Platform

P = _Backend()

__all__ = ["P", "NotSupported", "Platform"]
