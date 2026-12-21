"""Read-only differences between a signed batch and its own approved base.

Return only editable facts and numeric effects. Never expose entire source
records, filenames, request identities, secrets, or signed field metadata.
"""
from __future__ import annotations

_COMPARE=(
    ("실제기록","근태","기록ID",("시작일시","종료일시"),"일시"),
    ("지급항목","수당","지급행ID",("명세액","기지급액"),"원"),
    ("보험고지","보험","고지ID",("본인고지액","기관고지액"),"원"),
)

def _label(group, row):
    if group=="근태":
        return row["시작일시"][:10]+" · "+row["구간종류"]
    return row["항목명"] if group=="수당" else row["보험명"]

def _index(rows,key):
    records={r[key]:r for r in rows}
    if len(records)!=len(rows):
        raise ValueError("비교 자료의 행 번호가 중복됩니다.")
    return records

def input_changes(before, after):
    """Match stable IDs, not Excel row numbers. A missing notice is not zero."""
    if before["meta"]!=after["meta"]:
        raise ValueError("비교 자료의 계약 또는 기간이 다릅니다.")
    for table,group,key,fields,unit in _COMPARE:
        prior,latest=(_index(records[table],key) for records in (before,after))
        for rid in sorted(set(prior)|set(latest)):
            old,new=prior.get(rid),latest.get(rid)
            row=dict(group=group,key=rid,label=_label(group,old or new))
            if old is None or new is None:
                if group!="보험":
                    raise ValueError("필수 비교 행이 없습니다.")
                yield dict(**row,field="고지 행",unit="행",before=int(old is not None),after=int(new is not None))
            for field in fields:
                a,b=(record[field] if record is not None else None for record in (old,new))
                if a!=b:
                    yield dict(**row,field=field,unit=unit,before=a,after=b)

def effects(before, after):
    """Show net change and line changes separately, including offsetting edits."""
    def line(label,a,b,unit="원"):
        if type(a) is not int or type(b) is not int:
            raise ValueError("비교 금액을 확인하세요.")
        return dict(label=label,before=a,after=b,delta=b-a,unit=unit)
    for key,label,unit in (
        ("total","지급 항목 합계","원"),("minutes","실근로","분"),
        ("declared","명세 합계","원"),("diff","산출액과 명세 차이","원"),
        ("balance","기지급액 차감 후 잔액","원"),("employee","보험 본인 추정","원"),
        ("employer","보험 기관 추정","원")):
        a,b=before[key],after[key]
        if key=="total" or a!=b:
            yield line(label,a,b,unit)
    old,new=(_index(r["items"],"id") for r in (before,after))
    if old.keys()!=new.keys():
        raise ValueError("비교할 지급 항목이 다릅니다.")
    for rid in sorted(old):
        a,b=old[rid],new[rid]
        if a["code"]!=b["code"]:
            raise ValueError("지급항목 코드가 다릅니다.")
        for name,suffix in (("amount","산출액"),("diff","명세 차이")):
            if a[name]!=b[name]:
                yield line(b["label"]+" · "+suffix,a[name],b[name])

def compare(base, old_facts, new_facts, old_result, new_result):
    return dict(base=base, inputs=list(input_changes(old_facts,new_facts)),
                effects=list(effects(old_result,new_result)))
