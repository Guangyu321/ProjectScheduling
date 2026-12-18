"""Keep the original module path and core.paths bound to the same settings."""

import sys

from .core import paths

sys.modules[__name__] = paths
