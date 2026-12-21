"""P80 synthetic A01 round trip. Requires Windows, Excel and the QA-only COM helper.

python -I -B qa80.py --exe <application.exe> --helper <Excel80Qa.exe>
No installed instance, production paths, workbook arguments or persistent credentials.
"""
import argparse
import base64
from contextlib import closing, contextmanager
import hashlib
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import string
import subprocess
import tempfile
from threading import Thread
from uuid import uuid4


class Failure(Exception):
    """Only fixed stage names and numeric status codes may reach stdout."""


def check(condition, stage):
    if not condition:
        raise Failure(stage)


def password():
    # Excel SaveAs accepts a maximum of 15 characters on some installations.
    chars = string.ascii_letters + string.digits
    return "K3#p" + "".join(secrets.choice(chars) for _ in range(11))


@contextmanager
def sandbox(executable, root):
    target = root / "pilot.exe"
    shutil.copyfile(executable, target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    check(digest == hashlib.sha256(executable.read_bytes()).hexdigest(), "executable-copy")
    env = dict(os.environ, TEMP=str(root), TMP=str(root))
    with subprocess.Popen([str(target), "--self-test"], cwd=root, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        lines = []
        worker = Thread(target=lambda: lines.append(proc.stdout.readline(4096)), daemon=True)
        worker.start()
        try:
            worker.join(75)
            check(lines and lines[0], "self-test-startup")
            info = json.loads(lines[0])
            origin, _, ticket = info["launch"].partition("/#launch=")
            check(re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", origin), "self-test-address")
            check(re.fullmatch("[a-f0-9]{64}", ticket), "self-test-ticket")
            check(re.fullmatch("[0-9]{8}", info["approver"]), "self-test-role")
            yield origin, ticket, info["approver"], digest
        finally:
            if proc.poll() is None:
                try:
                    proc.communicate(b"STOP\n", timeout=45)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise Failure("self-test-stop-timeout")
            check(proc.returncode == 0, "self-test-stop")


def vault(root):
    homes = list(root.glob("SejongCheck-*/instance"))
    check(len(homes) == 1 and homes[0].resolve().parent.parent == root, "isolated-instance")
    home = homes[0]
    check({p.name for p in home.iterdir()} == {"vault.lock", "ledger.p78", "recovery.p78"},
          "vault-no-plaintext-files")
    data = (home / "ledger.p78").read_bytes()
    check(data and data == (home / "recovery.p78").read_bytes() and b"SQLite format 3" not in data,
          "vault-recovery-copy")
    return hashlib.sha256(data).digest()


def protected(data, stage):
    check(data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")) and
          all(key.encode("utf-16le") in data for key in ("EncryptedPackage", "EncryptionInfo")),
          stage + "-office-container")


def excel(helper, root, key, mode, *paths):
    result = subprocess.run([str(helper), mode, *map(str, paths)], input=(key + "\n").encode(),
                            cwd=root, env=dict(os.environ, TEMP=str(root), TMP=str(root)),
                            capture_output=True, timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        # Do not expose paths, Office messages, passwords or generic helper output.
        match = re.fullmatch(rb"QA stopped during ([A-Za-z0-9._-]{1,40}) \([A-Za-z0-9.]+, ([A-F0-9]{8})\)\s*",
                             result.stderr)
        code = str(result.returncode) if not match else match[1].decode() + "-" + match[2].decode()
        raise Failure("excel-" + mode + "-" + code)
    info = json.loads(result.stdout)
    check(info["ok"] and info["hasPassword"] and info["mode"] == mode and
          re.fullmatch(r"\d+(\.\d+)*", info["excel"]), "excel-" + mode)
    if mode == "edit":
        check(info["saved"] and info["reopened"] and info["end"] == "2026-12-07T19:00" and
              (info["e15"], info["e16"]) == (26609, 13305), "excel-edited-cells")
    else:
        check([info[k] for k in ("minutes", "gross", "difference", "employee", "employer")] ==
              [10620, 3284585, 0, 291520, 345820], "excel-report-cells")
    return info["excel"]


def command(base, **values):
    return dict(contract="A01", base=base, request=uuid4().hex, **values)


def inspect_row(row, corrected, approved):
    check(row["contract"] == "A01" and row["base"] == int(corrected), "history-contract")
    if approved:
        check(row["revision"] == int(corrected) + 1 and row["submittedBy"] and
              row["approvedBy"] and row["submittedBy"] != row["approvedBy"], "independent-approval")
    else:
        check(row["eligible"] and not row["revision"] and not row["approvedBy"], "pending-review")
    data = row["result"]
    total, minutes = (3284585, 10620) if corrected else (3274607, 10590)
    check(not data["issues"] and (data["total"], data["declared"], data["minutes"], data["diff"]) ==
          (total, total, minutes, 0), "history-pay-and-time")
    if not corrected:
        check(row["changes"] is None, "original-unchanged")
        return
    check((data["employee"], data["employer"]) == (291520, 345820), "insurance")
    changes = row["changes"]
    inputs = {i["key"]: (i["before"], i["after"]) for i in changes["inputs"]}
    check(len(changes["inputs"]) == 3 and inputs == {
        "E1207-05": ("2026-12-07T18:30", "2026-12-07T19:00"),
        "L05": (19957, 26609), "L06": (9979, 13305)}, "history-three-inputs")
    effects = {i["label"]: i["delta"] for i in changes["effects"]}
    check(effects["지급 항목 합계"] == effects["명세 합계"] == 9978 and
          effects["실근로"] == 30, "history-change-effects")


def verify(executable, helper, root):
    routes = ("attendance", "allowance", "edit", "report", "notice-export", "compare-export",
              "rounding-export", "settlement-export", "leave-export", "weekly-export",
              "school-export", "closing-export")
    keys = {name: password() for name in routes}
    edit_key, report_key, wrong_key = keys["edit"], keys["report"], password()
    check(len(set(keys.values()) | {wrong_key}) == len(routes) + 1, "fresh-passwords")
    exported = set()
    with sandbox(executable, root) as (origin, ticket, pin, digest):
        def request(op, data=None, session=None, *, expected=(200,), download=False):
            body, headers = None, {}
            if data is not None:
                body = json.dumps(data).encode()
                headers.update({"Origin": origin, "Content-Type": "application/json"})
            if session:
                headers["Cookie"] = session[0]
                if body is not None and session[1]:
                    headers["X-CSRF-Token"] = session[1]
            with closing(HTTPConnection("127.0.0.1", int(origin.rsplit(":", 1)[1]), timeout=90)) as conn:
                conn.request("POST" if body else "GET", "/api/" + op, body, headers)
                response = conn.getresponse()
                content, h = response.read(), response.headers
                check(response.status in expected, op + "-http-" + str(response.status))
                check(h.get("Cache-Control") == "no-store", op + "-no-cache")
                check(all(k.encode() not in content for k in (*keys.values(), wrong_key)),
                      op + "-secret-echo")
                if download:
                    check(h.get_content_type() == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                          and h.get("Content-Disposition", "").startswith("attachment;"), op + "-attachment")
                    protected(content, op)
                    exported.add(op)
                    return content
                check(h.get_content_type() == "application/json", op + "-json")
                result = json.loads(content)
                if response.status != 200:
                    check(result.get("error") and not h.get("Content-Disposition"), op + "-rejection")
                    return response.status
                if op in ("launch", "login"):
                    cookie = SimpleCookie(h["Set-Cookie"])
                    check(len(cookie) == 1, "session-cookie")
                    item = next(iter(cookie.values()))
                    check(item["httponly"] and item["samesite"].lower() == "strict" and item["path"] == "/"
                          and not item["domain"] and not item["expires"] and item.value and result["csrf"],
                          "session-properties")
                    return item.key + "=" + item.value, result["csrf"]
                return result

        def state(session, role, revision, batch, ids):
            data = request("status", session=session)
            check(data["role"] == role and data["csrf"] == session[1], "session-role")
            check(data["release"]["status"] == "verified", "release")
            check(data["integrity"] and data["recovery"]["state"] == "match" and
                  data["vault78"] == {"checked": True, "auditCount": data["count"]}, "integrity-audit")
            check(set(data["profiles"]) == {"A01", "C01"} and not data["profiles"]["C01"]["revision"],
                  "fixture-scope")
            profile = data["profiles"]["A01"]
            check((profile["revision"], profile["batch"]) == (revision, batch) and
                  [r["id"] for r in data["history"]] == ids, "approved-head-and-history")
            return data

        request("status", expected=(401,))
        editor = request("launch", {"ticket": ticket})
        approver = request("login", {"role": "approver", "pin": pin})
        check(editor[0] != approver[0] and editor[1] != approver[1], "independent-sessions")
        state(editor, "editor", 0, None, [])
        state(approver, "approver", 0, None, [])
        # Exercise the same two encrypted template downloads and paired upload as the UI.
        pair, pair_keys = {}, {}
        for name in ("attendance", "allowance"):
            pair_keys[name] = keys[name]
            raw = request(name, dict(contract="A01", xlsxPassword=keys[name]), editor, download=True)
            pair[name] = base64.b64encode(raw).decode("ascii")
        request("upload", command(0, **pair, xlsxPasswords=pair_keys), (editor[0], None), expected=(403,))
        pair_missing = request("upload", command(0, **pair), editor, expected=(400,))
        pair_wrong = request("upload", command(0, **pair, xlsxPasswords=dict(pair_keys, allowance=wrong_key)),
                             editor, expected=(400,))
        state(editor, "editor", 0, None, [])
        first = request("upload", command(0, **pair, xlsxPasswords=pair_keys), editor)["id"]
        request("approve", command(0, id=first), editor, expected=(403,))
        inspect_row(state(approver, "approver", 0, None, [first])["history"][0], False, False)
        request("approve", command(0, id=first, cursor=first), approver)
        approved = state(editor, "editor", 1, first, [first])
        original = approved["history"][0]
        check(original["origin"] == "엑셀 접수", "encrypted-pair-origin")
        inspect_row(original, False, True)
        baseline = vault(root)

        # Verify the remaining export envelopes. Only edit and report are opened in Excel.
        query = dict(contract="A01", id=first, revision=1)
        extra = {
            "notice-export": dict(contract="A01"),
            "compare-export": dict(query, scenario="SIM-MEAL-01"),
            "rounding-export": dict(query, method="CEIL"),
            "settlement-export": query,
            "weekly-export": query,
            "leave-export": dict(contract="A01"),
            "school-export": dict(snapshot=approved["school"]["snapshot"]),
            "closing-export": dict(snapshot=approved["closing"]["snapshot"]),
        }
        for op, parameters in extra.items():
            request(op, dict(parameters, xlsxPassword=keys[op]), editor, download=True)
        check(state(editor, "editor", 1, first, [first])["history"][0] == original,
              "exports-preserved-approval")

        edit = dict(contract="A01", base=1, cursor=first, id=first)
        missing = request("edit", edit, editor, expected=(400, 422))
        edit["xlsxPassword"] = edit_key
        request("edit", edit, approver, expected=(403,))
        issued = root / "issued.xlsx"
        returned = root / "returned.xlsx"
        issued.write_bytes(request("edit", edit, editor, download=True))
        version = excel(helper, root, edit_key, "edit", issued, returned)
        encrypted = returned.read_bytes()
        protected(encrypted, "excel-saved")
        check(issued.read_bytes() != encrypted, "new-excel-file")
        workbook = base64.b64encode(encrypted).decode("ascii")

        def correction(key):
            return command(1, cursor=first, reason="시간과 명세 정정", workbook=workbook,
                           xlsxPasswords={"workbook": key})

        no_key = command(1, cursor=first, reason="시간과 명세 정정", workbook=workbook)
        correct_missing = request("correct", no_key, editor, expected=(400,))
        wrong = request("correct", correction(wrong_key), editor, expected=(400, 422))
        check(state(editor, "editor", 1, first, [first])["history"][0] == original,
              "wrong-password-original")
        second = request("correct", correction(edit_key), editor)["id"]
        check(second != first, "new-correction-id")
        request("correct", correction(edit_key), editor, expected=(409,))
        pending = state(approver, "approver", 1, first, [second, first])
        inspect_row(pending["history"][0], True, False)
        request("approve", command(1, id=second, cursor=second), approver)
        final = state(editor, "editor", 2, second, [second, first])
        current, previous = final["history"]
        inspect_row(previous, False, True)
        check(previous["result"] == original["result"], "unchanged-first-calculation")
        inspect_row(current, True, True)
        report = root / "report.xlsx"
        report.write_bytes(request("report", dict(contract="A01", id=second, xlsxPassword=report_key),
                                   editor, download=True))
        check(excel(helper, root, report_key, "report", report) == version, "same-excel-version")
        check(len(exported) == 12 and exported == set(routes), "all-encrypted-export-envelopes")
        final_review = state(approver, "approver", 2, second, [second, first])
        check(final_review["history"] == final["history"] and final_review["count"] > final["count"],
              "reviewer-history-export-audit")
        check(vault(root) != baseline, "changed-vault-image")
        for session in (editor, approver):
            request("logout", {}, session)
            request("status", session=session, expected=(401,))

    return dict(ok=True, executableSHA256=digest, mode="self-test", contract="A01",
                release=final_review["release"]["status"], pending=final_review["release"]["pending"],
                excel=version, excelEditedSavedReopened=True, encryptedOfficeFiles=len(exported) + 1,
                encryptedExportCount=len(exported), encryptedExportRoutes=sorted(exported),
                encryptedTemplatePairUploaded=True, pairMissingPasswordHTTP=pair_missing,
                pairWrongPasswordHTTP=pair_wrong, correctionMissingPasswordHTTP=correct_missing,
                excelReportVerified=True, initialRevision=1, finalRevision=2, changedInputs=3,
                minutes=[10590, 10620], gross=[3274607, 3284585], difference=0,
                employee=291520, employer=345820, missingPasswordHTTP=missing, wrongPasswordHTTP=wrong,
                rejectedImportPreservedHead=True, replayRejected=True, rolesSeparated=True,
                csrfRequired=True, protectedVaultCopiesMatch=True, auditCount=final_review["count"],
                shutdown=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--helper", required=True, type=Path)
    args = parser.parse_args()
    try:
        exe, helper = args.exe.resolve(strict=True), args.helper.resolve(strict=True)
        check(os.name == "nt" and exe.is_file() and helper.is_file() and exe != helper, "windows-binaries")
        with tempfile.TemporaryDirectory(prefix="sj80-") as work:
            result = verify(exe, helper, Path(work).resolve())
        print(json.dumps(result))
    except Exception as error:
        stage = str(error) if isinstance(error, Failure) else type(error).__name__
        print(json.dumps(dict(ok=False, stage=stage)))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
