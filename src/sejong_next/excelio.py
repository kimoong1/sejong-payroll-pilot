"""세종 급여 시범 앱의 제한된 XLSX 입출력. 외부 참조와 입력 수식은 실행하지 않는다."""
from __future__ import annotations

import copy
import hashlib
import hmac
import io
import json
import re
import zlib
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

_LAYOUT = json.loads((Path(__file__).parent / "data" / "layout.json").read_text(encoding="utf-8-sig"))
_SPECS = {spec["meta_values"][-1]: spec for spec in _LAYOUT.values()}
_X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_P = "http://schemas.openxmlformats.org/package/2006/relationships"
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_NUMBER = re.compile(r"-?[0-9]{1,14}(?:\.[0-9]{1,24})?")
_RRN = re.compile(r"(?<![0-9])[0-9]{6}[\s‐‑–-]*[0-9]{7}(?![0-9])")
_PART = re.compile(
    r"\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core)\.xml|"
    r"xl/(?:workbook|styles|sharedStrings|theme/theme[0-9]+|tables/table[0-9]+|"
    r"worksheets/sheet[0-9]+)\.xml|xl/(?:_rels/workbook|worksheets/_rels/sheet[0-9]+)\.xml\.rels"
)
_LIMIT = 2 * 1024 * 1024
_MAXROW = 1200
_BAD = "허용된 XLSX 서식과 파일 크기를 확인하세요."
_META = "기관·계약·귀속월·묶음·서식판을 확인하세요."
_EDIT = "정정본의 서명·행·고정값을 확인하고 다시 발행하세요."
_EDIT_GUIDE = "행 순서를 유지한 채 .xlsx로 저장한 뒤 앱에서 파일과 정정 사유를 선택하세요."
_PREVIOUS_GUIDE = "정정 사유는 앱에서 기록합니다. 행을 추가하거나 순서를 바꾸면 접수할 수 없습니다."
_NOTICE_GUIDE = "본인 고지액은 E열, 기관 고지액은 G열에 입력하세요. 0원은 숫자 0, 아직 고지가 없으면 ‘미고지’를 입력합니다."
_NOTICE_COLUMNS = {"E": "본인고지액", "G": "기관고지액"}
_NOTICE_IDS = ("N01", "N02", "N03", "N04", "N05")
_LAST_WAGE = {"A01": 20, "C01": 21}
_SAVE_GUIDE = "   |   .xlsx로 저장한 뒤 앱에서 파일과 정정 사유를 선택하세요."
_EDIT_CONTEXT = re.compile(r"승인 ([1-9][0-9]{0,18})판 · 발급 시점 검산 #([1-9][0-9]{0,18})" + re.escape(_SAVE_GUIDE))


class FormError(ValueError):
    """고정된 안내문만 전달한다. ZIP·XML 라이브러리의 예외와 구별한다."""


def _need(condition, message=_BAD):
    if not condition:
        raise FormError(message)


def _xml(payload):
    # UTF-8 부품만 허용한다. 엔터티 선언 등은 파싱 전에 차단한다.
    s = payload.decode("utf-8-sig")
    _need("\0" not in s and "<!" not in s.upper())
    root = ET.fromstring(s)
    for node in root.iter():
        local = node.tag.rsplit("}", 1)[-1]
        if local in {"f", "formula", "formula1", "formula2", "calculatedColumnFormula",
                     "totalsRowFormula", "externalReference", "hyperlink", "oleObject", "definedName"}:
            raise FormError("입력 파일의 수식·이름 정의·외부 링크는 허용하지 않습니다.")
        if local in {"row", "col"}:
            _need(node.get("hidden", "0") in ("0", "false"), "숨긴 행과 열은 허용하지 않습니다.")
        if local == "Relationship":
            target = node.get("Target", "")
            _need(node.get("TargetMode", "Internal") == "Internal" and
                  re.fullmatch(r"/?[a-zA-Z0-9./_-]+", target) and "//" not in target and
                  node.get("Type", "").split("/")[-1] in
                  {"worksheet", "styles", "table", "sharedStrings", "theme", "officeDocument",
                   "core-properties", "extended-properties"}, "외부 연결과 첨부 개체는 허용하지 않습니다.")
        if local in ("Default", "Override"):
            _need(not re.search("macro|vba|activex|external", node.get("ContentType", ""), re.I))
    return root


def _text(element):
    return "".join(node.text or "" for node in element.iter("{%s}t" % _X))


def _cells(root, strings, sheet_name=None):
    _need(root.tag == f"{{{_X}}}worksheet")
    cells, rows = {}, set()
    for row in root.findall("./{*}sheetData/{*}row"):
        n = row.get("r", "")
        _need(re.fullmatch(r"[1-9]\d{0,3}", n) and int(n) <= _MAXROW and n not in rows,
              "중복 행 또는 입력 범위 초과입니다.")
        rows.add(n)
        seen = set()
        for cell in row.findall("{*}c"):
            addr = cell.get("r", "")
            _need(re.fullmatch("[A-Z]" + n, addr) and addr not in seen, "셀 위치가 겹치거나 범위를 벗어납니다.")
            seen.add(addr)
            kind = cell.get("t", "n")
            _need(kind in {"s", "str", "inlineStr", "n", "d"}, "셀의 문자·숫자 형식을 확인하세요.")
            _need(len(cell.findall("{*}v")) <= 1 and len(cell.findall("{*}is")) <= 1)
            value = cell.findtext("{*}v")
            inline = cell.find("{*}is")
            if inline is not None:
                _need(kind == "inlineStr" and not value)
                value = _text(inline)
            if value in (None, ""):
                continue
            if kind == "s":
                _need(re.fullmatch("[0-9]{1,6}", value) and int(value) < len(strings))
                value = strings[int(value)]
            if value:
                _need(len(value) <= 512 and not value.lstrip().startswith(("=", "@", "+")),
                      "셀에 수식이나 긴 문장을 입력할 수 없습니다.")
                if _RRN.search(value):
                    # Excel은 분 단위 일시도 13자리 소수부를 가진 숫자로 저장할 수 있다.
                    date_cell = ((sheet_name=="정정입력" and addr=="E10")
                                 or (sheet_name=="실제기록" and addr[0] in "DE" and int(n)>=10)
                                 or (sheet_name=="근무계획" and addr[0] in "FG" and int(n)>=10))
                    if date_cell and kind=="n" and re.fullmatch(r"[0-9]{5}\.[0-9]{13}",value):
                        _instant(value)
                    else:
                        # 서명 범위의 B7 안내만 13자리 원장 번호를 허용한다. 번호 추출은 서명 확인 뒤에 한다.
                        context = (sheet_name == "정정입력" and addr == "B7" and kind in {"inlineStr", "s", "str"}
                                   and _EDIT_CONTEXT.fullmatch(value))
                        _need(context or re.fullmatch(r"(?:발행 번호   [0-9a-fA-F]{32}|검증 서명   [0-9a-f]{64})", value),
                              "숫자 형식이 맞지 않습니다. 원본 양식과 입력한 자릿수를 확인하세요.")
                cells[addr] = value
    return cells


def _read(blob, names, *alternatives):
    _need(isinstance(blob, bytes) and 0 < len(blob) <= _LIMIT and blob.startswith(b"PK\x03\x04"))
    try:
        parts = {}
        with ZipFile(io.BytesIO(blob)) as book:
            _need(len(book.infolist()) <= 48)
            size = 0
            for item in book.infolist():
                name = item.filename
                size += item.file_size
                _need(name == item.orig_filename and _PART.fullmatch(name) and name not in parts
                      and item.compress_type in (ZIP_STORED, ZIP_DEFLATED) and not item.flag_bits & 1
                      and item.file_size <= _LIMIT and size <= 4 * _LIMIT)
                parts[name] = _xml(book.read(item))
        _need("[Content_Types].xml" in parts and "_rels/.rels" in parts)
        workbook = parts["xl/workbook.xml"]
        prop = workbook.find("{*}workbookPr")
        _need(prop is None or prop.get("date1904", "0") in ("0", "false"), "1900 날짜 체계를 사용하세요.")
        links = {}
        for rel in parts["xl/_rels/workbook.xml.rels"]:
            _need(rel.get("Id") not in links)
            target = rel.get("Target", "")
            links[rel.get("Id")] = target[1:] if target.startswith("/") else "xl/" + target
        sheets = workbook.findall("./{*}sheets/{*}sheet")
        actual = [s.get("name") for s in sheets]
        _need(any(actual == list(expected) for expected in (names, *alternatives)),
              "필수 시트의 이름·개수·순서를 확인하세요.")
        source = parts.get("xl/sharedStrings.xml")
        strings = [_text(s) for s in source] if source is not None else []
        tables, used = {}, set()
        for sheet in sheets:
            _need(sheet.get("state", "visible") == "visible", "숨긴 시트는 허용하지 않습니다.")
            path = links[sheet.get(f"{{{_R}}}id")]
            _need(path not in used and path.startswith("xl/worksheets/sheet"))
            used.add(path)
            tables[sheet.get("name")] = _cells(parts[path], strings, sheet.get("name"))
        _need(used == {name for name in parts if name.startswith("xl/worksheets/sheet")})
        return tables
    except (ET.ParseError, UnicodeError, BadZipFile, KeyError, IndexError, RuntimeError,
            OSError, OverflowError, zlib.error, NotImplementedError):
        raise FormError(_BAD) from None


def _integer(value):
    text = str(value)
    _need(_NUMBER.fullmatch(text), "금액과 분은 정수로 입력하세요.")
    number = Decimal(text)
    _need(number == int(number) and 0 <= number < 10**12, "음수·소수·범위를 벗어난 금액이나 분을 확인하세요.")
    return int(number)


def _instant(value, day_only=False):
    message = "날짜 또는 일시를 분 단위로 확인하세요."
    _need(isinstance(value, str), message)
    if _NUMBER.fullmatch(value):
        minutes = Decimal(value) * 1440
        _need(0 < minutes < 200000000 and abs(minutes - round(minutes)) < Decimal("0.00005"), message)
        dt = datetime(1899, 12, 30) + timedelta(minutes=round(minutes))
    else:
        _need(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}" +
                           ("" if day_only else r"[T ][0-9]{2}:[0-9]{2}(?::00(?:\.0+)?)?(?:\+09:00)?"),
                           value), message)
        try:
            dt = datetime.fromisoformat(value.split("+")[0])
        except ValueError:
            raise FormError(message) from None
    _need(1901 <= dt.year <= 2199 and (not day_only or (dt.hour, dt.minute) == (0, 0)), message)
    return dt.date().isoformat() if day_only else dt.isoformat(timespec="minutes")


def _field(name, value):
    if value is None:
        return None
    if name == "날짜":
        return _instant(value, True)
    if name in {"예정시작", "예정종료", "시작일시", "종료일시"}:
        return _instant(value)
    if name in {"예정근로분", "유급휴게분", "명세액", "기지급액", "차수", "본인고지액", "기관고지액"}:
        return _integer(value)
    if name.endswith(("ID", "코드", "참조")):
        _need(_ID.fullmatch(value), "식별자·코드·승인참조 형식을 확인하세요.")
    _need(value == value.strip() and len(value) <= 100, "앞뒤 공백 또는 긴 입력값을 확인하세요.")
    return value


