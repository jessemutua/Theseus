"""
Theseus Intelligence Platform - Engine Module

Layers:
  1. Standardization Layer (loaders, builders, validators, registry)
  2. Business Objects (objects.py)
  3. Computation Layer (compute.py)
  4. Tool Layer (tools.py - MCP)
  5. Planning Layer (planner.py)
  6. Output Layer
"""

__version__ = "0.1.0"
__author__ = "Theseus Team"

from . import loaders
from . import builders
from . import validators
from . import registry

__all__ = [
    "loaders",
    "builders",
    "validators",
    "registry",
]