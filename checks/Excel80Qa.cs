// Windows .NET Framework /platform:x64 /r:Microsoft.CSharp.dll /codepage:65001.
// Synthetic QA only. Pass exactly one UTF-8 password line via redirected stdin.
//   Excel80Qa.exe check issued.xlsx
//   Excel80Qa.exe edit issued.xlsx returned.xlsx
//   Excel80Qa.exe report recalculated.xlsx
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

internal static class Excel80Qa {
    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);

    private static readonly byte[] CompoundMagic =
        { 0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1 };
    private static readonly double EndTime = new DateTime(2026, 12, 7, 19, 0, 0).ToOADate();
    private static string phase = "args";

    private static void Require(bool condition) {
        if (!condition) throw new InvalidDataException();
    }

    private static string LocalFile(string name) {
        string full = Path.GetFullPath(name);
        Require(!full.StartsWith(@"\\") && full.IndexOf(':', 2) < 0 &&
            String.Equals(Path.GetExtension(full), ".xlsx", StringComparison.OrdinalIgnoreCase));
        for (var folder = Directory.GetParent(full); folder != null; folder = folder.Parent)
            Require(folder.Exists && (folder.Attributes & FileAttributes.ReparsePoint) == 0);
        return full;
    }

    private static void RequireEnvelope(string file) {
        Require((File.GetAttributes(file) & FileAttributes.ReparsePoint) == 0);
        using (var stream = File.OpenRead(file)) {
            Require(stream.Length >= 512 && stream.Length <= 32 * 1024 * 1024);
            foreach (var expected in CompoundMagic) Require(stream.ReadByte() == expected);
        }
    }

    private static void Release(object obj) {
        if (obj != null && Marshal.IsComObject(obj)) Marshal.FinalReleaseComObject(obj);
    }

    private static void Close(ref object current) {
        object saved = current;
        current = null;
        if (saved != null) {
            try { ((dynamic)saved).Close(false); }
            finally { Release(saved); }
        }
    }

    private static void Open(ref object current, object books, string path, string pass, bool readOnly) {
        object omit = Type.Missing;
        current = ((dynamic)books).Open(path, 0, readOnly, omit, pass, "", true, omit, omit,
                                         false, false, omit, false, true, 0);
        dynamic book = current;
        Require(current != null && (bool)book.HasPassword && !(bool)book.HasVBProject);
        Require((int)book.FileFormat == 51 && (bool)book.ReadOnly == readOnly);
        Require(book.LinkSources(1) == null && book.LinkSources(2) == null);
    }

    private static object Read(object sheet, string addr) {
        object cell = ((dynamic)sheet).Range[addr];
        try { return ((dynamic)cell).Value2; }
        finally { Release(cell); }
    }

    private static void Number(object sheet, string addr, double expected) {
        object value = Read(sheet, addr);
        Require(value is double && Math.Abs((double)value - expected) < 0.0000001);
    }

    private static void WriteBlank(object sheet, string addr, double value) {
        object cell = ((dynamic)sheet).Range[addr];
        try {
            dynamic range = cell;
            Require(!(bool)range.HasFormula && range.Value2 == null && !(bool)range.Locked);
            range.Value2 = value;
        } finally { Release(cell); }
    }

    private static void Inspect(object current, string mode, bool update) {
        object sheets = null, sheet = null;
        try {
            sheets = ((dynamic)current).Worksheets;
            int count = (int)((dynamic)sheets).Count;
            Require(count > 0);
            if (mode == "check") return;
            sheet = ((dynamic)sheets)[1];
            if (mode == "report") {
                Require(count == 7);
                int[] summary = { 10620, 3284585, 3284585, 0, 291520, 345820 };
                for (int i = 0; i < summary.Length; i++) Number(sheet, "C" + (7 + i), summary[i]);
                return;
            }
            Require(count == 1 && (string)((dynamic)sheet).Name == "정정입력");
            Require((string)Read(sheet, "B5") == "S01" && (string)Read(sheet, "C5") == "A01" &&
                    (string)Read(sheet, "D5") == "2026-12" && (string)Read(sheet, "F5") == "DEMO-1");
            Number(sheet, "D15", 19957);
            Number(sheet, "D16", 9979);
            if (update) {
                WriteBlank(sheet, "E10", EndTime);
                WriteBlank(sheet, "E15", 26609);
                WriteBlank(sheet, "E16", 13305);
            }
            Number(sheet, "E10", EndTime);
            Number(sheet, "E15", 26609);
            Number(sheet, "E16", 13305);
        } finally { Release(sheet); Release(sheets); }
    }

    private static string Run(string mode, string source, string output, string pass) {
        object app = null, books = null, book = null;
        bool owned = false, staged = false;
        string staging = null, version = null;
        try {
            phase = "envelope";
            RequireEnvelope(source);
            bool edit = mode == "edit";
            if (edit) {
                Require(!File.Exists(output) && !Directory.Exists(output));
                staging = Path.Combine(Path.GetDirectoryName(output), "p80-" + Guid.NewGuid().ToString("N") + ".xlsx");
                using (var input = File.OpenRead(source))
                using (var copy = new FileStream(staging, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                    staged = true;
                    input.CopyTo(copy);
                }
            }
            phase = "new-excel";
            var prior = new HashSet<int>();
            foreach (Process p in Process.GetProcessesByName("EXCEL")) using (p) prior.Add(p.Id);
            app = Activator.CreateInstance(Type.GetTypeFromProgID("Excel.Application", true));
            dynamic excel = app;
            uint pid;
            GetWindowThreadProcessId(new IntPtr((int)excel.Hwnd), out pid);
            Require(pid != 0 && !prior.Contains((int)pid));
            books = excel.Workbooks;
            Require((int)((dynamic)books).Count == 0);
            owned = true;
            excel.Visible = false;
            excel.DisplayAlerts = false;
            excel.EnableEvents = false;
            excel.AutomationSecurity = 3;
            excel.AskToUpdateLinks = false;
            version = Convert.ToString((object)excel.Version, CultureInfo.InvariantCulture);
            Require(System.Text.RegularExpressions.Regex.IsMatch(version, @"^\d+(\.\d+)*$"));
            phase = "open";
            Open(ref book, books, edit ? staging : source, pass, !edit);
            if (mode == "report") {
                phase = "recalculate";
                excel.CalculateFull();
            }
            phase = edit ? "fixture-edit" : "verify";
            Inspect(book, mode, edit);
            if (edit) {
                phase = "save";
                ((dynamic)book).Save();
                Require((bool)((dynamic)book).Saved && (bool)((dynamic)book).HasPassword);
                Close(ref book);
                phase = "reopen";
                RequireEnvelope(staging);
                Open(ref book, books, staging, pass, true);
                Inspect(book, mode, false);
            }
            phase = "close";
            Close(ref book);
            if (edit) {
                phase = "publish";
                File.Move(staging, output);
                staged = false;
            }
            return version;
        } finally {
            try {
                try { Close(ref book); }
                finally {
                    try { if (owned) ((dynamic)app).Quit(); }
                    finally { Release(books); Release(app); }
                }
            } finally {
                if (staged && File.Exists(staging)) File.Delete(staging);
            }
        }
    }

    [STAThread]
    private static int Main(string[] args) {
        if (!((args.Length == 3 && args[0] == "edit") ||
              (args.Length == 2 && (args[0] == "check" || args[0] == "report")))) return 3;
        try {
            Require(Console.IsInputRedirected);
            string pass;
            using (var reader = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false, true)))
                pass = reader.ReadLine();
            Require(!String.IsNullOrEmpty(pass) && pass.Length <= 255 && !pass.Contains("\0"));
            string version = Run(args[0], LocalFile(args[1]), args.Length == 3 ? LocalFile(args[2]) : null, pass);
            string extra = args[0] == "edit" ? ",\"saved\":true,\"reopened\":true,\"end\":\"2026-12-07T19:00\",\"e15\":26609,\"e16\":13305" :
                args[0] == "report" ? ",\"minutes\":10620,\"gross\":3284585,\"difference\":0,\"employee\":291520,\"employer\":345820" : "";
            Console.WriteLine("{\"ok\":true,\"mode\":\"" + args[0] + "\",\"excel\":\"" + version +
                              "\",\"hasPassword\":true" + extra + "}");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine("QA stopped during {0} ({1}, {2:X8})", phase, ex.GetType().Name, ex.HResult);
            return 2;
        }
    }
}
