"""Exercise both lookup paths with tiny dictionaries made from original test text."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mdict_utils.base.writemdict import MDictWriter

from server import Application


def make_book(path, entries):
    with path.open("wb") as output:
        MDictWriter(entries, "Test notebook", "Original test entries").write(output)


class PublicNotebookTests(unittest.TestCase):
    def test_unreadable_dictionary_keeps_paths_out_of_cards_and_exports(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            private_folder = root / "fictional-private-folder"
            private_folder.mkdir()
            missing = private_folder / "unreadable-book.mdx"
            # An invalid file exercises a real reader failure without using any dictionary text.
            missing.write_bytes(b"an intentionally invalid test file")
            (root / "dictionaries.json").write_text(json.dumps({
                "kojien": {"mdx": str(root / "working.mdx")},
                "shinmeikai": {"mdx": str(missing)},
            }))
            make_book(root / "working.mdx", {
                "ふわこま": '<span class="title">ふわこま</span>'
                    '<div class="honbun">このテストで使う、雲のかたちの駒。</div>',
            })
            app = Application(base=root)
            app.initialize_japanese()
            card = app.lookup("ふわこま", "manual")
            self.assertTrue(card["warnings"])
            self.assertTrue(any("新明解" in item or "Shinmeikai" in item for item in card["warnings"]))
            book = app.books["ja"]
            day = book.data / "days" / card["date"]
            outputs = [json.dumps(card, ensure_ascii=False),
                       json.dumps(book.entries(), ensure_ascii=False),
                       day.with_suffix(".md").read_text(),
                       day.with_suffix(".json").read_text()]
            for output in outputs:
                for private_value in (private_folder.name, missing.name, str(root)):
                    self.assertNotIn(private_value, output)

    def test_two_notebooks_with_user_supplied_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            books = root / "my books"
            books.mkdir()
            (root / "dictionaries.json").write_text(json.dumps({
                "oxford": {"mdx": "my books/first.mdx"},
                "kojien": {"mdx": "my books/second.mdx"},
            }))
            make_book(books / "first.mdx", {
                "rainspool": '<div class="entry"><h1 class="headword">rainspool</h1>'
                    '<span class="pos">noun</span><div class="sense">'
                    '<span class="def">In our game, a spool that winds up falling rain.</span>'
                    '</div></div>',
            })
            make_book(books / "second.mdx", {
                "くもまる": '<div class="midashi"><span class="title">くもまる</span></div>'
                    '<div class="honbun">このゲームで、雲を丸めて作る駒。</div>',
            })
            app = Application(base=root)
            app.initialize()
            app.initialize_japanese()
            first = app.lookup("rainspool", "chrome")
            again = app.lookup("rainspool", "word")
            other = app.lookup("くもまる", "powerpoint")
            self.assertIn("winds up falling rain", first["senses"][0]["english"])
            self.assertEqual(again["lookup_count"], 2)
            self.assertCountEqual(again["lookup_sources"], ["chrome", "word"])
            self.assertIn("ゲーム", other["japanese"]["definitions"][0]["text"])
            self.assertEqual(len(app.books["en"].entries(lookup_source="chrome")), 1)
            self.assertEqual(app.books["ja"].entries(lookup_source="chrome"), [])
            self.assertEqual(app.books["en"].days()[0]["date"], first["date"])
            self.assertEqual(len(app.books["ja"].entries()), 1)
            app.books["en"].delete(first["id"])
            self.assertEqual(app.books["en"].entries(), [])
            self.assertEqual(len(app.books["en"].trash()), 1)
            app.books["en"].restore(first["id"])
            self.assertEqual(app.books["en"].entries()[0]["lookup_count"], 2)


if __name__ == "__main__":
    unittest.main()
