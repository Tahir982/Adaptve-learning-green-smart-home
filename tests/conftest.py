"""Shared pytest set-up.

The backend writes a log file by default. Tests turn this off before
backend.main is imported, so a test run does not write to the
project's logs/ folder. Tests of file logging use their own temporary
folder (pytest's tmp_path) instead.
"""

import os

os.environ["SMART_HOME_LOG_TO_FILE"] = "false"
