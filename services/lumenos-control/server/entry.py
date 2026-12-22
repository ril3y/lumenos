#!/usr/bin/python3
"""Fixed image-owned import root under isolated Python; no CWD/user imports."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from runtime import main
main()
