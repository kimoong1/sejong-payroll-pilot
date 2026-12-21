using System;
using System.IO;
using System.Collections.Generic;
using System.Threading;
using System.Text.RegularExpressions;
using System.Security.Principal;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using System.Drawing;
using System.Diagnostics;
using System.Reflection;
[assembly:AssemblyTitle("세종 급여검산")]
[assembly:AssemblyProduct("세종 급여검산 · 단일 PC 시범판")]
[assembly:AssemblyVersion("1.4.0.0")]
[assembly:AssemblyInformationalVersion("P40")]

internal sealed class DeliveryStop : Exception {}

internal sealed class RecoveryStop : Exception {
    public readonly string Reason;
    internal RecoveryStop(string code) {
        switch(code) {
            case "earlier": Reason="이전 승인판이 감지되었습니다.";break;
            case "short": Reason="감사 이력이 대조 기록보다 짧습니다.";break;
            case "previous": Reason="이전 형식의 원장이 발견되었습니다.";break;
            case "missing": Reason="승인판 대조 기록이 없습니다.";break;
            case "ledger": Reason="원장이나 검증 키가 없습니다.";break;
            case "ahead": Reason="대조 기록이 원장보다 오래되었습니다.";break;
            case "storage": Reason="암호화 저장소, Windows 자격 증명 또는 응용 프로그램 로그에 접근할 수 없습니다.";break;
            case "invalid": Reason="대조 기록의 형식과 서명을 확인할 수 없습니다.";break;
            default: Reason="암호화 원장, 대조 사본과 Windows 감사 기록을 확인하세요.";break;
        }
    }
}

