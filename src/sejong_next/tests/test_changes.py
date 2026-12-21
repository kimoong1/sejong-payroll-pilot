"""승인판과 정정 입력의 대조 결과를 두 역할의 서비스 응답에서 검증한다."""

import json
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest

from service import Problem

if __package__:
    from .test_excel import change
    from .test_ledger import body, correction, encoded
else:
    from test_excel import change
    from test_ledger import body, correction, encoded


OLD = "2026-12-07T18:30"
NEW = "2026-12-07T19:00"
TIME_CHANGE = ("근태", "E1207-05", "종료일시", OLD, NEW, "일시")


class TestChanges(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = temp.name
        self.app = PilotFixture(self.home)

    def first(self, contract="A01"):
        batch = self.app.change("editor", "sample", body(contract))
        self.app.change("approver", "approve", body(contract, id=batch))
        return batch

    def edit(self, contract="A01", base=1):
        return self.app.export("editor", "edit", body(contract, base))

    def history(self, batch):
        def entry(role):
            rows = self.app.status(role)["history"]
            return next(row for row in rows if row["id"] == batch)
        editor, approver = entry("editor"), entry("approver")
        self.assertEqual(editor["changes"], approver["changes"])
        for row in (editor, approver):
            self.assertFalse({"facts", "sources", "token", "token_hash", "seal"} & row.keys())
        return approver

    def compare(self, row, base, expected):
        diff = row["changes"]
        self.assertEqual(set(diff), {"base", "inputs", "effects"})
        self.assertEqual((row["base"], diff["base"]), (base, base))
        # 원본 전체나 서명·발행 토큰이 변경 내역에 포함되지 않아야 한다.
        payload = json.dumps(diff, ensure_ascii=False)
        self.assertNotRegex(payload, r"[a-fA-F0-9]{32}|승인참조|근무계획|실제기록|원지급ID|검증 서명|발행 번호")
        actual = []
        for line in diff["inputs"]:
            self.assertEqual(set(line), {"group", "key", "label", "field", "before", "after", "unit"})
            self.assertIsInstance(line["label"], str)
            self.assertTrue(line["label"].strip())
            actual.append(tuple(line[k] for k in ("group", "key", "field", "before", "after", "unit")))
        self.assertCountEqual(actual, expected)
        effects = {}
        for effect in diff["effects"]:
            self.assertEqual(set(effect), {"label", "before", "after", "delta", "unit"})
            self.assertNotIn(effect["label"], effects)
            self.assertIn(effect["unit"], ("원", "분"))
            for key in ("before", "after", "delta"):
                self.assertIs(type(effect[key]), int)
            self.assertEqual(effect["after"] - effect["before"], effect["delta"])
            effects[effect["label"]] = tuple(effect[k] for k in ("before", "after", "delta", "unit"))
        return effects

    def test_contract_specific_inputs_and_effects(self):
        # 두 계약 모두 승인판 번호가 같고 L06의 의미는 다르다.
        for job in ("A01", "C01"):
            original = self.first(job)
            self.assertIsNone(self.history(original)["changes"])
        cases = (
            ("A01", (("L05", 19957, 26609), ("L06", 9979, 13305)), (3274607, 3284585, 9978, "원")),
            ("C01", (("L06", 20315, 27087), ("L07", 10158, 13544)), (3329210, 3339368, 10158, "원")),
        )
        for job, lines, total in cases:
            with self.subTest(job=job):
                batch = self.app.change("editor", "correct", correction(job, self.edit(job)))
                row = self.history(batch)
                self.assertEqual(row["contract"], job)
                self.assertTrue(row["eligible"])
                expected = [TIME_CHANGE] + [("수당", key, "명세액", old, new, "원") for key, old, new in lines]
                effects = self.compare(row, 1, expected)
                self.assertEqual(effects["지급 항목 합계"], total)
                self.assertEqual(effects["실근로"], (10590, 10620, 30, "분"))
                self.assertEqual(effects["명세 합계"], total)
                self.assertNotIn("산출액과 명세 차이", effects)
                for label, (_, old, new) in zip(("평일 추가 기본분", "평일 연장 가산"), lines):
                    self.assertEqual(effects[label + " · 산출액"], (old, new, new-old, "원"))

    def test_time_only_hold_compares_to_approved_values(self):
        original = self.first()
        held = self.app.change("editor", "correct", correction("A01", self.edit(), balance=False))
        row = self.history(held)
        effects = self.compare(row, 1, [TIME_CHANGE])
        self.assertFalse(row["eligible"])
        self.assertEqual(row["result"]["diff"], 9978)
        self.assertEqual(effects["지급 항목 합계"], (3274607, 3284585, 9978, "원"))
        self.assertEqual(effects["산출액과 명세 차이"], (0, 9978, 9978, "원"))
        self.assertNotIn("명세 합계", effects)
        self.assertEqual(self.app.status("editor")["profiles"]["A01"]["batch"], original)
        self.assertIsNone(self.history(original)["changes"])

    def test_revision_history_keeps_original_baselines_after_restart(self):
        first = self.first()
        held = self.app.change("editor", "correct", correction("A01", self.edit(), balance=False))
        before = self.history(held)["changes"]
        final = self.app.change("editor", "correct", correction("A01", self.edit()))
        approved = self.history(final)
        self.compare(approved, 1, [TIME_CHANGE, ("수당", "L05", "명세액", 19957, 26609, "원"),
                                   ("수당", "L06", "명세액", 9979, 13305, "원")])
        self.app.change("approver", "approve", body(base=1, id=final))
        book = change(self.edit(base=2), {"E10": "2026-12-07 18:30"})
        revert = self.app.change("editor", "correct", body(base=2, workbook=encoded(book), reason="시간 정정"))
        self.app = PilotFixture(self.home)
        self.assertIsNone(self.history(first)["changes"])
        self.assertEqual(self.history(held)["changes"], before)
        self.assertEqual(self.history(final)["changes"], approved["changes"])
        effects = self.compare(self.history(revert), 2, [("근태", "E1207-05", "종료일시", NEW, OLD, "일시")])
        self.assertEqual(effects["실근로"], (10620, 10590, -30, "분"))
        self.assertEqual(effects["지급 항목 합계"], (3284585, 3274607, -9978, "원"))

    def test_offsetting_lines_are_visible_and_block_approval(self):
        self.first()
        # 같은 금액으로 재입력한 기본급은 빼고 서로 상계되는 두 명세액만 표시한다.
        book = change(self.edit(), {"E11": 2144500, "E15": 20057, "E16": 9879})
        held = self.app.change("editor", "correct", body(base=1, workbook=encoded(book), reason="명세 보완"))
        row = self.history(held)
        effects = self.compare(row, 1, [("수당", "L05", "명세액", 19957, 20057, "원"),
                                        ("수당", "L06", "명세액", 9979, 9879, "원")])
        self.assertEqual(effects["지급 항목 합계"], (3274607, 3274607, 0, "원"))
        self.assertEqual(effects["평일 추가 기본분 · 명세 차이"], (0, -100, -100, "원"))
        self.assertEqual(effects["평일 연장 가산 · 명세 차이"], (0, 100, 100, "원"))
        self.assertEqual(row["result"]["diff"], 0)
        self.assertEqual(len(row["result"]["issues"]), 2)
        self.assertFalse(row["eligible"])
        with self.assertRaises(Problem) as error:
            self.app.change("approver", "approve", body(base=1, id=held))
        self.assertEqual(error.exception.status, 422)


if __name__ == "__main__":
    unittest.main()
