// Framework 4.x x64. Only synthetic QA files in the per-run directory.
using System;
using System.IO;
using System.Runtime.InteropServices;

class NativeExcel {
    static readonly string[] Policies={"국민연금","건강보험","장기요양","고용보험","산재보험"};
    static readonly int[] Employee={142500,107850,14170,27000,0,291520};
    static readonly int[] Employer={142500,107850,14170,52500,28800,345820};
    static void Check(bool pass, string name) {
        if (!pass) throw new InvalidDataException(name);
    }
    static void Number(dynamic cell, int expected, string name) {
        object value = cell.Value2;
        Check(value is double && ((double)value) == expected, name);
    }
    static void ComparisonRow(dynamic sheet, int row, string label, int before, int after) {
        Check(((string)sheet.Range["C"+row].Value2).Contains(label),"comparison label "+row);
        Number(sheet.Range["E"+row],before,"before "+row);
        Number(sheet.Range["F"+row],after,"after "+row);
        Check((string)sheet.Range["G"+row].Formula=="=F"+row+"-E"+row,"delta formula "+row);
        Number(sheet.Range["G"+row],after-before,"delta "+row);
    }
    static void EditNotice(dynamic sheet, string job, bool restore) {
        Check((string)sheet.Name=="정정입력" && (string)sheet.Range["C5"].Value2==job,"notice job");
        Check((bool)sheet.ProtectContents,"notice protection");
        for(int i=0;i<Policies.Length;i++) {
            int row=25+i;
            Check((string)sheet.Range["B"+row].Value2==Policies[i],"policy name "+row);
            Check((string)sheet.Range["C"+row].Value2=="N0"+(i+1),"notice identifier "+row);
            Number(sheet.Range["D"+row],Employee[i],"original employee "+row);
            Number(sheet.Range["F"+row],Employer[i],"original employer "+row);
            foreach(char col in "BCDEFG") {
                dynamic cell=sheet.Range[col.ToString()+row];
                bool input=col=='E' || col=='G';
                Check((bool)cell.Locked==!input,"notice lock "+col+row);
                if(input) Check(cell.Value2==null,"notice blank "+col+row);
            }
        }
        // The issuing service checks the signature itself on receipt.
        Check(((string)sheet.Range["B30"].Value2).StartsWith("검증 서명"),"notice seal");
        sheet.Range["E25"].Value2=restore?142500.0:0.0;
        sheet.Range["G26"].Value2=restore?107850.0:107860.0;
        sheet.Range["E29"].Value2=restore?(object)0.0:"미고지";
        sheet.Range["G29"].Value2=restore?28800.0:0.0;
    }
    static void VerifyNotice(dynamic xl, dynamic insurance, dynamic comparison) {
        int[] employeeNotice={0,107850,14170,27000};
        int[] employerNotice={142500,107860,14170,52500,0,317030};
        for(int i=0;i<=5;i++) {
            int row=6+i;
            if(i<5) Check((string)insurance.Range["B"+row].Value2==Policies[i],"policy order "+row);
            if(i<4) {
                Number(insurance.Range["F"+row],employeeNotice[i],"employee notice "+row);
                Check((bool)insurance.Range["G"+row].HasFormula,"employee variance formula "+row);
                Number(insurance.Range["G"+row],Employee[i]-employeeNotice[i],"employee variance "+row);
            } else {
                Check((string)insurance.Range["F"+row].Value2=="미고지","missing employee notice "+row);
                Check((string)insurance.Range["G"+row].Value2=="미대조","employee variance unavailable "+row);
            }
            Number(insurance.Range["J"+row],employerNotice[i],"employer notice "+row);
            Check((bool)insurance.Range["K"+row].HasFormula,"employer variance formula "+row);
            Number(insurance.Range["K"+row],Employer[i]-employerNotice[i],"employer variance "+row);
        }
        for(int i=9;i<=12;i++) {
            string field=i==9 || i==11?"본인고지액":"기관고지액";
            Check((string)comparison.Range["D"+i].Value2==field,"notice side "+i);
        }
        ComparisonRow(comparison,9,Policies[0],142500,0);
        ComparisonRow(comparison,10,Policies[1],107850,107860);
        Check((string)comparison.Range["C11"].Value2==Policies[4],"missing policy");
        Number(comparison.Range["E11"],0,"previous zero notice");
        Check((string)comparison.Range["F11"].Value2=="미고지" &&
              (string)comparison.Range["G11"].Value2=="미대조","missing versus zero");
        ComparisonRow(comparison,12,Policies[4],28800,0);
        // Exercise both variance directions and the total. Never persist this probe.
        insurance.Range["J7"].Value2=107861.0;
        insurance.Range["F6"].Value2=1.0;
        xl.CalculateFull();
        Number(insurance.Range["G6"],142499,"employee notice probe");
        Number(insurance.Range["K7"],-11,"employer notice probe");
        Number(insurance.Range["K11"],28789,"employer total probe");
        Check((string)insurance.Range["G11"].Value2=="미대조","missing total probe");
        Console.WriteLine("Notice one-won dependency probe matched");
    }
    static void Comparison(dynamic xl, dynamic book, bool admin, bool offset, int total, bool notice) {
        string[] names={"검산요약","수당검산","보험대조","일별근거","보류목록","적용근거","정정대조"};
        for(int i=0;i<names.Length;i++)
            Check((string)book.Worksheets[i+1].Name==names[i],"sheet name "+(i+1));
        dynamic comparison=book.Worksheets[7];
        string state=(string)comparison.Range["B4"].Value2;
        Check(state.Contains("승인 1판") && state.Contains(notice?"보류 4건":offset?"보류":"승인 2판"),"comparison revisions");
        int original=admin?3274607:3329210;
        ComparisonRow(comparison,6,"지급 항목 합계",original,total);
        string link=(string)comparison.Range["F6"].Formula;
        Check(link.Replace("'","").Replace("$","")=="=검산요약!C8","comparison source");
        if(notice) {
            VerifyNotice(xl,book.Worksheets[3],comparison);
        } else if(offset) {
            ComparisonRow(comparison,9,"기본급",2144500,2145500);
            ComparisonRow(comparison,10,"근속수당",164000,163000);
            ComparisonRow(comparison,13,"기본급 · 명세 차이",0,-1000);
            ComparisonRow(comparison,14,"근속수당 · 명세 차이",0,1000);
        } else {
            Check(Math.Abs((double)comparison.Range["E9"].Value2-new DateTime(2026,12,7,18,30,0).ToOADate())<1e-8,
                  "previous end time");
            Check(Math.Abs((double)comparison.Range["F9"].Value2-new DateTime(2026,12,7,19,0,0).ToOADate())<1e-8,
                  "new end time");
            Check((string)comparison.Range["G9"].Formula=="=ROUND((F9-E9)*1440,0)","elapsed formula");
            Number(comparison.Range["G9"],30,"elapsed minutes");
            int baseOld=admin?19957:20315, baseNew=admin?26609:27087;
            int extraOld=admin?9979:10158, extraNew=admin?13305:13544;
            ComparisonRow(comparison,10,"평일 추가 기본분",baseOld,baseNew);
            ComparisonRow(comparison,11,"평일 연장 가산",extraOld,extraNew);
            ComparisonRow(comparison,14,"실근로",10590,10620);
            ComparisonRow(comparison,15,"명세 합계",original,total);
            ComparisonRow(comparison,16,"기지급액 차감 후 잔액",original,total);
            ComparisonRow(comparison,17,"평일 추가 기본분 · 산출액",baseOld,baseNew);
            ComparisonRow(comparison,18,"평일 연장 가산 · 산출액",extraOld,extraNew);
        }
        // Change an input in memory only. The read-only workbook is discarded without saving.
        book.Worksheets[2].Range["E6"].Value2=2144501.0;
        xl.CalculateFull();
        Number(book.Worksheets[1].Range["C8"],total+1,"summary probe");
        ComparisonRow(comparison,6,"지급 항목 합계",original,total+1);
        Console.WriteLine("Comparison sheet verified, one-won dependency probe matched");
    }
    static void VerifyLedger(dynamic xl, dynamic book, string job) {
        Check(book.Worksheets.Count==2,"ledger sheet count");
        dynamic sheet=book.Worksheets[1], evidence=book.Worksheets[2];
        Check((string)sheet.Name=="고지이력" && (string)evidence.Name=="통지근거","ledger sheets");
        xl.CalculateFull();
        int[] policy={1,2,3,4,5,2,2,1,1};
        int[] sequence={1,1,1,1,1,2,3,1,2};
        int[] previous={0,0,0,0,0,7,11,0,13};
        int[] employee={142500,107850,14170,27000,0,107860,107850,142500,143000};
        int[] employer={142500,107850,14170,52500,28800,107860,107850,142500,142800};
        for(int i=0;i<policy.Length;i++) {
            int n=i+6, prior=previous[i];
            string code="N0"+policy[i], period=n<13?"2026-12":"2026-11";
            string prefix=job+"-"+code+"-"+period.Replace("-","")+"-";
            string id=prefix+sequence[i];
            Check((string)sheet.Range["B"+n].Value2==id && (string)evidence.Range["B"+n].Value2==id,
                  "notice reference "+n);
            Check((string)sheet.Range["C"+n].Value2==Policies[policy[i]-1] &&
                  (string)evidence.Range["C"+n].Value2==code,"policy "+n);
            Check((string)sheet.Range["D"+n].Value2==period &&
                  (string)sheet.Range["E"+n].Value2==(n==13?"2026-11":"2026-12"),"notice month "+n);
            Number(sheet.Range["F"+n],sequence[i],"sequence "+n);
            Number(sheet.Range["G"+n],employee[i],"ledger employee "+n);
            Number(sheet.Range["H"+n],employer[i],"ledger employer "+n);
            Number(sheet.Range["I"+n],prior==0?0:employee[i]-employee[prior-6],"employee change "+n);
            Number(sheet.Range["J"+n],prior==0?0:employer[i]-employer[prior-6],"employer change "+n);
            Check((string)evidence.Range["D"+n].Value2==prefix+"1" &&
                  (string)evidence.Range["E"+n].Value2==(prior==0?"—":prefix+(sequence[i]-1)),
                  "notice links "+n);
            Check(!String.IsNullOrEmpty((string)evidence.Range["F"+n].Value2) &&
                  !String.IsNullOrEmpty((string)evidence.Range["G"+n].Value2) &&
                  (double)evidence.Range["H"+n].Value2>0 &&
                  !String.IsNullOrEmpty((string)evidence.Range["I"+n].Value2),"notice evidence "+n);
            if(prior!=0) {
                Check((string)sheet.Range["I"+n].Formula=="=G"+n+"-G"+prior &&
                      (string)sheet.Range["J"+n].Formula=="=H"+n+"-H"+prior,"predecessor formula "+n);
            }
        }
        Check((string)sheet.Range["B15"].Value2=="소급 증감 합계" &&
              sheet.Range["I15"].HasFormula && sheet.Range["J15"].HasFormula,"retro formulas");
        Number(sheet.Range["I15"],500,"retro employee");
        Number(sheet.Range["J15"],300,"retro employer");

        // Perturb both series in memory. December corrections must stay out of the retro totals.
        sheet.Range["G11"].Value2=107861.0;
        sheet.Range["H12"].Value2=107852.0;
        sheet.Range["G13"].Value2=142501.0;
        sheet.Range["H14"].Value2=142802.0;
        xl.CalculateFull();
        Number(sheet.Range["I11"],11,"second sequence probe");
        Number(sheet.Range["I12"],-11,"third sequence probe");
        Number(sheet.Range["J12"],-8,"current-month probe");
        Number(sheet.Range["I14"],499,"employee predecessor probe");
        Number(sheet.Range["J14"],302,"employer latest probe");
        Number(sheet.Range["I15"],499,"retro employee probe");
        Number(sheet.Range["J15"],302,"retro employer probe");
        Console.WriteLine("Ledger predecessor and retro total dependency probe matched");
        Console.WriteLine("Native Excel ledger recalculation matched");
    }
    // Approved revision 1 of each synthetic contract, with either P28 option.
    static void VerifyScenario(dynamic xl, dynamic book, string job) {
        Check(book.Worksheets.Count==2 && (bool)book.ReadOnly,"scenario read-only workbook");
        dynamic sheet=book.Worksheets[1], basis=book.Worksheets[2];
        Check((string)sheet.Name=="기준비교" && (string)basis.Name=="시험근거","scenario sheets");
        Check((bool)sheet.ProtectContents && (bool)basis.ProtectContents,"scenario protection");
        string title=(string)sheet.Range["B3"].Value2;
        bool admin=job=="A01", meal=title.Contains("SIM-MEAL-01");
        string version=meal?"SIM-MEAL-01":"SIM-STEP-01";
        Check(title.Contains(job) && title.Contains("승인 1판") && title.Contains(version) &&
              title==(string)basis.Range["B3"].Value2,"scenario context");
        Check(((string)basis.Range["B18"].Value2).Contains("CBA25-SJ-202612-v1.1") &&
              ((string)basis.Range["B20"].Value2).Contains(version),"scenario versions");
        string original=(string)basis.Range["B19"].Value2, trial=(string)basis.Range["B21"].Value2;
        Check(original.Length==64 && trial.Length==64 && original!=trial,"scenario identities");
        int[] before=admin?
            new int[]{2144500,164000,50000,160000,19957,9979,133041,79825,13305,500000}:
            new int[]{2144500,164000,70000,30000,160000,20315,10158,135433,81260,13544,500000};
        int[] after=meal?
            (admin?new int[]{2144500,164000,50000,170000,20028,10014,133519,80112,13352,500000}:
                   new int[]{2144500,164000,70000,30000,170000,20387,10194,135912,81547,13592,500000}):
            (admin?new int[]{2144500,168000,50000,160000,19985,9993,133232,79939,13324,500000}:
                   new int[]{2144500,168000,70000,30000,160000,20344,10172,135625,81375,13563,500000});
        int oldTotal=admin?3274607:3329210;
        int newTotal=meal?(admin?3285525:3340132):(admin?3278973:3333579);
        int direct=meal?(admin?10:11):8, units=meal?1:4, proposed=meal?170000:42000;
        xl.CalculateFull();
        for(int n=6;n<before.Length+7;n++) {
            int oldAmount=n==6?oldTotal:before[n-7], newAmount=n==6?newTotal:after[n-7];
            Number(sheet.Range["C"+n],oldAmount,"approved amount "+n);
            Number(sheet.Range["D"+n],newAmount,"trial amount "+n);
            Number(sheet.Range["E"+n],newAmount-oldAmount,"trial delta "+n);
            Check((bool)sheet.Range["D"+n].HasFormula,"trial amount formula "+n);
            Check((string)sheet.Range["E"+n].Formula=="=D"+n+"-C"+n,"trial delta formula "+n);
            Check(!String.IsNullOrEmpty((string)sheet.Range["F"+n].Value2),"trial reason "+n);
        }
        Check((bool)sheet.Range["C6"].HasFormula && (bool)sheet.Range["D6"].HasFormula,"scenario sums");
        Check(((string)sheet.Range["D"+direct].Formula).Replace("'","").Replace("$","")=="=시험근거!D8",
              "scenario direct amount reference");
        Number(basis.Range["D6"],proposed,"trial rate");
        Number(basis.Range["D7"],units,"trial count");
        Number(basis.Range["E8"],meal?10000:4000,"trial direct change");
        Number(basis.Range["E9"],meal?10000:4000,"trial fixed change");
        int annual=admin?33366500:33966500;
        int annualTrial=annual+(meal?10000:4000)*12;
        Number(basis.Range["D10"],annualTrial,"trial annual");
        Number(basis.Range["D11"],2508,"trial hours");
        Check(Math.Abs((double)basis.Range["D12"].Value2-annualTrial/2508.0)<1e-8,"trial hourly");
        Number(basis.Range["D13"],291520,"trial employee");
        Number(basis.Range["D14"],345820,"trial employer");
        // Reset only the in-memory trial rate. The protected file remains read-only.
        basis.Unprotect("");
        basis.Range["D6"].Value2=meal?160000.0:41000.0;
        xl.CalculateFull();
        Number(basis.Range["D10"],annual,"annual rate reset");
        for(int n=6;n<=14;n++) Number(basis.Range["E"+n],0,"basis reset "+n);
        for(int n=6;n<before.Length+7;n++) {
            int expected=n==6?oldTotal:before[n-7];
            Number(sheet.Range["C"+n],expected,"approval unchanged "+n);
            Number(sheet.Range["D"+n],expected,"trial reset "+n);
            Number(sheet.Range["E"+n],0,"all deltas zero "+n);
        }
        Console.WriteLine("Native Excel scenario {0} recalculation and rate reset matched, all deltas zero",version);
    }
    static int RoundPay(long annual, int units, int method) {
        // Positive half-minute units. Exact integers keep each policy independent of Excel.
        long den=2508L*120;
        if (method==2) return (int)((((annual+1254)/2508)*units+60)/120);
        return (int)((annual*units+(method==0?den-1:den/2))/den);
    }
    static void RoundingTotals(dynamic sheet, dynamic basis, bool admin, bool revised,
                               int chosen, int annual, bool changed) {
        int[] weights={revised?240:180,revised?120:90,1200,720,120};
        int[] sums={0,0,0,0};
        int fixedPay=(admin?2518500:2568500)+500000;
        int weight=0;
        Number(basis.Range["E9"],annual,"annual ordinary earnings");
        Number(basis.Range["E10"],2508,"annual divisor");
        Check(Math.Abs((double)basis.Range["E11"].Value2-annual/2508.0)<1e-8,"hourly rate");
        Number(basis.Range["E12"],(annual+1254)/2508,"hourly half-up");
        Number(basis.Range["C15"],revised?90:60,"statutory minutes");
        Number(basis.Range["C16"],revised?120:90,"school minutes");
        Number(basis.Range["C17"],30,"additional school minutes");
        int statutory=RoundPay(annual,revised?90:60,0), school=RoundPay(annual,revised?120:90,0);
        Number(basis.Range["E15"],statutory,"statutory reference");
        Number(basis.Range["E16"],school,"school assumption");
        Number(basis.Range["E17"],school-statutory,"school difference");
        Number(basis.Range["C18"],480,"holiday first part");
        Number(basis.Range["C19"],120,"holiday excess");
        Number(basis.Range["E20"],RoundPay(annual,720,0),"combined holiday premium");
        Number(basis.Range["E23"],RoundPay(annual,120,0),"excluded overlap");
        for (int i=0;i<weights.Length;i++) {
            int n=i+6, u=weights[i];
            weight+=u;
            Number(sheet.Range["C"+n],u,"weighted minutes "+n);
            Check((bool)sheet.Range["D"+n].HasFormula &&
                  Math.Abs((double)sheet.Range["D"+n].Value2-annual/2508.0*u/120)<1e-7,"raw wage "+n);
            for(int m=0;m<3;m++) {
                int amount=RoundPay(annual,u,m);
                sums[m]+=amount;
                string cell="EFG"[m].ToString()+n;
                Check((bool)sheet.Range[cell].HasFormula,"time formula "+cell);
                Number(sheet.Range[cell],amount,"time amount "+cell);
            }
            if(chosen==3) Check(sheet.Range["H"+n].Value2==null,"no aggregate allocation "+n);
            else Number(sheet.Range["H"+n],RoundPay(annual,u,chosen)-RoundPay(annual,u,0),"item delta "+n);
        }
        sums[3]=RoundPay(annual,weight,3);
        for(int m=0;m<4;m++) {
            int n=15+m;
            Check((bool)sheet.Range["E"+n].HasFormula && (bool)sheet.Range["G"+n].HasFormula,"total formulas "+n);
            Number(sheet.Range["E"+n],sums[m],"additional "+n);
            Number(sheet.Range["F"+n],fixedPay,"other items "+n);
            Number(sheet.Range["G"+n],fixedPay+sums[m],"gross "+n);
            Number(sheet.Range["H"+n],sums[m]-sums[0],"delta "+n);
        }
        Number(sheet.Range["H11"],sums[chosen]-sums[0],"chosen difference");
        if (!changed) {
            int gross = admin?(revised?3284585:3274607):(revised?3339368:3329210);
            Number(sheet.Range["G15"],gross,"original gross");
        }
    }
    static void VerifyRounding(dynamic xl, dynamic book, string job) {
        Check(book.Worksheets.Count==2 && (bool)book.ReadOnly,"rounding read-only workbook");
        dynamic sheet=book.Worksheets[1], basis=book.Worksheets[2];
        Check((string)sheet.Name=="끝수비교" && (string)basis.Name=="시급가산","rounding sheets");
        Check((bool)sheet.ProtectContents && (bool)basis.ProtectContents,"rounding protection");
        string title=(string)sheet.Range["B3"].Value2;
        bool admin=job=="A01", revised=title.Contains("승인 2판");
        Check(title.Contains(job) && title.Contains("S01-ROUND-01") &&
              (revised || title.Contains("승인 1판")) && title==(string)basis.Range["B3"].Value2,
              "rounding approval context");
        string[] codes={"CEIL","ITEM","HOUR","TOTAL"};
        int method=-1;
        for(int i=0;i<codes.Length;i++) if(title.EndsWith(" · "+codes[i]))method=i;
        Check(method>=0,"rounding method");
        Check((string)sheet.Range["C"+(15+method)].Value2=="선택","selected method");
        int annual=admin?33366500:33966500;
        xl.CalculateFull();
        RoundingTotals(sheet,basis,admin,revised,method,annual,false);
        // All probes are confined to the read-only in-memory copy and discarded on close.
        basis.Unprotect("");
        int minutes=revised?90:60;
        basis.Range["C15"].Value2=(double)(minutes+2);
        xl.CalculateFull();
        Number(basis.Range["E15"],RoundPay(annual,minutes+2,0),"statutory change probe");
        Number(sheet.Range["G15"],admin?(revised?3284585:3274607):(revised?3339368:3329210),
               "statutory comparison excluded");
        basis.Range["C15"].Value2=(double)minutes;
        basis.Range["C7"].Value2=1002508.0;
        xl.CalculateFull();
        RoundingTotals(sheet,basis,admin,revised,method,annual+2508,true);
        Console.WriteLine("Native Excel rounding {0}, four methods, +1 hourly and statutory isolation matched",codes[method]);
    }
    static void SettlementTotals(dynamic sheet, dynamic basis, bool admin, bool revised, int probe) {
        int[] items=admin?new[]{revised?26609:19957,revised?13305:9979,133041,79825,13305}:
                          new[]{revised?27087:20315,revised?13544:10158,135433,81260,13544};
        int before=items[0]+items[1], after=items[2]+items[3]+items[4];
        int fixedPay=admin?3018500:3068500;
        int gross=admin?(revised?3284585:3274607):(revised?3339368:3329210);
        string[] codes={"EXTRA","OT","HOL_BASE","HOL_ADD","NIGHT"};
        for(int i=0;i<items.Length;i++) {
            int row=i+6;
            Check((string)basis.Range["B"+row].Value2==(i<2?"2026-12-07":"2026-12-25") &&
                  (string)basis.Range["C"+row].Value2==(i<2?"지급일 전":"지급일 후") &&
                  (string)basis.Range["D"+row].Value2==codes[i] &&
                  (string)sheet.Range["B"+(17+i)].Value2==codes[i],"settlement source "+row);
            Number(basis.Range["F"+row],items[i]+(i==2?probe:0),"settlement amount "+row);
        }
        int[] targets={6,7,8,9,10,11,12,14,15,17,18,19,20,21};
        int[] expected={fixedPay,before,0,after,gross,after,0,before,after,
                        items[0],items[1],items[2],items[3],items[4]};
        for(int i=0;i<targets.Length;i++) {
            int row=targets[i];
            int delta=(row==9 || row==10 || row==11 || row==15 || row==19)?probe:0;
            Check((bool)sheet.Range["E"+row].HasFormula && (bool)sheet.Range["F"+row].HasFormula,
                  "settlement comparison formula "+row);
            Number(sheet.Range["D"+row],expected[i],"settlement snapshot "+row);
            Number(sheet.Range["E"+row],expected[i]+delta,"settlement linked amount "+row);
            Number(sheet.Range["F"+row],delta,"settlement difference "+row);
        }
    }
    static void VerifySettlement(dynamic xl, dynamic book, string job) {
        Check(book.Worksheets.Count==2 && (bool)book.ReadOnly,"settlement read-only workbook");
        dynamic sheet=book.Worksheets[1], basis=book.Worksheets[2];
        Check((string)sheet.Name=="정산요약" && (string)basis.Name=="근무근거","settlement sheets");
        Check((bool)sheet.ProtectContents && (bool)basis.ProtectContents,"settlement protection");
        string title=(string)sheet.Range["B3"].Value2;
        bool admin=job=="A01", revised=title.Contains("승인 2판");
        Check(title.Contains(job) && title.Contains("S01-SETTLE-01") &&
              (revised || title.Contains("승인 1판")) && title==(string)basis.Range["B3"].Value2,
              "settlement approval context");
        string dates=(string)sheet.Range["B4"].Value2;
        Check(dates.Contains("2026-12-17") && dates.Contains("2026-12-31 (가상 검토일)") &&
              dates.Contains("실제 지급일 미확정") && (string)sheet.Range["B14"].Value2=="2026-12-07" &&
              (string)sheet.Range["B15"].Value2=="2026-12-25","settlement dates");
        xl.CalculateFull();
        SettlementTotals(sheet,basis,admin,revised,0);
        // Change the 25th's holiday base in the temporary, read-only workbook only.
        basis.Unprotect("");
        basis.Range["F8"].Value2=(double)basis.Range["F8"].Value2+1.0;
        xl.CalculateFull();
        SettlementTotals(sheet,basis,admin,revised,1);
        Console.WriteLine("Native Excel settlement {0} revision {1}, date split and +1 isolation matched",job,revised?2:1);
    }
    static void LeaveTotals(dynamic sheet, bool admin, int probe) {
        int[] server={admin?3:2,admin?2:3,3,8};
        int[] change={probe,0,-probe,0};
        for (int i=0;i<4;i++) {
            int row=i+6;
            Number(sheet.Range["C"+row],server[i],"leave server "+row);
            Number(sheet.Range["D"+row],server[i]+change[i],"leave Excel count "+row);
            Number(sheet.Range["E"+row],change[i],"leave difference "+row);
            Check((bool)sheet.Range["D"+row].HasFormula && (bool)sheet.Range["E"+row].HasFormula,
                  "leave live formulas "+row);
        }
    }
    static void VerifyLeave(dynamic xl, dynamic book, string job) {
        Check(book.Worksheets.Count==2 && (bool)book.ReadOnly,"leave read-only workbook");
        dynamic sheet=book.Worksheets[1], basis=book.Worksheets[2];
        Check((string)sheet.Name=="근태사례" && (string)basis.Name=="판정근거","leave sheets");
        Check((bool)sheet.ProtectContents && (bool)basis.ProtectContents,"leave protection");
        string title=(string)sheet.Range["B3"].Value2;
        Check(title.Contains(job) && title.Contains("S01-LEAVE-01") && title.Contains("2026-12")
              && title==(string)basis.Range["B3"].Value2,"leave case context");
        bool admin=job=="A01";
        string[] ids={"BREAK-BASE","BREAK-WORK","BREAK-MISSING","LEAVE-ANNUAL","LEAVE-UNPAID",
                      "LEAVE-MISSING","ABSENCE-DAY","ABSENCE-MISSING"};
        string[] labels={admin?"유급":"무급","유급","미정","유급","무급","미정","무급","미정"};
        for (int i=0;i<ids.Length;i++) {
            int row=i+11, refRow=i+6;
            Check((string)sheet.Range["D"+row].Value2==ids[i] && (string)basis.Range["B"+refRow].Value2==ids[i]
                  && (string)sheet.Range["E"+row].Value2==labels[i],"leave case "+ids[i]);
            string missing=(string)basis.Range["F"+refRow].Value2;
            Check(!String.IsNullOrWhiteSpace(missing) && (missing!="해당 없음")== (labels[i]=="미정"),
                  "leave missing evidence "+ids[i]);
            foreach(string col in new[]{"C","D","E"})
                Check(!String.IsNullOrWhiteSpace((string)basis.Range[col+refRow].Value2),"leave evidence "+ids[i]);
        }
        xl.CalculateFull();
        LeaveTotals(sheet,admin,0);
        // Change only the temporary, read-only workbook and restore the unresolved example.
        sheet.Unprotect("");
        sheet.Range["E13"].Value2="유급";
        xl.CalculateFull();
        LeaveTotals(sheet,admin,1);
        sheet.Range["E13"].Value2="미정";
        xl.CalculateFull();
        LeaveTotals(sheet,admin,0);
        Console.WriteLine("Native Excel leave {0}, 8 cases and review reclassification matched",job);
    }
    static void WeeklyTotals(dynamic sheet, bool admin, bool revised, int outside, int inside) {
        int[] minutes={2250, revised?2370:2340,2250,2400,1800};
        int extra=admin?(revised?39914:29936):(revised?40631:30473);
        int holiday=admin?226171:230237, premium=admin?79825:81260;
        for (int i=0;i<5;i++) {
            int r=i+6;
            Number(sheet.Range["C"+r],minutes[i]+(i==0?outside:i==1?inside:0),"weekly minutes "+r);
            Number(sheet.Range["D"+r],i==0?1800:minutes[i]+(i==1?inside:0),"weekly in-month "+r);
            Number(sheet.Range["E"+r],i<3?150:120,"weekly paid break "+r);
            Number(sheet.Range["F"+r],i==1?30:i==3?60:0,"weekly unpaid break "+r);
            Number(sheet.Range["G"+r],i==3?600:0,"weekly holiday "+r);
            Number(sheet.Range["H"+r],i==3?120:0,"weekly night "+r);
            Number(sheet.Range["I"+r],0,"weekly excess "+r);
            Number(sheet.Range["J"+r],0,"weekly limit "+r);
            Check((string)sheet.Range["K"+r].Value2==(i==4?"확인 필요":"유급 가정"),"weekly rest "+r);
            Number(sheet.Range["J"+(i+13)],i==1?extra:i==3?holiday+inside:0,"weekly additional "+r);
            Number(sheet.Range["K"+(i+13)],i==3?premium+inside:0,"weekly holiday premium "+r);
        }
        int[] server={revised?10620:10590,660,90,600,120,extra+holiday,premium};
        for (int i=0;i<server.Length;i++) {
            int r=i+13, delta=(i==0 || i>=5)?inside:0;
            Number(sheet.Range["C"+r],server[i],"monthly source "+r);
            Number(sheet.Range["D"+r],server[i]+delta,"monthly calculated "+r);
            Number(sheet.Range["E"+r],delta,"monthly difference "+r);
            Check((bool)sheet.Range["D"+r].HasFormula && (bool)sheet.Range["E"+r].HasFormula,
                  "weekly comparison formula "+r);
        }
        Number(sheet.Range["J18"],extra+holiday+inside,"monthly additional");
        Number(sheet.Range["K18"],premium+inside,"monthly premium");
    }
    static void VerifyWeekly(dynamic xl, dynamic book, string job) {
        Check(book.Worksheets.Count==2 && (bool)book.ReadOnly,"weekly read-only workbook");
        dynamic sheet=book.Worksheets[1], detail=book.Worksheets[2];
        Check((string)sheet.Name=="주간검산" && (string)detail.Name=="일별근거","weekly sheets");
        Check((bool)sheet.ProtectContents && (bool)detail.ProtectContents,"weekly protection");
        string title=(string)sheet.Range["B3"].Value2;
        bool admin=job=="A01", revised=title.Contains("승인 2판");
        Check(title.Contains(job) && title.Contains("S01-WEEK-01") && title.Contains("2026-12")
              && (revised || title.Contains("승인 1판")) && title==(string)detail.Range["B3"].Value2,
              "weekly approval context");
        for (int i=0;i<35;i++) {
            DateTime day=new DateTime(2026,11,30).AddDays(i);
            int row=i+6;
            Check((string)detail.Range["B"+row].Value2==day.ToString("yyyy-MM-dd",System.Globalization.CultureInfo.InvariantCulture)
                  && (string)detail.Range["C"+row].Value2==(day.Month==12?"귀속":"월외"),"weekly date "+row);
            if (day.Month!=12) {
                Number(detail.Range["K"+row],0,"out-of-month pay "+row);
                Number(detail.Range["L"+row],0,"out-of-month premium "+row);
            }
        }
        xl.CalculateFull();
        WeeklyTotals(sheet,admin,revised,0,0);
        detail.Unprotect("");
        // Nov 30 belongs to week 1, but neither its work nor its pay belongs to December.
        detail.Range["E6"].Value2=451.0;
        detail.Range["K6"].Value2=1.0;
        detail.Range["L6"].Value2=1.0;
        xl.CalculateFull();
        WeeklyTotals(sheet,admin,revised,1,0);
        // Positive control: a minute on Dec 7 and a won of premium on Dec 25 do count.
        detail.Range["E6"].Value2=450.0;
        detail.Range["K6"].Value2=0.0;
        detail.Range["L6"].Value2=0.0;
        double m=(double)detail.Range["E13"].Value2;
        double h=(double)detail.Range["K31"].Value2, p=(double)detail.Range["L31"].Value2;
        detail.Range["E13"].Value2=m+1;
        detail.Range["K31"].Value2=h+1;
        detail.Range["L31"].Value2=p+1;
        xl.CalculateFull();
        WeeklyTotals(sheet,admin,revised,0,1);
        detail.Range["E13"].Value2=m;
        detail.Range["K31"].Value2=h;
        detail.Range["L31"].Value2=p;
        xl.CalculateFull();
        WeeklyTotals(sheet,admin,revised,0,0);
        Console.WriteLine("Native Excel weekly {0} revision {1}, 35 days and boundary isolation matched",job,revised?2:1);
    }
    static int SchoolInt(object value, string name) {
        Check(value is double && (double)value >= 0 && (double)value <= Int32.MaxValue &&
              (double)value == Math.Truncate((double)value), "school numeric cell "+name);
        return (int)(double)value;
    }
    static void SchoolTotals(dynamic sheet, int[] amounts, int[] counts, int institutionDelta, int pendingDelta) {
        // The workbook preserves server totals separately from Excel's own totals.
        for(int i=0;i<amounts.Length;i++) {
            int r=13+i, delta=i>=2?institutionDelta:0;
            string sum="GHIJ"[i]+"8";
            Number(sheet.Range["C"+r],amounts[i],"school server amount "+r);
            Number(sheet.Range[sum],amounts[i]+delta,"school row sum "+sum);
            Number(sheet.Range["D"+r],amounts[i]+delta,"school calculated amount "+r);
            Number(sheet.Range["E"+r],delta,"school amount difference "+r);
            Check((bool)sheet.Range[sum].HasFormula && (bool)sheet.Range["D"+r].HasFormula &&
                  (bool)sheet.Range["E"+r].HasFormula,"school amount formulas "+r);
        }
        for(int i=0;i<counts.Length;i++) {
            int r=13+i, delta=i==1?pendingDelta:0;
            Number(sheet.Range["H"+r],counts[i],"school server count "+r);
            Number(sheet.Range["I"+r],counts[i]+delta,"school calculated count "+r);
            Number(sheet.Range["J"+r],delta,"school count difference "+r);
            Check((bool)sheet.Range["I"+r].HasFormula && (bool)sheet.Range["J"+r].HasFormula,
                  "school count formulas "+r);
        }
        Number(sheet.Range["F8"],counts[0],"school included contracts");
        Number(sheet.Range["K8"],counts[1]+pendingDelta,"school pending contracts");
        Check((bool)sheet.Range["F8"].HasFormula && (bool)sheet.Range["K8"].HasFormula,
              "school total count formulas");
    }
    static void VerifySchool(dynamic xl, dynamic book) {
        Check(book.Worksheets.Count==2 && (bool)book.ReadOnly,"school read-only workbook");
        dynamic sheet=book.Worksheets[1], detail=book.Worksheets[2];
        Check((string)sheet.Name=="학교집계" && (string)detail.Name=="계약현황","school sheets");
        Check((bool)sheet.ProtectContents && (bool)detail.ProtectContents,"school protection");
        string title=(string)sheet.Range["B3"].Value2;
        Check(title.Contains("S01") && title.Contains("2026-12") &&
              title==(string)detail.Range["B3"].Value2,"school reporting period");
        xl.CalculateFull();
        int[] amounts=new int[4], counts=new int[6], included=new int[2], pending=new int[2];
        for(int i=0;i<2;i++) {
            int r=6+i;
            string code=i==0?"A01":"C01";
            Check((string)sheet.Range["B"+r].Value2==code && (string)detail.Range["B"+r].Value2==code,
                  "school contract order "+r);
            int rev=SchoolInt(sheet.Range["D"+r].Value2,"D"+r);
            included[i]=SchoolInt(sheet.Range["F"+r].Value2,"F"+r);
            Check(included[i]==(rev==0?0:1),"school approval status "+r);
            counts[0]+=included[i];
            for(int k=1;k<counts.Length;k++) {
                string addr="EFGHI"[k-1].ToString()+r;
                int flag=SchoolInt(detail.Range[addr].Value2,addr);
                Check(flag<=(k==3?5:1),"school status flag "+addr);
                if(k==1) pending[i]=flag;
                counts[k]+=flag==0?0:1; // Mismatched notices count once per contract.
            }
            Number(sheet.Range["K"+r],pending[i],"school pending flag "+r);
            int gross=SchoolInt(sheet.Range["G"+r].Value2,"G"+r);
            int employee=SchoolInt(sheet.Range["H"+r].Value2,"H"+r);
            int employer=SchoolInt(sheet.Range["I"+r].Value2,"I"+r);
            Check(included[i]==1 || (gross==0 && employee==0 && employer==0),"school unapproved amount "+r);
            int cost=checked(gross+employer);
            Number(sheet.Range["J"+r],cost,"school cost "+r);
            int baseline=r+5;
            Check((string)detail.Range["B"+baseline].Value2==code,"school contract baseline "+r);
            Number(detail.Range["C"+baseline],gross,"school contract gross "+r);
            Number(detail.Range["E"+baseline],employee,"school contract employee "+r);
            Number(detail.Range["G"+baseline],employer,"school contract employer "+r);
            foreach(char col in "DFHI") {
                string address=col.ToString()+baseline;
                Check((bool)detail.Range[address].HasFormula,"school contract delta link "+address);
                Number(detail.Range[address],0,"school contract reconciliation "+address);
            }
            Check((bool)sheet.Range["J"+r].HasFormula && (bool)sheet.Range["K"+r].HasFormula,
                  "school per-contract formulas "+r);
            checked {
                amounts[0]+=gross;
                amounts[1]+=employee;
                amounts[2]+=employer;
                amounts[3]+=cost;
            }
        }
        SchoolTotals(sheet,amounts,counts,0,0);
        // Perturb each insurance contribution separately, including unapproved
        // rows. Only an included contract may alter the two affected totals.
        sheet.Unprotect("");
        for(int i=0;i<2;i++) {
            int r=6+i;
            double original=(double)sheet.Range["I"+r].Value2;
            sheet.Range["I"+r].Value2=original+1;
            xl.CalculateFull();
            SchoolTotals(sheet,amounts,counts,included[i],0);
            // Even on an excluded row, the contract-level difference detects the edit.
            Number(detail.Range["H11"],i==0?1:0,"school A01 employer probe");
            Number(detail.Range["H12"],i==1?1:0,"school C01 employer probe");
            sheet.Range["I"+r].Value2=original;
            xl.CalculateFull();
            SchoolTotals(sheet,amounts,counts,0,0);
            Number(detail.Range["H"+(r+5)],0,"school employer probe restored "+r);
        }
        // The pending flag is a separate cross-sheet dependency, never a pay component.
        detail.Unprotect("");
        detail.Range["E6"].Value2=(double)(1-pending[0]);
        xl.CalculateFull();
        Number(sheet.Range["K6"],1-pending[0],"school pending link probe");
        SchoolTotals(sheet,amounts,counts,0,1-2*pending[0]);
        detail.Range["E6"].Value2=(double)pending[0];
        xl.CalculateFull();
        Number(sheet.Range["K6"],pending[0],"school pending link restored");
        SchoolTotals(sheet,amounts,counts,0,0);
        Console.WriteLine("Native Excel school recalculation matched, one-won and pending probes restored");
        Console.WriteLine("{{\"approved\":{0},\"pending\":{1},\"total\":{2},\"employee\":{3},\"employer\":{4},\"cost\":{5}}}",
                          counts[0],counts[1],amounts[0],amounts[1],amounts[2],amounts[3]);
    }
    [STAThread]
    static int Main(string[] args) {
        if(args.Length==1 && args[0]=="School") args=new[]{"S01","School"};
        bool school=args.Length==2 && args[1]=="School";
        string[] modes={"Edit","Verify","Pair","Offset","Notice","RestoreNotice","VerifyNotice","VerifyLedger","VerifyScenario","VerifyRounding","VerifySettlement","VerifyLeave","VerifyWeekly"};
        if(args.Length!=2 || (args[0]!="A01" && args[0]!="C01" && !(school && args[0]=="S01")) ||
           (!school && Array.IndexOf(modes,args[1])<0)) return 3;
        dynamic xl=null, book=null;
        string step="startup";
        try {
            bool noticeEdit=args[1]=="Notice" || args[1]=="RestoreNotice", notice=args[1]=="VerifyNotice";
            bool edit=args[1]=="Edit" || noticeEdit, admin=args[0]=="A01", offset=args[1]=="Offset";
            string file=Path.GetFullPath(school?"school.xlsx":edit?"issued.xlsx":"result.xlsx");
            string target=Path.GetFullPath("returned.xlsx");
            if (args[1]!="Pair") Check(File.Exists(file) && (!edit || !File.Exists(target)),"invalid fixture");
            xl=Activator.CreateInstance(Type.GetTypeFromProgID("Excel.Application",true));
            xl.EnableEvents=false;
            xl.AutomationSecurity=3;
            Console.WriteLine("Microsoft Excel {0} build {1}",(object)xl.Version,(object)xl.Build);
            if (args[1]=="Pair") {
                foreach (string name in new[]{"attendance","allowance"}) {
                    step="resave "+name;
                    string path=Path.GetFullPath(name+".xlsx");
                    string resaved=Path.GetFullPath(name+"-saved.xlsx");
                    Check(File.Exists(path) && !File.Exists(resaved),"input pair unavailable");
                    book=xl.Workbooks.Open(path,0,true);
                    Check(book!=null,"Excel workbook unavailable");
                    book.SaveAs(resaved,51);
                    book.Close(false);
                    book=null;
                }
                Console.WriteLine("Native Excel pair saved");
                return 0;
            }
            step="open";
            book=xl.Workbooks.Open(file,0,true);
            Check(book!=null,"workbook unavailable");
            if(school) {
                step="school latest approvals and pending counts";
                VerifySchool(xl,book);
                return 0;
            }
            if(args[1]=="VerifyWeekly") {
                step="weekly time and month boundary";
                VerifyWeekly(xl,book,args[0]);
                return 0;
            }
            if(args[1]=="VerifyLeave") {
                step="leave counts and missing evidence";
                VerifyLeave(xl,book,args[0]);
                return 0;
            }
            if(args[1]=="VerifySettlement") {
                step="settlement date and item split";
                VerifySettlement(xl,book,args[0]);
                return 0;
            }
            if(args[1]=="VerifyRounding") {
                step="rounding and premiums";
                VerifyRounding(xl,book,args[0]);
                return 0;
            }
            if(args[1]=="VerifyScenario") {
                step="scenario comparison";
                VerifyScenario(xl,book,args[0]);
                return 0;
            }
            if(args[1]=="VerifyLedger") {
                step="notice ledger";
                VerifyLedger(xl,book,args[0]);
                return 0;
            }
            Check(book.Worksheets.Count==(edit?1:7),"sheet count");
            dynamic sheet=book.Worksheets[1];
            if (edit) {
                step="update";
                if(noticeEdit) {
                    EditNotice(sheet,args[0],args[1]=="RestoreNotice");
                } else {
                    sheet.Range["E10"].Value2=new DateTime(2026,12,7,19,0,0).ToOADate();
                    sheet.Range[admin?"E15":"E16"].Value2=admin?26609.0:27087.0;
                    sheet.Range[admin?"E16":"E17"].Value2=admin?13305.0:13544.0;
                }
                step="save";
                book.SaveAs(target,51);
                book.Close(false);
                book=null;
                Console.WriteLine(noticeEdit?"Native Excel "+args[1]+" SaveAs completed":"Native Excel SaveAs completed");
            } else {
                step="recalculate";
                xl.CalculateFull();
                int total=offset || notice?(admin?3274607:3329210):(admin?3284585:3339368);
                int[] expected={notice?4:offset?2:0,offset || notice?10590:10620,total,total,0,291520,345820};
                for(int n=0;n<expected.Length;n++) {
                    string a="C"+(6+n);
                    Number(sheet.Range[a],expected[n],a);
                }
                dynamic lines=book.Worksheets[2];
                for(int i=6;i<=(admin?15:16);i++) {
                    Check(lines.Range["F"+i].HasFormula,"formula "+i);
                    int amount=Convert.ToInt32(lines.Range["E"+i].Value2);
                    Number(lines.Range["F"+i],amount,"F"+i);
                    int adjustment=offset && i==6?1000:offset && i==7?-1000:0;
                    Number(lines.Range["G"+i],amount+adjustment,"G"+i);
                    Number(lines.Range["H"+i],-adjustment,"H"+i);
                    Number(lines.Range["K"+i],0,"K"+i);
                }
                dynamic ins=book.Worksheets[3];
                for(int i=6;i<=11;i++) {
                    Number(ins.Range["E"+i],Employee[i-6],"employee "+i);
                    Number(ins.Range["I"+i],Employer[i-6],"employer "+i);
                    if(!notice) {
                        Number(ins.Range["G"+i],0,"employee delta "+i);
                        Number(ins.Range["K"+i],0,"employer delta "+i);
                    }
                }
                step="comparison";
                Comparison(xl,book,admin,offset,total,notice);
                Console.WriteLine(notice?"Native Excel notice recalculation matched":
                                  offset?"Native Excel offset recalculation matched":"Native Excel recalculation matched");
            }
            return 0;
        } catch (Exception e) {
            Console.WriteLine("Excel check stopped during "+step+" "+e.GetType().Name+" "+e.HResult);
            if(e is InvalidDataException) Console.WriteLine(e.Message);
            return 2;
        } finally {
            if(book!=null) try { book.Close(false); } catch { Console.WriteLine("Check workbook prompt."); }
            if(xl!=null) {
                try { xl.Quit(); } catch { Console.WriteLine("Check Excel prompt."); }
                Marshal.FinalReleaseComObject(xl);
            }
        }
    }
}
