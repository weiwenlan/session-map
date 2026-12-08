#!/usr/bin/env python3
"""Entry point for the session-map skill: forwards to the plugin's engine/sd.py (see that file for the commands)."""
import runpy
import sys
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2] / "engine"
sys.path.insert(0, str(ENGINE))
sys.argv[0] = str(ENGINE / "sd.py")
runpy.run_path(str(ENGINE / "sd.py"), run_name="__main__")
