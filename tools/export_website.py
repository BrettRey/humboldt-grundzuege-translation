#!/usr/bin/env python3
"""Export the developing edition to a static website; never rewrite its sources.

Uses the existing Pandoc executable at export time. Hosting needs no runtime
dependencies. Add future authorized divisions to tools/website/sections.json.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from functools import lru_cache
import hashlib
from html import escape
from html.parser import HTMLParser
import difflib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
ASSETS = Path(__file__).parent / 'website'
sys.path.insert(0, str(ROOT / 'src'))
BASE = 'https://brettreynolds.ca/humboldt/'
REPO = 'https://github.com/BrettRey/humboldt-grundzuege-translation'


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def number(sid):
    match = re.match(r'^p(\d+[a-z]?):', sid)
    return match[1] if match else None


def check_anchor(note, version, unit):
    if note['target_version'] != version['id'] or unit['version_id'] != version['id'] or note['target_body_sha256'] != version['body_sha256']:
        raise ValueError('Note requires semantic reattachment: ' + note['id'])
    text = version['body'][unit['start']:unit['end']]
    offset = note['anchor']['offset_in_rendering']
    fragment = note['anchor']['after']
    if not 0 <= offset <= len(text):
        raise ValueError('Note offset outside rendering: ' + note['id'])
    if fragment not in {'complete source rendering block', 'complete rendering block'} and not text[:offset].endswith(fragment):
        raise ValueError('Note anchor differs: ' + note['id'])
    return unit['start'] + offset


@lru_cache(maxsize=None)
def markdown(text, flavor='markdown'):
    result = subprocess.run(['pandoc', '--from=' + flavor + '-smart', '--to=html5', '--wrap=none'], input=text,
                            text=True, capture_output=True, check=True).stdout.strip()
    # Repository-relative scholarly links resolve to the exact public source tree.
    def link(match):
        href = match[1]
        if href.startswith('#') or urlsplit(href).scheme:
            return match[0]
        # Notes were authored from translations/<section>/; ../../ targets root.
        if href.startswith('../../'):
            href = href[6:]
        return 'href="' + escape(REPO + '/blob/' + SOURCE_COMMIT + '/' + href, quote=True) + '"'
    return re.sub(r'href="([^"]+)"', link, result)


def annotation_text(record, edits):
    """Apply context-checked editorial typography to the projected excerpt."""
    text = record['excerpt']
    for original, formatted in edits.get(record['id'], []):
        if text.count(original) != 1:
            raise ValueError('Review typography for changed annotation: ' + record['id'])
        text = text.replace(original, formatted, 1)
    return text


class SearchText(HTMLParser):
    """Read visible annotation prose for search snippets."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def search_text(text):
    parser = SearchText()
    parser.feed(markdown(text))
    parser.close()
    return ' '.join(''.join(parser.parts).split())


def note_ref(note):
    nid = escape(note['id'], quote=True)
    return (f'<sup><a class="note-ref" id="ref-{nid}" href="#note-{nid}" '
            f'aria-label="Note {note["display_number"]}, {escape(note["attribution"])}">'
            f'{note["display_number"]}</a></sup>')


def corrected_from(versions, old_id, de):
    # True when de is a recorded transcription correction of old_id: a body revision
    # whose accepted proposal says so and which changes only a few characters.
    # Records pinned to old_id (notes, sentence boundaries) may then be carried over.
    old = versions.get(old_id)
    if old is None or de['id'] == old_id or (de.get('locator') or '') != 'body revision of ' + old_id:
        return False
    # Only a revision whose accepted proposal is recorded as a transcription
    # correction qualifies; a change of reading must re-anchor its notes instead.
    try:
        proposal_id = json.loads(de.get('provenance') or '{}').get('proposal_id')
        proposal = read(ROOT / 'edition/proposals' / f'{proposal_id}.json') if proposal_id else {}
    except (ValueError, OSError):
        return False
    if not str(proposal.get('reason', '')).startswith('Transcription correction:'):
        return False
    # Transcription-level only: a handful of changed characters in the passage.
    ops = difflib.SequenceMatcher(None, old['body'], de['body'], autojunk=False).get_opcodes()
    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != 'equal') <= 12


def map_offset(old_body, new_body, pos):
    # Carry an offset in old_body through a small recorded correction.
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old_body, new_body, autojunk=False).get_opcodes():
        if i1 <= pos < i2 or (pos == i2 == len(old_body)):
            return j1 + (pos - i1) if tag == 'equal' else j1
    return len(new_body)


