"""S01 근태 판정 연습. 근태표·명세·승인판을 입력으로 사용하지 않는다."""
from dataclasses import dataclass
from datetime import date

VERSION = "S01-LEAVE-01"
LABEL = {"PAID": "유급", "UNPAID": "무급", "REVIEW": "미정"}
GROUP = {"BREAK": "방학", "LEAVE": "휴가", "ABSENCE": "결근"}
CONTRACTS = {"A01": "상시 근무 가정", "C01": "방학 중 비근무"}
BREAK_START = date(2026, 12, 28)
HOLIDAY = date(2026, 12, 25)
BREAK_BASIS = ("세종 취업규칙 제20조·제22조", "지역협약 제60조·제64조")
ANNUAL_BASIS = ("근로기준법 제60조", "세종 취업규칙 제26조", "지역협약 제65조")
UNPAID_BASIS = ("근로기준법 제73조", "세종 취업규칙 제30조", "지역협약 제85조")
ABSENCE_BASIS = ("세종 취업규칙 제23조·제37조", "종합관리계획 3-1·4-1")


@dataclass(frozen=True)
class Example:
    id: str
    day: int
    title: str
    kind: str
    # (대조할 문서, 확인한 사실). 기록이 없으면 빈칸을 '무급'으로 해석하지 않는다.
    evidence: tuple[tuple[str, str | None], ...]


def _examples(contract):
    regular = contract == "A01"
    daily = ("근로계약서", CONTRACTS[contract])
    vacation = ("학사일정", "겨울방학 평일")
    roster = ("근무표", "소정근로일")
    return (
        Example("BREAK-BASE", 28, "방학 중 정규 근무" if regular else "방학 중 비근무일",
                "WORK" if regular else "OFF",
                (daily, vacation, ("근무표·근태기록", "근무표에 따라 출근" if regular else "근무 지정·출근 없음"),
                 ("방학 중 근무 합의서", "사전 합의 확인") if regular else ("유급휴일 대조", "유급 예외 없음"))),
        Example("BREAK-WORK", 29, "사전 합의한 방학 근무", "WORK",
                (daily, vacation, ("방학 중 근무 합의서", "근무일 사전 합의"), ("근태기록", "지정일 출근 확인"))),
        Example("BREAK-MISSING", 30, "방학 근무 기록 누락", "WORK",
                (daily, vacation, ("방학 중 근무 합의서", None), ("실제 출퇴근 기록", None))),
        Example("LEAVE-ANNUAL", 14, "연차 1일 사용", "ANNUAL",
                (roster, ("연차대장", "사용 가능 일수 1일"), ("근무상황부", "연차 1일 사용 확인"))),
        Example("LEAVE-UNPAID", 15, "월 1일 무급휴가", "UNPAID",
                (roster, ("휴가 신청 기록", "제73조 휴가 1일 청구"),
                 ("월별 사용대장", "이달 첫 사용"), ("적용 협약", "별도 유급 약정 없음"))),
        Example("LEAVE-MISSING", 16, "연차 잔여일 미확인", "ANNUAL",
                (roster, ("휴가 신청 기록", "연차 1일 신청"), ("연차 발생·잔여일 대장", None),
                 ("근무상황부의 사용 내역", None))),
        Example("ABSENCE-DAY", 21, "종일 결근 확인", "ABSENT",
                (roster, ("근무상황부", "종일 결근 확정"), ("근태·휴가 대장", "근로·유급휴가 없음"),
                 ("계약·지급 기준", "해당 시간 무급 처리 확인"))),
        Example("ABSENCE-MISSING", 22, "출근 기록만 비어 있음", "ABSENT",
                (roster, ("출퇴근부", "출근 기록 없음"), ("근무상황부·사후 승인", None),
                 ("출장·휴가·근무 기록", None))),
    )


