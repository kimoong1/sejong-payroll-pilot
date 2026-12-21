"""Independent checks for the selected approved snapshot and the Excel formula inputs."""
from copy import deepcopy
from decimal import localcontext
from fractions import Fraction
from math import ceil
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import payroll
import scenario
import service

if __package__:
    from .test_ledger import body
else:
    from test_ledger import body


class TestTrialMath(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app=PilotFixture(tmp.name)

    def trial(self, job, source, opt, engine=service.SCENARIO_HASH):
        return scenario.project(self.app.seed[job],source,opt,1,1,self.app.policy[job],engine)

    def test_unit_weights_and_cached_amounts_are_exact_in_both_directions(self):
        hashes=set()
        for job in ("A01","C01"):
            seed=self.app.seed[job]
            original=payroll.calculate(self.app.fixtures[job],seed)
            snapshot=deepcopy((seed,original))
            # 90 min extra, 90 min school increment, 600 min holiday
            # (480 at half plus 120 at full), 120 min night.
            weights={"EXTRA":180,"OT":90,"HOL_BASE":1200,"HOL_ADD":720,"NIGHT":120}
            for option in ("SIM-MEAL-01","SIM-STEP-01"):
                with localcontext() as context:
                    context.prec=7
                    result=self.trial(job,original,option)
                yearly_base=original["monthly_regular"]*12+1000000+2144500
                increase=(10000 if option=="SIM-MEAL-01" else 4000)*12
                self.assertEqual((result["beforeAnnual"],result["afterAnnual"],result["annualHours"]),
                                 (yearly_base,yearly_base+increase,209*12))
                for line in result["items"]:
                    weight=weights.get(line["code"],0)
                    self.assertEqual(line["premiumUnits"],weight)
                    if weight:
                        for column,annual in (("before",yearly_base),("after",yearly_base+increase)):
                            self.assertEqual(line[column],ceil(Fraction(annual*weight,209*12*120)))
                self.assertEqual(result,self.trial(job,original,option))
                self.assertNotEqual(result["trialHash"],self.trial(job,original,option,"0"*64)["trialHash"])
                hashes.add(result["trialHash"])
                self.assertEqual(snapshot,(seed,original))
        self.assertEqual(len(hashes),4)

    def test_projection_refuses_snapshot_and_time_disagreement(self):
        original=payroll.calculate(self.app.fixtures["C01"],self.app.seed["C01"])
        for part in ("issues","hours","amount","total","job"):
            copy=deepcopy(original)
            if part=="issues":copy["issues"].append("검토 보류")
            if part=="hours":copy["annual_hours"]+=1
            if part=="amount":
                copy["items"][5]["amount"]+=1
                copy["total"]+=1
            if part=="total":copy["total"]+=1
            if part=="job":copy["items"].append(copy["items"][0])
            with self.subTest(part=part),self.assertRaises(ValueError):
                self.trial("C01",copy,"SIM-MEAL-01")
        with self.assertRaises(ValueError):
            self.trial("C01",original,"manual")

    def test_read_only_connection_and_clean_rollback_if_export_fails(self):
        app=self.app
        bid=app.change("editor","sample",body())
        app.change("approver","approve",body(id=bid))
        query=dict(contract="A01",id=bid,revision=1,scenario="SIM-STEP-01")
        original=app._comparison
        def checked(db,fields):
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0],1)
            return original(db,fields)
        before=app.status("editor")
        with patch.object(app,"_comparison",side_effect=checked):
            self.assertEqual(app.compare("editor",query)["delta"],4366)
        with patch("service.excelio.scenario_report",side_effect=ValueError("시험용 중단")):
            with self.assertRaises(ValueError):
                app.export("approver","compare-export",query)
        self.assertEqual(app.status("editor"),before)

    def test_approved_amount_drift_in_shared_calculator_is_blocked(self):
        app=self.app
        bid=app.change("editor","sample",body())
        app.change("approver","approve",body(id=bid))
        query=dict(contract="A01",id=bid,revision=1,scenario="SIM-MEAL-01")
        before=app.status("editor")
        original=payroll._wages
        def changed(days,wage,seed,issues):
            charges,review=original(days,wage,seed,issues)
            if wage["meal"]==170000:
                x,reason,formula=charges["NIGHT"]
                charges["NIGHT"]=(x+1,reason,formula)
            return charges,review
        with patch("payroll._wages",side_effect=changed):
            with self.assertRaises(service.Problem) as caught:
                app.compare("editor",query)
            self.assertEqual(caught.exception.status,412)
        self.assertEqual(app.status("editor"),before)