def page_locator(versions, version):
    # A body revision keeps the printed-page locator of the version it corrects.
    loc = version.get('locator') or ''
    while loc.startswith('body revision of ') and loc[len('body revision of '):] in versions:
        loc = versions[loc[len('body revision of '):]].get('locator') or ''
    return loc


def reading_key(note):
    # (passage, sentence) of a note's source anchor, for ordering added notes.
    m = re.search(r'p(\d+)[ab]?:s(\d+)', note.get('source_id', ''))
    return (int(m.group(1)), int(m.group(2))) if m else None


def passage_order(label):
    match = re.match(r'(\d+)(.*)', label)
    return (int(match[1]), match[2])


def passage_list(labels):
    """'passage 20', 'passages 20 and 22', 'passages 16–18, 20 and 22'."""
    runs = []
    for label in sorted(labels, key=passage_order):
        if runs and label.isdigit() and runs[-1][-1].isdigit() and int(label) == int(runs[-1][-1]) + 1:
            runs[-1].append(label)
        else:
            runs.append([label])
    # Only runs of three or more become ranges; a pair is listed as two passages.
    items = [x for r in runs for x in ([r[0] + '–' + r[-1]] if len(r) > 2 else r)]
    if len(items) == 1:
        return ('passages ' if '–' in items[0] else 'passage ') + items[0]
    return 'passages ' + ', '.join(items[:-1]) + ' and ' + items[-1]


def manuscript_notice_text(labels):
    # D055/D056: scoped to the passages that follow the last revision (all of 16–55 once done).
    # Every sentence must stay true: most revised sentences carry no note of their own.
    if not labels:
        return ''
    return ('In ' + passage_list(labels)
            + ' the English follows Humboldt’s manuscript as he last revised it, as Lindorfer and Trabant (2017) print it.'
            + ' The German beside it is the 1906 edition, edited by Albert Leitzmann, which in many places prints'
            + ' his earlier wording, so the two often differ.'
            + ' Many of the revised sentences recur in his later treatise'
            + ' Über die Verschiedenheiten des menschlichen Sprachbaues, and where a revised sentence cites that treatise'
            + ' by paragraph, the English gives the corresponding passage number here.'
            + ' Notes mark the sentences he struck and some other differences.')


def manuscript_notice(labels):
    text = manuscript_notice_text(labels)
    return '<aside class="source-notice"><p>' + escape(text) + '</p></aside>' if text else ''


