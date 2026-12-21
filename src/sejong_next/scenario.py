"""Read-only S01 monthly scenarios. No database, approval or file-writing API."""
from copy import deepcopy
from decimal import localcontext
from hashlib import sha256
import json
from typing import NamedTuple

import payroll


class Option(NamedTuple):
    id: str
    label: str
    code: str
    field: str
    original: int
    proposed: int


OPTIONS = (
    Option("SIM-MEAL-01", "정액급식비 1만 원 인상", "MEAL", "meal", 160000, 170000),
    Option("SIM-STEP-01", "근속수당 급간당 1천 원 인상", "SERVICE", "service_step", 41000, 42000),
)
VARIABLE = {"EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT"}


def options():
    return [dict(id=o.id, label=o.label) for o in OPTIONS]


def _trial_identity(approved_hash, option, engine_hash):
    # Identify a *rule*, not an employee, batch or recomputation time.
    spec = dict(base=approved_hash, option=option._asdict(), engine=engine_hash)
    return sha256(json.dumps(spec, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


def _require(ok):
    if not ok:
        raise ValueError("시험 기준과 승인판의 산정 내역을 확인하세요.")


def project(seed, approved, scenario_id, batch, revision, approved_hash, engine_hash):
    """Apply one fixed hypothetical rate to a validated, freshly recomputed approval.

    The regular payroll validator checks the unchanged source data in Service.
    Only its wage arithmetic is reused here. No simulated declaration, insurance
    notice or approval object is generated.
    """
    opt = next((x for x in OPTIONS if x.id == scenario_id), None)
    _require(opt is not None and not approved["issues"] and approved["diff"] == 0
             and not approved["real_payroll_enabled"] and not seed["wage"]["production_enabled"])
    target = deepcopy(seed)
    w = target["wage"]
    _require(w[opt.field] == opt.original)
    units = 1 if opt.code == "MEAL" else min(w["approved_steps"], w["step_cap"])
    adjustment = (opt.proposed-opt.original)*units
    w[opt.field] = opt.proposed
    if opt.code == "SERVICE":
        # The existing illustrative minimum-wage check uses basic + seniority.
        w["min_included_demo"] += adjustment
    days = [dict(d) for d in approved["days"] if d["in_month"]]
    issues = []
    with localcontext() as context:
        context.prec = 40
        charges, calculated = payroll._wages(days, w, target, issues)
    _require(not issues and calculated["monthly_regular"] == approved["monthly_regular"]+adjustment
             and calculated["annual_ordinary"] == approved["annual_ordinary"]+12*adjustment
             and calculated["annual_hours"] == approved["annual_hours"])
    # Integer counts in half-rate minutes for the read-only Excel projection.
    # Check both recomputations against payroll before publishing any formula inputs.
    weights = {
        "EXTRA": 2*sum(d["extra"] for d in days),
        "OT": sum(d["school_ot"] for d in days),
        "HOL_BASE": 2*sum(d["holiday"] for d in days),
        "HOL_ADD": sum(d["holiday"] + max(0,d["holiday"]-480) for d in days),
        "NIGHT": sum(d["night"] for d in days),
    }
    den = approved["annual_hours"]*120
    if opt.code == "MEAL":
        reason = "가상으로 월 정액급식비를 160,000원에서 170,000원으로 올렸습니다."
        direct = "월 정액급식비 10,000원 인상"
    else:
        reason = f"가상으로 근속수당 단가를 41,000원에서 42,000원으로 올려 {units}급간에 적용했습니다."
        direct = f"급간당 1,000원 인상 × {units}급간"
    lines = []
    for line in approved["items"]:
        code = line["code"]
        old = line["amount"]
        new = charges[code][0]
        _require(type(old) is int and type(new) is int)
        if code == opt.code:
            _require(old == opt.original*units and new == opt.proposed*units)
            why = direct
        elif code in VARIABLE:
            for amount, source in ((old, approved), (new, calculated)):
                _require(amount == (source["annual_ordinary"]*weights[code]+den-1)//den)
            why = "같은 근무시간에 변경된 통상시급 적용" if old != new else "통상시급 변경 후 금액 동일"
        else:
            _require(old == new)
            why = "기준 유지"
        lines.append(dict(code=code, label=line["label"], before=old, after=new,
                          delta=new-old, reason=why, premiumUnits=weights.get(code,0)))
    before = sum(x["before"] for x in lines)
    after = sum(x["after"] for x in lines)
    _require(before == approved["total"] and sum(x["code"] == opt.code for x in lines) == 1
             and len({x["code"] for x in lines}) == len(lines))
    return dict(contract=seed["contract_id"], job=seed["job"], month=seed["month"],
                id=batch, revision=revision, scenario=opt.id, label=opt.label, reason=reason,
                version=seed["versions"]["rules"], trialVersion=opt.id,
                approvedHash=approved_hash, trialHash=_trial_identity(approved_hash,opt,engine_hash),
                code=opt.code, beforeUnit=opt.original, afterUnit=opt.proposed, units=units,
                before=before, after=after, delta=after-before, items=lines,
                beforeMonthly=approved["monthly_regular"], afterMonthly=calculated["monthly_regular"],
                beforeAnnual=approved["annual_ordinary"], afterAnnual=calculated["annual_ordinary"],
                annualHours=approved["annual_hours"],
                beforeHourly=approved["hourly"], afterHourly=calculated["hourly"],
                employee=approved["employee"], employer=approved["employer"],
                assumptions=["가상 단가로 같은 근태를 다시 계산했습니다. 승인액과 원장에는 반영되지 않습니다.",
                             "보험별 결정 기준액과 요율은 그대로 두고, 통상시급은 중간 반올림 없이 계산합니다."],
                simulation=True)
