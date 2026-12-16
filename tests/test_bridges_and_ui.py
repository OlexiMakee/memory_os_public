import unittest
from pathlib import Path
from memory_os.core.config import MemoryOSConfig
from memory_os.ui.server import _find_federated_spaces

class TestFederatedUI(unittest.TestCase):
    def test_find_federated_spaces_no_crash(self):
        # We can test against our own directory
        cwd = Path(__file__).parent.resolve()
        spaces = _find_federated_spaces(cwd)
        # Should not crash and should return a list
        self.assertIsInstance(spaces, list)

if __name__ == '__main__':
    unittest.main()