def model():
    from humboldt.ingest import load
    tables, _ = load(ROOT)
    versions = {v['id']: v for v in tables['text_version']}
    units = {u['id']: u for u in tables['unit']}
    evidence = {e['id']: e for e in tables['evidence']}
    typography = read(ASSETS / 'note-typography.json')
    if missing := typography.keys() - evidence.keys():
        raise ValueError('Unknown annotations in typography file: ' + ', '.join(sorted(missing)))
    defaults = {d['section']: d for d in read(ROOT / 'edition/manifest.json')['reading_defaults']}


    sections = []
    for spec in read(ASSETS / 'sections.json'):
        folder = ROOT / 'translations' / spec['folder']
        final, source = read(folder / 'revised.json'), read(folder / 'source.json')
        annotation = read(ROOT / 'translations' / spec['annotations'] / 'notes.json')
        if spec.get('sample'):
            paragraphs = [dict(number=147, sentences=[dict(source_id='p147:' + s['id'], english=s['text']) for s in final['sentences']], typographic_groups=[list(range(1, len(final['sentences']) + 1))])]
        else:
            paragraphs = final['paragraphs']
        updates = spec.get('reading_update') or []
        manuscript = set()
        for path in [updates] if isinstance(updates, str) else updates:
            # Later updates layer over earlier ones; an update may also add new notes.
            update = read(ROOT / path).get(spec['folder']) or read(ROOT / path).get(spec['annotations']) or {}
            if update.get('basis') == 'last manuscript revision':
                # D055/D056: these passages follow Humboldt's last revision, not the German shown.
                manuscript.update(update.get('paragraphs', {}))
                # A completed section declares every passage it covers, revised or not.
                manuscript.update(update.get('manuscript_passages', []))
            paragraphs = [update.get('paragraphs', {}).get(str(p['number']), p) for p in paragraphs]
            update_notes = dict(update.get('notes', {}))
            for folder_notes in (read(ROOT / path).get(spec['annotations'], {}).get('notes', {}),):
                update_notes.update(folder_notes)
            known = {n['id'] for n in annotation['notes']}
            annotation['notes'] = [update_notes.get(n['id'], n) for n in annotation['notes']]
            for nid, n in update_notes.items():
                if nid in known:
                    continue
                # Insert a new note at its reading position, before the first later note.
                key = reading_key(n)
                at = next((i for i, m in enumerate(annotation['notes']) if reading_key(m) and key and reading_key(m) > key), len(annotation['notes']))
                annotation['notes'].insert(at, n)
        wanted = {str(p['number']) for p in paragraphs}
        heading_ids = {h['id'] for h in source.get('headings', [])}
        selected = [n.copy() for n in annotation['notes']
                    if number(n['source_id']) in wanted or n['source_id'] in heading_ids]
        for n in selected:
            n['text'] = annotation_text(evidence[spec['prefix'] + 'note:' + n['id']], typography)
        # Keep printed reading order; numbering is local to this complete page.
        for i, n in enumerate(selected, 1):
            n['display_number'] = i
        guides = [g.copy() for g in annotation['term_guide'] if spec['annotations'] != 'annotated' or any(number(s) in wanted for s in g['source_ids'])]
        for g in guides:
            g['text'] = annotation_text(evidence[spec['prefix'] + 'guide:' + g['id']], typography)
        review = ROOT / 'translations' / spec['review'] / 'review.json'
        reviewed = review.exists() and read(review).get('completed', False)
        result = dict(spec, reviewed=reviewed, status='English-reading review completed' if reviewed else 'English-reading review pending', notes=selected, guides=guides, paragraphs=[], source=source, headings=[], manuscript_passages=sorted(manuscript, key=passage_order))
        for p in paragraphs:
            label = str(p['number'])
            default = dict(target_id=final['id'], source_id=source['id']) if spec.get('sample') else defaults[label]
            en, de = versions[default['target_id']], versions[default['source_id']]
            texts = [s['english'] for s in p['sentences']]
            if ' '.join(texts) != en['body']:
                raise ValueError('Reading differs from current recorded English: ' + label)
            groups = p['typographic_groups']
            if [i for group in groups for i in group] != list(range(1, len(texts) + 1)):
                raise ValueError('Incomplete printed paragraph groups: ' + label)
            offsets = {s['source_id']: sum(len(t) + 1 for t in texts[:i]) for i, s in enumerate(p['sentences'])}
            insertions = defaultdict(list)
            for n in selected:
                if number(n['source_id']) != label:
                    continue
                unit = units[n['source_unit']]
                corrected = corrected_from(versions, n['source_version'], de) and unit['version_id'] == n['source_version']
                if not corrected and (n['source_version'] != de['id'] or unit['version_id'] != de['id']):
                    raise ValueError('Note/source version differs: ' + n['id'])
                pinned = versions[n['source_version']]['body_sha256'] if corrected else de['body_sha256']
                if n.get('source_body_sha256', pinned) != pinned:
                    raise ValueError('Note/source body differs: ' + n['id'])
                position = check_anchor(n, en, units[n['target_unit']])
                n['_absolute_offset'] = position
                if n.get('display_at') == 'work_title':
                    continue
                expected = offsets[n['source_id']] + n['anchor']['offset_in_rendering']
                if position != expected:
                    raise ValueError('Note/source rendering mismatch: ' + n['id'])
                insertions[position].append(n)
            grouped = []
            for group in groups:
                start = sum(len(t) + 1 for t in texts[:group[0] - 1])
                text = ' '.join(texts[i - 1] for i in group)
                for position in sorted(insertions, reverse=True):
                    if start <= position <= start + len(text):
                        relative = position - start
                        text = text[:relative] + ''.join(note_ref(n) for n in insertions[position]) + text[relative:]
                grouped.append(markdown(text))
            source_p = source if spec.get('sample') else next(x for x in source['paragraphs'] if str(x['number']) == label)
            de_texts = [s['text'] for s in source_p['sentences']]
            declared = sorted((u for u in units.values() if u['version_id'] == de['id'] and u['kind'] == 'sentence'), key=lambda u: u['start'])
            if declared and len(declared) == len(de_texts):
                # A corrected German version with its own declared sentence layout.
                de_texts = [de['body'][u['start']:u['end']] for u in declared]
            if ' '.join(de_texts) != de['body']:
                # A recorded same-length transcription correction: re-slice the corrected
                # body at the source's sentence boundaries.
                checked = next((v for v in versions.values() if v['body'] == ' '.join(de_texts)), None)
                if checked is None or not corrected_from(versions, checked['id'], de):
                    raise ValueError('Checked German differs from source version: ' + label)
                sliced, pos = [], 0
                for t in de_texts:
                    start = map_offset(checked['body'], de['body'], pos)
                    end = map_offset(checked['body'], de['body'], pos + len(t))
                    sliced.append(de['body'][start:end])
                    pos += len(t) + 1
                if ' '.join(sliced) != de['body']:
                    raise ValueError('Checked German differs from source version: ' + label)
                de_texts = sliced
            de_groups = source_p.get('typographic_groups', [list(range(1, len(de_texts) + 1))])
            # German and English segmentation can differ; use the source's declared groups.
            if [i for g in de_groups for i in g] != list(range(1, len(de_texts) + 1)):
                raise ValueError('Incomplete German paragraph groups: ' + label)
            german = [' '.join(de_texts[i - 1] for i in g) for g in de_groups]
            result['paragraphs'].append(dict(number=label, english=en['body'], german=de['body'], html='\n'.join(grouped), english_groups=[' '.join(texts[i - 1] for i in g) for g in groups], german_groups=german, source_id=de['id'], target_id=en['id'], source_sha256=de['body_sha256'], target_sha256=en['body_sha256'], locator=page_locator(versions, de)))
        ancillary = {x['source_id']: x['english'] for x in final.get('ancillary', [])}
        for h in source.get('headings', []):
            heading = dict(before=str(h['before']), text=ancillary[h['id']], id=h['id'])
            notes = [n for n in selected if n['source_id'] == h['id']]
            if notes:
                # Printed title notes follow the whole heading.
                for n in notes:
                    de = versions[n['source_version']]
                    en = versions[n['target_version']]
                    if (units[n['source_unit']]['version_id'] != de['id']
                            or n['source_body_sha256'] != de['body_sha256']
                            or de['body'] != h['marker'] + ' ' + h['German']
                            or en['body'] != heading['text']
                            or check_anchor(n, en, units[n['target_unit']]) != len(heading['text'])):
                        raise ValueError('Note/heading version or anchor differs: ' + n['id'])
                heading['note_ids'] = [n['id'] for n in notes]
            result['headings'].append(heading)
        if final.get('heading_English'):
            result['headings'].append(dict(before=str(paragraphs[0]['number']), text=final['heading_English'], id='heading:part-i'))
        sections.append(result)
    return sections


