"""Explicit laboratory policy for legacy firmware fixtures (test process only)."""
import unittest
from unittest.mock import patch

from lib import firmware_policy


def use_lab_mode():
    override = patch.object(firmware_policy, "RUNTIME_ENABLED", False)
    override.start()
    unittest.addModuleCleanup(override.stop)
