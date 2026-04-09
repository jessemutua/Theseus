"""
Theseus Intelligence Platform - Engine Module

Layers:
  1. Standardization Layer (config, loaders, builders, validators, registry)
  2. Business Objects (objects.py)
  3. Computation Layer (compute.py)
  4. Tool Layer (tools.py - MCP)
  5. Planning Layer (planner/plan.py)
  6. Output Layer (output/render.py)
"""

__version__ = "0.1.0"
__author__ = "Theseus Team"

from . import config
from . import loaders
from . import builders
from . import validators
from . import registry

__all__ = [
    "config",
    "loaders",
    "builders",
    "validators",
    "registry",
]