def read_input(blob: bytes) -> dict:
    """근태표 또는 수당명세서 한 부를 읽고 모든 시트의 종류와 메타를 대조한다."""
    tables = _read(blob, _SPECS["ATTENDANCE"]["sheets"], _SPECS["ALLOWANCE"]["sheets"])
    kind = "ATTENDANCE" if list(tables) == list(_SPECS["ATTENDANCE"]["sheets"]) else "ALLOWANCE"
    spec = _SPECS[kind]
    data = {}
    for name, cells in tables.items():
        def line(n, width):
            return [cells.get(chr(66 + i) + str(n)) for i in range(width)]

        _need(line(5, 6) == spec["meta_headers"], _META)
        meta = line(6, 6)
        _need(all(meta) and meta[-1] == kind and meta[4] == spec["meta_values"][4]
              and all(_ID.fullmatch(meta[i]) for i in (0, 1, 3))
              and re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", meta[2]), _META)
        _need(data.setdefault("meta", meta) == meta, _META)
        fields = spec["sheets"][name]["fields"]
        head = spec["headers_row"]
        _need(line(head, len(fields)) == fields, "9행의 열 이름과 순서를 확인하세요.")
        _need(all("B" <= a[0] <= chr(65 + len(fields)) for a in cells if int(a[1:]) >= head),
              "입력 범위 밖에 값이 있습니다.")
        records, ids = [], set()
        for n in range(head + 1, max(int(a[1:]) for a in cells) + 1):
            values = line(n, len(fields))
            _need(values[0] and values[0] not in ids, "빈 행 또는 중복 행 ID를 확인하세요.")
            ids.add(values[0])
            records.append({k: _field(k, v) for k, v in zip(fields, values)})
        _need(records or name == "보험고지", "근무계획·실제기록·지급항목이 필요합니다.")
        data[name] = records
    return data


def join_inputs(attendance: dict, allowance: dict) -> dict:
    """read_input 결과 두 부의 종류, 메타 5개 항목 및 계획 ID 연결을 검증한다."""
    meta = attendance["meta"][:5]
    _need(attendance["meta"][5] == "ATTENDANCE" and allowance["meta"][5] == "ALLOWANCE"
          and allowance["meta"][:5] == meta, _META)
    data = {**attendance, **allowance, "meta": meta}
    plans = {p["계획ID"] for p in data["근무계획"]}
    _need(all(e["계획ID"] in plans for e in data["실제기록"]) and
          all(p["계획ID"] is None or p["계획ID"] in plans for p in data["지급항목"]),
          "계획 ID 연결을 확인하세요.")
    return data


def read_pair(attendance: bytes, allowance: bytes) -> dict:
    """근태와 수당을 읽는다. 입력 행과 열의 순서를 임의로 바꾸지 않는다."""
    return join_inputs(read_input(attendance), read_input(allowance))

# 자체 발행 서식은 고정된 형식만 사용한다. 일반 문자열은 무조건 inlineStr로 출력한다.
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_MAIN = "application/vnd.openxmlformats-officedocument.spreadsheetml."


def _styles(trial=False):
    fonts = "".join(
        f'<font>{"<b/>" if bold else ""}<sz val="{size}"/><color rgb="FF{color}"/>'
        '<name val="맑은 고딕"/></font>'
        for color, size, bold in [("193049", 10, False), ("FFFFFF", 16, True), ("FFFFFF", 10, True),
                                  ("135D5B", 10, True), ("7D4B06", 10, True), ("5B6F81", 9, False)])
    fills = '<fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
    fills += "".join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{color}"/>'
                     '<bgColor indexed="64"/></patternFill></fill>'
                     for color in ["16344E", "156965", "E3F2F1", "F0F5F8", "FFF0C2", "FFFFFF"])
    # 기본·표제·설명·열 머리글·본문·숫자·합계·편집일시·편집액·메타·키·강조·숫자 강조
    specs = [(0, 0, 0), (1, 2, 0), (3, 4, 0), (2, 3, 0), (0, 5, 0), (0, 5, 3),
             (3, 4, 3), (4, 6, 164), (4, 6, 3), (0, 7, 0), (5, 7, 0), (4, 6, 0), (4, 6, 3),
             (0, 5, 164), (0, 5, 165), (0, 5, 166), (3, 4, 165)]
    hourly_formats = ""
    if trial:
        specs.extend([(3, 4, 167), (3, 4, 168)])
        hourly_formats = ('<numFmt numFmtId="167" formatCode="#,##0.000000"/>'
                          '<numFmt numFmtId="168" formatCode="+#,##0.000000;-#,##0.000000;0"/>')
    formats = ""
    for i, (font, fill, fmt) in enumerate(specs):
        alignment = "center" if i == 3 else "right" if fmt else "left"
        unlocked = ' applyProtection="1"' if i in (7, 8) else ""
        protection = '<protection locked="0"/>' if unlocked else ""
        formats += (f'<xf fontId="{font}" fillId="{fill}" borderId="0" numFmtId="{fmt}" xfId="0" '
                    f'applyNumberFormat="1" applyFont="1" applyFill="1" applyAlignment="1"{unlocked}>'
                    f'<alignment horizontal="{alignment}" vertical="center" wrapText="1" '
                    f'indent="{0 if i == 3 else 1}"/>{protection}</xf>')
    return (f'<styleSheet xmlns="{_X}"><numFmts count="{5 if trial else 3}"><numFmt numFmtId="164" '
            'formatCode="yyyy-mm-dd hh:mm"/>'
            '<numFmt numFmtId="165" formatCode="+#,##0;-#,##0;0"/>'
            '<numFmt numFmtId="166" formatCode="+#,##0&quot;분&quot;;-#,##0&quot;분&quot;;0&quot;분&quot;"/>'
            f'{hourly_formats}</numFmts>'
            f'<fonts count="6">{fonts}</fonts><fills count="8">{fills}</fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(specs)}">{formats}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _clean(value):
    s = str(value)
    _need(len(s) < 32768 and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", s), "출력할 문자열을 확인하세요.")
    return escape(s)


class _Sheet:
    def __init__(self, name, widths, freeze=5):
        self.name, self.widths, self.freeze = name, widths, freeze
        self.rows, self.merges, self.values = [], [], {}

    def row(self, values, styles=4, height=25, merge=False):
        n = len(self.rows) + 1
        if isinstance(styles, int):
            styles = [styles] * len(values)
        if merge:
            self.merges.append(f"B{n}:{chr(65 + len(self.widths))}{n}")
        cells = []
        for col, (value, style) in enumerate(zip(values, styles, strict=True), 66):
            addr = f"{chr(col)}{n}"
            prefix = f'<c r="{addr}" s="{style}"'
            if value is None:
                cells.append(prefix + "/>")
            elif isinstance(value, tuple):
                formula, cached = value
                if isinstance(cached, Decimal):
                    _need(cached.is_finite())
                else:
                    cached = int(cached)
                cells.append(prefix + f'><f>{_clean(formula)}</f><v>{cached}</v></c>')
            elif isinstance(value, datetime):
                serial = (value - datetime(1899, 12, 30)).total_seconds() / 86400
                cells.append(prefix + f'><v>{serial}</v></c>')
            elif isinstance(value, int):
                self.values[addr] = str(value)
                cells.append(prefix + f'><v>{value}</v></c>')
            else:
                if value != "":
                    self.values[addr] = str(value)
                cells.append(prefix + f' t="inlineStr"><is><t xml:space="preserve">{_clean(value)}</t></is></c>')
        self.rows.append(f'<row r="{n}" ht="{height}" customHeight="1">{"".join(cells)}</row>')

    def band(self, text, style=2, height=27):
        self.row([text], style, height, True)

    def xml(self):
        cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
                       for i, w in enumerate([3] + self.widths, 1))
        merged = "".join(f'<mergeCell ref="{ref}"/>' for ref in self.merges)
        trial = self.name in ("기준비교", "시험근거", "끝수비교", "시급가산", "정산요약", "근무근거",
                              "근태사례", "판정근거", "주간검산", "일별근거", "학교집계", "계약현황",
                              "마감점검", "항목별점검")
        protected = self.name == "정정입력" or trial
        protection = '<sheetProtection sheet="1" objects="1" scenarios="1"/>' if protected else ""
        props = '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>' if self.name == "정정대조" or trial else ""
        fit = f' fitToWidth="1" fitToHeight="{int(trial)}"' if props else ""
        return (f'<worksheet xmlns="{_X}">{props}<sheetViews><sheetView workbookViewId="0" showGridLines="0">'
                f'<pane ySplit="{self.freeze}" topLeftCell="A{self.freeze+1}" activePane="bottomLeft" state="frozen"/>'
                '</sheetView></sheetViews><sheetFormatPr defaultRowHeight="17"/>'
                f'<cols>{cols}</cols><sheetData>{"".join(self.rows)}</sheetData>{protection}'
                f'<mergeCells count="{len(self.merges)}">{merged}</mergeCells>'
                '<pageMargins left="0.35" right="0.35" top="0.5" bottom="0.5" header="0.2" footer="0.2"/>'
                f'<pageSetup orientation="landscape" paperSize="9"{fit}/></worksheet>')


def _book(sheets):
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        def write(path, body):
            archive.writestr(path, (_XML + body).encode("utf-8"))

        write("_rels/.rels", f'<Relationships xmlns="{_P}"><Relationship Id="rId1" '
              f'Type="{_R}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        write("xl/styles.xml", _styles(trial=any(s.name in ("시험근거", "시급가산") for s in sheets)))
        links = f'<Relationship Id="rStyle" Type="{_R}/styles" Target="styles.xml"/>'
        types = (f'<Override PartName="/xl/workbook.xml" ContentType="{_MAIN}sheet.main+xml"/>'
                 f'<Override PartName="/xl/styles.xml" ContentType="{_MAIN}styles+xml"/>')
        entries = ""
        for i, sheet in enumerate(sheets, 1):
            path = f"worksheets/sheet{i}.xml"
            write("xl/" + path, sheet.xml())
            links += f'<Relationship Id="rId{i}" Type="{_R}/worksheet" Target="{path}"/>'
            types += f'<Override PartName="/xl/{path}" ContentType="{_MAIN}worksheet+xml"/>'
            entries += f'<sheet name="{sheet.name}" sheetId="{i}" r:id="rId{i}"/>'
        write("xl/workbook.xml", f'<workbook xmlns="{_X}" xmlns:r="{_R}"><bookViews><workbookView/>'
              f'</bookViews><sheets>{entries}</sheets><calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
        write("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{_P}">{links}</Relationships>')
        write("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              f'<Default Extension="xml" ContentType="application/xml"/>{types}</Types>')
    return stream.getvalue()


def _signature(fixed, secret):
    _need(isinstance(secret, bytes) and secret, _EDIT)
    raw = json.dumps(fixed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(secret, b"SEJONG-XLSX-CORRECTION-1\0" + raw, hashlib.sha256).hexdigest()


def _target(data):
    found = [row for row in data["실제기록"] if row["기록ID"] == "E1207-05" and row["구간종류"] == "추가근로"]
    _need(len(found) == 1, "시범 정정 대상인 추가근로 기록을 확인하세요.")
    return found[0]


def _check_context(base, latest):
    # 두 값 모두 SQLite 원장의 양수 정수 키다. bool과 문자열은 받지 않는다.
    _need(all(type(n) is int and 0 < n < 2**63 for n in (base, latest)), _EDIT)


def make_edit(data: dict, token: str, secret: bytes, *, base: int | None = None,
              latest: int | None = None) -> bytes:
    """승인판을 기준으로 근태·명세와 보험 고지액 10칸만 편집할 수 있게 발행한다."""
    _need(isinstance(token, str) and re.fullmatch("[0-9a-fA-F]{32}", token), _EDIT)
    event = _target(data)
    last = _LAST_WAGE.get(data["meta"][1])
    notices = sorted(data["보험고지"], key=lambda item: item["고지ID"])
    _need(last == 10 + len(data["지급항목"]) and
          tuple(r["고지ID"] for r in notices) == _NOTICE_IDS, "승인판의 지급 항목과 보험 고지 5행을 확인하세요.")
    sheet = _Sheet("정정입력", [23, 15, 24, 24, 23, 18], 3)
    sheet.row([], height=7)
    sheet.band("세종특별자치시교육청   |   급여 정정 입력   ·   가상 자료 검산용", 1, 36)
    sheet.band("노란 칸에 바꿀 값만 입력하세요. 빈칸은 승인값을 유지합니다. 보험 고지액은 25~29행에 있습니다.", 2, 32)
    sheet.row(["기관", "계약", "귀속월", "묶음", "서식판"], 3)
    sheet.row(data["meta"], 9)
    sheet.band("발행 번호   " + token, 10, 19)
    guide = _EDIT_GUIDE
    if base is not None or latest is not None:
        _check_context(base, latest)
        guide = f"승인 {base}판 · 발급 시점 검산 #{latest}" + _SAVE_GUIDE
    sheet.band(guide, 10, 22)
    sheet.band(f"E10에 추가근로 종료일시를 입력하세요. E11부터 E{last}까지는 항목별 명세액을 원 단위로 입력합니다.", 2)
    sheet.row(["구분", "행 ID", "기존값", "정정값", "입력 단위"], 3)
    sheet.row(["추가근로 종료", event["기록ID"], event["종료일시"].replace("T", " "), None,
               "YYYY-MM-DD HH:MM"], [4, 4, 4, 7, 4], 32)
    for line in data["지급항목"]:
        sheet.row([line["항목명"], line["지급행ID"], line["명세액"], None, "원  ·  정수"],
                  [4, 4, 5, 8, 4], 30)
    if last == 20:
        sheet.row([], height=8)
    sheet.band("4대보험 고지액 정정     " + data["meta"][2] + " 귀속분     단위 원", 2, 31)
    sheet.band(_NOTICE_GUIDE, 10, 28)
    sheet.row(["보험", "고지 ID", "본인 승인액", "본인 정정액", "기관 승인액", "기관 정정액"], 3, 29)
    for item in notices:
        sheet.row([item["보험명"], item["고지ID"], item["본인고지액"], None,
                   item["기관고지액"], None], [4, 4, 5, 8, 5, 8], 30)
    sheet.band("검증 서명   " + _signature(sheet.values, secret), 10, 21)
    return _book([sheet])


def read_edit_context(blob: bytes, secret: bytes) -> tuple[str, dict, int | None, int | None]:
    """서명을 먼저 검증하고 발행 키·변경분·승인판·발급 당시 검산 번호를 반환한다."""
    cells = _read(blob, ["정정입력"])["정정입력"]
    _need(cells, _EDIT)
    end = max(int(addr[1:]) for addr in cells)
    # 기존 서식에서 서명 행을 옮겨 보험 입력 범위를 넓힐 수 없도록 안내문과
    # 고정값까지 검증한다. 마지막 행에서 거꾸로 편집 범위를 추정하지 않는다.
    last = _LAST_WAGE.get(cells.get("C5"))
    _need(last is not None and end in (last+1, 30), _EDIT)
    sig = cells.pop(f"B{end}", "")
    edit_values = {n: cells.pop(f"E{n}", None) for n in range(10, last+1)}
    amounts = {}
    if end == 30:
        _need(cells.get("B23") == _NOTICE_GUIDE and
              tuple(cells.get(f"C{n}") for n in range(25, 30)) == _NOTICE_IDS, _EDIT)
        for n in range(25, 30):
            for col, field in _NOTICE_COLUMNS.items():
                raw = cells.pop(f"{col}{n}", None)
                if raw is not None:
                    amounts[(cells[f"C{n}"], field)] = raw
    _need(hmac.compare_digest(sig.encode(), ("검증 서명   " + _signature(cells, secret)).encode()), _EDIT)
    guide = cells.get("B7", "")
    base = latest = None
    if guide not in (_EDIT_GUIDE, _PREVIOUS_GUIDE):
        context = _EDIT_CONTEXT.fullmatch(guide)
        _need(context, _EDIT)
        base, latest = map(int, context.groups())
        _check_context(base, latest)
    token = cells["B6"].split()[-1]
    patch = {}
    for n, raw in edit_values.items():
        if raw is not None:
            key, old = cells["C" + str(n)], cells.get("D" + str(n))
            parse = _instant if n == 10 else _integer
            value = parse(raw)
            if old is None or value != parse(old):
                patch[key] = value
    # 재확인을 위해 사용자가 명시한 0과 승인액을 그대로 보존한다. 빈칸은
    # patch에 없는 키이며, 미고지는 값이 None인 키다.
    for key, raw in amounts.items():
        patch[key] = None if raw == "미고지" else _notice_amount(raw)
    return token, patch, base, latest


def read_edit(blob: bytes, secret: bytes) -> tuple[str, dict]:
    """기존 호출자를 위한 호환 함수. 접수 시점의 원장 대조는 read_edit_context를 사용한다."""
    token, patch, _, _ = read_edit_context(blob, secret)
    return token, patch


def _notice_amount(value):
    message = "보험 고지액은 0~99,999,999 사이의 정수나 ‘미고지’를 입력하세요."
    _need(isinstance(value, str) or type(value) is int, message)
    try:
        amount = _integer(value)
    except ValueError:
        raise ValueError(message) from None
    _need(amount < 100_000_000, message)
    return amount


def apply_edit(data: dict, patch: dict) -> dict:
    updated = copy.deepcopy(data)
    event = _target(updated)
    lines = {row["지급행ID"]: row for row in updated["지급항목"]}
    notices = {row["고지ID"]: row for row in updated["보험고지"]}
    _need(isinstance(patch, dict) and event["기록ID"] not in lines, _EDIT)
    for key, value in patch.items():
        if key == event["기록ID"]:
            event["종료일시"] = _instant(value)
        elif key in lines:
            lines[key]["명세액"] = _integer(value)
        elif isinstance(key, tuple) and len(key) == 2:
            rid, field = key
            _need(rid in _NOTICE_IDS and rid in notices and field in _NOTICE_COLUMNS.values(), _EDIT)
            notices[rid][field] = None if value is None else _notice_amount(value)
        else:
            raise ValueError(_EDIT)
    return updated

def _start(name, widths, caption, description):
    sheet = _Sheet(name, widths)
    sheet.row([], height=7)
    sheet.band("세종특별자치시교육청    |    " + name, 1, 37)
    sheet.band(caption, 2, 29)
    sheet.band(description, 10, 29)
    return sheet


def _sum(col, n, total):
    return (f"SUM({col}6:{col}{n+5})", total) if n else total


def _item_formula(item):
    # 앱의 산정 엔진이 만든 산술식만 허용하며 원본 파일의 수식은 전달하지 않는다.
    text = item.get("formula") or ""
    if not text:
        return item["amount"]
    _need(isinstance(text, str) and len(text) < 240 and
          re.fullmatch(r"=?(?:[0-9.+*/() -]+|ROUNDUP\([0-9.+*/() -]+,0\))", text),
          "검산식에 지원하지 않는 연산이 있습니다.")
    return text.removeprefix("="), item["amount"]


def _comparison_sheet(caption, detail, changes, result):
    """이전 값은 승인 스냅샷으로 고정하고 이번 값은 검산표의 같은 항목에 연결한다."""
    sheet = _start("정정대조", [13, 36, 17, 24, 24, 17], caption, detail)
    headings = ["구분", "항목", "단위", "이전 승인판", "이번 검산", "순증감"]
    sheet.row(headings, 3)
    if changes is None:
        sheet.band("비교할 이전 승인판이 없습니다. 첫 승인 후 정정한 검산부터 변경 내역이 표시됩니다.", 4, 38)
        return sheet

    total, *effects = changes["effects"]
    _need(total["label"] == "지급 항목 합계" and total["after"] == result["total"],
          "승인판 대조 합계를 확인하세요.")
    sheet.row(["산정액", total["label"], "원", total["before"],
               ("'검산요약'!C8", total["after"]), ("F6-E6", total["delta"])], [2, 2, 2, 6, 6, 16], 32)
    # Formula references come only from the report layout, never from a submitted cell.
    inputs = changes["inputs"]
    if not inputs and not effects:
        sheet.band("입력값과 산정 결과가 이전 승인판과 같습니다. 보류 당시 금액은 처리 이력에서 확인하세요.", 4, 36)
        return sheet
    sheet.band(f"입력값 변경  {len(inputs)}건     금액은 원 단위이며 시각 차이는 분으로 표시합니다.", 2, 30)
    sheet.row(["구분", "근태 구간 또는 항목", "변경한 값", "이전 승인판", "이번 검산", "증감"], 3)
    source_rows = {item["id"]: n for n, item in enumerate(result["items"], 6)}
    policy_rows = {f"N{i:02}": i+5 for i in range(1, len(result["insurance"])+1)}
    for n, line in enumerate(inputs, 9):
        prior, current = line["before"], line["after"]
        label = [line["group"], line["label"], line["field"]]
        if line["unit"] == "일시":
            prior, current = datetime.fromisoformat(prior), datetime.fromisoformat(current)
            minutes = int((current - prior).total_seconds() / 60)
            values = [prior, current, (f"ROUND((F{n}-E{n})*1440,0)", minutes)]
            styles = [13, 13, 15]
        elif prior is None or current is None:
            values = ["미고지" if v is None else v for v in (prior, current)] + ["미대조"]
            styles = [11 if v is None else 5 for v in (prior, current)] + [11]
        else:
            delta = current - prior
            if line["group"] == "수당":
                col = {"명세액": "G", "기지급액": "I"}[line["field"]]
                current = (f"'수당검산'!{col}{source_rows[line['key']]}", current)
            elif line["group"] == "보험" and line["field"] in _NOTICE_COLUMNS.values():
                col = "F" if line["field"] == "본인고지액" else "J"
                current = (f"'보험대조'!{col}{policy_rows[line['key']]}", current)
            values = [prior, current, (f"F{n}-E{n}", delta)]
            styles = [5, 5, 14]
        sheet.row(label + values, [4, 4, 4] + styles, 30)

    # Keep line differences even if the total is zero. Mixing summary and detail
    # in one SUM would double count changes, so calculate the net only in row 6.
    if any(line["group"] == "보험" for line in inputs):
        sheet.band("본인과 기관의 고지액은 ‘보험대조’에서 각각 추정액과 비교합니다. 미고지 금액은 대조를 보류합니다.", 11, 31)
        if not effects:
            return sheet
    offset = result["diff"] == 0 and any(i["diff"] for i in result["items"])
    notice = "명세 차이 합계는 0원입니다. 차이가 남은 항목을 각각 확인하세요." if offset else "증감은 이번 검산값에서 이전 승인값을 뺀 값입니다."
    sheet.band(f"검산 결과 변경  {len(effects)}건     {notice}", 11 if offset else 2, 30)
    sheet.row(headings[:-1] + ["증감"], 3)
    sources = {"실근로": "'검산요약'!C7", "명세 합계": "'검산요약'!C9",
               "산출액과 명세 차이": "'검산요약'!C10", "보험 본인 추정": "'검산요약'!C11",
               "보험 기관 추정": "'검산요약'!C12",
               "기지급액 차감 후 잔액": f"'수당검산'!J{len(result['items'])+6}"}
    for n, item in enumerate(result["items"], 6):
        sources[item["label"]+" · 산출액"] = f"'수당검산'!E{n}"
        sources[item["label"]+" · 명세 차이"] = f"'수당검산'!H{n}"
    for n, line in enumerate(effects, len(sheet.rows)+1):
        label = line["label"]
        group = "항목별" if " · " in label else "전체"
        sheet.row([group, label, line["unit"], line["before"], (sources[label], line["after"]),
                   (f"F{n}-E{n}", line["delta"])], [4, 4, 4, 5, 5, 14], 30)
    if not effects:
        sheet.band("검산 결과에서 달라진 항목이 없습니다.", 4)
    return sheet


def report(data: dict, result: dict, revision: int, *, changes=None, detail="") -> bytes:
    """시범 산정 결과를 별도의 읽기용 서식으로 만든다. 모든 수식에 서버 기준 표시값을 둔다."""
    org, contract, period, batch, _ = data["meta"]
    status = f"승인판 {revision}" if revision else "승인 전 검산"
    caption = f"{org}   /   {contract}   ·   {period}   ·   {status}   ·   {batch}   |   가상 자료 검산용"
    items, insurance = result["items"], result["insurance"]
    count = len(items)
    pay = _start("수당검산", [10, 24, 44, 16, 16, 16, 15, 15, 16, 14], caption,
                 "명세차 = 산정액 − 명세액   ·   잔액 = 산정액 − 기지급액   ·   수식차 = 수식액 − 산정액   |   단위 원")
    pay.row(["행 ID", "지급 항목", "산정 근거", "산정액", "수식액", "명세액", "명세차", "기지급액", "잔액", "수식차"], 3)
    for n, item in enumerate(items, 6):
        pay.row([item["id"], item["label"], item["basis"], item["amount"], _item_formula(item),
                 item["declared"], (f"E{n}-G{n}", item["diff"]), item["paid"],
                 (f"E{n}-I{n}", item["amount"] - item["paid"]), (f"F{n}-E{n}", 0)],
                [4, 4, 4, 5, 5, 5, 12 if item["diff"] else 5, 5, 5, 5], 51)
    paid = sum(i["paid"] for i in items)
    pay_totals = [result["total"], result["total"], result["declared"], result["diff"],
                  paid, result["total"] - paid, 0]
    pay.row(["합계", None, "항목별 차이를 따로 확인하세요."] +
            [_sum(c, count, amt) for c, amt in zip("EFGHIJK", pay_totals)], [2]*3 + [6]*7, 32)

    policies = _start("보험대조", [20, 42, 17, 16, 15, 14, 17, 16, 15, 14], caption,
                      "원액은 끝수 처리 전 금액입니다. 차이는 본인과 기관별로 추정액에서 고지액을 뺀 값입니다. 고지가 없으면 ‘미대조’로 표시합니다.   |   단위 원")
    policies.row(["보험", "기준", "본인 원액", "본인 추정", "본인 고지", "본인 차이",
                  "기관 원액", "기관 추정", "기관 고지", "기관 차이"], 3)
    for n, entry in enumerate(insurance, 6):
        line, styles = [entry["label"], entry["basis"]], [4, 4]
        for side, col1, col2 in (("employee", "E", "F"), ("employer", "I", "J")):
            amount, notice = entry[side], entry["notice_" + side]
            diff = (f"{col1}{n}-{col2}{n}", amount - notice) if notice is not None else "미대조"
            line.extend([entry["raw_" + side], amount, "미고지" if notice is None else notice, diff])
            styles.extend([4, 5, 11 if notice is None else 5, 11 if notice is None else 12 if amount != notice else 5])
        policies.row(line, styles, 47)
    line = ["합계", "미고지가 있는 쪽만 합계 대조를 보류합니다."]
    for side, cols in (("employee", "EFG"), ("employer", "IJK")):
        notices = [x["notice_" + side] for x in insurance]
        line.extend([None, _sum(cols[0], len(insurance), result[side])])
        if None in notices or not notices:
            line.extend(["미고지", "미대조"])
        else:
            line.extend([_sum(cols[1], len(insurance), sum(notices)),
                         _sum(cols[2], len(insurance), result[side] - sum(notices))])
    policies.row(line, [2, 2] + [6]*8, 39)

    days = _start("일별근거", [20, 30, 17, 17, 17, 17, 17], caption,
                  "귀속월 안의 일자만 합산합니다. 시간 단위는 분입니다. 야간·휴일·연장 구분은 실근로와 겹칠 수 있어 더하지 않습니다.")
    days.row(["날짜", "구분", "실근로", "유급", "야간", "휴일", "연장"], 3)
    month = [day for day in result["days"] if day["date"].startswith(period + "-")]
    keys = ["minutes", "paid", "night", "holiday", "overtime"]
    for day in month:
        days.row([day["date"], day["kind"]] + [day[k] for k in keys], [4, 4] + [5]*5, 26)
    days.row(["귀속월 합계", None] + [_sum(c, len(month), sum(d[k] for d in month))
                                for c, k in zip("DEFGH", keys)], [2, 2] + [6]*5, 32)

    notes = _start("보류목록", [14, 22, 94], caption,
                   "보류 항목은 원본 자료와 대조해 다시 검산하세요. 계산에 사용한 기준은 ‘적용근거’ 시트에서 확인할 수 있습니다.")
    notes.row(["번호", "분류", "확인할 내용"], 3)
    for i, text in enumerate(result["issues"], 1):
        notes.row([i, "보류", text], 11, 49)
    if not result["issues"]:
        notes.row(["—", "대조 완료", "보류 항목이 없습니다."], 4, 38)
    for i, text in enumerate(result["notes"], 1):
        # 이전 검산판의 저장 문구는 보존하고, 결과서에서는 보험 대조 방법을 안내한다.
        text = text.replace("보험 고지·세금·급여 확정 및 실제 지급은 지원하지 않습니다.",
                            "‘보험대조’ 시트에서 본인과 기관의 고지 차이를 따로 확인하세요.")
        notes.row([i, "참고", text], 4, 49)

    main = _start("검산요약", [24, 23, 72], caption,
                  "‘정정대조’에서 이전 승인판과 비교하고 ‘보류목록’에서 항목별 차이를 확인하세요." if changes else
                  "보류 건수를 먼저 확인한 뒤 ‘수당검산’과 ‘보험대조’ 시트에서 항목별 차이를 확인하세요.")
    main.row(["구분", "검산값", "확인 기준"], 3)
    main.row(["보류 건수", len(result["issues"]), "보류목록에서 원인을 확인하세요." if result["issues"]
              else "각 항목의 계산 기준은 ‘적용근거’ 시트에 있습니다."], 11 if result["issues"] else 2, 33)
    records = [
        ("실근로분", "일별근거", "D", len(month), "minutes", "해당 월 안의 실제 근로시간을 분 단위로 집계했습니다."),
        ("산정액", "수당검산", "E", count, "total", "해당 월 지급 항목 합계입니다. 이하 금액 단위는 원입니다."),
        ("명세액", "수당검산", "G", count, "declared", "입력한 지급 항목 합계입니다."),
        ("명세차", "수당검산", "H", count, "diff", "산정액에서 명세액을 뺀 값입니다. 개별 차이도 확인하세요."),
        ("보험 본인 추정", "보험대조", "E", len(insurance), "employee", "본인 부담 보험료의 추정 합계입니다."),
        ("보험 기관 추정", "보험대조", "I", len(insurance), "employer", "기관 부담 추정액은 본인 부담액과 구분합니다.")]
    for title, name, col, rows, key, reason in records:
        main.row([title, (f"'{name}'!{col}{rows+6}", result[key]), reason], [4, 5, 4], 32)
    main.band("추가근로 내역   |   아래 금액은 산정액에 이미 포함된 값입니다.", 2, 32)
    main.row(["추가 지급분", result["additional"], "평일 추가분과 휴일 근로대가, 가산액을 합산합니다."], [4, 5, 4], 31)
    main.row(["그중 가산액", result["premium"], "연장·휴일·야간 가산액만 집계합니다."], [4, 5, 4], 31)
    rules = _start("적용근거", [26, 34, 79], caption,
                   "2025년 임금협약과 세종 학교 기준을 대조합니다. 평일 가산액은 법정 기준과 학교 가정을 나란히 확인하세요.")
    rules.row(["검사 항목","검산 적용값","근거와 확인 조건"],3)
    rows = [
        ("기준판",result["agreement_ref"],"2026.2.11 체결 당시 재직·예산 확보 가정. 2026.8.31 후 새 협약 미체결 시 효력 유지 조건부"),
        ("월정액",f"{result['monthly_regular']:,}원","협약 제2·3·5·6조, 세종 학교 기준. 가상 4급간, 해당 직종의 월 수당 포함"),
        ("연 명절휴가비",f"{result['annual_holiday']:,}원","협약 제4조. 설·추석분은 통상임금 환산에 반영. 12월에 별도 지급하지 않음"),
        ("연 상여금","1,000,000원","세종 계획 4-1, 4-4. 하반기 전부 재직으로 가정해 12월에는 500,000원 반영"),
        ("통상시급",f"{result['hourly']}원",f"연 {result['annual_ordinary']:,}원 ÷ {result['annual_hours']:,}시간. 시급은 표시만 소수 6자리. 항목별 최종 1원 미만 올림 가정"),
        ("평일 법정 가산",f"{result['statutory_ot_min']}분 · {result['statutory_ot_won']:,}원","법정 일·주 기준의 가산분. 학교 가정 금액과 중복 합산하지 않음"),
        ("학교 가산 가정",f"{result['school_ot_min']}분 · {result['school_ot_won']:,}원",f"지급항목에는 학교 가정만 반영. 법정 기준 대비 +{result['local_increment']:,}원. 지역협약 제61~63조 확인"),
        ("휴일 추가분 검토",f"{result['holiday_overlap_review_won']:,}원","휴일 8시간 초과분에 추가 50%가 별도 인정될 때의 참고액. 중복 해석 미확정으로 합계에서 제외"),
        ("최저임금 비교",f"차이 {result['margin']:,}원",f"보수적 비교액 {result['included']:,}원 - 가상 하한 {result['minimum']:,}원. 정식 산입 항목 재검토 필요"),
        ("정산 검토","추가 확인","후속 협약, 지역 중복 가산, 끝수 처리와 공단 고지, 17일 이후 근로의 정산 시점을 확인하세요."),
        ("첨부 협약 지문","SHA-256",result["agreement_digest"])]
    for row in rows:
        rules.row(list(row),4,45)
    comparison = _comparison_sheet(caption, detail or status, changes, result)
    return _book([main, pay, policies, days, notes, rules, comparison])


def notice_report(contract: str, ledger: dict) -> bytes:
    """계약의 등록된 가상 통지와 직전 차수 대비 증감을 독립된 검토표로 내보낸다."""
    rows = ledger["rows"]
    _need(rows, "등록된 보험 고지 이력이 없습니다.")
    caption = f"S01   /   {contract}   ·   2026년 12월   ·   가상 자료 검산용"
    history = _start("고지이력", [25, 15, 14, 14, 9, 16, 16, 15, 15], caption,
                     "증감은 같은 보험과 귀속월의 직전 통지와 비교합니다. 첫 통지의 증감은 0원입니다.   단위 원")
    history.row(["통지 번호", "보험", "귀속월", "반영월", "차수", "본인 고지", "기관 고지", "본인 증감", "기관 증감"], 3, 29)
    evidence = _start("통지근거", [25, 12, 25, 25, 28, 29, 13, 34], caption,
                      "통지 번호로 고지이력과 대조하세요. 원통지는 첫 고지, 직전 통지는 이번 증감을 계산한 기준입니다.")
    evidence.row(["통지 번호", "보험 ID", "원통지", "직전 통지", "등록 사유", "근거 번호", "검산 번호", "등록 시각"], 3, 29)
    positions, last = {}, {}
    totals = [0, 0]
    error = "통지의 순서와 원통지 연결 또는 증감액을 확인하세요."
    for n, line in enumerate(rows, 6):
        ref = line["ref"]
        period, applied = line["period"], line["applied"]
        key = (line["code"], period)
        previous = last.get(key)
        _need(ref not in positions and line["previous"] == (previous["ref"] if previous else None)
              and line["root"] == (previous["root"] if previous else ref)
              and line["seq"] == (previous["seq"]+1 if previous else 1), error)
        retro = period == "2026-11" and applied == "2026-12"
        deltas = []
        for side, (col, who, change) in enumerate((("G", "employee", "deltaEmployee"),
                                                   ("H", "employer", "deltaEmployer"))):
            _need(type(line[who]) is int and type(line[change]) is int, error)
            delta = line[who] - previous[who] if previous else 0
            _need(delta == line[change], error)
            # 통지 번호는 산식에 삽입하지 않고 이미 확인된 행 번호만 사용한다.
            deltas.append((f"{col}{n}-{col}{positions[previous['ref']]}", delta) if previous else 0)
            if retro:
                totals[side] += delta
        history.row([ref, line["label"], period, applied, line["seq"], line["employee"],
                     line["employer"], *deltas], [4, 4, 4, 2 if retro else 4, 5, 5, 5, 14, 14], 30)
        evidence.row([ref, line["code"], line["root"], line["previous"] or "—", line["reason"],
                      line["proof"], line["batch"], line["made"]], [4, 4, 4, 4, 4, 4, 5, 4], 41)
        positions[ref], last[key] = n, line

    _need(totals == [ledger["retroEmployee"], ledger["retroEmployer"]], error)
    end = len(rows) + 5
    sums = [(f"SUMIFS({col}6:{col}{end},$D$6:$D${end},$D{end+1},$E$6:$E${end},$E{end+1})", amount)
            for col, amount in zip("IJ", totals)]
    history.row(["소급 증감 합계", "전체", "2026-11", "2026-12", None, None, None, *sums], [2]*7 + [16, 16], 33)
    history.band("11월 귀속분 중 12월에 반영하는 증감만 따로 집계합니다. 이 금액은 급여 검산 합계에서 제외됩니다.", 10, 31)
    if ledger.get("mismatch"):
        history.band("12월 승인액과 최근 고지액이 다른 보험   " + ", ".join(ledger["mismatch"]), 11, 34)
    return _book([history, evidence])


def scenario_report(comparison: dict) -> bytes:
    """별도 비교표로만 내보낸다. 원장 승인액은 고정하고 수식은 이 서식 안에서만 연결한다."""
    c = comparison
    error = "승인판과 시험판의 식별값 및 항목별 증감을 확인하세요."
    _need(c["simulation"] is True and c["contract"] in ("A01", "C01") and
          all(type(c[k]) is int and c[k] > 0 for k in (
              "id", "revision", "units", "beforeAnnual", "afterAnnual", "annualHours")) and
          c["approvedHash"] != c["trialHash"] and
          all(re.fullmatch("[0-9a-f]{64}", c[k]) for k in ("approvedHash", "trialHash")), error)
    _need(all(type(c[k]) is int and c[k] >= 0 for k in (
        "beforeUnit", "afterUnit", "beforeMonthly", "afterMonthly", "employee", "employer")), error)
    items = c["items"]
    _need(len(items) == len({r["code"] for r in items}) and c["code"] in ("MEAL", "SERVICE") and
          any(r["code"] == c["code"] for r in items), error)
    for line in [c, *items]:
        _need(all(type(line[k]) is int for k in ("before", "after", "delta")) and
              line["after"] - line["before"] == line["delta"], error)
    direct = next(r for r in items if r["code"] == c["code"])
    for side in ("before", "after"):
        _need(direct[side] == c[side+"Unit"] * c["units"] and
              c[side] == sum(r[side] for r in items), error)
    _need(c["afterMonthly"] - c["beforeMonthly"] == direct["delta"] and
          c["afterAnnual"] - c["beforeAnnual"] == direct["delta"] * 12, error)
    hours = c["annualHours"]

    caption = (f'S01 / {c["contract"]}   ·   {c["job"]}   ·   {c["month"]}    |    '
               f'승인 {c["revision"]}판 · 검산 #{c["id"]}    |    시험판 {c["trialVersion"]}')
    sheet = _start("기준비교", [22, 17, 17, 15, 62], caption, str(c["reason"]))
    sheet.row(["지급 항목", "승인액", "시험액", "증감", "변경 근거"], 3, 28)
    last = len(items) + 6
    sheet.row(["지급 항목 합계", (f"SUM(C7:C{last})", c["before"]), (f"SUM(D7:D{last})", c["after"]),
               ("D6-C6", c["delta"]), "증감은 시험액에서 승인액을 뺀 금액입니다.   단위 원"],
              [2, 6, 6, 16, 2], 34)
    for n, line in enumerate(items, 7):
        # Only the server's integer factor enters this formula. Use the annual
        # numerator, not the six-decimal display of the hourly wage.
        changed = line["code"] == c["code"]
        units = line["premiumUnits"]
        _need(type(units) is int and 0 <= units <= 100000, error)
        if line["code"] in ("EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT"):
            divisor = hours * 120
            for side in ("before", "after"):
                _need(line[side] == (c[side+"Annual"]*units+divisor-1)//divisor, error)
            den = "'시험근거'!D11*120"
            trial = (f"INT(('시험근거'!D10*{units}+{den}-1)/({den}))", line["after"])
        else:
            _need(units == 0 and (changed or not line["delta"]), error)
            trial = ("'시험근거'!D8", line["after"]) if changed else (f"C{n}", line["after"])
        sheet.row([str(line["label"]), line["before"], trial, (f"D{n}-C{n}", line["delta"]), str(line["reason"])],
                  [2, 6, 6, 16, 2] if changed else [4, 5, 5, 14, 4], 41)
    sheet.band("가상 기준을 적용한 비교 결과입니다. 승인판은 그대로 유지됩니다. 단가와 가정은 ‘시험근거’에서 확인하세요.", 10, 31)

    basis = _start("시험근거", [22, 20, 20, 17, 57], caption, f'가상 기준   /   {c["label"]}')
    basis.row(["비교 항목", "승인판", "시험판", "증감", "산정 기준"], 3, 28)
    service = c["code"] == "SERVICE"
    basis.row([f'{direct["label"]} 단가', c["beforeUnit"], c["afterUnit"],
               ("D6-C6", c["afterUnit"]-c["beforeUnit"]), "급간당 단가" if service else "월 지급 단가"],
              [4, 5, 5, 14, 4], 28)
    basis.row(["인정 급간" if service else "적용 개월", c["units"], c["units"], ("D7-C7", 0),
               "승인판과 동일한 급간 적용" if service else "12월 한 달 적용"], [4, 5, 5, 14, 4], 28)
    basis.row([str(direct["label"]), ("C6*C7", direct["before"]), ("D6*D7", direct["after"]),
               ("D8-C8", direct["delta"]), "단가 × 인정 급간" if service else "단가 × 적용 개월"], [2, 6, 6, 16, 2], 31)
    basis.row(["월 고정액", c["beforeMonthly"], ("C9+E8", c["afterMonthly"]), ("D9-C9", direct["delta"]),
               "승인판의 월 고정액에 해당 항목의 증감을 반영합니다."], [4, 5, 5, 14, 4], 31)
    basis.row(["연 통상임금", c["beforeAnnual"], ("C10+E8*12", c["afterAnnual"]), ("D10-C10", direct["delta"]*12),
               "월 고정액의 증감을 12개월에 적용합니다."], [4, 5, 5, 14, 4], 29)
    basis.row(["연 기준시간", hours, ("C11", hours), ("D11-C11", 0), "두 판에 동일한 기준시간을 적용합니다."],
              [4, 5, 5, 14, 4], 29)
    hourly = [Decimal(c[k])/hours for k in ("beforeAnnual", "afterAnnual")]
    basis.row(["통상시급", ("C10/C11", hourly[0]), ("D10/D11", hourly[1]), ("D12-C12", hourly[1]-hourly[0]),
               "소수 여섯 자리로 표시하며 연 통상임금과 연 기준시간으로 수당을 계산합니다."],
              [2, 17, 17, 18, 2], 42)
    for n, (title, field) in enumerate((("보험 본인 추정", "employee"), ("보험 기관 추정", "employer")), 13):
        basis.row([title, c[field], (f"C{n}", c[field]), (f"D{n}-C{n}", 0), "보험별 결정 기준액 유지"],
                  [4, 5, 5, 14, 4], 26)
    for note in c["assumptions"]:
        basis.band(str(note), 10, 36)
    basis.band("산정 기준별 지문   /   SHA-256", 3, 27)
    for title, version, digest in (("승인판", "version", "approvedHash"), ("시험판", "trialVersion", "trialHash")):
        basis.band(f'{title}   ·   {c[version]}', 2, 24)
        basis.band(c[digest], 4, 24)
    return _book([sheet, basis])


def rounding_report(analysis: dict) -> bytes:
    """검산판의 시간 수당을 비교한다. 다른 판·파일이나 편집 셀에는 연결하지 않는다."""
    a = analysis
    problem = "비교 방식과 통상시급, 가중 근무 분 및 합계를 확인하세요."
    keys = ("CEIL", "ITEM", "HOUR", "TOTAL")
    method = a["method"]
    _need(a["readOnly"] is True and method in keys and a["contract"] in ("A01", "C01")
          and all(type(a[k]) is int and a[k] >= 0 for k in (
              "id", "revision", "monthly", "annualBonus", "annualHoliday", "annual", "hours",
              "roundedHourly", "statutoryMinutes", "schoolMinutes", "statutoryWon", "schoolWon",
              "schoolDelta", "holidayFirst", "holidayLater", "nightMinutes", "overlapWon",
              "total", "alternative", "additional", "alternativeAdditional"))
          and a["id"] and type(a["delta"]) is int, problem)
    annual, hours = a["annual"], a["hours"]
    _need(annual == a["monthly"]*12+a["annualBonus"]+a["annualHoliday"] and hours == 209*12, problem)
    denominator = hours*120
    rounded_hour = (annual+hours//2)//hours
    _need(a["roundedHourly"] == rounded_hour, problem)

    def ceil_pay(units):
        return (annual*units+denominator-1)//denominator

    def nearest(units):
        return (annual*units+denominator//2)//denominator

    def hour_first(units):
        return (rounded_hour*units+60)//120

    _need(a["schoolMinutes"] >= a["statutoryMinutes"]
          and a["schoolWon"] == ceil_pay(a["schoolMinutes"])
          and a["statutoryWon"] == ceil_pay(a["statutoryMinutes"])
          and a["schoolDelta"] == a["schoolWon"]-a["statutoryWon"]
          and a["overlapWon"] == ceil_pay(a["holidayLater"]), problem)
    items, methods = a["items"], a["methods"]
    _need(tuple(m["id"] for m in methods) == keys and
          tuple(item["code"] for item in items) == ("EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT"), problem)
    weights = [item["units"] for item in items]
    first, later = a["holidayFirst"], a["holidayLater"]
    _need(all(type(w) is int and 0 <= w <= 100000 for w in weights) and weights[0]%2 == 0
          and weights[1:] == [a["schoolMinutes"],2*(first+later),first+2*later,a["nightMinutes"]], problem)
    chosen = keys.index(method)
    sums = [sum(map(fn,weights)) for fn in (ceil_pay,nearest,hour_first)] + [nearest(sum(weights))]
    fixed = a["total"] - a["additional"]
    _need(fixed >= 0 and sums[0] == a["additional"] and sums[chosen] == a["alternativeAdditional"]
          and a["alternative"] == fixed+sums[chosen] and a["delta"] == sums[chosen]-sums[0], problem)
    for m, amount in zip(methods, sums):
        _need(all(type(m[k]) is int for k in ("additional", "total", "delta"))
              and (m["additional"],m["total"],m["delta"]) == (amount,fixed+amount,amount-sums[0]), problem)
    for item, w in zip(items, weights):
        expected = (ceil_pay(w), nearest(w), hour_first(w), None)[chosen]
        _need(type(item["before"]) is int and item["before"] == ceil_pay(w)
              and type(item["after"]) is type(expected) and item["after"] == expected
              and (item["delta"] is None if expected is None else
                   type(item["delta"]) is int and item["delta"] == expected-item["before"]), problem)

    state = f'승인 {a["revision"]}판' if a["revision"] else "미승인"
    caption = (f'S01 / {a["contract"]}   ·   {a["job"]}   ·   {a["month"]}    |    '
               f'{state} · 검산 #{a["id"]}    |    {a["version"]} · {method}')
    sheet = _start("끝수비교", [23, 12, 21, 18, 18, 20, 17], caption,
                   f'선택 방식    {a["label"]}    /    항목별 올림과 비교한 금액입니다.   단위 원')
    sheet.row(["지급 항목", "가중 분", "처리 전 금액", "항목별 올림", "항목별 반올림", "시급 먼저 반올림", "선택 증감"], 3, 30)
    # The only formula fragments are fixed worksheet references or numeric row indices.
    annual_ref, hours_ref, rounded_ref = ("'시급가산'!E9", "'시급가산'!E10", "'시급가산'!E12")

    def half_formula(ref):
        return f"INT(({annual_ref}*{ref}+{hours_ref}*60)/({hours_ref}*120))"

    unit_refs = ("'시급가산'!C14*2", "'시급가산'!C16", "'시급가산'!C21*2",
                 "'시급가산'!C18+'시급가산'!C19*2", "'시급가산'!C22")
    original_rows = (14, 16, 21, 20, 22)
    for n, (item,w,ref,original_row) in enumerate(zip(items,weights,unit_refs,original_rows), 6):
        raw = Decimal(annual*w)/denominator
        delta = None if chosen == 3 else (f'{"EFG"[chosen]}{n}-E{n}', item["delta"])
        sheet.row([str(item["label"]), (ref,w), (f"{annual_ref}*C{n}/({hours_ref}*120)",raw),
                   (f"'시급가산'!E{original_row}",ceil_pay(w)), (half_formula(f"C{n}"), nearest(w)),
                   (f"INT(({rounded_ref}*C{n}+60)/120)", hour_first(w)), delta],
                  [4,5,17,5,5,5,14 if chosen != 3 else 4], 30)
    sheet.row(["시간 수당 합계", ("SUM(C6:C10)",sum(weights)),
               ("SUM(D6:D10)",Decimal(annual*sum(weights))/denominator),
               *((f"SUM({col}6:{col}10)",val) for col,val in zip("EFG",sums)),
               (f"H{15+chosen}",a["delta"])], [2,6,17,6,6,6,16], 33)
    sheet.band("가중 분은 50%당 1배로 환산한 분입니다. 합계만 반올림할 때의 차액은 개별 수당에 배분하지 않습니다.", 10, 31)
    sheet.band("처리 단계별 지급액 비교    /    원장 금액 유지", 3, 27)
    sheet.row(["처리 방식","구분","적용 시급","시간 수당","그 외 지급액","공제 전 합계","기준 대비"],3,28)
    for index, m in enumerate(methods):
        n = 15+index
        hour = rounded_hour if index == 2 else Decimal(annual)/hours
        formula = ("E11", "F11", "G11", half_formula("C11"))[index]
        sheet.row([str(m["label"]), "선택" if chosen == index else "—",
                   (rounded_ref if index == 2 else "'시급가산'!E11",hour), (formula,sums[index]),
                   fixed if index == 0 else ("F15",fixed), (f"E{n}+F{n}",m["total"]),
                   (f"G{n}-G$15",m["delta"])],
                  [2,2,17,6,6,6,16] if chosen == index else [4,4,17,5,5,5,14], 30)
    sheet.band("시급 먼저 반올림은 원 단위로 반올림한 시급으로 수당을 계산하고 각 항목을 다시 반올림합니다.",10,28)
    sheet.band("나머지 방식은 중간에 시급을 반올림하지 않습니다.  ‘시급가산’에서 통상시급과 가산 근거를 확인하세요.",10,28)

    basis = _start("시급가산", [25,20,18,22,58], caption,
                   "연 통상임금을 연 기준시간으로 나눕니다. 통상시급과 구간별 계산액은 소수 여섯 자리로 표시합니다.")
    basis.row(["항목","기준 금액·시간","횟수·시간","환산값","계산 기준"],3,27)
    for n,(title,value,count,detail) in enumerate((
            ("월 고정액",a["monthly"],12,"고정 지급분 12개월"),
            ("연 상여금",a["annualBonus"],1,"연간 금액을 한 번만 반영"),
            ("연 명절휴가비",a["annualHoliday"],1,"통상시급 산정에만 반영")), 6):
        basis.row([title,value,count,(f"C{n}*D{n}",value*count),detail],[4,5,5,5,4],24)
    basis.row(["연 통상임금",None,None,("SUM(E6:E8)",annual),"분자 · 월 고정액 × 12 + 연 상여금 + 연 명절휴가비"],[2,2,2,6,2],28)
    basis.row(["연 기준시간",209,12,("C10*D10",hours),"분모 · 월 209시간 × 12개월"],[2,6,6,6,2],28)
    basis.row(["통상시급",("E9",annual),("E10",hours),("C11/D11",Decimal(annual)/hours),
               "분자 ÷ 분모 · 계산 중에는 중간 반올림 생략"],[2,6,6,17,2],28)
    basis.row(["시급 반올림",None,None,("INT((E9*2+E10)/(E10*2))",rounded_hour),
               "‘시급 먼저 반올림’에만 적용하는 가상 시급"],[4,4,4,5,4],27)
    basis.row(["지급·검토 항목","근무 분","적용 비율","금액(원)","반영 범위"],3,27)

    def up(weight):
        return f"INT((E9*({weight})+E10*120-1)/(E10*120))"

    for n, (title,minutes,rate,detail) in enumerate((
        ("평일 추가 기본분",weights[0]//2,100,"실제 추가 근무시간의 기본분"),
        ("평일 법정 가산",a["statutoryMinutes"],50,"법정 기준의 비교액 · 학교 가산에 더하지 않음"),
        ("평일 학교 가정",a["schoolMinutes"],50,"학교 가정으로 산정한 연장 가산액")),14):
        basis.row([title,minutes,f"{rate}%",(up(f"C{n}*{rate//50}"),ceil_pay(minutes*(rate//50))),detail],
                  [4,5,4,5,4],27)
    basis.row(["학교 가정 증감",("C16-C15",a["schoolMinutes"]-a["statutoryMinutes"]),None,
               ("E16-E15",a["schoolDelta"]),"학교 가정과 법정 가산액의 차이만 비교"],[2,6,2,16,2],27)
    for n, (title,minutes,rate) in enumerate((("휴일 8시간 이내",first,50),("휴일 8시간 초과",later,100)),18):
        basis.row([title,minutes,f"{rate}%",(f"E9*C{n}*{rate//50}/(E10*120)",
                   Decimal(annual*minutes*(rate//50))/denominator),"구간별 원 미만을 유지하고 합산 후 올림"],[4,5,4,17,4],27)
    basis.row(["휴일 가산 합계",("C18+C19",first+later), "구간 합산",
               (up("C18+C19*2"),ceil_pay(weights[3])),"두 구간을 한 수당으로 합산"],[2,6,2,6,2],27)
    basis.row(["휴일 기본분",("C20",first+later),"100%",(up("C21*2"),ceil_pay(weights[2])),
               "휴일 실근로의 기본분"],[4,5,4,5,4],25)
    basis.row(["야간 가산",a["nightMinutes"],"50%",(up("C22"),ceil_pay(weights[4])),
               "귀속월의 야간근로에 적용"],[4,5,4,5,4],25)
    basis.row(["휴일 중복 검토액",("C19",later),"50%",(up("C23"),a["overlapWon"]),
               "합계 제외 · 휴일 8시간 초과분의 추가 중복 가산 검토"],[11,12,11,12,11],31)
    basis.band("학교 가산과 끝수 처리는 검산 가정입니다. 휴일 중복 검토액은 적용 여부를 확인하기 전까지 지급액에서 제외합니다.",10,29)
    return _book([sheet,basis])


def settlement_report(analysis: dict) -> bytes:
    """월 급여 스냅샷과 발생일별 금액을 대조한다. 실제 지급일이나 지급액은 추정하지 않는다."""
    a = analysis
    problem = "검산판과 근무일별 귀속·지급행·정산 검토액을 확인하세요."
    groups = {"BEFORE": ("지급일 전", "before"), "ON_DATE": ("지급일 당일", "onDate"),
              "AFTER": ("지급일 후", "after")}
    earnings = {"EXTRA": "평일 추가 기본분", "OT": "평일 연장 가산", "HOL_BASE": "휴일 근로대가",
                "HOL_ADD": "휴일 가산", "NIGHT": "야간 가산"}

    def integer(value):
        return type(value) is int and 0 <= value < 10**14

    _need(a["readOnly"] is True and a["version"] == "S01-SETTLE-01" and a["contract"] in ("A01", "C01")
          and a["month"] == "2026-12" and a["payday"] == "2026-12-17"
          and a["reviewDate"] == "2026-12-31" and a["paymentDate"] is None
          and all(integer(a[k]) for k in ("id", "revision", "fixed", "before", "onDate", "after",
                                         "review", "reportedPaid", "total")) and a["id"], problem)
    days = a["days"]
    lines = {code: f"L{i:02}" for i, code in enumerate(earnings, 5 if a["contract"] == "A01" else 6)}
    totals = dict.fromkeys(earnings, 0)
    rows = []
    previous = ""
    for d in days:
        date = d["date"]
        _need(isinstance(date, str) and re.fullmatch(r"2026-12-(0[1-9]|[12][0-9]|3[01])", date)
              and date > previous and d["plan"] == "P"+date[5:].replace("-", ""), problem)
        previous = date
        category = "BEFORE" if date < a["payday"] else "AFTER" if date > a["payday"] else "ON_DATE"
        _need(d["category"] == category and d["label"] == groups[category][0]
              and d["reviewDate"] == (None if category == "BEFORE" else a["reviewDate"])
              and all(integer(d[k]) for k in ("amount", "minutes", "nightMinutes"))
              and d["nightMinutes"] <= d["minutes"] <= 1440 and d["minutes"] > 0
              and d["records"] and all(isinstance(r, str) and _ID.fullmatch(r) for r in d["records"])
              and d["items"], problem)
        seen = set()
        for item in d["items"]:
            code = item["code"]
            _need(isinstance(code, str) and code in earnings and code not in seen
                  and item["line"] == lines[code] and item["label"] == earnings[code]
                  and item["key"] == f'S01/{a["contract"]}/{date}/{code}'
                  and integer(item["units"]) and item["units"] > 0 and integer(item["amount"]), problem)
            seen.add(code)
            rows.append((d, item))
            totals[code] += item["amount"]
        _need(d["amount"] == sum(i["amount"] for i in d["items"]), problem)
    for group, (_, field) in groups.items():
        _need(a[field] == sum(d["amount"] for d in days if d["category"] == group), problem)
    _need(a["review"] == a["onDate"] + a["after"] and a["total"] == a["fixed"] + sum(totals.values()), problem)

    state = f'승인 {a["revision"]}판' if a["revision"] else "미승인"
    caption = (f'S01 / {a["contract"]}   ·   {a["job"]}   ·   {a["month"]}    |    '
               f'{state} · 검산 #{a["id"]}    |    {a["version"]}')
    sheet = _start("정산요약", [21, 23, 16, 16, 13, 39], caption,
                   "지급일 기준  2026-12-17     |     정산 대상일  2026-12-31 (가상 검토일)     |     실제 지급일 미확정    ·    단위 원")
    basis = _start("근무근거", [17, 16, 16, 22, 16, 12, 13, 14], caption,
                   "한 행은 한 근무일의 수당 한 항목입니다. 가중치는 50%를 한 단위로 계산하며 실근로 시간은 하단에 따로 표시합니다.")
    basis.row(["근무일", "구분", "항목 코드", "수당명", "귀속액 (원)", "지급행", "계획 ID", "가중치"], 3, 27)
    for d, item in rows:
        style, number = (4, 5) if d["category"] == "BEFORE" else (2, 6)
        basis.row([d["date"], d["label"], item["code"], item["label"], item["amount"],
                   item["line"], d["plan"], item["units"]],
                  [style, style, style, style, number, style, style, number])
    last = len(rows) + 5
    basis.row(["월 고정·상여", "월 귀속", "정액 항목", "검산 기준액", a["fixed"]], [4, 4, 4, 4, 5])
    basis.row(["기지급 입력", "증빙 대조", "합계 제외", "수당명세서", a["reportedPaid"]], [11, 11, 11, 11, 12])
    basis.band("근무일별 원본 연결    |    야간 근로는 실근로에 포함됩니다.", 3)
    for d in days:
        review = d["reviewDate"] or "해당 없음"
        basis.band(f'{d["date"]}   ·   {d["plan"]}     |     실근로 {d["minutes"]}분  /  야간 {d["nightMinutes"]}분'
                   f'     |     가상 검토일  {review}', 2)
        basis.band("실제기록 ID     " + "  ·  ".join(d["records"]), 10, 33)

    # 범위는 수당 명세 행으로 한정한다. 날짜 문자열을 지역 설정에 따라 숫자로 바꾸지 않도록 직접 비교한다.
    def subtotal(column):
        if not rows:
            return "0"
        n = len(sheet.rows) + 1
        return (f"SUMPRODUCT(--('근무근거'!${column}$6:${column}${last}=B{n}),"
                f"'근무근거'!$F$6:$F${last})")

    def compare(name, label, amount, formula, note, highlight=False):
        n = len(sheet.rows) + 1
        styles = [2, 2, 6, 6, 16, 2] if highlight else [4, 4, 5, 5, 14, 4]
        sheet.row([name, label, amount, (formula, amount), (f"E{n}-D{n}", 0), note], styles, 26)

    sheet.row(["구분", "귀속 범위", "검산판 (원)", "엑셀 합계", "차이", "해석"], 3, 28)
    compare("월 고정·상여", a["month"], a["fixed"], f"'근무근거'!F{last+1}", "기본급·고정수당·상여금")
    for (label, field), period, note in zip(groups.values(), ("12.01 ~ 12.16", "12.17", "12.18 ~ 12.31"),
                                           ("지급일 전 발생한 수당", "당일 근무분도 정산 검토", "지급일 이후 발생한 수당")):
        compare(label, period, a[field], subtotal("C"), note)
    compare("월 급여 검산액", "고정·상여 + 수당", a["total"], "SUM(E6:E9)", "공제 전 월 귀속액 · 지급 여부 미확정", True)
    compare("정산 검토액", "당일 + 이후", a["review"], "SUM(E8:E9)", "월 급여에 포함된 금액", True)
    compare("기지급 입력", "명세서 기재분", a["reportedPaid"], f"'근무근거'!F{last+2}",
            "지급 증빙 확인 필요 · 합계 제외" if a["reportedPaid"] else "기지급 입력 없음 · 합계 제외")
    sheet.row(["근무일", "구분", "검산판 (원)", "엑셀 합계", "차이", "실근로 중 야간 근로"], 3)
    for d in days:
        compare(d["date"], d["label"], d["amount"], subtotal("B"),
                f'실근로 {d["minutes"]}분  /  야간 {d["nightMinutes"]}분')
    sheet.row(["항목 코드", "수당명", "검산판 (원)", "엑셀 합계", "차이", "명세서 지급행"], 3)
    for code, label in earnings.items():
        compare(code, label, totals[code], subtotal("D"), lines[code])
    sheet.band("날짜와 항목은 같은 수당을 두 기준으로 나누어 보여 줍니다. 차이는 엑셀 합계에서 검산판 금액을 뺀 값입니다.", 10)
    for note in a["notes"]:
        sheet.band(str(note), 10, 29)
    return _book([sheet, basis])


def school_report(school: dict) -> bytes:
    """학교의 최신 승인 금액과 현재 미결 상태를 같은 시점으로 대조한다."""
    a = school
    problem = "학교 집계의 계약별 승인판·미결 상태와 합계를 확인하세요."
    amounts = ("total", "employee", "employer", "cost")
    flags = ("pending", "held", "missing", "closed", "included")

    def integer(n):
        return type(n) is int and 0 <= n < 10**14

    def text(s):
        return (type(s) is str and s.strip() and len(s) <= 220
                and not s.lstrip().startswith(("=", "+", "-", "@")) and not _RRN.search(s))

    rows, totals = a["rows"], a["totals"]
    _need(a["org"] == "S01" and a["month"] == "2026-12"
          and type(a["snapshot"]) is str and re.fullmatch("[0-9a-f]{64}", a["snapshot"])
          and type(rows) is list and [r["contract"] for r in rows] == ["A01", "C01"]
          and type(a["notes"]) is list and a["notes"] and all(map(text, a["notes"])), problem)
    seen = set()
    for r in rows:
        _need(all(text(r[k]) for k in ("job", "state", "reason"))
              and all(type(r[k]) is bool for k in flags)
              and integer(r["revision"]) and r["included"] == (r["revision"] > 0)
              and integer(r["notice"]) and r["notice"] <= 5
              and (not r["held"] or r["pending"])
              and (not r["notice"] or r["included"] and (not r["pending"] or r["held"]))
              and (not r["closed"] or (r["included"] and not r["pending"]))
              and r["missing"] == (not r["included"] and not r["pending"])
              and all(integer(r[k]) for k in amounts)
              and r["cost"] == r["total"] + r["employer"]
              and (r["included"] or not any(r[k] for k in amounts)), problem)
        for key, present in (("batch", r["included"]), ("pendingId", r["pending"])):
            value = r[key]
            if present:
                _need(integer(value) and value > 0 and value not in seen, problem)
                seen.add(value)
            else:
                _need(value is None, problem)
        if r["pending"] and r["included"]:
            _need(r["pendingId"] > r["batch"], problem)
    expected = {k: sum(r[k] for r in rows if r["included"]) for k in amounts}
    expected.update({k: sum(r[k] for r in rows) for k in flags if k != "included"})
    expected.update(contracts=len(rows), approved=sum(r["included"] for r in rows),
                    notice=sum(r["notice"] > 0 for r in rows))
    _need(all(integer(totals[k]) and totals[k] == n for k, n in expected.items()), problem)

    caption = f'{a["org"]}    ·    {a["month"]}    |    가상 학교    ·    최신 승인판 집계    |    조회 전용'
    s = _start("학교집계", [18, 24, 15, 15, 10, 18, 15, 15, 18, 10], caption,
               "금액은 원 단위입니다. 정정 검토 중에도 기존 승인판을 유지합니다. 총비용은 공제 전 금액과 기관 부담 추정액의 합입니다.")
    d = _start("계약현황", [15, 20, 15, 14, 11, 14, 12, 11, 50], caption,
               "미결은 아직 승인되지 않은 최신 검산만 셉니다. 고지 차이는 계약별로 차이가 있는 보험 수입니다.")
    s.row(["계약", "직종", "승인판", "승인 검산 #", "반영", "공제 전 금액", "본인 추정", "기관 추정", "총비용", "미결"], 3, 32)
    d.row(["계약", "현재 상태", "미결 검산 #", "미결", "보류", "고지 차이", "미접수", "마감", "집계 근거와 확인 사항"], 3, 32)
    for n, r in enumerate(rows, 6):
        pending = int(r["pending"])
        s.row([r["contract"], r["job"], r["revision"], r["batch"], int(r["included"]),
               r["total"], r["employee"], r["employer"],
               (f"IF(F{n}=1,G{n}+I{n},0)", r["cost"]), (f"'계약현황'!E{n}", pending)],
              [4, 4, 5, 5, 6 if r["included"] else 12, 5, 5, 5, 6, 12 if pending else 5], 32)
        d.row([r["contract"], r["state"], r["pendingId"], pending, int(r["held"]), r["notice"],
               int(r["missing"]), int(r["closed"]), r["reason"]],
              [4, 11 if pending or r["notice"] or r["missing"] else 2, 5,
               *[12 if r[k] else 5 for k in ("pending", "held", "notice", "missing")], 5, 4],
              max(50, 19*(1+len(r["reason"])//22)))
    # The approval flag also guards every monetary sum if a reader unprotects
    # the sheet and enters a value for a contract without an approved revision.
    s.row(["학교 합계", f'전체 {totals["contracts"]}계약', None, None, _sum("F", 2, totals["approved"]),
           *[(f"SUMIF($F$6:$F$7,1,{col}6:{col}7)", totals[k]) for col, k in zip("GHIJ", amounts, strict=True)],
           _sum("K", 2, totals["pending"])], [2]*4 + [6]*6, 32)
    d.row(["계약 수", None, None, _sum("E", 2, totals["pending"]), _sum("F", 2, totals["held"]),
           ('COUNTIF(G6:G7,">0")', totals["notice"]), _sum("H", 2, totals["missing"]), _sum("I", 2, totals["closed"]),
           "고지 차이는 보험 수와 관계없이 계약당 한 번 셉니다."], [2]*3+[6]*5+[2], 42)

    s.band("반영과 미결은 해당하면 1, 아니면 0입니다. 승인판 0은 첫 승인 전이며 금액은 집계에서 제외합니다.", 10, 25)
    s.band("상태와 확인 사유는 계약현황에서 볼 수 있습니다. 미결 중 보류된 계약은 미결 건수에 포함됩니다.", 10, 25)
    s.band("원장 대조    |    발행 당시 원장과 엑셀에서 다시 계산한 합계의 차이를 확인하세요.", 2, 30)
    s.row(["금액 항목", "원장 금액", "엑셀 합계", "차이", "단위", "상태 구분", "원장 건수", "엑셀 건수", "차이", "단위"], 3, 28)
    states = (("승인 반영", "approved", "F8"), ("미결", "pending", "K8"),
              ("그중 보류", "held", "'계약현황'!F8"), ("고지 차이", "notice", "'계약현황'!G8"),
              ("미접수", "missing", "'계약현황'!H8"), ("마감", "closed", "'계약현황'!I8"))
    for i, (name, key, ref) in enumerate(states):
        n = 13+i
        left = [None]*5
        if i < len(amounts):
            amount = totals[amounts[i]]
            label = ("공제 전 금액", "본인 추정", "기관 추정", "총비용")[i]
            left = [label, amount, ("GHIJ"[i]+"8", amount), (f"D{n}-C{n}", 0), "원"]
        s.row([*left, name, totals[key], (ref, totals[key]), (f"I{n}-H{n}", 0), "건"],
              ([4, 5, 5, 16, 4] if i < len(amounts) else [9]*5) + [4, 5, 5, 16, 4], 26)
    d.band("계약별 금액 대조    |    학교 합계가 같아도 각 계약의 차이를 따로 확인합니다.", 2, 30)
    d.row(["계약", "공제 전 기준", "차이", "본인 기준", "차이", "기관 기준", "차이", "반영 차이", "직종"], 3, 36)
    for n, r in enumerate(rows, 6):
        detail = [r["contract"]]
        for key, src, dest in zip(amounts[:3], "GHI", "CEG", strict=True):
            detail.extend([r[key], (f"'학교집계'!{src}{n}-{dest}{n+5}", 0)])
        d.row([*detail, (f"'학교집계'!F{n}-{int(r['included'])}", 0), r["job"]], [4, 5, 16, 5, 16, 5, 16, 16, 4], 30)
    d.band("차이는 학교집계 값에서 발행 당시의 계약별 기준값을 뺀 값입니다. 이전 승인판과 미결 금액은 더하지 않습니다.", 10, 30)
    d.band("산정 기준과 검토 범위")
    for note in a["notes"]:
        d.band(note, 10, 28 if len(note) < 85 else 47)
    d.band("대조용 집계 번호    " + a["snapshot"][:12], 10, 26)
    return _book([s, d])


def closing_report(view: dict) -> bytes:
    """계약별 마감 판단과 승인판의 정산 검토액을 두 시트에서 대조한다."""
    problem = "마감 점검의 계약·확인 항목·정산 금액을 확인하세요."
    states = {"ready": "마감 가능", "blocked": "마감 보류", "closed": "마감 완료"}
    levels = {"ok": "통과", "block": "보류", "review": "검토", "wait": "대기"}
    codes = ("data", "basis", "approval", "notice", "correction", "settlement")
    money = ("onDate", "after", "review", "reportedPaid")

    def integer(n):
        return type(n) is int and 0 <= n < 10**13

    def text(value, limit):
        return (type(value) is str and value.strip() and len(value) <= limit
                and not value.lstrip().startswith(("=", "+", "-", "@")) and not _RRN.search(value))

    def height(value, width):
        # Excel keeps explicit row heights in a protected sheet. Count wide
        # Hangul glyphs as two units and allow for each manual line break.
        lines = sum(max(1, (sum(1 if ch.isascii() else 2 for ch in line)+width-1)//width)
                    for line in value.split("\n"))
        _need(lines <= 21, problem)
        return max(36, 10 + 18*lines)

    _need(type(view) is dict and view.get("org") == "S01" and view.get("month") == "2026-12"
          and view.get("realPay") is False and type(view.get("totals")) is dict
          and type(view.get("rows")) is list and len(view["rows"]) == 2, problem)
    rows, totals = view["rows"], view["totals"]
    for row, contract in zip(rows, ("A01", "C01"), strict=True):
        _need(type(row) is dict and row.get("contract") == contract and text(row.get("job"), 24)
              and type(row.get("state")) is str and row["state"] in states
              and row.get("closed") is (row["state"] == "closed")
              and row.get("canClose") is (row["state"] == "ready")
              and integer(row.get("revision")) and "post" in row, problem)
        checks = row.get("checks")
        _need(type(checks) is list and len(checks) == len(codes)
              and all(type(item) is dict and item.get("code") in codes
                      and type(item.get("level")) is str and item["level"] in levels
                      and text(item.get("label"), 60) and text(item.get("detail"), 500) for item in checks)
              and len({item["code"] for item in checks}) == len(codes), problem)
        post = row["post"]
        _need(not row["closed"] or row["revision"] > 0, problem)
        if row["canClose"]:
            _need(post is not None and all(x["level"] in ("ok", "review") for x in checks), problem)
        if post is not None:
            _need(type(post) is dict and row["revision"] > 0 and post.get("payday") == "2026-12-17"
                  and post.get("reviewDate") == "2026-12-31" and "paymentDate" in post and post["paymentDate"] is None
                  and integer(post.get("days")) and post["days"] <= 15
                  and all(integer(post.get(k)) for k in money)
                  and post["onDate"] + post["after"] == post["review"], problem)
    posts = [r["post"] for r in rows if r["post"] is not None]
    amounts = {k: sum(p[k] for p in posts) for k in (*money, "days")}
    expected = {key: sum(r["state"] == key for r in rows) for key in states}
    expected.update(reviewContracts=sum(p["review"] > 0 for p in posts), review=amounts["review"])
    _need(all(integer(totals.get(k)) and totals[k] == value for k, value in expected.items()), problem)

    caption = f'{view["org"]}    ·    {view["month"]}    |    가상 학교    ·    마감 전 점검표    |    조회 전용'
    s = _start("마감점검", [20, 23, 14, 16, 12, 17, 17, 18, 17, 16], caption,
               "시범 마감은 계약별 검산 이력을 잠급니다. 실제 지급일은 미확정이며 급여 이체와 공단 신고는 지원하지 않습니다.")
    d = _start("항목별점검", [13, 23, 24, 15, 84], caption,
               "보류 항목을 먼저 처리하고 다시 점검하세요. 검토 항목은 시범 마감 후에도 따로 확인합니다.")
    s.row(["계약", "직종", "승인판", "시범 마감", "검토\n근무일", "정기일 당일", "정기일 이후", "검토액", "기지급액", "검토액 차이"], 3, 34)
    d.row(["계약", "직종", "점검 항목", "판정", "확인 내용과 다음 조치"], 3, 29)
    for n, row in enumerate(rows, 6):
        p = row["post"]
        values = [None]*6 if p is None else [
            p["days"], p["onDate"], p["after"], (f"G{n}+H{n}", p["review"]),
            p["reportedPaid"], (f"I{n}-H{n+15}", 0)]
        s.row([row["contract"], row["job"], row["revision"] or None, states[row["state"]], *values],
              [4, 4, 5, 11 if row["state"] == "blocked" else 2, 5, 5, 5, 6, 5, 16], 33)
        by_code = {x["code"]:x for x in row["checks"]}
        for code in codes:
            item = by_code[code]
            mark = {"ok": 2, "block": 11, "review": 11, "wait": 4}[item["level"]]
            d.row([row["contract"], row["job"], item["label"], levels[item["level"]], item["detail"]],
                  [4, 4, 4, mark, 4], max(height(item["label"], 18), height(item["detail"], 68)))
    s.row(["학교 합계", "승인판 기준", None, None,
           *[_sum(col, 2, amounts[key]) for col, key in zip("FGHIJ", ("days", *money), strict=True)],
           ("I8-C17", 0)], [2]*4+[6]*5+[16], 30)
    s.band("원 단위    |    검토액은 12월 17일 당일과 이후 발생한 수당의 합입니다. 12월 31일에 검토하는 가상 사례이며 기지급액은 따로 표시합니다.", 10, 27)
    s.band("승인판 또는 정산 근거가 없으면 해당 금액을 비워 둡니다. 정정 대기 중이거나 이미 마감한 계약도 확인된 최신 승인판 금액을 반영합니다.", 10, 27)
    s.band("원장 대조    |    계약 수 및 검토액 차이와 계약별 여섯 가지 점검 결과", 2, 28)
    s.row(["구분", "원장", "엑셀", "차이", "단위", "계약", *levels.values()], 3, 28)
    comparisons = [(label, key, f'COUNTIF(E6:E7,"{label}")') for key, label in states.items()]
    comparisons += [("검토 대상", "reviewContracts", 'COUNTIF(I6:I7,">0")'), ("검토액", "review", "I8")]
    for n, (label, key, formula) in enumerate(comparisons, 13):
        right = [None]*5
        if n in (13, 14):
            r = rows[n-13]
            start = 6 + 6*(n-13)
            right = [r["contract"], *[(f'COUNTIF(\'항목별점검\'!E{start}:E{start+5},"{name}")',
                                        sum(x["level"] == kind for x in r["checks"])) for kind, name in levels.items()]]
        elif n == 15:
            right = ["항목 합계", *[(f"SUM({col}13:{col}14)",
                                  sum(x["level"] == kind for r in rows for x in r["checks"]))
                                 for col, kind in zip("HIJK", levels, strict=True)]]
        s.row([label, totals[key], (formula, totals[key]), (f"D{n}-C{n}", 0),
               "원" if key == "review" else "계약", *right],
              [4, 5, 5, 16, 4] + ([2]+[6]*4 if n == 15 else [4]+[5]*4), 25)
    s.band("검토 대상은 검토액이 0원보다 큰 계약 수입니다. 오른쪽 항목 합계는 항목별점검 시트의 판정 건수입니다.", 10, 26)
    s.band("계약별 원장 대조    |    차이는 위 금액에서 발행 당시의 기준액을 뺀 값입니다.", 2, 28)
    s.row(["계약", "직종", "당일 기준", "차이", "이후 기준", "차이", "검토액 기준", "차이", "기지급 기준", "차이"], 3, 32)
    for n, r in enumerate(rows, 6):
        fields = [r["contract"], r["job"]]
        for key, src, dest in zip(money, "GHIJ", "DFHJ", strict=True):
            fields.extend([None, None] if r["post"] is None else
                          [r["post"][key], (f"{src}{n}-{dest}{n+15}", 0)])
        s.row(fields, [4, 4]+[5, 16]*4, 29)
    d.band("통과는 점검 완료, 대기는 선행 자료를 기다리는 상태입니다. 실제 지급과 후속 정산은 별도로 확인하세요.", 10, 28)
    return _book([s, d])


def weekly_report(analysis: dict) -> bytes:
    """주 한도는 7일 전체, 해당 월의 시간과 금액은 귀속일만 다시 집계한다."""
    a = analysis
    problem = "검산판과 주간 경계·월 귀속·주휴 판정을 확인하세요."
    totals = (("minutes", "실근로", "E"), ("paidBreak", "유급휴게", "F"),
              ("unpaidBreak", "무급휴게", "G"), ("holiday", "휴일근로", "I"),
              ("night", "야간근로", "J"), ("additional", "시간수당", "K"),
              ("holidayPremium", "그중 휴일 가산", "L"))
    rest = {"ASSUMED": "유급 가정", "REVIEW": "확인 필요"}

    def integer(n):
        return type(n) is int and 0 <= n < 10**13

    def text(s):
        return type(s) is str and s.strip() and not s.lstrip().startswith(("=", "+", "-", "@"))

    _need(a["version"] == "S01-WEEK-01" and a["readOnly"] is True and a["month"] == "2026-12"
          and a["contract"] in ("A01", "C01") and integer(a["id"]) and a["id"] and integer(a["revision"])
          and text(a["job"]) and type(a["notes"]) is list and a["notes"] and all(map(text, a["notes"]))
          and a["threshold"] == 2400 and a["limit"] == 720 and len(a["weeks"]) == 5, problem)
    month = []
    cursor = datetime(2026, 11, 30)
    for w in a["weeks"]:
        days = w["days"]
        _need(len(days) == 7 and w["start"] == days[0]["date"] and w["end"] == days[-1]["date"]
              and w["restStatus"] in rest and w["restLabel"] == rest[w["restStatus"]]
              and text(w["restReason"]), problem)
        for d in days:
            date = cursor.date().isoformat()
            kind = ("공휴일" if date in ("2026-12-25", "2027-01-01") else
                    "근무일" if cursor.weekday() < 5 else ("휴무일", "주휴예정")[cursor.weekday()-5])
            _need(d["date"] == date and d["kind"] == kind and d["inMonth"] is (cursor.month == 12)
                  and all(integer(d[k]) for k, _, _ in totals) and integer(d["extra"])
                  and d["minutes"] + d["paidBreak"] + d["unpaidBreak"] <= 1440
                  and max(d["night"], d["holiday"], d["extra"]) <= d["minutes"]
                  and d["holidayPremium"] <= d["additional"]
                  and (d["inMonth"] or d["additional"] == 0)
                  and type(d["flags"]) is list and all(map(text, d["flags"])), problem)
            if d["inMonth"]:
                month.append(d)
            cursor += timedelta(days=1)
        _need(all(integer(w[k]) and w[k] == sum(d[k] for d in days) for k, _, _ in totals)
              and all(integer(w[k]) for k in ("monthMinutes", "excess", "limitOver", "attended", "scheduled"))
              and w["monthMinutes"] == sum(d["minutes"] for d in days if d["inMonth"])
              and w["excess"] == max(0, w["minutes"] - a["threshold"])
              and w["limitOver"] == max(0, w["excess"] - a["limit"])
              and w["attended"] <= w["scheduled"] <= 7
              and (w["restStatus"] == "REVIEW" or
                   (days[-1]["inMonth"] and w["attended"] == w["scheduled"] > 0)), problem)
    _need(all(integer(a[k]) and a[k] == sum(d[k] for d in month) for k, _, _ in totals), problem)

    state = f'승인 {a["revision"]}판' if a["revision"] else "미승인"
    caption = (f'S01 / {a["contract"]}    ·    {a["job"]}    ·    {a["month"]}    |    '
               f'{state} · 검산 #{a["id"]}    |    {a["version"]}')
    sheet = _start("주간검산", [21, 14, 14, 13, 13, 13, 12, 12, 15, 16], caption,
                   "월요일부터 일요일까지 7일을 대조합니다. 주 40시간 초과분과 연장 12시간 한도 초과분은 각각 분으로 표시합니다.")
    detail = _start("일별근거", [16, 10, 13, 10, 11, 11, 11, 11, 10, 14, 14, 33], caption,
                    "월외 날짜는 주간 시간에만 포함합니다. 시간은 분, 금액은 원입니다. 야간은 실근로에, 휴일 가산은 시간수당에 포함됩니다.")
    sheet.row(["주간 범위", "실근로", "12월 실근로", "유급휴게", "무급휴게", "휴일근로",
               "야간", "40시간 초과", "한도 초과", "주휴"], 3, 33)
    detail.row(["근무일", "귀속", "일 구분", "실근로", "유급휴게", "무급휴게", "평일 추가", "휴일근로",
                "야간", "시간수당", "휴일 가산", "근태 확인 사항"], 3, 32)

    def month_sum(col, value, first=6, last=40):
        return (f'SUMIF(\'일별근거\'!$C{first}:$C{last},"귀속",\'일별근거\'!{col}{first}:{col}{last})', value)

    for i, w in enumerate(a["weeks"]):
        row, first = 6+i, 6+i*7
        last = first+6
        summed = [(f"SUM('일별근거'!{col}{first}:{col}{last})", w[k]) for k, _, col in totals[:5]]
        period = w["start"][5:].replace("-", ".") + " ~ " + w["end"][5:].replace("-", ".")
        sheet.row([period, summed[0], month_sum("E", w["monthMinutes"], first, last), *summed[1:],
                   (f"MAX(0,C{row}-2400)", w["excess"]), (f"MAX(0,I{row}-720)", w["limitOver"]), w["restLabel"]],
                  [4, 5, 6, 5, 5, 5, 5, 5, 12 if w["limitOver"] else 5,
                   11 if w["restStatus"] == "REVIEW" else 2], 30)
        for d in w["days"]:
            label, number = (4, 5) if d["inMonth"] else (11, 12)
            if d["holiday"] and d["inMonth"]:
                label, number = 2, 6
            flags = " · ".join(d["flags"])
            detail.row([d["date"], "귀속" if d["inMonth"] else "월외", d["kind"], d["minutes"],
                        d["paidBreak"], d["unpaidBreak"], d["extra"], d["holiday"], d["night"],
                        d["additional"], d["holidayPremium"], flags or "—"],
                       [label]*3 + [number]*8 + [label], 27 if len(flags) <= 16 else 48)
    sheet.band("12월 귀속분 대조     |     시간은 분, 금액은 원입니다. 오른쪽은 주별 출근일과 12월 수당입니다.", 2, 29)
    sheet.row(["대조 항목", "검산판", "엑셀 합계", "차이", "단위", "주 종료일", "소정일", "출근일", "시간수당", "휴일 가산"], 3, 29)
    for i, (key, name, col) in enumerate(totals):
        n, first = 13+i, 6+i*7
        tail, styles = [], []
        if i < 5:
            w = a["weeks"][i]
            tail = [w["end"][5:].replace("-", "."), w["scheduled"], w["attended"],
                    month_sum("K", w["additional"], first, first+6),
                    month_sum("L", w["holidayPremium"], first, first+6)]
            styles = [4, 5, 5, 5, 5]
        elif i == 5:
            tail = ["합계", *[(f"SUM({c}13:{c}17)", sum(w[k] for w in a["weeks"]))
                           for c, k in zip("HIJK", ("scheduled", "attended", "additional", "holidayPremium"))]]
            styles = [2, 6, 6, 6, 6]
        sheet.row([name, a[key], month_sum(col, a[key]), (f"D{n}-C{n}", 0), "분" if i < 5 else "원", *tail],
                  [4, 5, 5, 14, 4] + styles, 28)
    sheet.band("주휴 판정 근거     |     일요일 기준", 3, 27)
    for w in a["weeks"]:
        sheet.band(f'{w["end"]}    ·    {w["restLabel"]}    |    {w["restReason"]}',
                   11 if w["restStatus"] == "REVIEW" else 4, 32)
    for note in a["notes"]:
        sheet.band(note, 10, 28)
    return _book([sheet, detail])


def leave_report(analysis: dict) -> bytes:
    """독립된 가상 사례를 판정별로 세고 미정 사유와 확인할 증빙을 연결한다."""
    a = analysis
    problem = "근태 사례와 판정 건수, 추가 확인 자료를 대조하세요."
    groups = {"BREAK": "방학", "LEAVE": "휴가", "ABSENCE": "결근"}
    labels = {"PAID": "유급", "UNPAID": "무급", "REVIEW": "미정"}
    ids = ["BREAK-BASE", "BREAK-WORK", "BREAK-MISSING", "LEAVE-ANNUAL", "LEAVE-UNPAID",
           "LEAVE-MISSING", "ABSENCE-DAY", "ABSENCE-MISSING"]

    def text(value):
        return type(value) is str and value.strip() and not value.lstrip().startswith(("=", "+", "-", "@"))

    def lines(values, optional=False):
        return type(values) is list and (optional or values) and all(text(v) for v in values)

    _need(a["version"] == "S01-LEAVE-01" and a["month"] == "2026-12" and a["contract"] in ("A01", "C01")
          and a["readOnly"] is True and a["autoPay"] is False and text(a["job"]) and text(a["calendar"])
          and lines(a["notes"]), problem)
    cases, counts = a["cases"], a["counts"]
    _need(type(cases) is list and [d["id"] for d in cases] == ids and set(counts) == set(labels), problem)
    for d in cases:
        group = d["id"].split("-")[0]
        _need(d["group"] == group and d["groupLabel"] == groups[group] and d["status"] in labels
              and d["label"] == labels[d["status"]] and d["amount"] is None and d["autoPay"] is False
              and text(d["date"]) and re.fullmatch(r"2026-12-(?:0[1-9]|[12][0-9]|3[01])", d["date"])
              and text(d["title"]) and text(d["reason"]) and lines(d["facts"]) and lines(d["basis"])
              and lines(d["checks"]) and lines(d["missing"], optional=True)
              and bool(d["missing"]) == (d["status"] == "REVIEW"), problem)
    for key in labels:
        _need(type(counts[key]) is int and counts[key] == sum(d["status"] == key for d in cases), problem)

    caption = f'S01 / {a["contract"]}    ·    {a["job"]}    ·    {a["month"]}    ·    가상 사례    ·    {a["version"]}'
    sheet = _start("근태사례", [17, 15, 23, 12, 30, 54], caption, a["calendar"])
    basis = _start("판정근거", [23, 40, 36, 32, 30], caption,
                   "근태사례의 사례 ID로 찾아보세요. 미정인 사례는 오른쪽의 추가 확인 항목부터 살펴보세요.")
    sheet.row(["판정", "프로그램", "엑셀 집계", "차이", "확인 대상", "검토 방법"], 3, 27)
    guides = [("근로·휴가 기록", "유급 사유와 기록을 대조합니다."),
              ("근무일·휴가 구분", "계약과 복무 기록에서 무급 범위를 살핍니다."),
              ("미확인 자료", "판정근거 시트에서 필요한 증빙을 확인합니다.")]
    # 서버 집계는 고정하고 판정별 엑셀 건수는 아래 8개 사례에서 다시 센다.
    for n, (key, (topic, guide)) in enumerate(zip(labels, guides, strict=True), 6):
        style = [11, 12, 12, 14, 11, 11] if key == "REVIEW" else [4, 5, 5, 14, 4, 4]
        sheet.row([labels[key], counts[key], (f"COUNTIFS($E$11:$E$18,$B{n})", counts[key]),
                   (f"D{n}-C{n}", 0), topic, guide], style, 29)
    sheet.row(["전체", ("SUM(C6:C8)", len(cases)), ("SUM(D6:D8)", len(cases)), ("D9-C9", 0),
               "독립 사례 수", "각 사례를 한 건씩 셉니다."], [2, 6, 6, 16, 2, 2], 28)
    sheet.row(["사례일", "구분", "사례 ID", "판정", "상황", "판정 사유"], 3, 28)
    basis.row(["사례 ID", "가상 조건", "적용 근거", "확인할 기록", "추가 확인"], 3, 28)
    for d in cases:
        status_style = {"PAID": 2, "UNPAID": 4, "REVIEW": 11}[d["status"]]
        sheet.row([d["date"], d["groupLabel"], d["id"], d["label"], d["title"], d["reason"]],
                  [4, 4, 4, status_style, 4, 4], 57)
        basis.row([d["id"], "\n".join(d["facts"]), "\n".join(d["basis"]), "\n".join(d["checks"]),
                   "\n".join(d["missing"]) or "해당 없음"], [4, 4, 4, 4, 11 if d["missing"] else 9], 90)
    for note in a["notes"]:
        sheet.band(note, 10, 31)
    return _book([sheet, basis])


