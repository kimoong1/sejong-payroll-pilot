"""Read-only explanation of the S01 time allowances.

All monetary operations use non-negative integer fractions. Six-digit strings
are presentation values and are never used as operands in a wage calculation.
"""
from decimal import Decimal, localcontext

VERSION = "S01-ROUND-01"
METHODS = (("CEIL", "항목별 올림"), ("ITEM", "항목별 반올림"),
           ("HOUR", "시급 먼저 반올림"), ("TOTAL", "합계만 반올림"))


def options():
    return [dict(id=code, label=label) for code, label in METHODS]


def _check(condition):
    if not condition:
        raise ValueError("저장된 근무시간·시급·수당의 연결을 확인하세요.")


def _amount(numerator, denominator, *, ceiling=False):
    _check(type(numerator) is int and numerator >= 0 and type(denominator) is int and denominator > 0)
    whole, remainder = divmod(numerator, denominator)
    return whole + int(remainder > 0 if ceiling else 2*remainder >= denominator)


def _display(numerator, denominator):
    with localcontext() as ctx:
        ctx.prec = 40
        return f"{Decimal(numerator)/denominator:.6f}"


def analyze(seed, result, batch, revision, method):
    """Validate a recomputed batch and return explanations, never a new result for approval."""
    labels = dict(METHODS)
    _check(method in labels and result["real_payroll_enabled"] is False)
    wage = seed["wage"]
    monthly = result["monthly_regular"]
    bonus, holiday = wage["annual_bonus"], wage["annual_holiday"]
    annual, hours = monthly*12+bonus+holiday, wage["hour_divisor"]*12
    _check(annual == result["annual_ordinary"] and hours == result["annual_hours"]
           and result["annual_holiday"] == holiday and hours == 12*209)
    hourly = _display(annual, hours)
    _check(hourly == result["hourly"])
    rounded = _amount(annual, hours)
    days = [day for day in result["days"] if day["in_month"]]
    _check(days and all(day["date"][:7] == seed["month"] for day in days))
    # Split each holiday separately. Only the combined holiday premium is rounded.
    first = sum(min(480,d["holiday"]) for d in days)
    later = sum(max(0,d["holiday"]-480) for d in days)
    extra = sum(d["extra"] for d in days)
    night = sum(d["night"] for d in days)
    statutory = sum(d["overtime"] for d in days)
    school = sum(d["school_ot"] for d in days)
    _check(statutory == result["statutory_ot_min"] and school == result["school_ot_min"]
           and all(d["school_ot"] == (0 if d["holiday"] else max(d["extra"],d["overtime"])) for d in days))
    # One unit is a minute at half the hourly rate.
    den = hours*120
    def current(units):
        return _amount(annual*units, den, ceiling=True)
    statutory_won, school_won, overlap = current(statutory), current(school), current(later)
    _check(statutory_won == result["statutory_ot_won"] and school_won == result["school_ot_won"]
           and school_won-statutory_won == result["local_increment"]
           and overlap == result["holiday_overlap_review_won"])
    factors = (
        ("EXTRA", 2*extra, f"{extra}분 × 100%"),
        ("OT", school, f"학교 가정 {school}분 × 50%"),
        ("HOL_BASE", 2*(first+later), f"{first+later}분 × 100%"),
        ("HOL_ADD", first+2*later, f"{first}분 × 50% + {later}분 × 100%"),
        ("NIGHT", night, f"{night}분 × 50%"),
    )
    source = {r["code"]:r for r in result["items"]}
    total = sum(line["amount"] for line in source.values())
    _check(len(source) == len(result["items"]) and total == result["total"])
    rows, subtotals = [], dict.fromkeys(labels,0)
    for code,units,rule in factors:
        old = current(units)
        _check(source[code]["amount"] == old)
        # TOTAL has no individual rounded amount and never assigns a residual.
        values = dict(CEIL=old, ITEM=_amount(annual*units,den),
                      HOUR=_amount(rounded*units,120))
        for key,value in values.items():
            subtotals[key] += value
        after = values.get(method)
        rows.append(dict(code=code,label=source[code]["label"],basis=rule,units=units,
                         raw=_display(annual*units,den),before=old,after=after,
                         delta=None if after is None else after-old))
    subtotals["TOTAL"] = _amount(annual*sum(units for _,units,_ in factors),den)
    base = subtotals["CEIL"]
    _check(base == result["additional"] and total-base == monthly+source["BONUS"]["amount"])
    methods = [dict(id=k,label=v,additional=subtotals[k],total=total-base+subtotals[k],
                    delta=subtotals[k]-base) for k,v in METHODS]
    delta = subtotals[method]-base
    return dict(contract=seed["contract_id"],job=seed["job"],month=seed["month"],
                id=batch,revision=revision,method=method,label=labels[method],version=VERSION,readOnly=True,
                monthly=monthly,annualBonus=bonus,annualHoliday=holiday,annual=annual,hours=hours,
                hourly=hourly,roundedHourly=rounded,statutoryMinutes=statutory,schoolMinutes=school,
                statutoryWon=statutory_won,schoolWon=school_won,schoolDelta=school_won-statutory_won,
                holidayFirst=first,holidayLater=later,nightMinutes=night,overlapWon=overlap,
                total=total,alternative=total+delta,delta=delta,
                additional=base,alternativeAdditional=subtotals[method],items=rows,methods=methods,
                notes=["원장에는 학교 가정과 항목별 올림을 적용했습니다. 끝수 처리 단계는 비교용 가정입니다.",
                       "시급 먼저 반올림은 시급과 각 항목을 원 단위로 반올림합니다. 합계만 반올림은 시간수당 5개를 합친 뒤 한 번만 반올림합니다.",
                       "휴일 중복 가산은 해석을 확인할 검토액입니다. 모든 합계에서 제외했습니다."])
