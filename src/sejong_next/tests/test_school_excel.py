"""학교집계의 승인 범위, 건수, 금액 대조와 산출물 경계를 확인한다."""
from copy import deepcopy
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import excelio
if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


class TestSchoolExcel(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit

    def sheet_data(self, raw):
        output = []
        with ZipFile(BytesIO(raw)) as archive:
            self.assertIsNone(archive.testzip())
            doc = ET.fromstring(archive.read('xl/workbook.xml'))
            self.assertEqual([s.get('name') for s in doc.findall('.//{*}sheet')], ['학교집계', '계약현황'])
            self.assertEqual(doc.find('{*}calcPr').get('fullCalcOnLoad'), '1')
            for name in archive.namelist():
                self.assertNotRegex(name, r'vbaProject|externalLinks|embeddings|connections|docProps')
                if name.endswith('.rels'):
                    for rel in ET.fromstring(archive.read(name)):
                        self.assertNotEqual(rel.get('TargetMode'), 'External')
            for i in (1, 2):
                root = ET.fromstring(archive.read(f'xl/worksheets/sheet{i}.xml'))
                self.assertEqual(root.find('{*}sheetProtection').get('sheet'), '1')
                self.assertEqual(root.find('{*}pageSetup').get('fitToWidth'), '1')
                values, formulas = {}, {}
                for cell in root.findall('.//{*}c'):
                    addr = cell.get('r')
                    self.assertNotIn(cell.get('s'), ('7', '8'))
                    value = cell.findtext('{*}v')
                    values[addr] = int(value) if value is not None else cell.findtext('{*}is/{*}t')
                    if cell.find('{*}f') is not None:
                        self.assertIsNotNone(value)
                        formulas[addr] = cell.findtext('{*}f')
                output.append((values, formulas))
        return output

    def export(self, role='editor'):
        current = self.app.status(role)['school']
        raw = self.app.export(role, 'school-export', {'snapshot':current['snapshot']})
        (s, f), (d, g) = self.sheet_data(raw)
        self.assertEqual(s['B3'], d['B3'])
        self.assertIn('2026-12', s['B3'])
        self.assertIn('조회 전용', s['B3'])
        self.assertIn(current['snapshot'][:12], d['B18'])
        self.assertNotIn(current['snapshot'], d['B18'])
        self.assertNotIn(current['snapshot'], str(s))
        for n, row in enumerate(current['rows'], 6):
            for sheet in (s, d):
                self.assertEqual(sheet[f'B{n}'], row['contract'])
            self.assertEqual(s[f'K{n}'], d[f'E{n}'])
            self.assertEqual(d[f'J{n}'], row['reason'])
            self.assertEqual(d[f'C{n}'], row['state'])
            self.assertEqual([d[f'{col}{n+5}'] for col in 'DFHI'], [0]*4)
            for col, ref in zip('GHI', 'CEG', strict=True):
                self.assertEqual(s[f'{col}{n}'], d[f'{ref}{n+5}'])
        for n, col in enumerate('GHIJ',13):
            self.assertEqual([s[f'{k}{n}'] for k in 'CDE'], [s[col+'8'],s[col+'8'],0])
            self.assertEqual(f[f'E{n}'],f'D{n}-C{n}')
            self.assertEqual(f[col+'8'], f'SUMIF($F$6:$F$7,1,{col}6:{col}7)')
        for n in range(13,19):
            self.assertEqual([s[f'I{n}'], s[f'J{n}']], [s[f'H{n}'],0])
            self.assertEqual(f[f'J{n}'],f'I{n}-H{n}')
        self.assertEqual(f['J6'],'IF(F6=1,G6+I6,0)')
        self.assertEqual(f['K7'],"'계약현황'!E7")
        self.assertEqual(f['I14'],'K8')
        self.assertEqual(g['H11'],"'학교집계'!I6-G11")
        self.assertEqual(g['G8'],'COUNTIF(G6:G7,">0")')
        return s, d

    def test_initial_and_first_pending_are_separate(self):
        s, d = self.export()
        self.assertEqual([s[col+'8'] for col in 'FGHIJK'], [0]*6)
        self.assertEqual([s['I17'], d['H8']], [2,2])
        pending = self.upload()
        s, d = self.export('approver')
        self.assertIsNone(s['E6'])
        self.assertEqual([s[col+'8'] for col in 'FGHIJK'], [0,0,0,0,0,1])
        self.assertEqual([s[f'I{i}'] for i in range(13,19)], [0,1,0,0,1,0])
        self.assertEqual([d['D6'], d['E6'], d['H6'], d['H7']], [pending,1,0,1])

    def test_previous_revision_and_draft_amounts_excluded(self):
        first = self.first_revision()
        self.first_revision('C01')
        change = self.app.change('editor','correct',ledger.correction('A01',self.edit()))
        s, d = self.export()
        self.assertEqual((s['E6'], d['D6']), (first, change))
        self.assertEqual([s[col+'8'] for col in 'FGHIJK'], [2,6603817,583040,691640,7295457,1])
        self.assertNotIn(3284585, s.values())
        self.app.change('approver','approve',ledger.body('A01',1,id=change))
        s, d = self.export('approver')
        self.assertEqual([s[col+'8'] for col in 'FGHIJK'], [2,6613795,583040,691640,7305435,0])
        self.assertEqual((s['D6'],s['E6'],d['D6']), (2,change,None))
        self.assertNotIn(3274607, s.values())
        self.assertNotIn(3274607, d.values())

    def test_held_draft_keeps_only_approved_amounts(self):
        first = self.first_revision('C01')
        change = self.app.change('editor','correct',ledger.correction('C01',self.edit('C01'),balance=False))
        s, d = self.export()
        self.assertEqual([s[col+'8'] for col in 'FGHIJK'], [1,3329210,291520,345820,3675030,1])
        self.assertEqual([s[f'I{i}'] for i in range(13,19)], [1,1,1,0,1,0])
        self.assertEqual((s['E7'],d['D7'],d['F7']), (first,change,1))

    def test_notice_counts_contracts_not_insurance_lines(self):
        self.first_revision('C01')
        school = self.app.status('editor')['school']
        school['rows'][1].update(notice=3, state='고지 확인', reason='고지 차이 3종')
        school['totals']['notice'] = 1
        (s,_), (d,_) = self.sheet_data(excelio.school_report(school))
        self.assertEqual((d['G7'],d['G8'],s['I16']), (3,1,1))

    def test_reject_inconsistent_or_formula_like_sources(self):
        self.first_revision()
        current = self.app.status('editor')['school']
        for changes in (dict(revision=0), dict(revision=True), dict(contract='C01'),
                        dict(cost=1), dict(included=False), dict(batch=None),
                        dict(pending=True), dict(missing=True), dict(held=True),
                        dict(employer=-1), dict(notice=6), dict(reason='  =A1+5'),
                        dict(state='+SUM(B1)'), dict(job=('C5', 10))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                a=deepcopy(current)
                a['rows'][0].update(changes)
                excelio.school_report(a)
        for key in current['totals']:
            with self.subTest(key=key), self.assertRaises(ValueError):
                a=deepcopy(current)
                a['totals'][key] += 1
                excelio.school_report(a)

    def test_export_is_not_an_input_or_correction(self):
        current = self.app.status('editor')['school']
        original = deepcopy(current)
        raw = excelio.school_report(current)
        self.assertEqual(current, original)
        with self.assertRaises(ValueError):
            excelio.read_pair(raw, raw)
        with self.assertRaises(ValueError):
            excelio.read_edit(raw, b'local-demo-test')
