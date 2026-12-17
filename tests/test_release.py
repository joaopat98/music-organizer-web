import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('release_version', Path(__file__).parents[1] / 'scripts/release_version.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseVersions(unittest.TestCase):
    def test_patch_versions_and_idempotent_reruns(self):
        cases = [
            ([], [], '0.1.0'),
            (['v0.1.0'], [], '0.1.1'),
            (['v0.1.9', 'v0.1.10'], [], '0.1.11'),
            (['v0.1.0', 'v1.0.0', 'v0.5.0'], [], '1.0.1'),
            (['v0.1.0', 'v0.1.1'], ['v0.1.0'], '0.1.0'),
            (['unrelated', 'v9.0.0-rc.1'], [], '0.1.0'),
        ]
        for tags, head_tags, expected in cases:
            with self.subTest(tags=tags, head_tags=head_tags):
                self.assertEqual(release.next_version(tags, head_tags), expected)
