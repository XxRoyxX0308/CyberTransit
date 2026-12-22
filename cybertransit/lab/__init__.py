"""Lab console: watch attacks hit an open and a defended server side by side."""

from .core import Lab
from .lanes import LAYERS, Lane

__all__ = ["LAYERS", "Lab", "Lane"]
