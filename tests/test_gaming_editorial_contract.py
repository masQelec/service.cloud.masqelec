from unittest import TestCase
from lib import gaming_navigation as nav, gaming_github as github


class EditorialContractTests(TestCase):
    def test_optional_fields(self):
        source = {"genre": "Action", "developer": "Studio", "publisher": "Publisher",
                  "region": "EU", "language": "es", "release_date": "2024-02-29",
                  "players": "1-4", "rating": 0.75}
        path = "roms/gba/A.gba"
        row = nav.index([path], {path: source})["games"][nav.game_id(path)]
        self.assertEqual({key: row[key] for key in source}, source)
        self.assertEqual(nav.editorial_fields({"rating": True, "players": "4-1",
                                               "release_date": "2023-02-29"}), {})

    def test_binding_revision_namespace(self):
        first = {"generation": "a" * 64, "revision": 1}
        second = dict(first, revision=2)
        self.assertNotEqual(nav.binding_path(first), nav.binding_path(second))
        self.assertIsNotNone(github.CONTENT_PATH.fullmatch(nav.binding_path(second)))