def navigation(sections, current=None):
    links = []
    for s in sections:
        selected = 'aria-current="page"' if s['slug'] == current else ''
        links.append(f'<li><a {selected} href="/humboldt/{s["slug"]}/">{escape(s["title"])} <span class="meta">{escape(s["range"])}</span></a></li>')
    return ('<nav aria-label="Translation contents"><ol class="contents">' + ''.join(links)
            + '</ol><a href="/humboldt/indexes/">Name, language and subject indexes</a></nav>')


def search_form():
    return '''<form class="search" role="search"><label for="search-input">Search this developing edition</label>
<div class="search-row"><input id="search-input" name="q" type="search" placeholder="English, German, a term or passage number" autocomplete="off"><button type="submit">Search</button></div><noscript><p class="meta">Search needs JavaScript. All reading pages, German text and notes remain available; use your browser’s Find command within a page.</p></noscript>
<p id="search-status" class="meta" role="status"></p><ol id="search-results"></ol></form>'''


def shell(title, content, slug='', description='An English translation of Humboldt’s Grundzüge des allgemeinen Sprachtypus made by AI language models, in progress, with the German text and attributed notes.'):
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · Humboldt in AI translation · Brett Reynolds</title><meta name="description" content="{escape(description, quote=True)}">
<link rel="canonical" href="{BASE + slug}"><script src="/theme.js"></script><link rel="stylesheet" href="/style-v3.css">
<link rel="stylesheet" href="/humboldt/reader.css"><script type="module" src="/humboldt/reader.js"></script></head>
<body class="humboldt" data-section-slugs="{SECTION_SLUGS}"><a class="skip" href="#main">Skip to reading</a>
<header class="site-header"><a href="/">Brett Reynolds</a><span aria-hidden="true"> / </span><a href="/humboldt/">Humboldt</a></header>
{content}
<footer class="edition-footer"><p>Translated by AI language models, not by a human translator, and still in development. A human review of the English does not certify that it’s faithful to the German.</p>
<p>Translation and original commentary: <a href="/humboldt/content-license.txt">CC BY 4.0</a>. Reader software: <a href="/humboldt/code-license.txt">MIT</a>. Historical source and third-party material retain their own status; see the <a href="{REPO}/blob/{SOURCE_COMMIT}/NOTICE.md">attribution notice</a>.</p>
<p><a href="/humboldt/#about">About the edition</a> · <a href="{REPO}/tree/{SOURCE_COMMIT}">Source and editorial record</a> · <a href="/humboldt/snapshot.json">Edition snapshot</a></p></footer>
<dialog id="note-dialog" aria-labelledby="note-heading"><div class="dialog-head"><h2 id="note-heading">Note</h2><button type="button" id="close-note">Close</button></div><div id="note-body"></div><a id="note-original">Go to the endnote</a></dialog>
<p id="action-status" class="sr-only" role="status"></p></body></html>'''


def section_page(section, sections):
    slug = section['slug']
    title_notes = ''.join(note_ref(n) for n in section['notes'] if n.get('display_at') == 'work_title')
    status = escape(section['status'])
    intro = f'''<div class="reading-top"><p class="eyebrow">Wilhelm von Humboldt · AI translation in progress</p>
