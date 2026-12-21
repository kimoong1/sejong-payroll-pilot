"""Build a clean synthetic Windows release and test a separate extraction."""
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
import hashlib,sys,subprocess,shutil,json,tempfile,re,os
work=Path(__file__).resolve().parent
home=work/'sejong_next'
root=work.parent/'outputs'/'추가개발'
if len(sys.argv)!=2 or sys.argv[1] not in ('P39','P40'):
 raise SystemExit('P39 / P40')
stage=sys.argv[1]
dest=root/stage
dest.mkdir(parents=True,exist_ok=True)
build=Path(tempfile.mkdtemp(dir=work,prefix=stage+'-'))
archive=build/f'세종_급여검산_{stage}_개발자.zip'
def sha(b):return hashlib.sha256(b).hexdigest()
if sha((work/'pyembed.zip').read_bytes())!='52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964':
 raise RuntimeError('Python runtime hash mismatch')
files={}
# Only reviewed source paths are eligible. Never glob the installation or a user's documents.
from datetime import datetime,timedelta,timezone
from io import BytesIO
from xml.etree import ElementTree as ET
for rel in (work/'release_files.txt').read_text('utf8').splitlines():
 f=home/rel
 if (not rel or rel in files or not f.is_file() or f.resolve()!=f or
     not f.resolve().is_relative_to(home) or not re.fullmatch(r'(?:[A-Za-z0-9가-힣_-]+/)*[A-Za-z0-9가-힣_-]+\.(?:md|py|exe|cs|xlsx|hwpx|js|html|png|css|json|csv)',rel)):
  raise RuntimeError('Unreviewed package path or missing file')
 data=f.read_bytes()
 if rel.endswith(('.xlsx','.hwpx')):
  with ZipFile(BytesIO(data)) as book:
   for item in book.namelist():
    if item.startswith('docProps/') or item=='Contents/content.hpf':
     if item.endswith(('.xml','.hpf')):
      for el in ET.fromstring(book.read(item)).iter():
       names={el.tag.split('}')[-1].lower(),el.get('name','').lower()}
       if names.intersection({'creator','author','lastmodifiedby','lastsaveby','lastsavedby','manager','company'}) and ''.join(el.itertext()).strip():
        raise RuntimeError('Unexpected document author metadata')
 files[rel]=data
files['배포단계.txt']=(stage+' · 세종 급여검산 개발자 패키지\r\n사용자용 프로그램은 별도 배포한 세종 급여검산.exe 하나로 실행합니다.\r\n이 폴더에는 개발과 시험을 위한 소스 및 개별 관리 도구가 있습니다.').encode('utf-8-sig')
files['먼저읽기.txt']=files['README.md'].decode().replace('\r\n','\n').replace('\n','\r\n').encode('utf-8-sig')
with ZipFile(work/'pyembed.zip') as z:
 for n in z.namelist():
  files['runtime/'+n]=z.read(n)
sys.path.insert(0,str(work))
from fetch_office import packages
for n,data in packages():
 if n in files: raise ValueError('Runtime name collision')
 files[n]=data
for id,action in [('01_START','run'),('02_TEST','test'),('03_BACKUP','backup'),('04_CHECK','check'),('05_EXCEL_TEST','excel')]:
 cmd='@echo off\nsetlocal\nchcp 65001 >nul\ncd /d "%~dp0"\n"%~dp0runtime\\python.exe" -I -B -X utf8 "%~dp0start.py" '+action+'\nset "PILOT_EXIT=%errorlevel%"\nif not defined SJ_TEST_BATCH pause\nexit /b %PILOT_EXIT%\n'
 files[id+'.cmd']=cmd.replace('\n','\r\n').encode('ascii')

assert sum(k.endswith('.xlsx') and k.startswith('samples/') for k in files)>=4
assert not any(k.endswith(('sqlite3','.key','.ndjson')) for k in files)
for source in ('Launcher.cs','Bundle.cs','build.py'):
 files['desktop/'+source]=(work/'desktop'/source).read_bytes()
