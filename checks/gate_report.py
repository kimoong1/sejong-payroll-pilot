"""Check three isolated regression logs and write a supplementary review in Korean."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parents[1] / "src/sejong_next/docs/보안통제_검증표.csv"
SOURCE_HASH = "e5c93863f7aeea2e88a7655dd57132a78668bc7b10e8203e03df1aba6cd6f96f"
# Same canonical ordered list of 430 test IDs used by the baseline evidence.
TEST_HASH = "a67da530044cbf0127299d6207c021bed5ed8ad5a24cf7404862694e5ade44c1"
RUNS = (("사전", "사전시험.txt", 307), ("배포", "자동시험.txt", 308),
        ("빈 폴더 독립 추출", "빈폴더_재시험.txt", 308))
CASE = re.compile(r"(test_\w+) \((test_\w+\.\w+\.(test_\w+))\) \.\.\. ok", re.ASCII)

# These are cross-references only. Never edit the release decision or the signed-off template.
GATES = {
    "G01": ("기관 심사 건수와 결정이 임의로 바뀐 증빙을 거부합니다. 아래 검토 의뢰 초안을 준비했습니다.",
            "사업 유형, 의뢰 경로와 일정, 심사 의견에 따른 보완 사항을 결정합니다.",
            ["test_delivery40.DeliveryTests.test_declared_stage_and_institutional_decision"]),
    "G02": ("두 가상 직종의 자료를 대조하고 다른 학교에 부여한 권한을 거부합니다.",
            "원본, 계산 결과, 집계물, 백업과 처리 환경의 등급을 정하고 등급 간 이동을 검토합니다.",
            ["test_excel.TestExcelIO.test_pair_types_and_agreement_layout",
             "test_access37.TestBoundUsers.test_valid_grant_for_wrong_school_denied_even_when_directory_changed"]),
    "G03": ("지정 셀의 긴 식별번호 형태를 거부하고 낯선 입력 정보가 오류에 그대로 나타나지 않는지 확인했습니다. 모든 개인정보를 탐지하지는 못합니다.",
            "항목별 사용 근거, 최소 범위, 보관·파기 시점 및 영향평가 필요 여부를 검토합니다.",
            ["test_excel_edges.TestExcelEdges.test_identifiers_are_rejected_in_text_and_number_cells",
             "test_intake.TestIntake.test_unknown_metadata_is_never_echoed_even_when_both_files_agree"]),
    "G04": ("같은 PC의 127.0.0.1에서만 수신하고 잘못된 호스트, 다른 출처와 요청 확인값 불일치를 거부합니다.",
            "실제 망 구성과 내보내기·반입 경로별 허용 및 차단 정책을 결정합니다.",
            ["test_http.TestHTTP.test_loopback_host_and_headers", "test_http.TestHTTP.test_origin_and_csrf"]),
    "G05": ("작성자 본인의 승인 시도와 권한을 회수한 세션의 재사용을 차단합니다.",
            "기관 계정과 관리자 다중 인증을 연결하고 학교 간 접근 제한, 전출·퇴직 시 회수를 시험합니다.",
            ["test_access37.TestBoundUsers.test_author_cannot_approve_even_with_valid_new_role_and_same_request",
             "test_sessions37.TestSessions37.test_entitlement_removed_during_session_does_not_revive"]),
    "G06": ("브라우저의 다른 사이트 연결과 화면 삽입을 제한합니다. 자동 접속용 일회성 코드의 만료와 재사용 차단을 확인했습니다. 로컬 연결은 HTTP입니다.",
            "공용 운영 전 서버 구성, 허용 단말, 보안 업데이트, TLS 인증서 검증과 갱신을 확인합니다.",
            ["test_http.TestHTTP.test_loopback_host_and_headers", "test_desktop.TestDesktop.test_desktop_ticket_expiry",
             "test_desktop.TestDesktop.test_desktop_single_use_concurrent"]),
    "G07": ("**P80 설치판에 적용**. 원장과 복구 사본은 Windows 사용자 단위 DPAPI로 보호합니다. 무결성 키와 추가 보호값은 Windows 자격 증명 관리자에 분리했습니다. XLSX 12종에 열기 암호를 적용했습니다. 운영용 키 서버와 한글·증빙 ZIP의 암호화는 별도입니다.",
            "운영 키 보관과 접근 감사를 정하고 교체·폐기·복구, 반출 파일 보호와 검증필 모듈 적용 여부를 확인합니다.",
            ["test_maintenance.TestMaintenance.test_restore_both_contracts_no_key_copy_no_change",
             "test_maintenance.TestMaintenance.test_wrong_key_or_broken_request_seal_blocks_capture"]),
    "G08": ("엑셀의 매크로·추가 실행 자료와 한글 서식의 스크립트·첨부물 등 비허용 구조를 거부합니다.",
            "승인 단말, 이동식 매체, 동기화 제한 및 악성 파일 검사·격리·복구 절차를 시험합니다.",
            ["test_excel_edges.TestExcelEdges.test_macro_container_and_extra_binary_are_blocked",
             "test_hwpx.TestHwpx.test_script_attachments_unknown_parts_and_ambiguous_names"]),
    "G09": ("**P80 설치판에 적용**. 원장 밖의 Windows 응용 프로그램 로그 및 자격 증명에 저장한 최신 세대와 대조합니다. 기존 파일 두 개의 동시 복원과 모의 과거 기록 재사용을 차단했습니다. 같은 PC 전체를 함께 되돌리는 경우에는 별도 관제 서버가 필요합니다.",
            "별도 보호 장소에 감사 기록을 보관하고 시각 동기화, 변경 경보와 사고 대응을 훈련합니다.",
            ["test_ledger.TestLedger.test_event_guard_and_invalid_chain_fail_closed",
             "test_recovery38.TestRecovery38.test_previous_matched_pair_demonstrates_same_machine_limit"]),
    "G10": ("동시 승인, 승인 중 실패 시 원장과 기준 사본의 동시 복구, 손상된 백업의 덮어쓰기 방지를 확인했습니다.",
            "실제 부하 기준으로 허용 복구 시간과 자료 손실 범위를 정하고 복원 후 금액·거래 내역을 대조합니다.",
            ["test_recovery38.TestRecovery38.test_failed_approval_rolls_back_both_current_and_reference",
             "test_recovery38.TestRecovery38.test_concurrent_approvals_publish_both_heads_and_latest_audit",
             "test_maintenance.TestMaintenance.test_damaged_archive_does_not_replace_current_ledger"]),
    "G11": ("누락·중복된 항목이나 시험만으로 심사를 통과한 것으로 바뀐 증빙을 거부합니다.",
            "미비점별 담당자와 기한, 재시험 결과, 허용 범위와 재검토일을 기록하고 도입 여부를 결정합니다.",
            ["test_delivery40.DeliveryTests.test_no_control_gaps_duplicates_or_automatic_approval",
             "test_evidence39.TestEvidence.test_reports_only_mapped_results_and_preserves_decisions"]),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def parse_log(data, count):
    lines = [line for line in data.decode("utf-8-sig").splitlines() if line]
    require(len(lines) == 435 and lines[0] == f"배포 파일 {count}개 SHA-256 대조 완료"
            and lines[-4] == "-" * 70 and lines[-2:] == ["OK", "시험 결과 정상"]
            and re.fullmatch(r"Ran 430 tests in [0-9]+\.[0-9]+s", lines[-3]), "시험 머리말 또는 요약 불일치")
    ids = set()
    for line in lines[1:-4]:
        m = CASE.fullmatch(line)
        require(m and m[1] == m[3] and m[2] not in ids, "중복, 미통과 또는 형식 오류")
        ids.add(m[2])
    digest = sha(json.dumps(sorted(ids), separators=(",", ":")).encode())
    require(len(ids) == 430 and digest == TEST_HASH, "기준 시험 목록과 불일치")
    return ids


def report(pack):
    source = SOURCE.read_bytes()
    require(sha(source) == SOURCE_HASH, "검토 원본 지문 불일치")
    rows = [r for r in csv.DictReader(io.StringIO(source.decode("utf-8-sig"))) if r["내부 번호"].startswith("G")]
    require([r["내부 번호"] for r in rows] == list(GATES) and all(r["판정"] == "심사 전" for r in rows),
            "검토 대상 또는 판정 불일치")
    expected = {case for _, _, cases in GATES.values() for case in cases}
    logs = []
    baseline = None
    for label, filename, n in RUNS:
        data = (pack / filename).read_bytes()
        ids = parse_log(data, n)
        require(baseline is None or ids == baseline, "실행 간 시험 목록 차이")
        require(expected <= ids, "심사 참고 시험 누락")
        baseline = ids
        logs.append(f"| {label} | {filename} | 430건 | `{sha(data)}` |")

    lines = [
        "# 급여검산 시범판 보안 검토 11건",
        "",
        "**기관 심사 전 11건 · 실자료 및 공용망 전환 보류**",
        "",
        f"가상자료로 같은 430개 시험을 세 차례 통과했습니다. 이 중 {len(expected)}개를 아래 항목에 연결했습니다. "
        "시험은 기능과 한계를 확인하는 근거입니다. 기관의 판단과 승인 상태는 바뀌지 않습니다.",
        "",
        "G07과 G09는 설치판에서 구현하고 [별도 보안 시험](검증기록.md)으로 확인했습니다. 아래 430건은 기존 저장 방식의 한계 재현을 포함한 공통 시험입니다. "
        "가상 학교 한 곳에서 확인한 범위를 실제 학교에 그대로 적용할 수 없습니다.",
        "",
        "## 항목별 확인 결과와 후속 조치",
    ]
    for row in rows:
        key = row["내부 번호"]
        observed, action, cases = GATES[key]
        lines.extend(["", f"### {key}  {row['위험·검증 주제']}", "",
                      observed, "", f"- **{row['담당 역할']}**  {action}",
                      f"- **남길 자료**  {row['남길 증빙']}"])
    lines.extend(["", "## 검토 의뢰 초안과 자료 범위", "",
        "**G01 검토 의뢰 초안**  세종 교육공무직 급여검산 시범판의 업무 적용 가능성을 검토해 주시기 바랍니다. "
        "현재 범위는 단일 PC에서 가상 근태와 수당을 대조하는 작업입니다. 적용할 검토 절차, 제출 서류와 담당 부서, 보완 기한을 알려 주시기 바랍니다. "
        "아래 흐름과 항목별 시험 결과를 첨부합니다. 이 초안은 발송하지 않았습니다.", "",
        "**G02 자료 흐름**  가상 학교 S01의 2026년 12월 사무행정실무원 A01과 조리실무사 C01을 사용합니다. "
        "근태표와 수당명세서 → 같은 PC의 브라우저와 검산 프로그램 → 로컬 원장과 검토 기록 → 결과 파일·백업 순으로 관리합니다. "
        "공개 예시에는 합성자료만 사용하고 원장, 백업, 접속 코드, 키와 업로드 경로는 제외합니다.", "",
        "**G03 최소 항목 초안**", "",
        "| 용도 | 예시에 필요한 항목 | 예시에서 제외 |", "|---|---|---|",
        "| 두 서식 연결 | 가상 학교·계약 코드, 귀속월, 직종 | 실명, 실제 사번, 주민등록번호 |",
        "| 근태 대조 | 날짜, 시간, 근무·휴가 구분 | 진단명, 개인 사유 원문 |",
        "| 금액 비교 | 합성 수당과 보험 금액, 차액 | 계좌, 실급여, 실제 고지 자료 |",
        "| 변경 확인 | 가상 역할, 판 번호와 처리 기록 | 실제 사용자 계정 및 인증 정보 |", "",
        "## 시험 증빙", "",
        "입력한 세 시험 기록의 목록과 통과 여부를 대조했습니다. 기록 자체로 실행 환경이나 배포본의 출처까지 확인할 수는 없습니다.", "",
        "| 구분 | 기록 | 통과 | 기록의 SHA-256 |", "|---|---|---:|---|", *logs, "",
        "<details><summary>항목별로 대조한 시험 이름 보기</summary>", ""])
    for key, (_, _, cases) in GATES.items():
        lines.extend(f"- {key}  `{test}`" for test in cases)
    lines.extend(["", "</details>", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        require(args.output.suffix.lower() == ".md" and not args.output.is_symlink(), "새 보고서의 .md 경로를 지정하세요.")
        content = report(args.pack)
        with args.output.open("x", encoding="utf-8", newline="\n") as output:
            output.write(content)
    except FileExistsError:
        parser.error("기존 보고서는 덮어쓰지 않습니다. 새 파일명을 지정하세요.")
    except (OSError, UnicodeError, csv.Error):
        parser.error("시험 기록과 검토 원본, 출력 경로 및 문자 인코딩을 확인하세요.")
    except ValueError as exc:
        parser.error(str(exc))
    print("430 × 3 확인, 기관 심사 전 11건 유지")


if __name__ == "__main__":
    main()
