"""가상 서식만으로 파일별 판독 및 계약별 짝짓기를 확인한다."""
import json
import unittest
from unittest.mock import patch

import excelio
import intake
if __package__:
    from .test_excel import SHEET, books, change, rewrite
    from .test_excel_edges import _with_shared_strings
else:
    from test_excel import SHEET, books, change, rewrite
    from test_excel_edges import _with_shared_strings


def change_both(raw, updates):
    return change(change(raw, updates), updates, "xl/worksheets/sheet2.xml")


class TestIntake(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.att, cls.pay = books()
        cls.catt, cls.cpay = books(True)

    def test_reverse_and_mixed_order_same_facts_as_single_path(self):
        files = [self.cpay, self.att, self.catt, self.pay]
        view, jobs = intake.inspect(files)
        self.assertTrue(view["ok"])
        self.assertEqual(view["errors"], [])
        self.assertEqual(list(jobs), ["A01", "C01"])
        self.assertEqual(view["pairs"], [
            {"contract": "A01", "attendance": 2, "allowance": 4},
            {"contract": "C01", "attendance": 3, "allowance": 1},
        ])
        self.assertEqual(view["files"][0], dict(index=1, contract="C01", kind="ALLOWANCE",
                                                month="2026-12", org="S01"))
        for code, att, pay in [("A01", self.att, self.pay), ("C01", self.catt, self.cpay)]:
            self.assertEqual(jobs[code], (att, pay, excelio.read_pair(att, pay)))
            self.assertEqual(intake.inspect([pay, att])[1][code], jobs[code])
        with self.assertRaises(ValueError):
            excelio.read_pair(self.pay, self.att)
        with self.assertRaises(ValueError):
            excelio.read_pair(self.att, self.cpay)

    def test_shared_string_and_edited_amount(self):
        edited = _with_shared_strings(change(self.pay, {"G10": 1250000}))
        view, jobs = intake.inspect([edited, self.att])
        self.assertTrue(view["ok"])
        self.assertEqual(jobs["A01"][2]["지급항목"][0]["명세액"], 1250000)
        self.assertNotIn("1250000", json.dumps(view))

    def test_mixed_contract_is_two_missing_counterparts(self):
        view, jobs = intake.inspect([self.att, self.cpay])
        self.assertFalse(view["ok"])
        self.assertFalse(jobs)
        self.assertEqual([e["contract"] for e in view["errors"]], ["A01", "C01"])
        self.assertIn("수당명세서", view["errors"][0]["message"])
        self.assertIn("근태표", view["errors"][1]["message"])

    def test_duplicate_bytes_and_different_saves_both_disqualify(self):
        for duplicate in (self.pay, change(self.pay, {"G10": 30})):
            with self.subTest(identical=self.pay == duplicate):
                view, jobs = intake.inspect([self.att, self.pay, self.catt, duplicate])
                self.assertFalse(view["ok"])
                self.assertFalse(jobs)
                self.assertFalse(view["pairs"])
                self.assertEqual(view["errors"][0]["index"], 4)
                self.assertIn("2번과 중복", view["errors"][0]["message"])
                self.assertEqual(view["errors"][1]["contract"], "C01")

    def test_count_size_and_malformed_values(self):
        with patch.object(excelio, "read_input", side_effect=AssertionError("조기 차단 실패")):
            for raw in [None, self.att, [], [self.att], [self.att] * 5,
                        [b"x" * (intake.FILE_LIMIT + 1), None], [b"", "bad"],
                        [b"x" * intake.FILE_LIMIT] * 2 + [self.att, self.pay]]:
                view, jobs = intake.inspect(raw)
                self.assertFalse(view["ok"])
                self.assertTrue(view["errors"])
                self.assertFalse(jobs)
        view, _ = intake.inspect([self.catt, self.att, self.cpay])
        self.assertFalse(view["ok"])
        self.assertEqual({e["contract"] for e in view["errors"]}, {"", "A01"})

    def test_unknown_metadata_is_never_echoed_even_when_both_files_agree(self):
        for updates in ({"B6": "OtherSchool"}, {"C6": "OtherCode"}, {"D6": "2026-11"},
                        {"E6": "OtherBundle"}, {"F6": "OtherVersion"}, {"G6": "OtherKind"}):
            with self.subTest(cell=next(iter(updates))):
                view, jobs = intake.inspect([change_both(raw, updates) for raw in (self.pay, self.att)])
                self.assertFalse(view["ok"])
                self.assertEqual([e["index"] for e in view["errors"]], [1, 2])
                self.assertFalse(jobs)
                self.assertNotIn(next(iter(updates.values())), json.dumps(view))

    def test_mismatched_sheet_and_mismatched_plan_link(self):
        wrong_sheet = change(self.att, {"C6": "C01"}, "xl/worksheets/sheet2.xml")
        wrong_kind = change_both(self.pay, {"G6": "ATTENDANCE"})
        view, jobs = intake.inspect([wrong_sheet, wrong_kind])
        self.assertFalse(view["ok"])
        self.assertFalse(jobs)
        self.assertEqual([e["index"] for e in view["errors"]], [1, 2])
        view, jobs = intake.inspect([self.att, change(self.pay, {"F14": "Unlinked"})])
        self.assertFalse(view["ok"])
        self.assertFalse(jobs)
        self.assertIn("계획 ID", view["errors"][0]["message"])

    def test_each_unsafe_input_reported_and_valid_pair_remains_a_preview_only(self):
        bad1 = rewrite(self.att, "_rels/.rels", lambda s: s.replace(b'Target=', b'TargetMode="External" Target='))
        bad2 = rewrite(self.pay, SHEET, lambda s: b'<!DOCTYPE root>' + s)
        bad3 = change(self.att, {"B10": "000000-0000000"})
        bad4 = change(self.pay, {"E10": "=1+1"})
        view, jobs = intake.inspect([bad1, bad2, bad3, bad4])
        self.assertFalse(view["ok"])
        self.assertFalse(jobs)
        self.assertEqual([e["index"] for e in view["errors"]], [1, 2, 3, 4])
        self.assertNotIn("000000-0000000", json.dumps(view))
        self.assertNotIn("=1+1", json.dumps(view))
        view, jobs = intake.inspect([b"PK\x03\x04", self.cpay, self.att, self.catt])
        self.assertFalse(view["ok"])
        self.assertEqual(list(jobs), ["C01"])
        self.assertEqual(view["errors"][0]["index"], 1)

    def test_library_error_text_is_private(self):
        with patch.object(excelio, "read_input", side_effect=ValueError("sensitive")):
            view, jobs = intake.inspect([self.att, self.pay])
        self.assertFalse(view["ok"])
        self.assertFalse(jobs)
        self.assertNotIn("sensitive", json.dumps(view))
