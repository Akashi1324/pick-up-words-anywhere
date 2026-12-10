# Pick Up Words Anywhere

Spot a word? Pick it up. This is a local vocabulary notebook for people who read in English and Japanese. Pick up English and Japanese words in Chrome, Word, and PowerPoint, or English words in the Zotero reader. Each lookup uses your own dictionaries. You can also type a word directly into the notebook.

## Why I made it

I often use GoldenDict with dictionaries I've downloaded to my computer. I kept wishing I could look up a word right where I was reading. Opening another window broke my flow, and a full dictionary entry often had much more than I wanted at that moment. Later, I couldn't tell where I'd picked up a word or how many times I'd looked it up. I built this notebook so I could collect words as I go, then come back to them with that context intact.

## Start on a Mac

1. Install **Python 3.13** and download this repository (on GitHub, choose **Code → Download ZIP**). Unzip it and keep the project folder somewhere permanent.
2. Open Terminal in that folder. Run these three commands:

   ```sh
   python3.13 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/python server.py --open
   ```

3. The notebook opens at [127.0.0.1:8774](http://127.0.0.1:8774/). Keep the Terminal window open while you read. Press **Control+C** to stop it. On later visits you can double-click **Start Notebook.command**.

## Connect your own dictionary

The download contains the app. To look up real words, connect at least one supported **MDX** dictionary file. An MDX contains the entries. Some Japanese editions also come with an **MDD** containing pictures or special characters.

**The simplest setup:** create a folder named `dictionaries` inside the project. Copy a supported MDX into it and give the copy the filename below. For example, an Oxford English–Chinese learner's dictionary (10th edition) goes at `dictionaries/oxford.mdx`. Your original file can stay where it is.

| What you want to read | Supported edition | Filename in `dictionaries/` |
| --- | --- | --- |
| English definitions, Chinese meanings and examples | Oxford Advanced Learner's English–Chinese Dictionary, 10th edition | `oxford.mdx` |
| English definitions when Oxford has no entry | Collins COBUILD, 2024 | `cobuild.mdx` |
| Japanese definitions | Kōjien (広辞苑), 7th edition | `kojien.mdx` |
| Japanese definitions when Kōjien has no match | Shinmeikai (新明解国語辞典), 8th edition | `shinmeikai.mdx` |
| Japanese examples and Chinese translations, where provided | Shogakukan Japanese–Chinese Dictionary (小学館 日中辞典), 3rd edition | `shogakukan.mdx` |
| Psychology entries | Yuhikaku Dictionary of Psychology (有斐閣現代心理学辞典) or Oxford Dictionary of Psychology | `yuhikaku.mdx` or `odp.mdx` |

For a Japanese resource file, use the same name with the `.mdd` extension, such as `kojien.mdd`. The reader expects these editions' entry layouts. A different MDX may open in GoldenDict but still use a layout this notebook cannot read.

**Already using GoldenDict?** You can leave the files in your existing dictionary folder. Create a plain-text file named `dictionaries.json` beside `server.py` and point it at each file you want to use. Replace the example paths with your own:

```json
{
  "oxford": {"mdx": "~/Documents/My Dictionaries/english.mdx"},
  "kojien": {
    "mdx": "~/Documents/My Dictionaries/japanese.mdx",
    "mdd": "~/Documents/My Dictionaries/japanese.mdd"
  }
}
```

Restart the notebook after changing the files or paths. On the first start, allow time for indexing. Try a headword you can already see in the same dictionary in GoldenDict. A successful lookup adds the word to the day's English or Japanese archive. The day changes at midnight in Tokyo. Looking for dictionaries or format advice? The [FreeMdict Forum](https://forum.freemdict.com/?tl=en) is one place to look. Check the source and terms for the edition you choose.

## Pick up words while reading

| Where you read | What to do |
| --- | --- |
| In the notebook | Type or paste a word and save it. English and Japanese have separate archives. |
| Chrome | Load the [Chrome extension](chrome-extension/README.md). Select a word on a page, then use the right-click menu. |
| Zotero | Build the [Zotero plugin](zotero-plugin/README.md) on your Mac. Select an English word or phrase in the reader. |
| Word or PowerPoint for Mac | Install the [Office Services](word-integration/README.md). Select text and open the notebook alongside your document or slide. |

For an English entry, the notebook shows the first two meanings in detail, then shorter meanings. It keeps dictionary examples and usage patterns when available. For Japanese, it combines definitions and examples from the connected books. Missing translations are left blank. Word forms can link back to a dictionary headword.

Browse by day, check lookup counts, filter by the app you used, and export a day's selection as Markdown or JSON. The source label identifies the app where you looked up the word. Your word history, notes, and indexes live in the local `data/` folder. Keep a personal backup before moving the notebook.

## Updating your copy

Stop the notebook with **Control+C** and keep a backup of `data/` and your dictionary settings. If you installed with Git, run `git pull --ff-only` in the same project folder. If you downloaded a ZIP, copy the new program files into the existing folder, keeping your `data/`, `dictionaries/`, and `dictionaries.json` in place. Run `.venv/bin/python -m pip install -r requirements.txt` again, then start the notebook.

After an integration changes, reload the Chrome extension, rebuild and reinstall the Zotero add-on, or rerun the Office Services installer for the integration you use.

## License and contributions

The application code is released under the [GNU General Public License, version 3](LICENSE) (GPL-3.0-only). Dictionary publishers retain their rights to their entries and media. Python dependencies are installed separately and carry their own licenses. See [How to contribute and publish updates](CONTRIBUTING.md).
