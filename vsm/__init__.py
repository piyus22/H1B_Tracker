"""US visa slot monitor (India).

Importing this package installs a runtime egress guard that makes it impossible
for this process to connect to the official visa booking portal. See egress.py.
"""
from . import egress as _egress

_egress.install()

__all__ = ["egress"]
