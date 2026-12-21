"""계약별 시범 마감 판정. 원장의 승인·미결 구분과 지급일 정산 결과만 읽는다."""
ORG="S01"
MONTH="2026-12"
CODES=("A01","C01")
LABELS={"data":"입력 자료","basis":"산정 근거","approval":"검산 승인",
        "notice":"보험 고지","correction":"미결 정정","settlement":"지급일 정산"}


def settlement_summary(report,code,bid,revision):
    """Do not treat a future review, or reported paid amount, as a payment."""
    if (report["contract"]!=code or report["month"]!=MONTH or report["id"]!=bid
            or report["revision"]!=revision or report["readOnly"] is not True
            or report["paymentDate"] is not None or report["payday"]!="2026-12-17"
            or report["reviewDate"]!="2026-12-31"):
        raise ValueError("정산 기준판과 검토일을 확인하세요.")
    amounts=[report[k] for k in ("onDate","after","review","reportedPaid")]
    if any(type(n) is not int or n<0 for n in amounts) or sum(amounts[:2])!=amounts[2]:
        raise ValueError("정산 대상 합계를 확인하세요.")
    days=[d for d in report["days"] if d["category"] in ("ON_DATE","AFTER")]
    if (len({d["date"] for d in days})!=len(days)
            or any(d["reviewDate"]!=report["reviewDate"] or d["date"][:7]!=MONTH
                   or d["date"]<report["payday"] or (d["category"]=="ON_DATE")!=(d["date"]==report["payday"])
                   or type(d["amount"]) is not int or d["amount"]<0 for d in days)
            or any(sum(d["amount"] for d in days if d["category"]==k)!=subtotal
                   for k,subtotal in zip(("ON_DATE","AFTER"),amounts))):
        raise ValueError("근무일과 정산 합계를 확인하세요.")
    return dict(days=len(days),**{k:report[k] for k in (
        "payday","reviewDate","onDate","after","review","reportedPaid","paymentDate")})


def contract_row(code,job,rev,bid,latest,active,closed,basis_ok,calculation_ok,live,notices,post):
    """Missing evidence is a hold. The latest approval alone supplies the review amount."""
    approved=bid is not None
    pending=active is not None and active!=bid
    if (code not in CODES or approved!=(rev>0) or (closed and (pending or not approved))
            or (post is not None and (not approved or not basis_ok or not calculation_ok))):
        raise ValueError("계약과 승인 상태를 확인하세요.")
    checks=[]
    def add(code,level,detail):
        checks.append(dict(code=code,label=LABELS[code],level=level,detail=detail))

    missing=[]
    differences=[]
    if live is not None:
        for row in live["insurance"]:
            for side,label in (("employee","본인"),("employer","기관")):
                amount=row["notice_"+side]
                if amount is None:
                    missing.append(row["label"]+" "+label)
                elif amount!=row[side]:
                    differences.append(row["label"]+" "+label)
    if active is None:
        add("data","block","근태표와 수당명세서를 처음 접수하세요.")
    elif missing:
        add("data","block",f"고지액 누락 {len(missing)}칸 · {missing[0]}부터 확인하세요.")
    elif live is None:
        add("data","wait","근거 확인 후 입력 자료를 다시 검산합니다.")
    elif live["issues"]:
        add("data","block",f'미해결 {len(live["issues"])}건 · {live["issues"][0]}')
    else:
        add("data","ok","근태·지급 명세와 보험 고지 입력을 확인했습니다.")

    if not basis_ok:
        add("basis","block","근거 미확정 · 산정 기준에서 적용 범위와 자료를 확인하세요.")
    elif not calculation_ok:
        add("basis","block","검산판 또는 정산 근거를 재현할 수 없습니다. 기준을 확인하세요.")
    else:
        add("basis","ok","가상 기준 확인 · 후속 협약 미체결 등은 가정입니다.")

    if approved:
        add("approval","ok",f"승인 {rev}판 · 검산 #{bid}")
    elif pending:
        add("approval","block",f"검산 #{active}의 보류 사유를 확인하세요." if live and live["issues"]
            else f"검산 #{active}의 첫 승인이 필요합니다.")
    else:
        add("approval","wait","자료 접수 후 별도 승인합니다.")

    mismatch=notices["mismatch"]
    if mismatch:
        add("notice","block",f"당월 고지 차이 {len(mismatch)}종 · {mismatch[0]} 통지 이력을 확인하세요.")
    elif missing or differences:
        add("notice","block",f"고지 누락 {len(missing)}칸 · 차이 {len(differences)}칸. 본인·기관을 대조하세요.")
    elif live is None:
        add("notice","wait","검산 가능한 고지 자료를 기다립니다.")
    elif not approved:
        add("notice","ok","입력 고지액 일치 · 첫 승인 후 통지 이력을 대조합니다.")
    elif notices["retroEmployee"] or notices["retroEmployer"]:
        add("notice","review","당월 일치 · 이전 달 소급분은 고지 이력에서 별도로 확인하세요.")
    else:
        add("notice","ok","당월 고지와 승인판이 일치합니다.")

    if approved and pending:
        add("correction","block",f"검산 #{active} 정정안이 미결입니다. 검토 후 승인·반려 또는 철회하세요.")
    else:
        add("correction","ok" if approved else "wait",
            "처리할 정정안이 없습니다." if approved else "첫 승인 이후 확인합니다.")

    if not approved:
        add("settlement","wait","승인판이 생기면 정기일 당일과 이후 근무를 대조합니다.")
    elif post is None:
        add("settlement","block","승인판의 지급일 정산표를 확인할 수 없습니다.")
    elif post["review"] or post["reportedPaid"]:
        detail=f'12월 31일 검토 · 정기일 당일과 이후 {post["days"]}일, {post["review"]:,}원'
        if post["reportedPaid"]:
            detail+=f' · 기지급 {post["reportedPaid"]:,}원 별도'
        add("settlement","review",detail)
    else:
        add("settlement","ok","정기일 당일과 이후에 검토할 수당이 없습니다.")

    ready=(approved and not closed and not pending and post is not None
           and all(item["level"] in ("ok","review") for item in checks))
    state="closed" if closed else ("ready" if ready else "blocked")
    return dict(contract=code,job=job,revision=rev,batch=bid,cursor=latest,closed=closed,
                state=state,canClose=ready,checks=checks,post=post,snapshot=None)


def summarize(rows):
    if tuple(row["contract"] for row in rows)!=CODES:
        raise ValueError("점검 계약이 일치하지 않습니다.")
    totals={key:sum(row["state"]==key for row in rows) for key in ("ready","blocked","closed")}
    reviews=[row["post"]["review"] for row in rows if row["post"] is not None]
    totals.update(review=sum(reviews),reviewContracts=sum(n>0 for n in reviews))
    return dict(org=ORG,month=MONTH,realPay=False,rows=rows,totals=totals)
