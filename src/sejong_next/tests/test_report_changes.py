"""임시 원장에서 발행한 검산표의 승인판 기준과 항목별 증감을 검사한다."""

from datetime import datetime
from io import BytesIO
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile



if __package__:
    from . import test_ledger as ledger
    from .test_excel import change
else:
    import test_ledger as ledger
    from test_excel import change


EARLY, LATE = "2026-12-07 18:30", "2026-12-07 19:00"
JOBS = {
    "A01": (3274607, 3284585, (19957, 26609), (9979, 13305)),
    "C01": (3329210, 3339368, (20315, 27087), (10158, 13544)),
}


class TestReportChanges(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    rejected = ledger.TestLedger.rejected

    def report(self, batch, job="A01", role="editor"):
        data = self.app.export(role, "report", ledger.body(job, id=batch))
        with ZipFile(BytesIO(data)) as book:
            names = ET.fromstring(book.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")
            self.assertEqual([s.get("name") for s in names],
                             ["검산요약", "수당검산", "보험대조", "일별근거", "보류목록", "적용근거", "정정대조"])
            for part in book.namelist():
                self.assertNotRegex(part, r"externalLinks|vbaProject|embeddings|connections\.xml")
                if part.endswith(".rels"):
                    for link in ET.fromstring(book.read(part)):
                        self.assertNotEqual(link.get("TargetMode"), "External")
            sheet = ET.fromstring(book.read("xl/worksheets/sheet7.xml"))
            styles = ET.fromstring(book.read("xl/styles.xml"))
            formats = {f.get("numFmtId"): f.get("formatCode") for f in styles.findall("./{*}numFmts/{*}numFmt")}
            cell_formats = styles.findall("./{*}cellXfs/{*}xf")
        self.assertNotRegex(" ".join(sheet.itertext()),
                            r"[0-9a-fA-F]{32}|발행 번호|검증 서명|원지급ID|승인참조|token_hash")
        values, formulas = {}, {}
        for cell in sheet.findall(".//{*}c"):
            addr = cell.get("r")
            number = cell.findtext("{*}v")
            if number is not None:
                fmt = cell_formats[int(cell.get("s", 0))].get("numFmtId")
                if formats.get(fmt) == "yyyy-mm-dd hh:mm":
                    values[addr] = float(number)
                else:
                    values[addr] = int(number)
            else:
                values[addr] = cell.findtext("{*}is/{*}t")
            formula = cell.findtext("{*}f")
            if formula is not None:
                self.assertIsNotNone(number, addr)
                self.assertNotRegex(formula, r"\[|\]|https?:|\\|\||#REF!|#DIV/0!")
                formulas[addr] = formula
        return values, formulas

    def delta(self, report, row, before, after):
        values, formulas = report
        self.assertEqual([values[f"{col}{row}"] for col in "EFG"], [before, after, after - before])
        self.assertEqual(formulas[f"G{row}"], f"F{row}-E{row}")

    def time_delta(self, report, before, after):
        values, formulas = report
        self.assertEqual((values["B9"], values["D9"]), ("근태", "종료일시"))
        first, last = datetime.fromisoformat(before), datetime.fromisoformat(after)
        for key, instant in (("E9", first), ("F9", last)):
            self.assertIsInstance(values[key], float)
            serial = (instant - datetime(1899, 12, 30)).total_seconds() / 86400
            self.assertAlmostEqual(values[key], serial, places=8)
        self.assertEqual(formulas["G9"], "ROUND((F9-E9)*1440,0)")
        self.assertEqual(values["G9"], (last - first).total_seconds() / 60)

    def summary(self, report, base, status, old, new):
        values, formulas = report
        self.assertIn(f"승인 {base}판", values["B4"])
        self.assertIn(status, values["B4"])
        self.assertEqual(values["C6"], "지급 항목 합계")
        self.assertEqual(formulas["F6"], "'검산요약'!C8")
        self.delta(report, 6, old, new)

    def submit(self, cells, reason, job="A01", base=1):
        file = change(self.edit(job, base), cells)
        form = ledger.body(job, base, workbook=ledger.encoded(file), reason=reason)
        return self.app.change("editor", "correct", form)

    def test_initial_upload_and_first_approval_have_no_fictitious_baseline(self):
        batch = self.upload()
        for approved in (False, True):
            if approved:
                self.app.change("approver", "approve", ledger.body(id=batch))
            values, formulas = self.report(batch)
            self.assertIn("이전 승인판이 없습니다", values["B6"])
            self.assertIsNone(values.get("E6"))
            self.assertNotIn("G6", formulas)

    def test_both_jobs_use_their_own_approved_values_and_current_status(self):
        for job in JOBS:
            self.first_revision(job)
        for job, (old, new, extra, overtime) in JOBS.items():
            with self.subTest(job=job):
                draft = self.app.change("editor", "correct", ledger.correction(job, self.edit(job)))
                pending = self.report(draft, job, "approver")
                self.summary(pending, 1, "검토 대기", old, new)
                self.app.change("approver", "approve", ledger.body(job, 1, id=draft))
                report = self.report(draft, job)
                self.summary(report, 1, "승인 2판", old, new)
                values, formulas = report
                self.time_delta(report, EARLY, LATE)
                # 조리실무원의 평일 추가 기본분은 수당검산 시트에서 한 행 아래에 있다.
                pay_row = 10 if job == "A01" else 11
                for n, amounts in enumerate((extra, overtime)):
                    self.delta(report, 10 + n, *amounts)
                    self.assertEqual(formulas[f"F{10+n}"], f"'수당검산'!G{pay_row+n}")
                    self.delta(report, 17 + n, *amounts)
                    self.assertEqual(formulas[f"F{17+n}"], f"'수당검산'!E{pay_row+n}")
                self.assertEqual((values["C14"], values["D14"]), ("실근로", "분"))
                self.assertEqual(formulas["F14"], "'검산요약'!C7")
                self.delta(report, 14, 10590, 10620)
                self.assertEqual(report, self.report(draft, job, "approver"))
                with self.rejected(404):
                    self.report(draft, "C01" if job == "A01" else "A01")

    def test_offsetting_declarations_keep_opposite_signs_and_hold(self):
        for job, (total, _, _, _) in JOBS.items():
            with self.subTest(job=job):
                self.first_revision(job)
                draft = self.submit({"E11": 2145500, "E12": 163000}, "명세 보완", job)
                report = self.report(draft, job)
                self.summary(report, 1, "보류", total, total)
                self.delta(report, 9, 2144500, 2145500)
                self.delta(report, 10, 164000, 163000)
                self.assertIn("0원", report[0]["B11"])
                for row, label, amount in ((13, "기본급", -1000), (14, "근속수당", 1000)):
                    self.assertEqual(report[0][f"C{row}"], label + " · 명세 차이")
                    self.assertEqual(report[1][f"F{row}"], f"'수당검산'!H{row-7}")
                    self.delta(report, row, 0, amount)
                with self.rejected(422):
                    self.app.change("approver", "approve", ledger.body(job, 1, id=draft))

    def test_comparison_failure_blocks_incomplete_report_and_rolls_back_issuance(self):
        self.first_revision()
        draft = self.submit({"E10": LATE}, "시간 정정")
        snapshot = self.app.status("approver")
        with patch("service.revision.compare", side_effect=ValueError), self.rejected(503):
            self.app.export("editor", "report", ledger.body(id=draft))
        self.assertEqual(snapshot, self.app.status("approver"))

    def test_superseded_draft_keeps_original_values_without_pending_status(self):
        self.first_revision()
        draft = self.app.change("editor", "correct", ledger.correction("A01", self.edit()))
        held = self.submit({"E11": 2145500}, "명세 보완")
        report = self.report(draft)
        self.summary(report, 1, "미승인 이력", 3274607, 3284585)
        self.assertNotIn("검토 대기", report[0]["B4"])
        self.time_delta(report, EARLY, LATE)
        self.summary(self.report(held), 1, "보류", 3274607, 3274607)

    def test_reopened_closed_ledger_uses_original_base_for_each_historical_row(self):
        first = self.first_revision()
        held = self.submit({"E10": LATE}, "시간 정정")
        before = self.report(held)
        self.summary(before, 1, "보류", 3274607, 3284585)
        self.time_delta(before, EARLY, LATE)
        self.delta(before, 12, 10590, 10620)
        self.app.change("approver", "reject", ledger.body(base=1, id=held, reason="근태 재확인"))
        second = self.app.change("editor", "correct", ledger.correction("A01", self.edit()))
        self.app.change("approver", "approve", ledger.body(base=1, id=second))
        withdrawn = self.submit({"E10": EARLY}, "시간 정정", base=2)
        self.app.change("editor", "withdraw", ledger.body(base=2, id=withdrawn, reason="정정 취소"))
        third = self.submit({"E10": EARLY, "E15": 19957, "E16": 9979}, "시간과 명세 정정", base=2)
        self.app.change("approver", "approve", ledger.body(base=2, id=third))
        self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(base=3, id=third, cursor=third)))
        self.app = PilotFixture(self.home)
        self.assertIn("이전 승인판이 없습니다", self.report(first)[0]["B6"])
        rejected = self.report(held)
        self.summary(rejected, 1, "반려", 3274607, 3284585)
        self.assertIn("근태 재확인", rejected[0]["B4"])
        self.summary(self.report(second), 1, "승인 2판", 3274607, 3284585)
        cancelled = self.report(withdrawn)
        self.summary(cancelled, 2, "철회", 3284585, 3274607)
        self.assertIn("정정 취소", cancelled[0]["B4"])
        final = self.report(third)
        self.summary(final, 2, "승인 3판", 3284585, 3274607)
        self.time_delta(final, LATE, EARLY)
        self.delta(final, 14, 10620, 10590)


if __name__ == "__main__":
    unittest.main()
