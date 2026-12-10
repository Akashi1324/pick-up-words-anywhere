"""Plain-text cards generated from invented test fields."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from word_card import format_card


class CardTests(unittest.TestCase):
    def test_english_fields_and_duplicate_examples(self):
        sample = {"english": "Fixture sentence.", "chinese": "Fixture translation.", "collocation": "pattern one"}
        card = format_card({
            "word": "fixture", "source": "Test dictionary", "us_ipa": "test sound",
            "lookup_count": 2, "lookup_count_legacy": True,
            "senses": [{"number": 1, "pos": "noun", "english": "Definition A", "chinese": "Gloss B",
                        "translation_source": "dictionary_ai", "patterns": ["pattern two"],
                        "examples": [sample, sample]}],
            "collocation_examples": [sample, {"english": "Additional fixture."}], "notes": "Fixture note."
        })
        self.assertEqual(card["title"], "fixture")
        for value in ("Test dictionary", "Lookups: ≥2", "US pronunciation: test sound", "1. noun Gloss B",
                      "AI translation", "Definition A", "Usage: pattern two", "Collocation examples",
                      "Additional fixture.", "My notes\nFixture note."):
            self.assertIn(value, card["body"])
        self.assertEqual(card["body"].count("Fixture sentence."), 1)

    def test_japanese_grouping_images_and_unabridged_supplements(self):
        paragraph = "Synthetic paragraph. " * 512 + "End of fixture."
        data = {"word": "テスト", "lang": "ja", "japanese": {
            "primary_source": "Fixture dictionary",
            "definitions": [{"headword": "テスト", "reading": "てすと", "text": "Definition A",
                             "images": [{"label": "Test illustration"}]},
                            {"headword": "試料", "reading": "しりょう", "text": "Definition B"}],
            "examples": [{"headword": "試料", "reading": "しりょう", "ja": "Example B"}],
            "specialist": [{"source": "Fixture supplement", "headword": "テスト", "text": paragraph}]}}
        body = format_card(data)["body"]
        for value in ("Reading: てすと", "Figure 1 Test illustration",
                      "試料 (しりょう)\nDefinition B\nExample: Example B", paragraph):
            self.assertIn(value, body)

    def test_empty_entry_displays_warnings(self):
        self.assertEqual(format_card({"word": "fixture", "warnings": ["Fixture warning."]})["body"], "Fixture warning.")


if __name__ == "__main__":
    unittest.main()
