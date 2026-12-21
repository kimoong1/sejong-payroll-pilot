"""S01의 한 검산판을 근무일 기준으로 분해한다. 원장·지급 상태를 다루지 않는다."""
from datetime import datetime, timedelta

VERSION = "S01-SETTLE-01"
PAYDAY = "2026-12-17"
REVIEW = "2026-12-31"
VARIABLE = ("EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT")
MINUTE = timedelta(minutes=1)


def _check(ok):
    if not ok:
        raise ValueError("정산 원자료와 월 검산 내역이 일치하지 않습니다.")


def _bucket(day):
    if day < PAYDAY:
        return "BEFORE", "지급일 전", None
    if day == PAYDAY:
        return "ON_DATE", "지급일 당일", REVIEW
    return "AFTER", "지급일 후", REVIEW


def _index(rows, key):
    by_id = {row[key]: row for row in rows}
    _check(len(by_id) == len(rows))
    return by_id


def _records(facts):
    plans = _index(facts["근무계획"], "계획ID")
    dates = _index(facts["근무계획"], "날짜")
    events = _index(facts["실제기록"], "기록ID")
    records = {day: [] for day in dates}
    minutes = dict.fromkeys(dates, 0)
    end = None
    for event in sorted(events.values(), key=lambda e: e["시작일시"]):
        day = plans[event["계획ID"]]["날짜"]
        a, b = (datetime.fromisoformat(event[k]) for k in ("시작일시", "종료일시"))
        # 자정 종료는 근무 시작일에만 귀속한다. 다른 ID로 겹친 시간도 중단한다.
        _check(a < b and (end is None or end <= a) and
               a.date().isoformat() == day == (b - MINUTE).date().isoformat())
        end = b
        kind = event["구간종류"]
        if kind in ("유급휴게", "무급휴게"):
            continue
        _check(kind in ("근로", "추가근로", "휴일근로"))
        records[day].append(event["기록ID"])
        minutes[day] += (b - a) // MINUTE
    return dates, records, minutes


def _weights(day):
    # 50% × 1분 단위. 휴일 8시간 초과분은 가산분만 한 단위 더 센다.
    holiday = day["holiday"]
    return dict(EXTRA=2*day["extra"], OT=day["school_ot"], HOL_BASE=2*holiday,
                HOL_ADD=holiday + max(0, holiday-480), NIGHT=day["night"])


def analyze(seed, facts, result, bid, rev):
    """재산출 대조가 끝난 단일 검산판에 한해 월별 올림액을 날짜순 배분한다."""
    c, month = seed["contract_id"], seed["month"]
    _check(c in ("A01", "C01") and month == "2026-12" and facts["meta"][:3] == ["S01", c, month])
    dates, records, minutes = _records(facts)
    source = _index(facts["지급항목"], "지급행ID")
    items = _index(result["items"], "code")
    _check(set(_index(result["items"], "id")) == set(source))
    for code, item in items.items():
        line = source[item["id"]]
        _check((code, item["paid"]) == (line["항목코드"], line["기지급액"]))
    paid = sum(item["paid"] for item in items.values())
    annual, denominator = result["annual_ordinary"], result["annual_hours"] * 120

    def won(units):
        return (annual * units + denominator - 1) // denominator

    allocated = dict.fromkeys(VARIABLE, 0)
    totals = dict(BEFORE=0, ON_DATE=0, AFTER=0)
    days = []
    calendar = _index(result["days"], "date")
    _check(set(calendar) == set(dates))
    for day, row in sorted(calendar.items()):
        _check(row["in_month"] == (day[:7] == month) and minutes[day] == row["minutes"]
               and 0 <= row["night"] <= minutes[day])
        if not row["in_month"]:
            continue
        category, label, review = _bucket(day)
        detail = []
        for code, units in _weights(row).items():
            _check(type(units) is int and units >= 0)
            if not units:
                continue
            previous = allocated[code]
            allocated[code] += units
            amount = won(allocated[code]) - won(previous)
            item = items[code]
            detail.append(dict(code=code, label=item["label"], amount=amount, units=units,
                               line=item["id"], key=f"S01/{c}/{day}/{code}"))
        if detail:
            amount = sum(it["amount"] for it in detail)
            totals[category] += amount
            days.append(dict(date=day, plan=dates[day]["계획ID"], category=category, label=label,
                             reviewDate=review, minutes=minutes[day], nightMinutes=row["night"],
                             records=records[day], amount=amount, items=detail))
    fixed = result["monthly_regular"] + items["BONUS"]["amount"]
    _check(all(won(allocated[code]) == items[code]["amount"] for code in VARIABLE))
    _check(fixed == sum(item["amount"] for code, item in items.items() if code not in VARIABLE))
    _check(sum(totals.values()) == result["additional"] and fixed + sum(totals.values()) == result["total"])
    return dict(contract=c, job=seed["job"], month=month, id=bid, revision=rev, version=VERSION,
                readOnly=True, payday=PAYDAY, reviewDate=REVIEW, paymentDate=None, fixed=fixed,
                before=totals["BEFORE"], onDate=totals["ON_DATE"], after=totals["AFTER"],
                review=totals["ON_DATE"] + totals["AFTER"], reportedPaid=paid, total=result["total"],
                days=days, notes=[
                    "세종 취업규칙 제38조제2항과 지역협약 제57조제1항에 따라 12월 월급제 정기 지급일을 17일로 잡았습니다.",
                    "당일 마감 시각은 미정입니다. 당일과 이후 근무를 31일에 함께 검토하는 가상 사례입니다.",
                    "항목별 월 합계를 올림한 뒤 누계 차이로 나눕니다. 기지급액은 증빙 확인 전까지 별도로 표시합니다."])