# 판정 대상은 이 날의 근로·휴가 한 건이다. 월 수당이나 주휴일을 판단하지 않는다.
RULES = {
    "WORK": ("PAID", BREAK_BASIS, "방학 중 합의한 날에 실제 근무해 근로 대가가 발생합니다.",
             "근무 합의와 출근 사실을 확인한 뒤 근무분을 판단합니다."),
    "OFF": ("UNPAID", BREAK_BASIS, "근로일로 지정되지 않은 방학 평일입니다. 결근으로 세지 않습니다.",
            "방학 일정과 근무 지정 여부를 확인합니다."),
    "ANNUAL": ("PAID", ANNUAL_BASIS, "소정근로일에 사용한 연차 1일을 유급으로 봅니다.",
               "신청만으로는 잔여 일수와 실제 사용 여부를 알 수 없습니다."),
    "UNPAID": ("UNPAID", UNPAID_BASIS, "청구한 1일에 세종의 무급휴가 규정을 적용합니다.",
               "해당 월의 사용 내역과 별도 유급 약정을 확인합니다."),
    "ABSENT": ("UNPAID", ABSENCE_BASIS, "결근이 확인된 시간만 무급입니다. 수당별 조정은 별도 검토합니다.",
               "누락된 출근 기록만으로 결근을 판단할 수 없습니다."),
}


def _judge(example, contract):
    day = date(2026, 12, example.day)
    group = example.id.split("-", 1)[0]
    if (group not in GROUP or day.weekday() >= 5 or day == HOLIDAY
            or (day >= BREAK_START) != (group == "BREAK")
            or example.kind not in {"BREAK": ("WORK", "OFF"), "LEAVE": ("ANNUAL", "UNPAID"),
                                    "ABSENCE": ("ABSENT",)}[group]
            or (example.kind == "OFF" and contract != "C01")):
        raise ValueError("근태 사례의 근무일과 적용 대상을 확인하세요.")
    checks = [name for name, _ in example.evidence]
    if (not checks or len(checks) != len(set(checks)) or any(not name.strip() for name in checks)
            or any(value is not None and (type(value) is not str or not value.strip())
                   for _, value in example.evidence)):
        raise ValueError("사례의 증빙 항목을 확인하세요.")
    missing = [name for name, value in example.evidence if value is None]
    facts = [value for _, value in example.evidence if value is not None]
    status, basis, reason, waiting = RULES[example.kind]
    if missing:
        status, reason = "REVIEW", waiting
    return dict(id=example.id, group=group, groupLabel=GROUP[group], date=day.isoformat(),
                title=example.title, facts=facts, checks=checks, missing=missing, reason=reason,
                basis=list(basis), status=status, label=LABEL[status], autoPay=False, amount=None)


def analyze(seed):
    contract = seed["contract_id"]
    if (contract not in CONTRACTS or seed["org_id"] != "S01" or seed["month"] != "2026-12"
            or seed["vacation_work"] != CONTRACTS[contract] or seed["school_term_all_days"] is not True):
        raise ValueError("S01 근태 사례의 대상 계약을 확인하세요.")
    cases = [_judge(e, contract) for e in _examples(contract)]
    counts = {k: sum(c["status"] == k for c in cases) for k in LABEL}
    return dict(contract=contract, job=seed["job"], month=seed["month"], version=VERSION,
                readOnly=True, autoPay=False, calendar="12월 28일부터 겨울방학으로 가정",
                cases=cases, counts=counts, notes=[
                    "각 날짜는 독립된 가상 사례입니다. 월 검산은 기존 학기 중 근무표를 유지합니다.",
                    "유급·무급은 해당 근로일이나 휴가에 한해 표시합니다. 월 수당과 주휴는 별도 검토합니다.",
                    "미정 건은 표시된 기록을 먼저 확인하세요. 사례표는 지급액과 공제액을 산출하지 않습니다."])


def validate(result, seed):
    """조회와 파일 발행 직전 사례별 분류·증빙과 지급 격리를 다시 확인한다."""
    expected = _examples(seed["contract_id"])
    cases = result["cases"]
    if (result["version"] != VERSION or result["readOnly"] is not True or result["autoPay"] is not False
            or (result["contract"], result["month"], result["job"]) !=
               (seed["contract_id"], seed["month"], seed["job"])
            or len(cases) != 8 or len({c["id"] for c in cases}) != len(cases)
            or len({c["date"] for c in cases}) != len(cases)
            or result["counts"] != {k: sum(c["status"] == k for c in cases) for k in LABEL}):
        raise ValueError("근태 사례표의 계약과 집계를 확인하세요.")
    for case, example in zip(cases, expected, strict=True):
        if (case["autoPay"] is not False or case["amount"] is not None
                or not case["facts"] or not case["checks"] or not case["basis"]
                or bool(case["missing"]) != (case["status"] == "REVIEW")
                or case != _judge(example, seed["contract_id"])):
            raise ValueError("근태 사례와 확인할 증빙이 일치하지 않습니다.")
