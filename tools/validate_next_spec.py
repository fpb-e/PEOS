#!/usr/bin/env python3
"""Validate the owner-accepted rev0.329 public specification, not live model acceptance."""
import runpy
from pathlib import Path
if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).with_name('validate_rev0_329.py')), run_name='__main__')
