"""Offline registry of evaluated payroll inputs for the two S01 simulations.

A ruleset's existing ledger identity stays stable. The reviewed index binds
that identity to a specific month, contract, calculator and evidence set.
"""
from calendar import monthrange
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
INDEX = "data/basis.json"
INDEX_SHA256 = "6b4e3b712f707b07d95bf0c4e8043e11959642367d992affcb7124ad6ed0aaa8"
SCOPE = ("org_id", "contract_id", "job", "type")
AGREEMENT_FLAGS = ("employment_at_signing", "budget_approved_demo",
                   "coverage_confirmed_demo", "full_service_second_half", "school")


class Hold(ValueError):
    """Only these fixed messages may be returned to the browser."""


def require(condition, message):
    if not condition:
        raise Hold(message)


def _date(value):
    require(type(value) is str and re.fullmatch(r"\d{4}-\d\d-\d\d", value, re.ASCII),
            "기준 기간의 날짜 형식을 확인하세요.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise Hold("기준 기간에 존재하지 않는 날짜가 있습니다.") from None


def select_period(periods, seed):
    """Require exactly one reviewed ruleset for every day, including both boundaries."""
    start = _date(seed["month"]+"-01")
    end = start.replace(day=monthrange(start.year, start.month)[1])
    applicable = []
    for row in periods:
        if not all(seed[key] == row[key] for key in SCOPE):
            continue
        if row["contract"] != seed["versions"]["contract"]:
            continue
        first, last = _date(row["start"]), _date(row["end"])
        require(first <= last, "기준의 시작일이 종료일보다 늦습니다.")
        if last >= start and first <= end:
            applicable.append((first, last, row))
    require(applicable, "기관·직종·계약에 적용할 산정 기준이 없습니다.")
    cursor = start
    for first, last, row in sorted(applicable, key=lambda item: item[:2]):
        require(max(first, start) <= cursor, "귀속월 중 산정 기준이 없는 날짜가 있습니다.")
        require(max(first, start) == cursor, "같은 날짜에 산정 기준이 중복됩니다.")
        cursor = min(last, end) + timedelta(days=1)
    require(cursor > end, "귀속월 말일까지 적용할 산정 기준이 없습니다.")
    require(len(applicable) == 1, "월중 산정 기준이 바뀌었습니다. 기간별 산정 방식의 검토가 필요합니다.")
    selected = applicable[0][2]
    require(selected["review"] == "DEMO_REVIEWED" and selected["coverage"] == "DEMO_ONLY",
            "해당 계약의 적용 대상 또는 기준 검토가 미확정입니다.")
    require(selected["profile"] == seed["profile"] and
            all(selected[k] == seed["versions"][k] for k in ("rules", "insurance")),
            "급여·보험 기준판과 계약의 버전이 다릅니다.")
    return selected


def _check_agreement(catalog, seed):
    a = seed["agreement"]
    rule = catalog["agreement"]
    require(rule["signed"] == a["signed"] and rule["initial_end"] == a["initial_end"]
            and _date(a["signed"]) <= _date(a["initial_end"]) < _date(seed["month"]+"-01")
            and a["policy_month"] == seed["month"], "협약 기간과 귀속월의 연결을 확인하세요.")
    require(rule["successor"] == a["renewal_basis"] == "DEMO_NO_SUCCESSOR_ASSUMED"
            and rule["actual_successor"] == "UNVERIFIED",
            "후속 협약의 체결 여부와 적용 시작일을 재검토하세요.")
    require(_date(seed["hire_date"]) <= _date(a["signed"])
            and all(a[k] is True for k in AGREEMENT_FLAGS)
            and seed["wage"]["production_enabled"] is False,
            "체결일 재직·적용 대상·예산 등 검산 조건이 확정되지 않았습니다.")
    require(rule["source_sha256"] == a["source_sha256"] == catalog["sources"][0]["sha256"],
            "협약 원문과 계약의 근거 지문이 다릅니다.")


def _read(name, expected):
    raw = (ROOT/name).read_bytes()
    require(sha256(raw).hexdigest() == expected,
            "산정 기준 파일의 지문이 다릅니다. 배포본과 근거 자료를 확인하세요.")
    return raw


def _validated(seed, policy):
    catalog = json.loads(_read(INDEX, INDEX_SHA256))
    require(catalog["schema"] == 1 and catalog["edition"] == "SJ-202612-P27.1",
            "등록된 산정 기준 목록의 판을 확인하세요.")
    code = seed["contract_id"]
    require(code in ("A01", "C01"), "적용할 계약이 없습니다.")
    row = select_period(catalog["periods"], seed)
    _check_agreement(catalog, seed)
    files = catalog["files"]
    fingerprints = []
    for label, name in (("산정 본체", "payroll.py"), ("계약 기초자료", f"data/{code}.json"),
                        ("협약·노무 대조표", "docs/협약_노무대조.md"),
                        ("보험 검토서", "docs/보험_검토.md")):
        raw = _read(name, files[name])
        if name.startswith("data/"):
            require(json.loads(raw) == seed, "실행 중인 계약과 기초자료가 다릅니다.")
        fingerprints.append(dict(label=label, source=name, sha256=files[name], kind="내장 파일"))
    # Same canonical identity used by the P26 ledger. Check the in-memory
    # calculator binding as well as the exact on-disk input bytes.
    canonical = json.dumps(seed, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    expected = sha256((canonical+files["payroll.py"]).encode()).hexdigest()
    require(policy == row["policy"] == expected, "검산 원장과 기준판의 지문이 다릅니다.")
    fingerprints.extend([
        dict(label="원장 산정 기준", source="계약과 산정 본체", sha256=policy, kind="규칙 조합"),
        dict(label="산정 기준 목록", source=catalog["edition"], sha256=INDEX_SHA256, kind="내장 파일")])
    for source in catalog["sources"]:
        require(re.fullmatch("[0-9a-f]{64}", source["sha256"]), "근거 원문의 지문을 확인하세요.")
        fingerprints.append(dict(**source, kind="원문 기록"))
    return dict(ok=True, reason="", edition=catalog["edition"], version=row["rules"], insurance=row["insurance"],
                profile=row["profile"], target=f'S01 · 월급제 Ⅱ유형 · {row["job"]}', month=seed["month"],
                period=dict(start=row["start"], end=row["end"]),
                agreement=dict(signed=seed["agreement"]["signed"], end=seed["agreement"]["initial_end"],
                               successor="미체결 가정", review="실제 체결 여부 미확인"),
                review="가상 검산용 검토 완료",
                assumptions=["체결일 재직, 협약 적용 대상, 예산 확보와 하반기 전체 근무를 가정합니다.",
                             "후속 협약이 체결되지 않았다고 가정해 12월 검산에 기존 협약을 사용합니다.",
                             "12월 내내 학기 중에 근무하고 근속 4급간을 인정받는다고 가정합니다. 방학 중 근속수당은 별도 검토 대상입니다.",
                             "보험별 기준액 300만 원과 항목별 10원 미만 버림은 이 사례의 가정입니다."],
                fingerprints=fingerprints)


def assess(seed, policy):
    """Return a safe status without leaking paths or trusting unverified metadata."""
    try:
        return _validated(seed, policy)
    except Hold as exc:
        reason = str(exc)
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError):
        reason = "산정 기준 자료를 읽을 수 없습니다. 설치 파일과 적용 기간을 확인하세요."
    return dict(ok=False, reason=reason, edition="미확정", version="확인 필요", insurance="확인 필요", profile="확인 필요",
                target="적용 대상 확인 필요", month="2026-12", period=dict(start="미확정", end="미확정"),
                agreement=dict(signed="미확정", end="미확정", successor="확인 필요", review="미확정"),
                review="검산 보류", assumptions=[], fingerprints=[])
