"""The field checks, at their old address.

They live in netplanner.checks, beside the layers, so the domain layer
can use them without depending on persistence (#288). Importing them
from here still works, for code written before the move.
"""

from netplanner.checks import *  # noqa: F403
