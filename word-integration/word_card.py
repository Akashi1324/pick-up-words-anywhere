"""Format saved dictionary content for the scrollable Word lookup panel."""
from itertools import groupby

from notebook import form_description, queried_form_details


def _translation(text, row):
    if text and row.get("translation_source") == "dictionary_ai":
        return text + " (AI translation, as labeled by the dictionary)"
    return text


def _with_images(text, row):
    captions = [f"Figure {number} {image.get('label') or 'Original image'}"
                for number, image in enumerate(row.get("images") or [], 1)]
    if captions:
        return "\n".join(filter(None, [text, "Notebook images: " + ", ".join(captions)]))
    return text


def _examples(rows, original, translated):
    """Keep the archived order, including every distinct translation or pattern."""
    examples = []
    for row in rows:
        sentence = row.get(original, "")
        translation = _translation(row.get(translated, ""), row)
        label = row.get("collocation", "")
        text = "\n".join(filter(None, [sentence, translation]))
        if label:
            text = " · ".join(filter(None, [label, text]))
        text = _with_images(text, row)
        if text:
            examples.append("Example: " + text)
    return list(dict.fromkeys(examples))


def _specialist(rows):
    for row in rows:
        head = row.get("headword", "")
        equivalent = row.get("english_headword") or row.get("english", "")
        heading = " · ".join(dict.fromkeys(filter(None, [row.get("source"), head])))
        if equivalent and equivalent.casefold() != head.casefold():
            heading = " · ".join(filter(None, [heading, equivalent]))
        text = _with_images(row.get("text", ""), row)
        if text:
            yield "\n".join(filter(None, [heading, text]))


def _english(entry):
    forms = [form_description(detail, entry["word"]) for detail in queried_form_details(entry)
             if detail["form"].casefold() != entry["word"].casefold()]
    if forms:
        yield "\n".join(forms)
    if entry.get("us_ipa"):
        yield "US pronunciation: " + entry["us_ipa"]

    seen_examples = set()
    senses = (entry.get("senses") or []) + (entry.get("more_senses") or [])
    for index, row in enumerate(senses, 1):
        chinese = _translation(row.get("chinese", ""), row)
        english = row.get("english", "")
        heading = " ".join(filter(None, [row.get("pos"), chinese or english]))
        lines = [heading] if heading else []
        if chinese and english and chinese != english:
            lines.append(english)

        rows = row.get("examples") or []
        example_patterns = {example.get("collocation") for example in rows}
        patterns = [p for p in row.get("patterns") or [] if p and p not in example_patterns]
        if patterns:
            lines.append("Usage: " + " · ".join(dict.fromkeys(patterns)))
        examples = _examples(rows, "english", "chinese")
        lines.extend(examples)
        seen_examples.update(examples)
        if lines:
            yield f"{row.get('number', index)}. " + "\n".join(lines)

    collocations = _examples(entry.get("collocation_examples") or [], "english", "chinese")
    remaining = [example for example in collocations if example not in seen_examples]
    if remaining:
        yield "\n".join(["Collocation examples", *remaining])
    yield from _specialist(entry.get("specialist") or [])


def _japanese(entry):
    dictionary = entry.get("japanese") or {}
    # Dictionaries can use different spellings or return several homophones.
    groups = {}
    for section in ("definitions", "examples"):
        for row in dictionary.get(section) or []:
            key = (row.get("headword", ""), row.get("reading", ""))
            group = groups.setdefault(key, {"definitions": [], "examples": []})
            group[section].append(row)

    for (head, reading), group in groups.items():
        lines = []
        if head and head != entry["word"]:
            lines.append(f"{head} ({reading})" if reading and reading != head else head)
        elif reading and reading != entry["word"]:
            lines.append("Reading: " + reading)
        for section, rows in group.items():
            for source, source_rows in groupby(rows, key=lambda row: row.get("source")):
                if section == "examples":
                    content = _examples(source_rows, "ja", "zh")
                else:
                    content = [_with_images(row.get("text", ""), row) for row in source_rows]
                if any(content):
                    if source and source != dictionary.get("primary_source"):
                        lines.append(source)
                    lines.extend(line for line in content if line)
        if lines:
            yield "\n".join(lines)
    yield from _specialist(dictionary.get("specialist") or [])


def format_card(entry):
    """Return the heading and plain text for a card from the lookup response."""
    is_japanese = (entry.get("lang") or entry.get("language")) == "ja" or "japanese" in entry
    source = (entry.get("japanese") or {}).get("primary_source") if is_japanese else entry.get("source")
    metadata = [entry.get("date"), source]
    count = entry.get("lookup_count")
    if type(count) is int and count >= 0:
        lower_bound = "≥" if entry.get("lookup_count_legacy") else ""
        metadata.append(f"Lookups: {lower_bound}{count}")

    sections = list(_japanese(entry) if is_japanese else _english(entry))
    sections.extend(dict.fromkeys(entry.get("warnings") or []))
    if not sections:
        sections.append("The dictionary provided no displayable definition.")
    if entry.get("notes"):
        sections.append("My notes\n" + entry["notes"])
    sections.insert(0, " · ".join(filter(None, metadata)))
    return {"title": entry["word"], "body": "\n\n".join(filter(None, sections))}
