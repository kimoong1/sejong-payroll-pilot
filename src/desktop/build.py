"""Make a GUI-only .NET 4.x single-file build from a tested offline bundle."""
from pathlib import Path
import struct
import subprocess, os, hashlib
from zipfile import ZipFile, ZIP_DEFLATED
ROOT=Path(__file__).resolve().parent

def app_icon():
    n=32
    # A blue ledger, two white rows and a mint approval check.
    def pixel(x,y):
        if x<1 or x>30 or y<1 or y>30 or min(x,31-x)**2+min(y,31-y)**2<11:
            return bytes(4)
        rgb=(19,79,154)
        if 7<=x<=24 and 7<=y<=10:rgb=(225,240,252)
        if 7<=x<=12 and (14<=y<=16 or 20<=y<=22):rgb=(225,240,252)
        if 14<=x<=27 and (14<=x<=18 and abs((x-14+19)-y)<=2 or 18<=x<=27 and abs((23-x+18)-y)<=2):
            rgb=(67,235,186)
        return bytes(reversed(rgb))+b'\xff'
    bits=b''.join(pixel(x,y) for y in reversed(range(n)) for x in range(n))
    data=struct.pack('<IiiHHIIiiII',40,n,n*2,1,32,0,len(bits),0,0,0,0)+bits+bytes(4*n)
    return struct.pack('<HHHBBBBHHII',0,1,1,n,n,0,0,1,32,len(data),22)+data

def package(program, dest):
    build=program.parent
    bundle=build/'desktop.zip'
    icon=build/'pilot.ico'
    icon.write_bytes(app_icon())
    names=['app.py','g07_78.py','g09_78.py','vault78.py','office80.py','service.py','access.py','recovery.py','payroll.py','revision.py','excelio.py','maintenance.py','notice_history.py',
           'basis.py','scenario.py','rounding.py','settlement.py','leave.py','weekly.py','school.py','intake.py','hwpxio.py','closing.py',
           'docs/협약_노무대조.md','docs/보험_검토.md']
    if (program/'evidence.py').is_file():
        if not (program/'review.zip').is_file():
            raise ValueError('Missing review evidence')
        names.extend(['delivery.py','evidence.py','review.zip'])
    with ZipFile(bundle,'w',compression=ZIP_DEFLATED) as z:
        for file in sorted(program.rglob('*')):
            if not file.is_file():continue
            name=file.relative_to(program).as_posix()
            if name not in names and name.split('/')[0] not in ('runtime','data','samples','web'):continue
            if name.endswith(('.key','.sqlite3','.ndjson','.cmd')):raise ValueError(name)
            z.writestr(name,file.read_bytes())
    compiler=Path(os.environ['SystemRoot'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    exe=build/'세종 급여검산.exe'
    args=[str(compiler),'/nologo','/target:winexe','/codepage:65001','/platform:x64','/optimize+',
          '/r:System.IO.Compression.dll','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:System.Web.Extensions.dll',
          '/resource:'+str(bundle)+',app.zip','/win32icon:'+str(icon),'/out:'+str(exe),
          str(ROOT/'Launcher.cs'),str(ROOT/'Bundle.cs')]
    subprocess.run(args,cwd=build,check=True,timeout=45)
    if os.environ.get('SJ_BUILD_SIGNER'):
        subprocess.run([os.environ['SJ_BUILD_SHELL'],'-NoProfile','-NonInteractive','-File',str(ROOT.parent/'sign_build.ps1'),str(exe)],check=True,timeout=90)
    binary=exe.read_bytes()
    assert binary[:2]==b'MZ'
    (dest/exe.name).write_bytes(binary)
    h=hashlib.sha256(binary).hexdigest()
    (dest/'EXE_SHA256.txt').write_text(h+'  '+exe.name+'\n','utf8')
    print('EXE',len(binary),h)
if __name__=='__main__':
    import sys
    package(Path(sys.argv[1]),Path(sys.argv[2]))
