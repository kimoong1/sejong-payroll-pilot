"""S01 검산 한 건을 월요일부터 일요일까지 5주로 묶는다. 지급액은 P30 귀속액을 사용한다."""
from datetime import date, timedelta
import settlement

VERSION = "S01-WEEK-01"
START = date(2026, 11, 30)
DATES = tuple((START + timedelta(days=n)).isoformat() for n in range(35))
TOTALS = ("minutes", "paidBreak", "unpaidBreak", "holiday", "night", "additional", "holidayPremium")


def _check(ok):
    if not ok:
        raise ValueError("주간 달력과 근태·수당 원자료를 대조하세요.")


def _index(rows, key):
    result = {row[key]: row for row in rows}
    _check(len(result) == len(rows))
    return result


def _totals(days):
    return {key: sum(d[key] for d in days) for key in TOTALS}


def _limits(minutes, threshold, limit):
    # 일별 가산 대상 시간과 별도로, 휴일 근로를 포함한 주 실근로에 한 번 적용한다.
    excess = max(minutes - threshold, 0)
    return excess, max(excess - limit, 0)


def _day(source, plan, earning):
    ds, kind = source["date"], source["kind"]
    in_month = ds[:7] == "2026-12"
    _check(source["in_month"] is in_month and plan["날짜"] == ds and plan["일구분"] == kind)
    _check(earning is None or (in_month and earning["plan"] == plan["계획ID"]
           and earning["date"] == ds and earning["minutes"] == source["minutes"]))
    amount = premium = 0
    if earning:
        codes = _index(earning["items"], "code")
        amount = sum(i["amount"] for i in codes.values())
        premium = codes.get("HOL_ADD", {}).get("amount", 0)
        _check(amount == earning["amount"] and 0 <= premium <= amount)
    minutes, paid, unpaid = source["minutes"], source["paid_break"], source["unpaid_break"]
    night, holiday, extra = source["night"], source["holiday"], source["extra"]
    _check(all(type(n) is int and n >= 0 for n in (minutes, paid, unpaid, night, holiday, extra)))
    _check(source["paid"] == minutes + paid and paid == plan["유급휴게분"]
           and minutes == plan["예정근로분"] + extra and night <= minutes
           and holiday == (minutes if kind == "공휴일" else 0))
    flags = []
    if not in_month:
        flags.append("월외 참고")
    if extra:
        flags.append("평일 추가")
    if holiday:
        flags.append("휴일근로")
        if holiday > 480:
            flags.append("휴일 8시간 초과")
    if night:
        flags.append("야간 포함")
    required = 60 if minutes >= 480 else 30 if minutes >= 240 else 0
    if paid + unpaid < required:
        flags.append("휴게 확인")
    if kind == "근무일" and (plan["확인상태"] != "근무확인" or minutes == 0):
        flags.append("출근 확인")
    return dict(date=ds, inMonth=in_month, kind=kind, minutes=minutes,
                paidBreak=paid, unpaidBreak=unpaid, extra=extra, holiday=holiday,
                night=night, additional=amount, holidayPremium=premium, flags=flags)


def _rest(days, seed):
    scheduled = [d for d in days if d["kind"] == "근무일"]
    attended = sum(d["minutes"] > 0 and "출근 확인" not in d["flags"] for d in scheduled)
    sunday = days[-1]["date"]
    _check(days[-1]["kind"] == "주휴예정" and date.fromisoformat(sunday).weekday() == 6)
    # 가상 계약의 재직과 출근 사실을 모두 확인한 경우에만 유급 가정을 표시한다.
    if not days[-1]["inMonth"]:
        reason = "1월 3일은 다음 달 주휴일입니다. 1월 재직과 적용 기준을 확인하세요."
    elif (seed["hire_date"] > days[0]["date"] or
          (seed["active_through"] is not None and seed["active_through"] < sunday)):
        reason = "해당 주의 재직 기간과 주휴일을 확인하세요."
    elif not scheduled or attended != len(scheduled):
        reason = "소정근로일과 출근·휴가 기록을 대조하세요. 누락만으로 결근을 확정하지 않습니다."
    elif any("휴게 확인" in day["flags"] for day in days):
        reason = "근태 기록의 휴게시간을 먼저 대조하세요. 주휴는 별도 검토합니다."
    else:
        return dict(scheduled=len(scheduled), attended=attended, restStatus="ASSUMED", restLabel="유급 가정",
                    restReason=f"소정근로일 {attended}일 모두 출근한 재직자로 가정합니다. 월급에 포함된 주휴를 다시 더하지 않습니다.")
    return dict(scheduled=len(scheduled), attended=attended, restStatus="REVIEW",
                restLabel="확인 필요", restReason=reason)


def analyze(seed, facts, result, bid, rev):
    """기준 및 저장 결과 재현을 마친 한 검산판에서만 달력을 생성한다."""
    h = seed["hours"]
    threshold, limit = h["weekly_threshold_min"], h["weekly_extra_limit_min"]
    _check((threshold, limit, seed["week_start"], seed["weekly_holiday"]) == (2400, 720, "MON", "SUN"))
    _check(seed["school_term_all_days"] is True and seed["scope_dates"] == [DATES[0], DATES[-1]])
    # P30에서 근태 ID, 별도 ID의 동일/중첩 구간과 항목별 원 단위 누계를 검증한다.
    split = settlement.analyze(seed, facts, result, bid, rev)
    earnings = _index(split["days"], "date")
    calendar = _index(result["days"], "date")
    plans = _index(facts["근무계획"], "날짜")
    _check(set(calendar) == set(plans) == set(DATES) and set(earnings) <= set(DATES))
    days = [_day(calendar[ds], plans[ds], earnings.get(ds)) for ds in DATES]
    original = _index(result["weeks"], "start")
    _check(set(original) == set(DATES[::7]))
    weeks = []
    for offset in range(0, 35, 7):
        group = days[offset:offset+7]
        start, end = group[0]["date"], group[-1]["date"]
        totals = _totals(group)
        excess, over = _limits(totals["minutes"], threshold, limit)
        check = original[start]
        _check((check["end"], check["minutes"], check["excess"]) == (end, totals["minutes"], excess))
        weeks.append(dict(start=start, end=end, days=group, excess=excess, limitOver=over,
                          monthMinutes=sum(d["minutes"] for d in group if d["inMonth"]),
                          **_rest(group, seed), **totals))
    monthly = _totals([d for d in days if d["inMonth"]])
    _check(monthly["minutes"] == result["minutes"] == sum(w["monthMinutes"] for w in weeks))
    _check(monthly["additional"] == result["additional"] == sum(w["additional"] for w in weeks))
    _check(monthly["holidayPremium"] == _index(result["items"], "code")["HOL_ADD"]["amount"])
    return dict(contract=seed["contract_id"], job=seed["job"], month=seed["month"],
                id=bid, revision=rev, version=VERSION, readOnly=True, threshold=threshold,
                limit=limit, weeks=weeks, **monthly, notes=[
                    "주간 실근로는 월요일부터 일요일까지 휴일근로를 포함해 셉니다. 유급·무급 휴게는 따로 표시합니다.",
                    "주 40시간 초과분을 연장 한도 12시간과 대조합니다. 일별 가산과 주휴는 별도로 판단합니다.",
                    "11월 30일과 1월 1~3일은 주간 확인용입니다. 12월 시간수당에 휴일 가산이 이미 포함됩니다."])
