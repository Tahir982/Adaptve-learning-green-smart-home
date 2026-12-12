"""Shared pytest set-up.

The backend writes a log file by default. Tests turn this off before
backend.main is imported, so a test run does not write to the
project's logs/ folder. Tests of file logging use their own temporary
folder (pytest's tmp_path) instead.

The database path is also pointed at a temporary folder, so tests that
start the application (which initializes the database) never touch the
development database data/smart_home.db. The folder is removed when the
test run ends.
"""

import atexit
import os
import shutil
import tempfile

os.environ["SMART_HOME_LOG_TO_FILE"] = "false"

_TEST_DB_DIR = tempfile.mkdtemp(prefix="smart_home_test_db_")
os.environ["SMART_HOME_DB_PATH"] = os.path.join(_TEST_DB_DIR, "test.db")
atexit.register(shutil.rmtree, _TEST_DB_DIR, ignore_errors=True)
