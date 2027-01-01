import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

# Run the way a scratch script would, without a test runner loaded, so lutris.settings
# does not redirect DB_PATH on import.
SCRIPT = """
import sys
from lutris import settings
from lutris.util.test_config import setup_test_environment
assert "unittest" not in sys.modules, "the check is meaningless if a test runner is loaded"
setup_test_environment()
print(settings.DB_PATH)
"""

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestSetupTestEnvironment(TestCase):
    def test_script_without_a_test_runner_gets_a_temporary_database(self):
        with TemporaryDirectory() as home:
            # If this fails, it must fail in here, and not on the real library
            environment = dict(
                os.environ,
                XDG_DATA_HOME=os.path.join(home, "data"),
                XDG_CONFIG_HOME=os.path.join(home, "config"),
                XDG_CACHE_HOME=os.path.join(home, "cache"),
            )
            result = subprocess.run(
                [sys.executable, "-c", SCRIPT],
                cwd=PROJECT_ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            db_path = result.stdout.strip().splitlines()[-1]
            self.assertTrue(db_path.endswith("pga.db"), db_path)
            self.assertFalse(db_path.startswith(home), db_path)
            self.assertFalse(os.path.exists(os.path.join(home, "data", "lutris", "pga.db")))
