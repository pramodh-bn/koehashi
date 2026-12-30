"""Events of test runs go to a temporary folder, never to the real ones in runs/."""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

from app import events

os.environ["KOEHASHI_EVENTS_DIR"] = tempfile.mkdtemp(prefix="koehashi-test-events-")
atexit.register(shutil.rmtree, os.environ["KOEHASHI_EVENTS_DIR"], ignore_errors=True)
events.RUNS = Path(os.environ["KOEHASHI_EVENTS_DIR"])  # for tests that pass their own environment
