"""Release checks. The externally distributed archive digest is the trust anchor."""
import sys
from pathlib import Path
import hashlib
import json
import os
import runpy
import unittest

HOME = Path(__file__).resolve().parent
os.chdir(HOME)
sys.path.insert(0,str(HOME))

def check_files():
    manifest = json.loads((HOME/"SHA256.json").read_text("utf-8"))
    for rel,digest in manifest.items():
        p=(HOME/rel).resolve()
        if not p.is_relative_to(HOME) or not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:
            raise SystemExit("배포 파일 변경 또는 누락. 원본 ZIP과 비교하세요. "+rel)
    print(f"배포 파일 {len(manifest)}개 SHA-256 대조 완료",flush=True)

if __name__=="__main__":
    check_files()
    action=sys.argv[1]
    if action=="test":
        cases=unittest.defaultTestLoader.discover(str(HOME/"tests"))
        ok=unittest.TextTestRunner(verbosity=2).run(cases).wasSuccessful()
        print("\n시험 결과", "정상" if ok else "오류")
        sys.exit(0 if ok else 1)
    elif action=="excel":
        import excel_verify
        sys.exit(excel_verify.main())
    elif action in ("backup","check"):
        sys.argv=["maintenance.py",action]
        runpy.run_path(str(HOME/"maintenance.py"),run_name="__main__")
    elif action=="run":
        sys.argv=["app.py"]
        runpy.run_path(str(HOME/"app.py"),run_name="__main__")
    else:
        raise SystemExit(1)