internal sealed class Engine : IDisposable {
    Process child;
    internal string Url, Editor, Approver, Launch;
    public void Start(string home,bool test=false) {
        Directory.CreateDirectory(home);
        if((File.GetAttributes(home)&FileAttributes.ReparsePoint)!=0)throw new IOException();
        var root=Bundle.Prepare(home);
        string data=Path.Combine(home,"instance");
        if(Directory.Exists(data)&&(File.GetAttributes(data)&FileAttributes.ReparsePoint)!=0)
            throw new IOException();
        var psi=new ProcessStartInfo(Path.Combine(root,@"runtime\python.exe"),
            "-I -B -X utf8 -u app.py --desktop --require-release "+(test?"--synthetic ":"")+"--data \""+data+"\"");
        psi.WorkingDirectory=root;
        psi.UseShellExecute=false;
        psi.RedirectStandardOutput=psi.RedirectStandardInput=psi.RedirectStandardError=true;
        psi.CreateNoWindow=true;
        child=Process.Start(psi);
        child.ErrorDataReceived+=delegate(object s,DataReceivedEventArgs e){};
        child.BeginErrorReadLine();
        var task=child.StandardOutput.ReadLineAsync();
        if(!task.Wait(24000)||String.IsNullOrEmpty(task.Result))throw new IOException("START");
        var record=new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(task.Result);
        if(record.ContainsKey("release"))throw new DeliveryStop();
        if(record.ContainsKey("recovery"))throw new RecoveryStop(record["recovery"]);
        Url=record["url"];Editor=record["editor"];Approver=record["approver"];
        if(!Regex.IsMatch(Url,@"\Ahttp://127\.0\.0\.1:[1-9][0-9]{0,4}\z") ||
           !Regex.IsMatch(record["ticket"],@"\A[0-9a-f]{64}\z") ||
           !Regex.IsMatch(Editor,@"\A[0-9]{8}\z") || !Regex.IsMatch(Approver,@"\A[0-9]{8}\z"))
            throw new InvalidDataException();
        Launch=Url+"/#launch="+record["ticket"];
    }
    internal bool Alive { get {return child!=null && !child.HasExited;} }
    public void Dispose(){
        if(child==null)return;
        try{
            if(!child.HasExited){
                child.StandardInput.WriteLine("STOP");
                child.StandardInput.Close();
                child.WaitForExit(5000);
            }
        } catch(IOException){}catch(InvalidOperationException){}
        child.Dispose();child=null;
    }
}
internal class Desk:Form {
    readonly Engine engine;
    readonly EventWaitHandle revive;
    readonly System.Windows.Forms.Timer watch=new System.Windows.Forms.Timer();
    Label state,editor,approver;
    Button open,codes;
    bool visibleCodes;
    static Color navy=Color.FromArgb(21,48,78),blue=Color.FromArgb(19,88,174),muted=Color.FromArgb(71,98,128);
    Label Caption(string label,int y,int height,int sz,bool bold,Color color){
        var control=new Label{Text=label,Location=new Point(28,y),Size=new Size(378,height),
            AutoSize=false,ForeColor=color,TextAlign=ContentAlignment.MiddleLeft,
            Font=new Font("Malgun Gothic",sz,bold?FontStyle.Bold:FontStyle.Regular)};
        Controls.Add(control);return control;
    }
    Button ActionButton(string title,int x,int width,bool main){
        var b=new Button{Text=title,FlatStyle=FlatStyle.Flat,Cursor=Cursors.Hand,
            Location=new Point(x,216),Size=new Size(width,44),ForeColor=main?Color.White:navy,
            BackColor=main?blue:Color.White,Font=new Font("Malgun Gothic",10,FontStyle.Bold)};
        b.FlatAppearance.BorderColor=main?blue:Color.FromArgb(201,214,231);
        Controls.Add(b);return b;
    }
    internal Desk(Engine instance,EventWaitHandle signal){
        engine=instance;revive=signal;
        Text="세종 급여검산 P78"; StartPosition=FormStartPosition.CenterScreen;
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        BackColor=Color.White;FormBorderStyle=FormBorderStyle.FixedSingle;
        AutoScaleMode=AutoScaleMode.Dpi;AutoScaleDimensions=new SizeF(96f,96f);
        ClientSize=new Size(434,288);MaximizeBox=false;
        Controls.Add(new Panel{BackColor=blue,Height=5,Dock=DockStyle.Top});
        Caption("교육공무직 급여 검산",21,41,16,true,navy);
        state=Caption("이 창을 닫으면 프로그램이 종료됩니다.",61,32,10,false,muted);
        editor=Caption("",106,34,12,true,navy);
        approver=Caption("",144,34,12,true,navy);
        open=ActionButton("검산 화면 열기",210,196,true);
        codes=ActionButton("접속 코드 보기",28,168,false);
        codes.Click+=delegate{visibleCodes=!visibleCodes;RefreshCodes();};
        open.Click+=delegate{OpenBrowser(false);};
        RefreshCodes();
        watch.Interval=500;
        watch.Tick+=delegate{
            if(!engine.Alive){watch.Stop();MessageBox.Show("검산 서버 연결이 끝났습니다. 프로그램을 다시 열어 주세요.",Text);Close();return;}
            if(revive.WaitOne(0)){WindowState=FormWindowState.Normal;Show();Activate();OpenBrowser(false);}
        };
        watch.Start();
        Shown+=delegate{BeginInvoke(new MethodInvoker(delegate{OpenBrowser(true);}));};
    }
    void RefreshCodes(){
        codes.Text=visibleCodes?"접속 코드 숨기기":"접속 코드 보기";
        editor.Text="입력 담당자      "+(visibleCodes?engine.Editor:"•••• ••••");
        approver.Text="승인 담당자      "+(visibleCodes?engine.Approver:"•••• ••••");
    }
    void OpenBrowser(bool initial) {
        try{
            Process.Start(new ProcessStartInfo(initial?engine.Launch:engine.Url){UseShellExecute=true});
            engine.Launch=null;visibleCodes=false;RefreshCodes();WindowState=FormWindowState.Minimized;
        }catch(System.ComponentModel.Win32Exception){
            state.Text="브라우저에서 "+engine.Url+" 주소를 여세요.";
            WindowState=FormWindowState.Normal;
        }
    }
    protected override void OnFormClosed(FormClosedEventArgs e){watch.Stop();watch.Dispose();base.OnFormClosed(e);}
}
static class Start {
    [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [STAThread] static int Main(string[] args) {
        bool test=args.Length==1 && args[0]=="--self-test";
        try{
            if(test) {
                // Always a fresh synthetic installation. No access to the user's normal ledger.
                string sandbox=Path.Combine(Path.GetTempPath(),"SejongCheck-"+Guid.NewGuid().ToString("N"));
                using(var app=new Engine()){
                    app.Start(sandbox,true);
                    Console.WriteLine(new JavaScriptSerializer().Serialize(new{launch=app.Launch,editor=app.Editor,approver=app.Approver}));
                    Console.Out.Flush();
                    Console.ReadLine();
                }
                Bundle.Prepare(sandbox);
                return 0;
            }
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"SejongPayrollPilotP78");
            string key=@"Local\SejongPayrollPilotP78-"+WindowsIdentity.GetCurrent().User.Value;
            bool created;
            using(var signal=new EventWaitHandle(false,EventResetMode.AutoReset,key,out created)){
                if(!created){signal.Set();return 0;}
                using(var app=new Engine()){
                    app.Start(home);
                    using(var window=new Desk(app,signal))Application.Run(window);
                }
            }
            return 0;
        } catch(DeliveryStop) {
            if(test)Console.Error.WriteLine("Release unavailable");
            else MessageBox.Show("배포 파일과 검토 증빙이 일치하지 않습니다.\r\n기존 원장을 그대로 보관하고 P40 원본 실행 파일을 확인해 주세요.",
                "세종 급여검산 · 배포본 확인",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 3;
        } catch(RecoveryStop e) {
            if(test)Console.Error.WriteLine(e.Reason);
            else MessageBox.Show(e.Reason+"\r\n\r\n현재 원장과 기준 사본을 그대로 보관하세요.\r\n최신 승인판과 백업 시점을 대조한 뒤 다시 실행하세요.",
                "세종 급여검산 · 복구 기준 확인",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 2;
        } catch(Exception e) {
            if(test)Console.Error.WriteLine(e.GetType().Name+" "+e.Message);
            else MessageBox.Show("프로그램 파일이나 저장 위치를 확인할 수 없습니다.\r\n사용자 폴더의 쓰기 권한과 파일 상태를 확인해 주세요.\r\n오류 유형  "+e.GetType().Name,"세종 급여검산",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}
