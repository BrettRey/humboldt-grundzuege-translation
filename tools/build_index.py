#!/usr/bin/env python3
"""Generate the reader indexes and a map of LangSci marks from curated entries."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from itertools import groupby
import re
import unicodedata

from export_website import BASE, ROOT, model, number

INDEXES = {"name": "Name", "language": "Language", "subject": "Subject"}
COMMANDS = {"name": "ia", "language": "il", "subject": "is"}
INDEX_DIR = ROOT / "indexes"
COLUMNS = ["index", "heading", "subentry", "locators", "see", "see_also"]


@dataclass(frozen=True)
class Location:
    slug: str
    label: str
    anchor: str
    text: str

    def link(self):
        return f"[{self.label}]({BASE}{self.slug}/#{self.anchor})"


def reading_locations(sections):
    locations = {}
    passages = []
    for section in sections:
        if section.get("sample"):
            continue
        slug = section["slug"]
        notes_by_passage = defaultdict(list)
        for note in section["notes"]:
            notes_by_passage[number(note["source_id"])].append(note)
        for p in section["paragraphs"]:
            label = str(p["number"])
            passages.append(label)
            locations[label] = Location(slug, label, "p" + label, p["english"] + "\n" + p["german"])
            for note in notes_by_passage[label]:
                add_note(locations, slug, label, note)
        for note in notes_by_passage[None]:
            add_note(locations, slug, "", note)
    return locations, passages


def add_note(locations, slug, passage, note):
    key = "#" + note["id"]
    if key in locations:
        raise ValueError(f"Ambiguous note locator {key}")
    label = f"{passage} n. {note['display_number']}" if passage else f"{slug} n. {note['display_number']}"
    locations[key] = Location(slug, label, "note-" + note["id"], note["text"])


def sort_key(text):
    text = unicodedata.normalize("NFKD", text.casefold().replace("ł", "l"))
    return "".join(c for c in text if c.isalnum() or c.isspace())


def load_entries(locations, passages):
    with (INDEX_DIR / "entries.tsv").open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source, delimiter="\t")
        if reader.fieldnames != COLUMNS:
            raise ValueError("Unexpected index columns")
        entries = list(reader)
    seen = set()
    order = {key: i for i, key in enumerate(locations)}
    for row in entries:
        if None in row or any(value is None or value != value.strip() for value in row.values()):
            raise ValueError(f"Malformed row {row}")
        kind, head, sub, raw, see, related = (row[key] for key in COLUMNS)
        key = (kind, head.casefold(), sub.casefold())
        if kind not in INDEXES or not head or key in seen or (kind == "name" and sub):
            raise ValueError(f"Invalid or duplicate entry {key}")
        seen.add(key)
        row["related"] = related.split(";") if related else []
        row["references"] = []
        if see and (sub or raw or related):
            raise ValueError(f"Alias {head} must contain only a see reference")
        covered = set()
        for token in raw.split():
            start, separator, end = token.partition("–")
            if start not in locations or (separator and end not in locations):
                raise ValueError(f"{head}: unknown locator {token}")
            if separator:
                if start not in passages or end not in passages or order[start] >= order[end]:
                    raise ValueError(f"{head}: invalid passage range {token}")
                expanded = passages[passages.index(start):passages.index(end) + 1]
            else:
                expanded = [start]
            if covered.intersection(expanded):
                raise ValueError(f"{head}: overlapping locator {token}")
            covered.update(expanded)
            row["references"].append((start, end))
        row["references"].sort(key=lambda pair: order[pair[0]])
        if sub.startswith("*"):
            form = sub.removeprefix("*").removesuffix("*")
            if not sub.endswith("*") or not form or not covered:
                raise ValueError(f"Invalid form subentry {sub}")
            for locator in covered:
                source = unicodedata.normalize("NFC", locations[locator].text)
                literal = unicodedata.normalize("NFC", form)
                if not re.search(r"(?<!\w)" + re.escape(literal) + r"(?!\w)", source):
                    raise ValueError(f"{head}: {sub} does not occur at {locator}")
    grouped = defaultdict(list)
    for row in entries:
        grouped[(row["index"], row["heading"])].append(row)
    for row in entries:
        kind, head, sub = (row[key] for key in COLUMNS[:3])
        for target in [row["see"], *row["related"]]:
            if target and (target == head or not any(
                r["references"] for r in grouped[(kind, target)]
            )):
                raise ValueError(f"{head}: unresolved cross-reference to {target}")
        if not (row["references"] or row["see"] or (not sub and len(grouped[(kind, head)]) > 1)):
            raise ValueError(f"{head}: missing references")
    return sorted(entries, key=lambda r: (list(INDEXES).index(r["index"]),
                                          sort_key(r["heading"]), sort_key(r["subentry"])))


def render_reader(entries, locations):
    anchors = {}
    for kind, head in dict.fromkeys((row["index"], row["heading"]) for row in entries):
        slug = "-".join(sort_key(head).split())
        anchors[(kind, head)] = f"index-{kind}-{slug}"
    if len(set(anchors.values())) != len(anchors):
        raise ValueError("Index headings generate duplicate reader anchors")

    lines = [
        "# Humboldt’s *Grundzüge* indexes", "",
        "Name, language and subject indexes to the English reading and its notes "
        "in the [1 December 2026 edition](../docs/edition-2026-12-01.md). "
        "Numbers link to passages in the bilingual reader. A locator such as "
        "“129 n. 2” links to a note. In a range, each end links to its passage. "
        "*See* and *See also* link to the named entries.", "",
        "[Name index](#name-index) · [Language index](#language-index) · [Subject index](#subject-index)", "",
    ]
    for kind, title in INDEXES.items():
        lines.extend([f"## {title} index", ""])
        selected = [row for row in entries if row["index"] == kind]
        for head, rows in groupby(selected, key=lambda r: r["heading"]):
            group = list(rows)
            heading = f'<a name="{anchors[(kind, head)]}"></a>{head}'
            if group[0]["subentry"]:
                lines.append("- " + heading)
            for row in group:
                sub = row["subentry"]
                label = ("  - " + sub) if sub else ("- " + heading)
                locators = [
                    locations[start].link() + ("–" + locations[end].link() if end else "")
                    for start, end in row["references"]
                ]
                if locators:
                    label += ", " + ", ".join(locators)
                if row["see"]:
                    target = row["see"]
                    label += f". *See* [{target}](#{anchors[(kind, target)]})"
                if row["related"]:
                    label += ". *See also* " + ", ".join(
                        f"[{target}](#{anchors[(kind, target)]})" for target in row["related"]
                    )
                lines.append(label)
        lines.append("")
    return "\n".join(lines)


def makeindex_text(text):
    return re.sub(r'(["!@|])', r'"\1', text).replace("&", r"\&").replace("%", r"\%")


def render_marks(entries, locations):
    pending = defaultdict(list)
    crossrefs = [
        "% Generated by tools/build_index.py. Merge these lines into localseealso.tex.",
    ]
    for row in entries:
        kind, head, sub = (row[key] for key in COLUMNS[:3])
        cmd = COMMANDS[kind]
        term = makeindex_text(head)
        if "*" in sub:
            formatted = re.sub(r"\*([^*]+)\*", r"\\textit{\1}", makeindex_text(sub))
            term += "!" + makeindex_text(sort_key(sub)) + "@" + formatted
        elif sub:
            term += "!" + makeindex_text(sub)
        for start, end in row["references"]:
            if end:
                pending[start].append(f"\\{cmd}{{{term}|(}}")
                pending[end].append(f"\\{cmd}{{{term}|)}}")
            else:
                pending[start].append(f"\\{cmd}{{{term}}}")
        if row["see"]:
            crossrefs.append(f"\\{cmd}{{{term}| see {{{makeindex_text(row['see'])}}}}}")
        if row["related"]:
            related = makeindex_text(", ".join(row["related"]))
            crossrefs.append(f"\\{cmd}sa{{{term}}}{{{related}}}")
    marks = [
        "% Generated by tools/build_index.py. Placement map for a future manuscript.",
        "% Transfer marks to the relevant locations after punctuation. See INDEXING.md.",
        r"\endinput",
    ]
    for key, location in locations.items():
        if key in pending:
            marks.extend(["", f"% {location.slug}/#{location.anchor}", *pending[key]])
    return "\n".join(marks) + "\n", "\n".join(crossrefs) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the generated files match the entries")
    args = parser.parse_args()
    locations, passages = reading_locations(model())
    entries = load_entries(locations, passages)
    marks, crossrefs = render_marks(entries, locations)
    for name, content in [("README.md", render_reader(entries, locations)),
                          ("langsci-marks.tex", marks), ("localseealso.tex", crossrefs)]:
        path = INDEX_DIR / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                raise SystemExit(f"Stale output {path}. Run python3 tools/build_index.py.")
        else:
            path.write_text(content, encoding="utf-8")
    print(f"{len(entries)} index entries validated against {len(passages)} passages and "
          f"{len(locations) - len(passages)} notes")


if __name__ == "__main__":
    main()
