"""Database adapters. Each one hides the differences of a single engine."""

from .base import Adapter, Target
from .factory import open_adapter
from .file import SchemaFileAdapter

__all__ = ["Adapter", "SchemaFileAdapter", "Target", "open_adapter"]
