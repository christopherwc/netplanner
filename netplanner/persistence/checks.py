"""The field checks, under persistence's name for them.

They live in netplanner.checks, beside the layers, so the domain layer
can use them without depending on persistence (#288). The layers above
the domain may import them from either address, and both stay
supported: this module makes itself an alias of netplanner.checks, so
the two names are one module object. A private name, or a test that
patches a check, sees the same thing whichever address it used.
"""

import sys

from netplanner import checks as _checks
from netplanner.checks import *  # noqa: F403  (names for type checkers)

sys.modules[__name__] = _checks
