using System;
using System.IO;
using System.Diagnostics;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows.Forms;

static class Setup {
    const string Product="세종 급여검산 P77", FileName="세종 급여검산.exe";
    static string Sha(string file){
        using(var stream=File.OpenRead(file))
        using(var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","");
    }
    static void Check(string path){
        if ((File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0) throw new IOException("연결된 경로는 사용할 수 없습니다.");
    }
    static string Folder(string root,string name){
        Check(root);
        string dir=Path.Combine(root,name);
        Directory.CreateDirectory(dir);
        Check(dir);
        return dir;
    }
    static void Shortcut(string desktop,string exe){
        Check(desktop);
        string file=Path.Combine(desktop,Product+".lnk");
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        if(File.Exists(file)){
            Check(file);
            dynamic old=shell.CreateShortcut(file);
            if(!String.Equals((string)old.TargetPath,exe,StringComparison.OrdinalIgnoreCase) || !String.IsNullOrEmpty((string)old.Arguments) ||
                !String.Equals((string)old.WorkingDirectory,Path.GetDirectoryName(exe),StringComparison.OrdinalIgnoreCase))
                throw new IOException("같은 이름의 다른 바로가기가 있습니다. 기존 바로가기의 이름을 바꾼 후 다시 설치해 주세요.");
            return;
        }
        string tmp=Path.Combine(desktop,Guid.NewGuid().ToString("N")+".lnk");
        try{
            dynamic link=shell.CreateShortcut(tmp);
            link.TargetPath=exe;
            link.WorkingDirectory=Path.GetDirectoryName(exe);
            link.Description="세종 급여검산 시범판 P77 열기";
            link.IconLocation=exe+",0";
            link.Save();
            File.Move(tmp,file);
        }finally{if(File.Exists(tmp))File.Delete(tmp);}
    }
    [STAThread] static int Main(string[] args){
        bool test=args.Length==1 && args[0]=="--verify-install";
        bool quiet=args.Length==1 && args[0]=="--install-only";
        if(args.Length>0 && !test && !quiet)return 64;
        try {
            string root=test?Folder(AppDomain.CurrentDomain.BaseDirectory,"test-install"):Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string desktop=test?Folder(root,"Desktop"):Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            string dir=Folder(Folder(root,"Programs"),"SejongPayrollPilotP77");
            string exe=Path.Combine(dir,FileName);
            if(!File.Exists(exe)){
                string tmp=Path.Combine(dir,Guid.NewGuid().ToString("N")+".tmp");
                try{
                    using(var input=Assembly.GetExecutingAssembly().GetManifestResourceStream("pilot.exe"))
                    using(var dest=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None))input.CopyTo(dest);
                    if(Sha(tmp)!=Payload.Hash)throw new InvalidDataException("설치 파일의 무결성을 확인할 수 없습니다.");
                    File.Move(tmp,exe);
                }finally{if(File.Exists(tmp))File.Delete(tmp);}
            }
            Check(exe);
            if(Sha(exe)!=Payload.Hash)throw new IOException("설치 위치에 다른 실행 파일이 있어 교체하지 않았습니다. 기존 파일을 확인해 주세요.");
            Shortcut(desktop,exe);
            if(!test && !quiet)Process.Start(new ProcessStartInfo(exe){WorkingDirectory=dir,UseShellExecute=false});
            return 0;
        }catch(Exception e){
            if(!test && !quiet)MessageBox.Show(e.Message,Product+" 설치 확인",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}