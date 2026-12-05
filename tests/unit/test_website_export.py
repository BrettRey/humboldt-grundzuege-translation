"""A stale note must never silently attach to a new website translation."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('website_export', ROOT / 'tools/export_website.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class WebsiteAttachment(unittest.TestCase):
    def setUp(self):
        self.version = dict(id='en-fake-v1', body='First. Second thought.', body_sha256='frozen')
        self.unit = dict(start=7, end=22, version_id='en-fake-v1')
        self.note = dict(id='fake-note', target_version='en-fake-v1', target_body_sha256='frozen', anchor=dict(offset_in_rendering=6, after='Second'))

    def test_rendering_offset_is_converted_to_body_offset(self):
        self.assertEqual(module.check_anchor(self.note, self.version, self.unit), 13)

    def test_changed_body_or_version_requires_reattachment(self):
        for field in ['id', 'body_sha256']:
            changed = dict(self.version, **{field:'changed'})
            with self.assertRaisesRegex(ValueError, 'semantic reattachment'):
                module.check_anchor(self.note, changed, self.unit)
        with self.assertRaisesRegex(ValueError, 'semantic reattachment'):
            module.check_anchor(self.note, self.version, dict(self.unit, version_id='wrong-version'))

    def test_same_offset_with_different_words_is_rejected(self):
        changed = dict(self.version, body='First. Altered thought.')
        with self.assertRaisesRegex(ValueError, 'anchor differs'):
            module.check_anchor(self.note, changed, self.unit)
        invalid = deepcopy(self.note)
        invalid['anchor']['offset_in_rendering'] = 99
        with self.assertRaisesRegex(ValueError, 'outside rendering'):
            module.check_anchor(invalid, self.version, self.unit)


class WebsiteTypography(unittest.TestCase):
    def test_an_edit_requires_one_match_in_the_projected_note(self):
        edits = {'E.note': [['“der”', '*der*']]}
        note = dict(id='E.note', excerpt='Deleted after “der”: “the phrase”.')
        self.assertEqual(module.annotation_text(note, edits), 'Deleted after *der*: “the phrase”.')
        self.assertEqual(note['excerpt'], 'Deleted after “der”: “the phrase”.')
        for changed in ['Deleted after “dem”.', '“der” follows “der”.']:
            with self.assertRaisesRegex(ValueError, 'Review typography for changed annotation'):
                module.annotation_text(dict(note, excerpt=changed), edits)


class ManuscriptNotice(unittest.TestCase):
    """The Nature-of-language notice names exactly the passages revised from the manuscript."""

    def test_passage_lists(self):
        cases = {('20',): 'passage 20', ('21', '20'): 'passages 20 and 21', ('20', '22'): 'passages 20 and 22',
                 ('16', '17', '18', '20', '22'): 'passages 16–18, 20 and 22', ('16', '17', '20'): 'passages 16, 17 and 20',
                 ('16', '20', '21'): 'passages 16, 20 and 21', ('20', '21', '23', '24'): 'passages 20, 21, 23 and 24',
                 ('16', '17', '18', '20', '21'): 'passages 16–18, 20 and 21',
                 tuple(str(n) for n in range(16, 56)): 'passages 16–55'}
        for labels, expected in cases.items():
            self.assertEqual(module.passage_list(labels), expected)

    def test_notice_only_when_passages_are_revised(self):
        self.assertEqual(module.manuscript_notice([]), '')
        notice = module.manuscript_notice(['20'])
        self.assertIn('In passage 20 the English follows Humboldt’s manuscript', notice)
        self.assertIn('Lindorfer and Trabant (2017)', notice)


if __name__ == '__main__':
    unittest.main()


class TranscriptionCorrections(unittest.TestCase):
    """Only a recorded transcription correction may carry notes and boundaries over."""

    def setUp(self):
        self.old = dict(id='g-v1', body='im strengsten Verstände, und Beschaffenheitsund Art.', locator='printed 392 / PDF 402')
        self.new = dict(id='g-v2', body='im strengsten Verstande, und Beschaffenheits- und Art.',
                        locator='body revision of g-v1', provenance='{"proposal_id": "p1"}')
        self.versions = {v['id']: v for v in (self.old, self.new)}

    def accepts(self, reason, new=None):
        with mock.patch.object(module, 'read', return_value={'reason': reason}):
            return module.corrected_from(self.versions, 'g-v1', new or self.new)

    def test_recorded_transcription_correction_is_accepted(self):
        self.assertTrue(self.accepts('Transcription correction: the 1906 print reads Verstande.'))

    def test_change_of_reading_is_not_accepted(self):
        self.assertFalse(self.accepts('Reading adopted from the 2017 edition.'))

    def test_large_change_is_not_accepted(self):
        rewritten = dict(self.new, body='Ein ganz anderer Satz, der nichts mehr mit dem alten gemein hat.')
        self.assertFalse(self.accepts('Transcription correction: rewritten.', rewritten))

    def test_unrelated_version_is_not_accepted(self):
        other = dict(self.new, locator='body revision of something-else')
        self.assertFalse(self.accepts('Transcription correction: x', other))

    def test_offsets_follow_an_inserted_hyphen(self):
        boundary = self.old['body'].index(' Art.')
        mapped = module.map_offset(self.old['body'], self.new['body'], boundary)
        self.assertEqual(self.new['body'][mapped:], ' Art.')

    def test_locator_follows_the_revision_chain(self):
        self.assertEqual(module.page_locator(self.versions, self.new), 'printed 392 / PDF 402')