<p class="work-name"><cite>Outlines of the General Type of Language</cite>{title_notes}</p><h1>{escape(section['title'])}</h1>
<p class="meta">Passages {escape(section['range'])} · {status}</p><p>{escape(section['description'])}</p></div>
<details class="section-menu"><summary>Contents and search</summary>{navigation(sections, slug)}<nav class="passage-index" aria-label="Passages in this section"><span class="meta">Jump to passage</span><div>{' '.join('<a href="#p' + p['number'] + '">' + p['number'] + '</a>' for p in section['paragraphs'])}</div></nav>{search_form()}</details>
<div class="reader-controls"><button type="button" id="parallel-toggle" aria-pressed="false" hidden>Show parallel German</button><a href="#terminology">Terminology</a><a href="#notes">Notes</a><a href="reading.md" download>Markdown</a><button type="button" id="print-reading" hidden>Print</button></div>'''
    if slug == 'introduction':
        intro += '<aside class="source-notice"><p>Humboldt struck through the first seven passages in the manuscript (Lindorfer and Trabant 2017: 2, 98–99). After the deletion, the text begins with the general argument of passage 8. This reading keeps passages 1–7 as printed in the 1906 edition on which the translation is based. The deletion does not extend to later passages.</p></aside>'
    intro += manuscript_notice(section.get('manuscript_passages', []))
    intro += '<p class="reading-help meta">Open a note number to read it nearby. Each passage also has its German text, source-page link and permanent reference. Historical judgments about peoples and languages remain Humboldt’s.</p>'
    parts = ['<main id="main">', intro, '<div id="reading">']
    for p in section['paragraphs']:
        n = p['number']
        for h in section['headings']:
            if h['before'] == n:
                refs = ''.join(note_ref(note) for note in section['notes'] if note['id'] in h.get('note_ids', ()))
                parts.append(f'<h2 class="printed-heading" id="{escape(h["id"], quote=True)}">{escape(h["text"])}{refs}</h2>')
        citation = f'Wilhelm von Humboldt, Outlines of the General Type of Language, passage {n}. Developing English translation, edition {SOURCE_COMMIT[:7]}. {BASE}{slug}/#p{n}'
        # Scanleaf coordinates are retained separately in snapshot metadata.
        match = re.search(r'PDF\s*(\d+)', p['locator'], re.I)
        if section.get('sample'):
            match = re.search(r'PDF\s*(\d+)', p['locator'], re.I)
        pdf_page = int(match[1]) if match else None
        if pdf_page is None:
            coords = section['source'].get('coordinates', {})
            pdf_page = coords.get('pdf_page')
        if pdf_page is None:
            raise ValueError('Missing PDF locator: ' + n + ' ' + p['locator'])
        scan = 'https://archive.org/download/gesammelteschrif05humbuoft/gesammelteschrif05humbuoft.pdf#page=' + str(pdf_page)
        record = f'{REPO}/blob/{SOURCE_COMMIT}/translations/{section["folder"]}/source.json'
        feedback = REPO + '/issues/new?' + 'title=' + quote('Translation comment: passage ' + n) + '&body=' + quote(citation + '\n\nSuggested correction or question:\n')
        parts.append(f'''<article class="passage" id="p{n}" aria-labelledby="label-{n}">
