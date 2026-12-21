"""가상 계약의 일괄 접수 전 검사. 파일명과 선택 순서는 판정에 쓰지 않는다."""
from struct import error as StructError

import excelio


FILE_LIMIT = 2 * 1024 * 1024
TOTAL_LIMIT = 4 * 1024 * 1024
MAX_FILES = 4
_LABELS = {"ATTENDANCE": "근태표", "ALLOWANCE": "수당명세서"}


def inspect(raw_files):
    """화면용 요약과 검증 완료한 쌍을 분리한다. 저장하려면 전체 검사도 통과해야 한다."""
    view = {"ok": False, "files": [], "pairs": [], "errors": []}
    jobs = {}

    def error(message, index=0, contract=""):
        view["errors"].append({"index": index, "contract": contract, "message": message})

    if not isinstance(raw_files, (list, tuple)) or not 2 <= len(raw_files) <= MAX_FILES:
        error("근태표와 수당명세서를 한 쌍씩, 총 2개 또는 4개 선택하세요.")
        return view, jobs
    if len(raw_files) % 2:
        error("파일이 홀수입니다. 계약마다 근태표와 수당명세서가 한 부씩 필요합니다.")
    if sum(len(raw) for raw in raw_files if isinstance(raw, bytes)) > TOTAL_LIMIT:
        error("파일 크기 합계가 4 MiB를 넘습니다. 한 계약씩 나누어 선택하세요.")
        return view, jobs

    groups = {}
    ambiguous = set()
    for index, raw in enumerate(raw_files, 1):
        info = {"index": index, "contract": "", "kind": "", "month": "", "org": ""}
        view["files"].append(info)
        if not isinstance(raw, bytes) or not 0 < len(raw) <= FILE_LIMIT:
            error("비어 있지 않은 2 MiB 이하의 엑셀 파일을 선택하세요.", index)
            continue
        try:
            data = excelio.read_input(raw)
        except excelio.FormError as exc:
            error(str(exc), index)
            continue
        except (ValueError, LookupError, ArithmeticError, StructError):
            # 압축·숫자·문자 해석 오류는 내부 경로 또는 입력값을 포함할 수 있다.
            error("파일을 읽지 못했습니다. 원본 엑셀 서식을 확인하세요.", index)
            continue

        org, code, month, bundle, version, kind = data["meta"]
        if code not in ("A01", "C01"):
            error("계약 ID를 확인하세요. 가상 계약 A01과 C01을 지원합니다.", index)
            continue
        if (org, month, bundle, version) != ("S01", "2026-12", "B202612A", "DEMO-1"):
            error("기관·귀속월·묶음·서식판을 확인하세요. S01의 2026년 12월 서식이 필요합니다.", index, code)
            continue
        info.update(contract=code, kind=kind, month=month, org=org)
        group = groups.setdefault(code, {})
        if kind in group:
            first, original, _ = group[kind]
            reason = "동일한 파일" if original == raw else f"같은 계약의 {_LABELS[kind]}"
            error(f"{first}번과 중복입니다. {reason}은 한 부만 선택하세요.", index, code)
            ambiguous.add(code)
            continue
        group[kind] = (index, raw, data)

    for code, group in sorted(groups.items()):
        for kind, label in _LABELS.items():
            if kind not in group:
                error(f"같은 계약의 {label}가 빠졌습니다. 두 파일의 계약 ID를 확인하세요.", contract=code)
        if len(group) != 2 or code in ambiguous:
            continue
        att_index, att_raw, attendance = group["ATTENDANCE"]
        pay_index, pay_raw, allowance = group["ALLOWANCE"]
        try:
            parsed = excelio.join_inputs(attendance, allowance)
        except excelio.FormError as exc:
            error(str(exc), contract=code)
            continue
        view["pairs"].append({"contract": code, "attendance": att_index, "allowance": pay_index})
        jobs[code] = (att_raw, pay_raw, parsed)
    view["ok"] = not view["errors"] and len(jobs) * 2 == len(raw_files)
    return view, jobs
