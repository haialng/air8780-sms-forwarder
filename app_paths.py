"""Separate read-only bundled resources from private, persistent desktop data."""
import os
import sys
from pathlib import Path

RESOURCE_ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
DESKTOP = bool(getattr(sys, 'frozen', False) or os.environ.get('AIR8780_DESKTOP') == '1')
DATA_ROOT = (Path(os.environ.get('AIR8780_DATA_DIR', str(Path.home() / 'Library/Application Support/Air8780SMSForwarder')))
             if DESKTOP else Path(__file__).resolve().parent)
