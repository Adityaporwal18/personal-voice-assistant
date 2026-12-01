"""The allowed actions.

Importing this package fills REGISTRY. To add an action, write a function with
the @action decorator in one of the files below. Nothing else is needed.
"""

from . import apps, control, daily, files, vision, web  # noqa: F401  (imported so the actions register)
from .registry import REGISTRY, Action, ActionError, ActionResult, action

__all__ = ["REGISTRY", "Action", "ActionError", "ActionResult", "action"]
