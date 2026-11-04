"""Synthetic source-selection and note-guard regressions; no browser access."""
import unittest

import confluence as c


def agenda(vote, extra=""):
    return ('<ul><li><a href="https://jira.hl7.org/browse/FHIR-123">FHIR-123</a>'
            f'<ul><li>{vote}</li>{extra}</ul></li></ul>')


def snapshot(published, editor):
    raw = {
        "url": "https://confluence.hl7.org/pages/viewpage.action?pageId=123",
        "editor_html": editor,
        "responses": [
            {"requested_status": "current", "http_status": 200, "data": {
                "id": "123", "status": "current", "title": "Meeting 2030-01-15",
                "body": {"storage": {"value": published}}, "version": {"number": 1}}},
            {"requested_status": "draft", "http_status": 404},
        ],
    }
    return c.assemble_snapshot(raw, c.validate_config("fixture:0", "fixture", "123"))


class ConfluenceTests(unittest.TestCase):
    def test_completed_editor_supersedes_historical_incomplete_line(self):
        result = snapshot(agenda("Motion: Alex / Taylor"), agenda("Alex / Taylor : 7-0-1"))
        self.assertEqual(result["source"], "editor")
        self.assertEqual(result["votes"][0]["for"], 7)
        self.assertFalse(result["errors"])
        self.assertFalse(result["conflicts"])
        self.assertTrue(result["diagnostics"])

    def test_differing_complete_votes_remain_conflict(self):
        result = snapshot(agenda("Alex / Taylor : 6-1-1"), agenda("Alex / Taylor : 7-0-1"))
        self.assertTrue(result["conflicts"])

    def test_nested_historical_vote_is_excluded(self):
        nested = ('<li><a href="https://jira.hl7.org/browse/FHIR-999">FHIR-999</a>'
                  '<ul><li>Earlier Mover / Earlier Seconder : 9-0-1</li></ul></li>')
        parsed = c.parse_votes(agenda("Alex / Taylor : 7-0-1", nested))
        self.assertEqual(parsed["agenda_issues"], ["FHIR-123"])
        self.assertEqual(len(parsed["votes"]), 1)
        self.assertEqual(parsed["votes"][0]["for"], 7)

    def test_note_replacement_requires_prior_structure(self):
        action = {"issue": "FHIR-123", "label": "Discussion:", "assistant_owned": True,
                  "expected_text": "Discussion: Before", "html": "<strong>Discussion:</strong> After"}
        with self.assertRaises(c.GuardError):
            c.validate_note_action(action)
        action["expected_html"] = "<strong>Discussion:</strong> Before"
        c.validate_note_action(action)

    def test_link_target_is_part_of_saved_note_signature(self):
        before = '<strong>Discussion:</strong> <a href="https://example.test/a">Source</a>'
        after = before.replace("/a", "/b")
        self.assertNotEqual(c.note_signature(before), c.note_signature(after))


if __name__ == "__main__":
    unittest.main()