def trial(folder):
 folder.mkdir(parents=True,exist_ok=True)
 manifest={n:sha(b) for n,b in sorted(files.items())}
 with ZipFile(archive,'w',compression=ZIP_DEFLATED) as z:
  for n,b in files.items():z.writestr('SejongPilot/'+n,b)
  z.writestr('SejongPilot/SHA256.json',json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf8'))
 with ZipFile(archive) as z:
  assert z.testzip() is None
  z.extractall(folder)
 program=folder/'SejongPilot'
 assert all(sha((program/n).read_bytes())==h for n,h in manifest.items())
 result=subprocess.run(['cmd.exe','/d','/c','02_TEST.cmd'],cwd=program,env={**os.environ,'SJ_TEST_BATCH':'1'},stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=720)
 log=result.stdout.decode('utf8','replace').replace('\r','')
 (folder/'tests.txt').write_text(log,'utf8')
 if result.returncode or 'OK' not in log or 'skipped=' in log or (program/'instance').exists():
  print(log[-2800:]);raise SystemExit(1)
 assert all(sha((program/n).read_bytes())==h for n,h in manifest.items())
 return program,manifest,log

sys.path.insert(0,str(home))
import proofgen,evidence
day=datetime.now(timezone(timedelta(hours=9))).date().isoformat()
def produce(manifest,log):
 report=proofgen.make_report(files,manifest,log,stage,day)
 proofgen.check(report['testsPassed']>=419 and report['linkedRows']==20 and report['linkedTests']>=52)
 return proofgen.dossier(report)

# First, run every case in a clean extraction. Do not assume any tests will pass.
_,source_manifest,source_log=trial(build/'preflight')
report=produce(source_manifest,source_log)
print(stage,'preflight verified, binding release dossier',sha(report),flush=True)
assert files['evidence.py'].count(b'EXPECTED = ""')==1
files['evidence.py']=files['evidence.py'].replace(b'EXPECTED = ""',('EXPECTED = "'+sha(report)+'"').encode())
files[evidence.NAME]=report
# Test the exact final ZIP in another empty folder. The second attestable subset
# excludes only generated data and its pin, never any test contributing a result.
program,manifest,log=trial(build)
proofgen.check(produce(manifest,log)==report)
count=len(proofgen.accepted(log,len(manifest)))
if stage=='P40':
 # Validate the runtime in the extracted final package, not the source import path.
 probe="import sys,json;sys.path.insert(0,'.');import delivery;print(json.dumps(delivery.inspect()))"
 result=subprocess.run([str(program/'runtime/python.exe'),'-I','-B','-X','utf8','-c',probe],
                       check=True,capture_output=True,cwd=program,timeout=40)
 expected=dict(stage=stage,status='verified',files=len(evidence.CORE),tests=count,linked=52,pending=11)
 proofgen.check(json.loads(result.stdout)==expected and count>=430)
digest=sha(archive.read_bytes())
release=build/'release'
release.mkdir()
subprocess.run([sys.executable,'-I','-B','-X','utf8',str(work/'desktop/build.py'),str(program),str(release)],check=True)
with ZipFile(build/'desktop.zip') as z:
 assert z.read(evidence.NAME)==report and z.read('evidence.py')==files['evidence.py']
 assert set(evidence.CORE)<=set(z.namelist())
 assert all(sha(z.read(n))==manifest[n] for n in z.namelist())
if stage=='P40':
 filename='세종 급여검산.exe'
 user_zip=release/f'세종_급여검산_{stage}_사용자.zip'
 with ZipFile(user_zip,'w',compression=ZIP_DEFLATED) as z:
  z.writestr(filename,(release/filename).read_bytes())
 with ZipFile(user_zip) as z:
  proofgen.check(z.namelist()==[filename] and z.testzip() is None
                 and z.read(filename)==(release/filename).read_bytes())
 shutil.copyfile(user_zip,dest/user_zip.name)
 (dest/'USER_SHA256.txt').write_text(sha(user_zip.read_bytes())+'  '+user_zip.name+'\n','utf8')
for name in ('세종 급여검산.exe','EXE_SHA256.txt'):
 shutil.copyfile(release/name,dest/name)
shutil.copyfile(archive,dest/archive.name)
shutil.copyfile(build/'tests.txt',dest/'자동시험.txt')
shutil.copyfile(build/'preflight/tests.txt',dest/'사전시험.txt')
(dest/'SHA256.txt').write_text(digest+'  '+archive.name+'\n','utf8')
(work/(stage+'-path.txt')).write_text(str(program),'utf8')
print(stage,count,'passed',len(manifest),'files verified',digest)
print(program)
