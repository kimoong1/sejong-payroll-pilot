"""Serve only the release-bound offline report. No paths or payloads from callers."""
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile, BadZipFile

ROOT=Path(__file__).resolve().parent
# Set only by next_release after a successful full run. Source trees cannot issue reports.
EXPECTED = ""
NAME="review.zip"
PARTS=("01_검토요약.html","02_통제별증빙.csv","03_근거목록.json","SHA256.txt")
CORE=tuple(
    f+".py" for f in ("app","g07_78","g09_78","vault78","office80","delivery","service","access","recovery","payroll","revision","excelio","maintenance",
                     "notice_history","basis","scenario","rounding","settlement","leave","weekly",
                     "school","intake","hwpxio","closing")
)+("docs/협약_노무대조.md","docs/보험_검토.md","web/ui.js","web/index.html","web/ui.css","web/sejong.png",
   "data/A01.json","data/C01.json","data/basis.json","data/layout.json","data/layout_A01.json")+tuple(
    "samples/"+folder+item for folder in ("","kitchen/") for item in (
        "01_가상근태표_2026-12.xlsx","02_가상수당명세서_2026-12.xlsx","03_가상수당명세서_2026-12.hwpx"))

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

class Unavailable(Exception):
    pass

def _file(name,limit):
    path=ROOT/name
    if path.is_symlink() or not path.is_file() or path.resolve()!=path or path.stat().st_size>limit:
        raise Unavailable
    with path.open("rb") as stream:
        data=stream.read(limit+1)
    if not data or len(data)>limit:
        raise Unavailable
    return data

def read():
    if not EXPECTED:
        raise Unavailable
    try:
        data=_file(NAME,1024*1024)
        if sha(data)!=EXPECTED:
            raise Unavailable
        with ZipFile(io.BytesIO(data)) as z:
            if tuple(z.namelist())!=PARTS or any(p.file_size>2*1024*1024 for p in z.infolist()):
                raise Unavailable
            files=json.loads(z.read(PARTS[2]))["files"]
            for name in CORE:
                if files[name]!=sha(_file(name,4*1024*1024)):
                    raise Unavailable
        return data
    except (OSError,RuntimeError,BadZipFile,KeyError,TypeError,ValueError,UnicodeError):
        raise Unavailable from None
