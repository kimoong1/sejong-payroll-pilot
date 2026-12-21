"""2026년 12월 S01 모의 급여 대조. 외부 입출력, 실제 신고와 지급 기능이 없다.

형식 오류나 계산할 수 없는 근거는 ValueError로 거절한다. 계산할 수 있지만
명세·고지·승인 근거가 어긋나면 결과에 issues를 남긴다. 금액은 원, 시간은 분이다.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re


_JOBS = {"A01": "사무행정실무원(월급제)", "C01": "조리실무사"}
_LABELS = {
    "BONUS": "상여금", "BASE": "기본급", "SERVICE": "근속수당", "ADMIN": "특수업무수당",
    "RISK": "위험수당", "HYGIENE": "위생수당", "MEAL": "정액급식비",
    "EXTRA": "평일 추가 기본분", "OT": "평일 연장 가산",
    "HOL_BASE": "휴일 근로대가", "HOL_ADD": "휴일 가산", "NIGHT": "야간 가산",
}
_INSURANCE = {"NPS": "국민연금", "NHIS": "건강보험", "LTC": "장기요양",
              "EI": "고용보험", "WCI": "산재보험"}
_MINUTE = timedelta(minutes=1)


class _Invalid(ValueError):
    """원본 셀의 값을 포함하지 않는 메시지만 전달한다."""


def _require(condition, message):
    if not condition:
        raise _Invalid(message)


def _number(value, low=0, high=999_999_999):
    _require(type(value) is int and low <= value <= high, "정수 입력값의 형식 또는 범위를 확인하세요.")
    return value


def _rate(value):
    _require(isinstance(value, str) and re.fullmatch(r"[0-9](?:\.[0-9]{1,8})?", value),
             "요율은 소수 여덟 자리 이내의 양수여야 합니다.")
    result = Decimal(value)
    _require(0 < result <= 1, "요율 범위를 확인하세요.")
    return result


def _index(rows, key):
    _require(isinstance(rows, list) and 0 < len(rows) <= 5000, "시트의 행 수를 확인하세요.")
    result = {}
    for row in rows:
        value = row[key]
        _require(isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9_-]{1,24}", value)
                 and value not in result, "행 식별자 형식 또는 중복을 확인하세요.")
        result[value] = row
    return result


def _profile(data, seed):
    key = seed["contract_id"]
    v = seed["versions"]
    _require(key in _JOBS and seed["job"] == _JOBS[key] and seed["type"] == "Ⅱ"
             and seed["org_id"] == "S01" and seed["month"] == "2026-12"
             and data["meta"] == ["S01", key, seed["month"], v["batch"], v["template"]],
             "시범 기관·계약·기간·묶음 또는 서식판이 다릅니다.")
    a=seed["agreement"]
    _require(a["signed"]=="2026-02-11" and a["initial_end"]=="2026-08-31" and
             a["policy_month"]==seed["month"] and a["renewal_basis"]=="DEMO_NO_SUCCESSOR_ASSUMED" and
             a["source_sha256"]=="138269cc3b97aa9b2712047f23c1f36d13c01359728e986663e6c412be1d843b" and
             date.fromisoformat(seed["hire_date"])<=date.fromisoformat(a["signed"]) and
             all(a[f] is True for f in ("employment_at_signing","budget_approved_demo","coverage_confirmed_demo",
                              "full_service_second_half","school")) and a["bonus_month"]==12,
             "2025 협약의 적용 대상·재직·효력·예산 또는 하반기 상여금 요건이 불명확합니다. 노무 검토가 필요합니다.")
    w = seed["wage"]
    _require((w["monthly_basic"],w["service_step"],w["step_cap"],w["annual_holiday"],w["meal"],
              w["annual_bonus"],w["hour_divisor"],w["rounding"])==
             (2144500,41000,24,2144500,160000,1000000,209,"CEIL_ITEM_DEMO")
             and (w["risk"],w["hygiene"],w.get("admin",0)) ==
                 ((0,0,50000) if key=="A01" else (70000,30000,0)),
             "협약 제2~6조·세종 기준판의 기본급, 급간, 수당 또는 산정 조건과 다릅니다.")
    _require(w["min_wage_hour"]==10320 and w["min_month_hours"]==209 and
             w["premium_rates"]=={"daily_extra":"0.50","holiday_first":"0.50","holiday_later":"1.00","night":"0.50"},
             "2026년 시범 최저임금 또는 가산 기준이 바뀌었습니다.")
    _require(w["production_enabled"] is False and w["local_premium_state"] == "SCHOOL_EXTRA_DEMO"
             and w["paid_holiday_in_monthly"] is True and w["full_month_ratio"] == [1, 1]
             and seed["full_month"] is True and seed["school_term_all_days"] is True
             and seed["series"] == "일반 근로시간제" and seed["time_zone"] == "Asia/Seoul"
             and seed["week_start"] == "MON" and seed["weekly_holiday"] == "SUN"
             and seed["scope_dates"] == ["2026-11-30", "2027-01-03"]
             and seed["holiday_dates"] == ["2026-12-25", "2027-01-01"]
             and date.fromisoformat(seed["hire_date"]) <= date(2026, 11, 30)
             and (seed["active_through"] is None or
                  date.fromisoformat(seed["active_through"]) >= date(2027, 1, 3)),
             "일반 근로시간제로 한 달 전체를 재직한 가상 사례만 지원합니다.")
    _require(w["risk_eligible"] is (key == "C01") and w["hygiene_eligible"] is (key == "C01")
             and (w.get("admin", 0) == 0 if key == "C01" else w["risk"] == w["hygiene"] == 0),
             "직종별 수당 자격과 계약을 확인하세요.")
    h = seed["hours"]
    _require((h["daily_threshold_min"], h["weekly_threshold_min"], h["weekly_extra_limit_min"],
              h["holiday_step_min"], h["night_start"], h["night_end"])
             == (480, 2400, 720, 480, "22:00", "06:00"), "시범 시간 기준의 변경은 별도 검토가 필요합니다.")
    _require((_number(h["ordinary_day_work_min"]), _number(h["ordinary_day_paid_min"])) == (450, 480),
             "시범 일반 근무일은 실근로 450분과 유급휴게 30분입니다.")


def _timestamp(value):
    _require(isinstance(value, str) and len(value) == 16, "분 단위의 날짜와 시각을 입력하세요.")
    stamp = datetime.fromisoformat(value)
    _require(stamp.tzinfo is None and stamp.isoformat(timespec="minutes") == value,
             "시각은 한국 현지 시각을 분 단위로 입력하세요.")
    return stamp


def _day(plan, events, day, seed, issues):
    h = seed["hours"]
    ds = day.isoformat()
    special = ds in seed["holiday_dates"]
    kind = "공휴일" if special else ("근무일" if day.weekday() < 5 else ("휴무일", "주휴예정")[day.weekday()-5])
    _require((plan["날짜"], plan["요일"], plan["일구분"]) == (ds, "월화수목금토일"[day.weekday()], kind),
             "날짜·요일·일구분이 가상 달력과 다릅니다.")
    result = dict(date=ds, kind=kind, in_month=ds[:7] == seed["month"], minutes=0, paid=0,
                  night=0, holiday=0, overtime=0, extra=0, paid_break=0, unpaid_break=0)
    work = _number(plan["예정근로분"], high=1440)
    rest = _number(plan["유급휴게분"], high=1440)
    if work == 0:
        _require(kind != "근무일" and not events and rest == 0 and plan["확인상태"] == "무근무확인"
                 and plan["예정시작"] is None and plan["예정종료"] is None and plan["승인참조"] == "NONE",
                 "무근무일의 상태 또는 실제기록을 확인하세요.")
        return result
    _require(kind in ("근무일", "공휴일") and events and plan["확인상태"] == "근무확인"
             and re.fullmatch(r"AP-[A-Z0-9_-]{1,16}", plan["승인참조"]),
             "근무일 구분·승인참조 또는 실제기록을 확인하세요.")
    start, end = map(_timestamp, (plan["예정시작"], plan["예정종료"]))
    zero = datetime.combine(day, datetime.min.time())
    midnight = zero + timedelta(days=1)
    _require(zero <= start < end <= midnight, "근무계획은 해당 날짜 안에서 작성하세요.")
    if special:
        _require(rest == 0, "공휴일 유급휴게는 별도 검토가 필요합니다.")
    else:
        _require((start, end, work, rest + work) ==
                 (_timestamp(ds + "T" + h["shift_start"]), _timestamp(ds + "T" + h["shift_end"]),
                  h["ordinary_day_work_min"], h["ordinary_day_paid_min"]), "가상 계약의 소정근무와 다릅니다.")
    current = start
    ordered = sorted(events, key=lambda e: e["시작일시"])
    for i, event in enumerate(ordered):
        a, b = map(_timestamp, (event["시작일시"], event["종료일시"]))
        _require(current == a < b <= midnight and event["승인참조"] == plan["승인참조"],
                 "실제기록의 겹침·공백·자정 경계·승인참조를 확인하세요.")
        current = b
        n = (b - a) // _MINUTE
        category = event["구간종류"]
        is_break = category in ("유급휴게", "무급휴게")
        _require(event["유급"] == ("N" if category == "무급휴게" else "Y")
                 and event["자유이용"] == ("Y" if is_break else "해당없음"),
                 "유급 여부 또는 휴게시간 자유이용 증빙을 확인하세요.")
        if is_break:
            _require(0 < i < len(events) - 1, "휴게는 근무 도중의 구간이어야 합니다.")
            if category == "유급휴게":
                _require(not special and (a, b) == (_timestamp(ds+"T"+h["paid_break_start"]),
                                                   _timestamp(ds+"T"+h["paid_break_end"])),
                         "계약상 유급휴게 구간을 확인하세요.")
                result["paid_break"] += n
            else:
                result["unpaid_break"] += n
            continue
        expected = "휴일근로" if special else ("추가근로" if a >= end else "근로")
        _require(category == expected and (category == "추가근로" or b <= end),
                 "근로 구분 또는 소정근무 종료 경계가 잘못되었습니다.")
        result["minutes"] += n
        if category == "추가근로":
            result["extra"] += n
        if special:
            result["holiday"] += n
        # 모든 구간을 같은 날 자정에서 닫으므로 06시 전과 22시 이후만 더한다.
        result["night"] += max(0, (min(b, zero + timedelta(hours=6)) - a) // _MINUTE)
        result["night"] += max(0, (b - max(a, zero + timedelta(hours=22))) // _MINUTE)
    _require(result["minutes"] - result["extra"] == work and result["paid_break"] == rest
             and (current == end or (current > end and result["extra"] > 0)),
             "예정근로분·휴게분 또는 종료시각이 실제기록과 다릅니다.")
    result["paid"] = result["minutes"] + result["paid_break"]
    # 정확히 4시간인 날의 휴게 생략 신청 등은 이 서식에 없으므로 검토한다.
    required = 60 if result["minutes"] >= 480 else 30 if result["minutes"] >= 240 else 0
    if rest + result["unpaid_break"] < required:
        issues.append(f"{ds} 휴게시간과 예외 근거를 확인하세요.")
    return result


def _attendance(data, seed, issues):
    plans = _index(data["근무계획"], "계획ID")
    events = defaultdict(list)
    for event in _index(data["실제기록"], "기록ID").values():
        _require(event["계획ID"] in plans, "실제기록과 연결되는 계획이 없습니다.")
        events[event["계획ID"]].append(event)
    first, last = map(date.fromisoformat, seed["scope_dates"])
    _require(len(plans) == (last-first).days + 1, "월 경계의 주를 포함한 전체 근무계획이 필요합니다.")
    days, weeks = [], []
    h = seed["hours"]
    for offset in range(len(plans)):
        day = first + timedelta(days=offset)
        pid = day.strftime("P%m%d")
        _require(pid in plans, "날짜에 맞는 계획ID가 없습니다.")
        d = _day(plans[pid], events[pid], day, seed, issues)
        if day.weekday() == 0:
            weekly_minutes = counted = 0
        weekly_minutes += d["minutes"]
        # 일 기준으로 이미 가산한 분을 주 기준 초과분에 중복 산입하지 않는다.
        capped = min(d["minutes"], h["daily_threshold_min"])
        room = max(0, h["weekly_threshold_min"] - counted)
        counted += capped
        if not d["holiday"]:
            d["overtime"] = d["minutes"] - capped + max(0, capped - room)
        days.append(d)
        if day.weekday() == 6:
            excess = max(0, weekly_minutes - h["weekly_threshold_min"])
            weeks.append(dict(start=days[-7]["date"], end=d["date"], minutes=weekly_minutes, excess=excess))
            if excess > h["weekly_extra_limit_min"]:
                issues.append(f"{days[-7]['date']} 시작 주의 실근로가 주간 한도를 초과합니다.")
    return days, weeks


def _wages(days, w, seed, issues):
    """각 항목의 수치와 엑셀용 산술식을 신뢰 가능한 수치만으로 만든다."""
    charge = {}
    for code, field in (("BASE", "monthly_basic"), ("MEAL", "meal"), ("ADMIN", "admin"),
                        ("RISK", "risk"), ("HYGIENE", "hygiene")):
        if field in w:
            value = _number(w[field], 1 if code == "BASE" else 0)
            charge[code] = value, f"월 전액 {value:,}원", f"={value}"
    step = _number(w["service_step"])
    steps = min(_number(w["approved_steps"], high=100), _number(w["step_cap"], high=100))
    charge["SERVICE"] = step * steps, f"{step:,}원 × 인정 {steps}급간", f"={step}*{steps}"
    # 2026 세종 실무교재 138~139쪽. 정기상여와 명절을 연간 1회만 가산한다.
    fixed_month = sum(v[0] for v in charge.values())
    annual = fixed_month*12 + w["annual_bonus"] + w["annual_holiday"]
    divisor = w["hour_divisor"] * 12
    hourly = Decimal(annual) / divisor
    rate_label = f"{hourly:,.6f}"
    # 2026년 하반기 전체 재직 가정. 명절은 12월 현금 지급행에 넣지 않는다.
    charge["BONUS"]=(w["annual_bonus"]//2,"7~12월 재직 전액 · 연 상여 1/2","=1000000/2")
    for d in days:
        d["school_ot"] = 0 if d["holiday"] else max(d["extra"],d["overtime"])
    statutory = sum(d["overtime"] for d in days)
    agreed = sum(d["school_ot"] for d in days)
    # 정확한 유리수로 항목별 최종 1원 미만 올림. 기관의 끝수 지침을 확정한 것이 아니다.
    def pay(units):
        den=divisor*120
        return (annual*units + den-1)//den
    for code, key, percent in (("EXTRA","extra",100),("OT","school_ot",50),
                               ("HOL_BASE","holiday",100),("NIGHT","night",50)):
        minutes=sum(d[key] for d in days)
        value=pay(minutes*(percent//50))
        title="학교 가정" if code=="OT" else "통상시급"
        charge[code]=(value,f"{title} {rate_label}원 × {minutes}분 ÷ 60 × {percent}%",
                      f"=ROUNDUP({annual}/{divisor}*{minutes}/60*{percent}/100,0)")
    first=sum(min(d["holiday"],480) for d in days)
    later=sum(max(0,d["holiday"]-480) for d in days)
    charge["HOL_ADD"]=(pay(first+2*later),f"휴일 {first}분 × 50% + {later}분 × 100%",
                       f"=ROUNDUP({annual}/{divisor}*({first}+2*{later})/120,0)")
    minimum = _number(w["min_wage_hour"], 10320) * _number(w["min_month_hours"], 1, 744)
    included = _number(w["min_included_demo"])
    if included < minimum:
        issues.append("가상 최저임금 비교액이 기준에 미달합니다.")
    if included != charge["BASE"][0] + charge["SERVICE"][0]:
        issues.append("기본급과 근속수당 변경에 따른 최저임금 산입액을 확인하세요.")
    return charge, dict(hourly=f"{hourly:.6f}", annual_ordinary=annual, annual_hours=divisor,
        monthly_regular=fixed_month, minimum=minimum, included=included, margin=included-minimum,
        agreement_ref="CBA25-SJ-202612-v1.1", real_payroll_enabled=False, 
        statutory_ot_min=statutory, school_ot_min=agreed, statutory_ot_won=pay(statutory),
        school_ot_won=pay(agreed), local_increment=pay(agreed)-pay(statutory),
        holiday_overlap_review_won=pay(later), annual_holiday=w["annual_holiday"],
        agreement_digest=seed["agreement"]["source_sha256"])


def _items(rows, charge, key, days, issues):
    fixed = ["ADMIN"] if key == "A01" else ["RISK", "HYGIENE"]
    codes = ["BASE", "SERVICE", *fixed, "MEAL", "EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT", "BONUS"]
    lines = _index(rows, "지급행ID")
    _require(len(lines) == len(codes), "계약별 지급항목 수가 다릅니다.")
    lookups = {"EXTRA": "extra", "OT": "extra", "HOL_BASE": "holiday",
               "HOL_ADD": "holiday", "NIGHT": "night"}
    plans = {"P" + d["date"][5:].replace("-", ""): d for d in days}
    items = []
    for i, code in enumerate(codes, 1):
        line_id = f"L{i:02}"
        _require(line_id in lines and lines[line_id]["항목코드"] == code,
                 "지급행ID와 계약별 항목코드의 연결을 확인하세요.")
        line = lines[line_id]
        label = _LABELS[code]
        _require(line["항목명"] == label or (code == "ADMIN" and line["항목명"] == label + "(가상)"),
                 "지급항목 이름이 코드와 다릅니다.")
        pid = line["계획ID"]
        if code in lookups:
            _require(pid in plans, "지급항목과 연결되는 귀속월 계획이 없습니다.")
            if not plans[pid][lookups[code]] and any(d[lookups[code]] for d in days):
                issues.append(f"{line_id} 명세의 근무계획 연결을 확인하세요.")
        else:
            _require(pid is None, "월 정액 항목에는 개별 근무계획을 연결할 수 없습니다.")
        amount, basis, formula = charge[code]
        _require(amount == int(amount), "항목 금액의 원 미만 처리 근거가 필요합니다.")
        amount = int(amount)
        declared = _number(line["명세액"])
        paid = _number(line["기지급액"])
        if paid or line["원지급ID"] is not None:
            issues.append(f"{line_id} " + ("초과 지급 환수 검토가 필요합니다." if paid > amount
                                            else "기지급 증빙과 원지급 내역을 검토하세요."))
        if amount != declared:
            issues.append(f"{line_id} {label} 명세 차이 {amount - declared:+,}원")
        items.append(dict(id=line_id, code=code, label=label, amount=amount, declared=declared,
                          paid=paid, balance=amount-paid, diff=amount-declared, basis=basis, formula=formula))
    return items


def _insurance(rows, ins, month, issues):
    _require(ins["all_eligible_demo"] is True and ins["notice_period"] == ins["eligibility_period"] == month,
             "모의 보험 자격과 고지 귀속월을 확인하세요.")
    basis, limits = ins["basis_won"], ins["limits"]
    rates = {k: _rate(v) for k, v in ins["rates"].items()}
    unit = _number(ins["notice_demo_floor_per_line_won"], 1, 100)
    places = _number(ins["ltc_ratio_decimals"], 0, 8)
    for code in ("NPS", "NHIS", "EI", "WCI"):
        _number(basis[code], 1)

    def bounded(value, key):
        lo, hi = limits[key]
        _number(lo, 1)
        _number(hi, lo)
        return min(max(value, lo), hi)

    _require(basis["NPS"]%1000==0 and limits=={"NPS_base":[410000,6590000],"NHIS_total":[20160,9183480]}
             and ins["rates"]=={"NPS_employee":"0.0475","NPS_employer":"0.0475","NHIS_total":"0.0719",
                 "NHIS_share":"0.5","LTC_income":"0.009448","EI_employee":"0.009",
                 "EI_employer_extra":"0.0085","WCI_employer_assumed":"0.0096"} and places==4 and unit==10,
             "2026년 12월 시험용 보험별 결정액·요율·한도·끝수 조건을 확인하세요.")
    pension = bounded(basis["NPS"], "NPS_base")
    health = bounded(basis["NHIS"] * rates["NHIS_total"], "NHIS_total")
    ratio = (rates["LTC_income"] / rates["NHIS_total"]).quantize(
        Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    share = rates["NHIS_share"]
    health_self, health_org = health * share, health * (1 - share)
    ei_self = rates["EI_employee"]
    ei_org = ei_self + rates["EI_employer_extra"]
    raw = {
        "NPS": (pension * rates["NPS_employee"], pension * rates["NPS_employer"],
                f"기준소득 {pension:,}원 × 본인 {rates['NPS_employee']} / 기관 {rates['NPS_employer']}"),
        "NHIS": (health_self, health_org,
                 f"보수월액 {basis['NHIS']:,}원 × {rates['NHIS_total']} 한도 반영 후 본인 비율 {share}"),
        "LTC": (health_self * ratio, health_org * ratio, f"각 건강보험료 × {ratio}"),
        "EI": (basis["EI"] * ei_self, basis["EI"] * ei_org,
               f"월평균보수 {basis['EI']:,}원 × 본인 {ei_self} / 기관 {ei_org}"),
        "WCI": (Decimal(0), basis["WCI"] * rates["WCI_employer_assumed"],
                f"월평균보수 {basis['WCI']:,}원 × 기관 가정 {rates['WCI_employer_assumed']}"),
    }
    notices = {} if rows == [] else _index(rows, "고지ID")
    expected_ids = {f"N{i:02}" for i in range(1, len(raw)+1)}
    _require(notices.keys() <= expected_ids, "보험고지 행 식별자를 확인하세요.")
    result = []
    for i, (code, label) in enumerate(_INSURANCE.items(), 1):
        row = notices.get(f"N{i:02}")
        if row is not None:
            _require((row["보험코드"], row["보험명"], row["귀속월"], row["종류"]) ==
                     (code, label, month, "당월") and _number(row["차수"]) == 1,
                     "보험고지 코드·귀속월·종류·차수가 다릅니다.")
        self_raw, org_raw, description = raw[code]
        entry = dict(code=code, label=label, basis=description)
        for side, who, amount in (("employee", "본인", self_raw), ("employer", "기관", org_raw)):
            notice = row[who+"고지액"] if row is not None else None
            estimated = int(amount // unit) * unit
            if notice is None:
                issues.append(f"{label} {who} 고지액이 비어 있습니다.")
            elif _number(notice) != estimated:
                issues.append(f"{label} {who} 고지 차이 {estimated-notice:+,}원")
            entry[side] = estimated
            entry["notice_"+side] = notice
            entry["raw_"+side] = format(amount, ".2f") if amount == amount.quantize(Decimal(".01")) else format(amount, "f")
        result.append(entry)
    return result


def calculate(data: dict, seed: dict) -> dict:
    """두 입력을 수정하지 않고 가상 계약 1건의 검산 결과를 반환한다."""
    try:
        with localcontext() as context:
            context.prec = 40
            _profile(data, seed)
            issues = []
            days, weeks = _attendance(data, seed, issues)
            month_days = [d for d in days if d["in_month"]]
            charge, check = _wages(month_days, seed["wage"], seed, issues)
            items = _items(data["지급항목"], charge, seed["contract_id"], month_days, issues)
            insurance = _insurance(data["보험고지"], seed["insurance"], seed["month"], issues)
    except _Invalid:
        raise
    except (TypeError, ValueError, KeyError, ArithmeticError, IndexError, AttributeError):
        raise ValueError("필수 입력 또는 계산 기준의 형식을 확인하세요.") from None

    total = sum(x["amount"] for x in items)
    declared = sum(x["declared"] for x in items)
    premium = sum(x["amount"] for x in items if x["code"] in ("OT", "HOL_ADD", "NIGHT"))
    additional = premium + sum(x["amount"] for x in items if x["code"] in ("EXTRA", "HOL_BASE"))
    return dict(total=total, declared=declared, diff=total-declared,
                balance=sum(x["balance"] for x in items),
                minutes=sum(d["minutes"] for d in month_days),
                premium=premium, additional=additional,
                employee=sum(x["employee"] for x in insurance),
                employer=sum(x["employer"] for x in insurance),
                items=items, insurance=insurance, days=days, weeks=weeks, issues=issues, **check,
                notes=[
                "2025년 협약 제2~6조와 세종 기준을 적용한 모의 산정입니다. 2026.2.11 재직·적용대상·예산 확보와 8.31 이후 새 협약 미체결을 가정했습니다.",
                "209시간·항목별 원 미만 올림은 검산 가정입니다. 통상임금에 연 상여·명절을 포함하고 명절 지급액은 12월에 더하지 않습니다.",
                "학교 7시간 30분 이후 추가 가산을 시연합니다. 법정 초과분과 별도로 비교하며 휴일 중복 가산의 범위는 노무 확인이 필요합니다.",
                "보험별 결정 기준액과 10원 미만 버림은 대조용입니다. 보험 고지·세금·급여 확정 및 실제 지급은 지원하지 않습니다."])
