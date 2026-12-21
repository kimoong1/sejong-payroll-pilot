"""P40 distribution check. No disk paths, identifiers or release documents in the UI."""
import io
import json
import re
from zipfile import ZipFile, BadZipFile

import evidence

STAGE="P40"
UNAVAILABLE={"stage":STAGE,"status":"unavailable"}
DEMO=tuple(f"D{n:02d}" for n in range(1,21))
REVIEW=tuple(f"G{n:02d}" for n in range(1,12))


def _require(value):
    if not value:
        raise evidence.Unavailable


def _describe(report):
    # The entire archive and each runtime input were checked by evidence.read().
    # Do not pass through arbitrary report keys or take the summary on trust.
    _require(report["stage"]==STAGE and report["schema"]=="N2SF-review-1")
    _require(report["officialApproval"] is False)
    _require(report["decision"]=="기관 심사 전 · 운영 전환 보류")
    _require(all(type(report[k]) is int for k in ("testsPassed","linkedTests","linkedRows","pendingReviews")))
    files=report["files"]
    _require(type(files) is dict and set(evidence.CORE)<=files.keys())
    _require(all(type(v) is str and re.fullmatch("[0-9a-f]{64}",v) for v in files.values()))
    _require(re.fullmatch("[0-9a-f]{64}",report["testListSHA256"]))
    rows=report["controls"]
    _require(type(rows) is list and tuple(r["id"] for r in rows)==DEMO+REVIEW)
    ids=set()
    for item in rows:
        demo=item["id"] in DEMO
        tests=item["tests"]
        _require(type(tests) is list and bool(tests)==demo and len(tests)==len(set(tests)))
        _require(item["original"]==("미점검" if demo else "심사 전"))
        _require(item["status"]==("연결 시험 통과" if demo else "기관 심사 전"))
        _require(type(item["remaining"]) is str and item["remaining"].strip())
        paths=item["files"]
        _require(type(paths) is list and paths and set(paths)<=files.keys())
        for name in tests:
            _require(re.fullmatch(r"test_[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.test_[A-Za-z0-9_]+",name))
            _require("tests/"+name.split(".")[0]+".py" in paths)
            ids.add(name)
    _require(report["linkedRows"]==len(DEMO) and report["pendingReviews"]==len(REVIEW))
    _require(report["linkedTests"]==len(ids) and 0<len(ids)<=report["testsPassed"])
    return dict(stage=STAGE,status="verified",files=len(evidence.CORE),
                tests=report["testsPassed"],linked=len(ids),pending=len(REVIEW))


def inspect():
    """Check on startup and on authenticated status requests, without touching the ledger."""
    if not evidence.EXPECTED:
        return dict(stage=STAGE,status="source")
    try:
        data=evidence.read()
        with ZipFile(io.BytesIO(data)) as archive:
            return _describe(json.loads(archive.read(evidence.PARTS[2])))
    except (evidence.Unavailable,KeyError,ValueError,TypeError,AttributeError,
            OSError,BadZipFile,RuntimeError,OverflowError,IndexError):
        return UNAVAILABLE.copy()


def ready(require_release=False):
    state=inspect()["status"]
    return state=="verified" or (state=="source" and not require_release)