<header class="passage-tools"><h3 id="label-{n}"><a href="#p{n}" aria-label="Permanent link to passage {n}">{n}</a></h3><div><button type="button" class="copy-citation" data-citation="{escape(citation, quote=True)}" hidden>Copy citation</button><a href="{record}">Record</a><a href="{escape(feedback, quote=True)}">Suggest a correction</a></div></header>
<div class="language-pair"><div class="english" lang="en">{p['html']}</div>
<details class="german" lang="de"><summary><span lang="en">German · {escape(p['locator'])}</span></summary>{''.join('<p>' + escape(t) + '</p>' for t in p['german_groups'])}<p class="source-links" lang="en"><a href="{scan}">Open scanned page</a> · <a href="{record}">Checked transcription</a></p></details></div></article>''')
    parts += ['</div>', '<section id="terminology"><h2>Terminology guide</h2><p class="meta">Local reading aids for this section. They do not impose fixed English equivalents across the whole work.</p>']
    for g in section['guides']:
        words = ', '.join(f'<em>{escape(word)}</em>' for word in g['German'])
        parts.append(f'<article class="term-entry" id="term-{escape(g["id"], quote=True)}"><h3>{escape(g["term"])}</h3><p class="german-terms" lang="de">{words}</p>{markdown(g["text"])}</article>')
    parts += ['</section>', '<section id="notes"><h2>Notes</h2><p class="meta">Humboldt: his own notes. 1906 Ed.: the print editor’s apparatus. Trans.: our explanations and qualifications. One Arabic sequence covers all three.</p><ol class="endnotes">']
    for n in section['notes']:
        parts.append(f'<li id="note-{escape(n["id"], quote=True)}" data-number="{n["display_number"]}" tabindex="-1"><div class="note-text">{markdown(n["text"] + " (" + n["attribution"] + ")")}</div><a class="note-back" href="#ref-{escape(n["id"], quote=True)}" aria-label="Return to note {n["display_number"]} in the reading">Return to text ↑</a></li>')
    parts += ['</ol></section>']
    current = next(i for i, s in enumerate(sections) if s['slug'] == slug)
    contiguous = [s for s in sections if not s.get('sample')]
    previous = sections[current - 1] if current and not section.get('sample') else None
    following = contiguous[current + 1] if current + 1 < len(contiguous) else None
    parts.append('<nav class="next-previous" aria-label="Reading sequence">')
    if previous:
        parts.append(f'<a rel="prev" href="../{previous["slug"]}/">← {escape(previous["title"])}</a>')
    if following:
        parts.append(f'<a rel="next" href="../{following["slug"]}/">{escape(following["title"])} →</a>')
    elif not section.get('sample'):
        parts.append('<span class="meta">End of the surviving text</span>')
    else:
        parts.append('<a href="../">← Back to contents</a>')
    parts.append('</nav></main>')
    return shell(section['title'], '\n'.join(parts), slug + '/')


def home_page(sections):
    rows = ''.join(f'<li><a href="{s["slug"]}/"><span class="contents-title">{escape(s["title"])}</span><span class="meta">{escape(s["range"])}</span></a><p>{escape(s["description"])}</p><p class="review-status">{escape(s["status"])}</p></li>' for s in sections if not s.get('sample'))
    sample = next(s for s in sections if s.get('sample'))
    text = f'''<main id="main"><div class="reading-top"><p class="eyebrow">Wilhelm von Humboldt</p><h1>Outlines of the General Type of Language</h1>
