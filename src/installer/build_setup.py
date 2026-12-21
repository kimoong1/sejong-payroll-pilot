from pathlib import Path
import os,sys,subprocess,hashlib,tempfile
root=Path(__file__).resolve().parent
def compile_installer(exe,icon,dest):
    compiler=Path(os.environ['SystemRoot'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    digest=hashlib.sha256(exe.read_bytes()).hexdigest().upper()
    dest.mkdir(exist_ok=True,parents=True)
    out=dest/'세종 급여검산 P80 설치.exe'
    if out.exists():raise FileExistsError(out)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        pin=Path(folder)/'Payload.cs'
        pin.write_text('static class Payload {public const string Hash="'+digest+'";}',encoding='ascii')
        subprocess.run([str(compiler),'/nologo','/target:winexe','/platform:x64','/optimize+','/codepage:65001','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:Microsoft.CSharp.dll','/resource:'+str(exe)+',pilot.exe','/win32icon:'+str(icon),'/out:'+str(out),str(root/'Setup.cs'),str(pin)],check=True,creationflags=subprocess.CREATE_NO_WINDOW)
    if os.environ.get('SJ_BUILD_SIGNER'):
        subprocess.run([os.environ['SJ_BUILD_SHELL'],'-NoProfile','-NonInteractive','-File',str(root.parent/'sign_build.ps1'),str(out)],check=True,timeout=90)
    print('Setup SHA256',hashlib.sha256(out.read_bytes()).hexdigest())
if __name__=='__main__':
    compile_installer(*(Path(k).resolve() for k in sys.argv[1:]))
