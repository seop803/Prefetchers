"""Import-path bootstrap shared by every test module in this directory.

research/scripts/ is not a normal Python package on sys.path by default, so
each test does `import conftest_path` (or the equivalent sys.path.insert)
before importing anything under `lib`.
"""
import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