<p class="original-title" lang="de"><cite>Grundzüge des allgemeinen Sprachtypus</cite></p><p class="edition-deck">An English translation by AI language models, in progress</p>
<p>Read Humboldt’s account of language, with the German available alongside the English, explanatory notes and a record of consequential translation choices.</p>
<p class="meta">Complete surviving text: passages 1–149, including 62a and 62b.</p><a class="start-reading" href="introduction/">Begin with the Introduction →</a><a class="resume-reading" hidden>Resume reading →</a></div>
<section class="edition-contents"><h2>Read the translation</h2><ol>{rows}</ol><p class="sample-link">The <a href="{sample['slug']}/">earlier translation pilot for passage 147</a> has its own reading and notes.</p></section>
<section><h2>Find a passage or term</h2><p><a href="/humboldt/indexes/">Browse the name, language and subject indexes</a></p>{search_form()}</section>
<section id="about"><h2>About this developing edition</h2>
<p>The base text is Albert Leitzmann’s 1906 edition, <cite>Gesammelte Schriften</cite>, volume V, pages 364–473. This is a provisional research translation, not a critical edition. Collation against the 2017 critical edition by Bettina Lindorfer and Jürgen Trabant is under way; the manuscript itself has not been inspected.</p>
<p>The English was written by AI language models, not by a human translator. A language model is a computer program trained on large amounts of text to produce text of its own; it’s the kind of program behind ChatGPT and Claude. For each part of the text, several models drafted an English version separately. Others then compared the drafts with the German and combined them, and each starting afresh, checked the result against the German. The decisions that followed are recorded with their reasons.</p>
<p>I then read each section’s English for clarity and usefulness; each section shows whether this English-reading review is done. No one with expert knowledge of Humboldt’s German has yet checked the translation against the original.</p>
<p>Humboldt struck through the first seven passages in the manuscript; the Introduction explains how this reading treats them. Historical assertions and evaluations remain in the translation, with focused qualifications in the notes. Unresolved readings remain visible.</p>
<p>Note labels identify the author: <strong>(Humboldt)</strong>, <strong>(1906 Ed.)</strong> and <strong>(Trans.)</strong>. The German preserves historical spelling. The English follows Oxford spelling and uses local terminology guides to explain consequential distinctions.</p>
<p>This website is generated from the edition records. Permanent paragraph links and snapshot-specific citations make the current draft identifiable as it develops. Source versions, alternative translations, audit findings and correction history remain in the <a href="{REPO}">public repository</a>.</p>
<p>Your reading position and choice of English or parallel text are remembered on this device.</p>
<p>Suggestions are welcome through the correction link on each passage, or by <a href="mailto:brett.reynolds@humber.ca?subject=Humboldt%20translation">email</a>. Please include the passage number and, where relevant, the German wording.</p></section></main>'''
    return shell('Outlines of the General Type of Language', text)


def index_page():
    source = (ROOT / 'indexes' / 'README.md').read_text(encoding='utf-8')
    source = source.replace('](../', f']({REPO}/blob/{SOURCE_COMMIT}/')
    content = markdown(source, 'gfm').replace(f'href="{BASE}', 'href="/humboldt/')
    content = re.sub(r'<a name="(index-[^"]+)"></a>', r'<a id="\1"></a>', content)
    return shell('Indexes', f'<main id="main" class="reader-index">{content}</main>', 'indexes/',
                 'Name, language and subject indexes to the English translation of Humboldt’s Grundzüge.')


def download(section):
    lines = ['# ' + section['title'], '', 'Wilhelm von Humboldt · English translation by AI language models, in progress', '', section['status'] + '; German fidelity remains provisional.', '', 'Edition snapshot: ' + SOURCE_COMMIT, '', 'Source: GS V, Leitzmann 1906. ' + REPO, '']
    if notice := manuscript_notice_text(section.get('manuscript_passages', [])):
        lines += [notice, '']
    title_notes = [n for n in section['notes'] if n.get('display_at') == 'work_title']
    if title_notes:
        lines += ['Outlines of the General Type of Language' + ''.join('[^' + n['id'] + ']' for n in title_notes), '']
    # Build Markdown from exact bodies, inserting note markers at checked unit offsets.
    for p in section['paragraphs']:
        for h in section['headings']:
            if h['before'] == p['number']:
                refs = ''.join('[^' + nid + ']' for nid in h.get('note_ids', ()))
                lines += ['## ' + h['text'] + refs, '']
        positions = defaultdict(list)
        for n in section['notes']:
            if number(n['source_id']) == p['number'] and n.get('display_at') != 'work_title':
                positions[n['_absolute_offset']].append(n)
        start = 0
        for i, group in enumerate(p['english_groups']):
            text = group
            for at in sorted(positions, reverse=True):
                if start <= at <= start + len(group):
                    relative = at - start
                    text = text[:relative] + ''.join('[^' + n['id'] + ']' for n in positions[at]) + text[relative:]
            lines += [('**' + p['number'] + '** ' if i == 0 else '') + text, '']
            start += len(group) + 1
    lines += ['## Terminology guide', '']
    for g in section['guides']:
        words = ', '.join('*' + word + '*' for word in g['German'])
        lines += ['**' + g['term'] + '** (' + words + '). ' + g['text'], '']
    lines += ['## Notes', '']
    for n in section['notes']:
        lines += ['[^' + n['id'] + ']: ' + n['text'] + ' (' + n['attribution'] + ')', '']
    return '\n'.join(lines)


def export(output):
    global SOURCE_COMMIT, SECTION_SLUGS
    SOURCE_COMMIT = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if not shutil.which('pandoc'):
        raise ValueError('Export requires the existing Pandoc executable; hosting has no runtime dependencies.')
    sections = model()
    SECTION_SLUGS = ' '.join(s['slug'] for s in sections)
    output.mkdir(parents=True, exist_ok=True)
    search = []
    snapshot = dict(format='humboldt.website-snapshot', version=1, source_commit=SOURCE_COMMIT, source_repository=REPO, manifest_sha256=sha(ROOT / 'edition/manifest.json'), sections=[], files=[])
    for section in sections:
        folder = output / section['slug']; folder.mkdir(exist_ok=True)
        (folder / 'index.html').write_text(section_page(section, sections))
        (folder / 'reading.md').write_text(download(section))
        provenance = dict(slug=section['slug'], title=section['title'], range=section['range'], review_status=section['status'], headings=section['headings'], paragraphs=[{k:v for k,v in p.items() if k not in {'html'}} for p in section['paragraphs']], notes=[{k:v for k,v in n.items() if not k.startswith('_')} for n in section['notes']], terminology=section['guides'])
        (folder / 'records.json').write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + '\n')
        snapshot['sections'].append(dict(slug=section['slug'], title=section['title'], passages=[p['number'] for p in section['paragraphs']], review_status=section['status'], note_count=len(section['notes'])))
        for p in section['paragraphs']:
            search.append(dict(title=section['title'] + ' · ' + p['number'], href='/humboldt/' + section['slug'] + '/#p' + p['number'], kind='Passage', text='p' + p['number'] + ' ' + p['english'] + '\n' + p['german']))
        for n in section['notes']:
            search.append(dict(title=section['title'] + ' · note ' + str(n['display_number']), href='/humboldt/' + section['slug'] + '/#note-' + n['id'], kind=n['attribution'], text=search_text(n['text'])))
        for g in section['guides']:
            search.append(dict(title=g['term'] + ' · ' + section['title'], href='/humboldt/' + section['slug'] + '/#term-' + g['id'], kind='Terminology', text=', '.join(g['German']) + ' ' + search_text(g['text'])))
    (output / 'index.html').write_text(home_page(sections))
    index_dir = output / 'indexes'
    index_dir.mkdir(exist_ok=True)
    (index_dir / 'index.html').write_text(index_page(), encoding='utf-8')
    (output / 'search-index.json').write_text(json.dumps(search, ensure_ascii=False, separators=(',', ':')) + '\n')
    for asset in ['reader.css', 'reader.js']:
        shutil.copyfile(ASSETS / asset, output / asset)
    for source, target in [('LICENSE', 'code-license.txt'), ('LICENSE-CONTENT', 'content-license.txt')]:
        (output / target).write_text((ROOT / source).read_text().rstrip('\n') + '\n')
    for path in sorted(output.rglob('*')):
        if path.is_file() and path.name != 'snapshot.json':
            snapshot['files'].append(dict(path=path.relative_to(output).as_posix(), sha256=sha(path)))
    (output / 'snapshot.json').write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(dict(output=str(output), sections=len(sections), passages=sum(len(s['paragraphs']) for s in sections), notes=sum(len(s['notes']) for s in sections), files=len(snapshot['files']) + 1)))
    return snapshot


SOURCE_COMMIT = ''
SECTION_SLUGS = ''
if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='Dedicated humboldt/ directory in the website checkout or a temporary export')
    args = parser.parse_args()
    export(args.output.resolve())
