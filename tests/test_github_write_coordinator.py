import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lib import github_write_coordinator as c


class CoordinatorTests(unittest.TestCase):
    def test_same_branch_busy_and_other_branch_independent(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(c, 'ROOT', Path(directory)):
            with c.hold('masQelec/cloud.masqelec', '21'):
                with self.assertRaises(BlockingIOError):
                    with c.hold('masqelec/cloud.masqelec', '21'):
                        pass
                with c.hold('masQelec/cloud.masqelec', 'lab/gaming-catalog-v2'):
                    pass
                with c.mutation('POST', 'masQelec/cloud.masqelec', '21'):
                    pass
            with c.hold('masQelec/cloud.masqelec', '21'):
                pass

    def test_release_after_failure(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(c, 'ROOT', Path(directory)):
            with self.assertRaises(RuntimeError):
                with c.hold('masQelec/cloud.masqelec', '21'):
                    raise RuntimeError('failure')
            with c.hold('masQelec/cloud.masqelec', '21'):
                pass
