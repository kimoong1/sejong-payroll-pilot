"""P32의 주별 시간, 월 귀속 및 시간수당을 별개의 기준으로 재확인한다."""
from copy import deepcopy
from datetime import date, timedelta
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import excelio
if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


class TestWeeklyExcel(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    rejected = ledger.TestLedger.rejected

    def sheets(self, raw):
        with ZipFile(BytesIO(raw)) as archive:
            self.assertIsNone(archive.testzip())
            sheets=ET.fromstring(archive.read("xl/workbook.xml")).findall(".//{*}sheet")
            self.assertEqual([s.get("name") for s in sheets], ["주간검산", "일별근거"])
            for name in archive.namelist():
                self.assertNotRegex(name, r"vbaProject|externalLinks|embeddings|connections|docProps")
                if name.endswith(".rels"):
                    for rel in ET.fromstring(archive.read(name)):
                        self.assertNotEqual(rel.get("TargetMode"), "External")
            output=[]
            for number in (1,2):
                xml=ET.fromstring(archive.read(f"xl/worksheets/sheet{number}.xml"))
                self.assertEqual(xml.find("{*}sheetProtection").get("sheet"), "1")
                self.assertEqual(xml.find("{*}pageSetup").get("fitToWidth"), "1")
                values, formulas = {}, {}
                for cell in xml.findall(".//{*}c"):
                    ref=cell.get("r")
                    self.assertNotIn(cell.get("s"), ("7", "8"))
                    value=cell.findtext("{*}v")
                    values[ref]=int(value) if value is not None else cell.findtext("{*}is/{*}t")
                    if cell.find("{*}f") is not None:
                        formulas[ref]=cell.findtext("{*}f")
                output.append((values, formulas))
            return output

    def check(self, q, sheets):
        (s, f), (d, formulas) = sheets
        self.assertFalse(formulas)
        revised=q["revision"]==2
        admin=q["contract"]=="A01"
        extra=(39914 if revised else 29936) if admin else (40631 if revised else 30473)
        holiday, premium = (226171,79825) if admin else (230237,81260)
        self.assertEqual(s["B3"],d["B3"])
        self.assertIn(f'승인 {q["revision"]}판',s["B3"])
        self.assertIn(f'검산 #{q["id"]}',s["B3"])
        for i in range(35):
            day=date(2026,11,30)+timedelta(days=i)
            self.assertEqual(d[f"B{i+6}"],day.isoformat())
            self.assertEqual(d[f"C{i+6}"],"귀속" if day.month==12 else "월외")
            if day.month!=12:
                self.assertEqual((d[f"K{i+6}"],d[f"L{i+6}"]),(0,0))
        self.assertEqual((d["E6"],d["E13"],d["K13"]), (450,570 if revised else 540,extra))
        self.assertEqual([d[c+"31"] for c in "EIJKL"],[600,600,120,holiday,premium])
        self.assertIn("야간",d["M31"])
        self.assertEqual([s[f"C{n}"] for n in range(6,11)], [2250,2370 if revised else 2340,2250,2400,1800])
        self.assertEqual(s["D6"],1800)
        self.assertEqual([s[f"K{n}"] for n in range(6,11)],["유급 가정"]*4+["확인 필요"])
        self.assertIn("확인 필요",s["B25"])
        self.assertEqual(f["C6"],"SUM('일별근거'!E6:E12)")
        self.assertEqual(f["D6"],'SUMIF(\'일별근거\'!$C6:$C12,"귀속",\'일별근거\'!E6:E12)')
        self.assertEqual(f["I9"],"MAX(0,C9-2400)")
        self.assertEqual(f["J9"],"MAX(0,I9-720)")
        self.assertEqual((s["J18"],s["K18"]),(extra+holiday,premium))
        amounts=[10620 if revised else 10590,660,90,600,120,extra+holiday,premium]
        for i,(col,value) in enumerate(zip("EFGIJKL",amounts,strict=True),13):
            self.assertEqual([s[f"{c}{i}"] for c in "CDE"],[value,value,0])
            self.assertEqual(f[f"D{i}"],f'SUMIF(\'일별근거\'!$C6:$C40,"귀속",\'일별근거\'!{col}6:{col}40)')
            self.assertEqual(f[f"E{i}"],f"D{i}-C{i}")
            self.assertEqual(sum(d[f"{col}{n}"] for n in range(7,38)),value)

    def test_both_jobs_original_pending_approved_and_closed(self):
        for job in ("A01","C01"):
            with self.subTest(job=job):
                first=dict(contract=job,id=self.first_revision(job),revision=1)
                saved=self.sheets(self.app.export("editor","weekly-export",first))
                self.check(first,saved)
                bid=self.app.change("editor","correct",ledger.correction(job,self.edit(job)))
                draft=dict(contract=job,id=bid,revision=0)
                pending=self.sheets(self.app.export("approver","weekly-export",draft))
                self.assertIn("미승인",pending[0][0]["B3"])
                self.assertEqual(pending[0][0]["C13"],10620)
                self.app.change("approver","approve",ledger.body(job,1,id=bid))
                self.app.change("approver","close",ledger.for_close(self.app, ledger.body(job,2,id=bid,cursor=bid)))
                with self.rejected(409):
                    self.app.export("editor","weekly-export",draft)
                latest=dict(draft,revision=2)
                self.check(latest,self.sheets(self.app.export("approver","weekly-export",latest)))
                self.assertEqual(saved,self.sheets(self.app.export("editor","weekly-export",first)))

    def analysis(self):
        return self.app.weekly("editor",dict(contract="A01",id=self.first_revision(),revision=1))

    def test_boundary_work_increases_weekly_excess_but_not_month_minutes(self):
        a=self.analysis()
        week=a["weeks"][0]
        week["days"][0].update(minutes=700,extra=250,unpaidBreak=30)
        week.update(minutes=2500,excess=100,unpaidBreak=30)
        (s,_),(d,_)=self.sheets(excelio.weekly_report(a))
        self.assertEqual([s[k] for k in ("C6","D6","I6","J6","D13","D15","D18")],
                         [2500,1800,100,0,10590,90,256107])
        self.assertEqual(d["C6"],"월외")

    def test_invalid_dates_duplicates_wrong_weekday_or_monthly_pay_rejected(self):
        a=self.analysis()
        for values in (dict(inMonth=True),dict(kind="공휴일"),dict(date="2026-12-01"),
                       dict(additional=1),dict(flags=["=1+2"]),dict(minutes=True)):
            bad=deepcopy(a)
            bad["weeks"][0]["days"][0].update(values)
            with self.assertRaises(ValueError):
                excelio.weekly_report(bad)
        bad=deepcopy(a)
        bad["weeks"][4]["days"][4].update(additional=1,holidayPremium=1)
        bad["weeks"][4].update(additional=1,holidayPremium=1)
        with self.assertRaises(ValueError):
            excelio.weekly_report(bad)

    def test_reject_inconsistent_context_and_totals(self):
        a=self.analysis()
        for values in (dict(readOnly=False),dict(month="2027-01"),dict(limit=700),dict(threshold=2399),
                       dict(minutes=11040),dict(holidayPremium=0),dict(weeks=a["weeks"][:-1]),dict(notes=["@x"])):
            with self.assertRaises(ValueError):
                excelio.weekly_report(dict(a,**values))
        for values in (dict(monthMinutes=2250),dict(excess=1),dict(limitOver=1),
                       dict(attended=4),dict(paidBreak=0),dict(restReason=("1+1",2))):
            bad=deepcopy(a)
            bad["weeks"][0].update(values)
            with self.assertRaises(ValueError):
                excelio.weekly_report(bad)

    def test_weekly_output_cannot_be_returned_as_correction_or_input(self):
        q=dict(contract="C01",id=self.first_revision("C01"),revision=1)
        before=self.app.status("approver")["history"]
        raw=self.app.export("approver","weekly-export",q)
        with self.assertRaises(ValueError):
            excelio.read_pair(raw,raw)
        with self.assertRaises(ValueError):
            excelio.read_edit(raw,self.app.editkey)
        self.assertEqual(self.app.status("approver")["history"],before)
