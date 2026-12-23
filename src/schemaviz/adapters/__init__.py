"""Database adapters. Each one hides the differences of a single engine."""

from .base import Adapter, Target
from .factory import open_adapter

__all__ = ["Adapter", "Target", "open_adapter"]
