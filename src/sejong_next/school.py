"""가상 학교 월별 승인 집계. 입력의 한 행은 한 계약의 현재 상태다."""

ORG = "S01"
MONTH = "2026-12"
CONTRACTS = ("A01", "C01")
MONEY = ("total", "employee", "employer", "cost")
NOTES = (
    "공제 전 금액과 보험 부담은 계약별 최신 검산 승인판만 합산합니다.",
    "미결은 보류를 포함한 현재 미승인 검산입니다. 고지 차이는 별도로 셉니다.",
    "2025년 협약 적용과 후속 협약 미체결, 보험 기준액 300만 원을 가정합니다.",
)


def contract_row(code, job, revision, batch, approved, closed, pending_id, issues, notice):
    """미결 건은 번호·보류 사유 수만 받는다. 금액 출처는 승인 결과 한 건이다."""
    included = batch is not None
    pending = pending_id is not None
    missing = not included and not pending
    held = pending and (issues > 0 or notice > 0)
    if (included != (revision > 0) or included != (approved is not None)
            or (closed and (pending or not included)) or (issues and not pending)
            or (pending and included and pending_id <= batch)
            or (notice and not included)):
        raise ValueError("승인판과 현재 검산의 연결이 맞지 않습니다.")
    if included:
        if (approved["issues"] or approved["diff"] or approved["real_payroll_enabled"] is not False
                or any(type(approved[key]) is not int or approved[key] < 0 for key in MONEY[:3])):
            raise ValueError("승인 합계와 가상 기준을 다시 확인하세요.")
        total, employee, employer = (approved[key] for key in MONEY[:3])
    else:
        total = employee = employer = 0

    if missing:
        state, reason = "미접수", "근태표와 수당명세서를 접수하세요."
    elif pending:
        state = ("정정" if included else "검산") + (" 보류" if held else " 대기")
        reason = f"승인 {revision}판 유지" if included else "첫 승인 전으로 합계 제외"
        if issues:
            reason += f" · 확인 {issues}건"
    elif closed:
        state, reason = "마감", f"승인 {revision}판으로 마감"
    else:
        state, reason = "승인", f"승인 {revision}판 반영"
    if notice:
        if not pending:
            state = "고지 확인"
        reason += f" · 고지 차이 {notice}종"
    return dict(contract=code, job=job, revision=revision, batch=batch, included=included,
                closed=closed, missing=missing, pending=pending, pendingId=pending_id,
                held=held, notice=notice, state=state, reason=reason, total=total,
                employee=employee, employer=employer, cost=total+employer)


def summarize(rows):
    if tuple(r["contract"] for r in rows) != CONTRACTS:
        raise ValueError("집계 대상과 순서를 확인하세요.")
    totals = {key:sum(r[key] for r in rows if r["included"]) for key in MONEY}
    totals.update(contracts=len(rows), approved=sum(r["included"] for r in rows),
                  notice=sum(r["notice"] > 0 for r in rows))
    for key in ("pending", "held", "missing", "closed"):
        totals[key] = sum(r[key] for r in rows)
    return dict(org=ORG, month=MONTH, rows=rows, totals=totals, notes=list(NOTES))
