"""정수 산식과 날짜 경계의 독립 시험. 원장 금액을 고치지 않는다."""
from copy import deepcopy
from decimal import localcontext
from fractions import Fraction
from math import ceil
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import payroll
import rounding
import service
if __package__:
    from .test_ledger import body
else:
    from test_ledger import body


class TestRoundingMath(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app=PilotFixture(tmp.name)
        self.seed=self.app.seed["A01"]
        self.original=payroll.calculate(self.app.fixtures["A01"],self.seed)

    def test_exact_half_large_amount_and_adjacent_rationals(self):
        for whole in (0,1,10000,999999,10**17):
            for rest in (0,1,59,60,61,119):
                top=whole*120+rest
                self.assertEqual(rounding._amount(top,120),whole+(rest>=60))
                self.assertEqual(rounding._amount(top,120,ceiling=True),ceil(Fraction(top,120)))
        for terms in ((0,0),(-1,2),(0,-1),(True,2),(1,True),(1.5,2)):
            with self.assertRaises(ValueError):
                rounding._amount(*terms)

    def test_display_does_not_reduce_precision_or_change_inputs(self):
        baseline=deepcopy((self.original,self.seed))
        with localcontext() as ctx:
            ctx.prec=5
            data=rounding.analyze(self.seed,self.original,1,1,"TOTAL")
        self.assertEqual((data["annual"],data["hours"],data["hourly"]),(33366500,2508,"13304.027113"))
        self.assertEqual([r["delta"] for r in data["methods"]],[0,-5,-5,-4])
        self.assertTrue(all(r["delta"] is None and r["after"] is None for r in data["items"]))
        self.assertEqual(baseline,(self.original,self.seed))

    def test_each_holiday_has_its_own_eight_hour_threshold(self):
        for minutes,first,later in (((480,0),480,0),((481,0),480,1),((420,300),720,0),
                                    ((480,480),960,0),((600,510),960,150),((0,0),0,0)):
            result=deepcopy(self.original)
            days=[day for day in result["days"] if day["in_month"]]
            for day in result["days"]:
                for field in ("holiday","overtime","night","extra","school_ot"):
                    day[field]=0 if day["in_month"] else 777
            for day,value in zip(days,minutes):
                day["holiday"]=value
            issues=[]
            charges,checks=payroll._wages(days,self.seed["wage"],self.seed,issues)
            self.assertFalse(issues)
            result.update(checks)
            for item in result["items"]:
                item["amount"]=charges[item["code"]][0]
            result["total"]=sum(i["amount"] for i in result["items"])
            result["additional"]=charges["HOL_BASE"][0]+charges["HOL_ADD"][0]
            analysis=rounding.analyze(self.seed,result,1,1,"CEIL")
            self.assertEqual((analysis["holidayFirst"],analysis["holidayLater"]),(first,later))
            unit=Fraction(analysis["annual"],analysis["hours"]*120)
            self.assertEqual(analysis["overlapWon"],ceil(unit*later))
            self.assertEqual(analysis["additional"],ceil(unit*(first+later)*2)+ceil(unit*(first+2*later)))
            self.assertEqual(analysis["nightMinutes"],0)
            self.assertEqual(analysis["delta"],0)

    def test_mismatch_stops_analysis(self):
        for key in ("total","annual_ordinary","annual_hours","monthly_regular","statutory_ot_min",
                    "school_ot_won","local_increment","holiday_overlap_review_won","additional"):
            fake=deepcopy(self.original)
            fake[key]+=1
            with self.subTest(key=key), self.assertRaises(ValueError):
                rounding.analyze(self.seed,fake,1,1,"ITEM")
        with self.assertRaises(ValueError):
            rounding.analyze(self.seed,self.original,1,1,"override")

    def test_read_only_transaction_and_failed_excel_rollback(self):
        app=self.app
        bid=app.change("editor","sample",body())
        query=dict(contract="A01",id=bid,revision=0,method="HOUR")
        original=app._rounding
        def checked(db,fields):
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0],1)
            return original(db,fields)
        before=app.status("editor")
        with patch.object(app,"_rounding",side_effect=checked):
            self.assertEqual(app.rounding("editor",query)["alternative"],3274602)
        with patch("service.excelio.rounding_report",side_effect=ValueError("시험용 중단")):
            with self.assertRaises(ValueError):
                app.export("approver","rounding-export",query)
        self.assertEqual(app.status("editor"),before)
