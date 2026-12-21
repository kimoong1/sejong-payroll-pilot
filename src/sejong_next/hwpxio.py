"""Read just the synthetic S01 allowance form, in memory. Never open Hancom on the server."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import os
import re
import struct
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib

LIMIT=2*1024*1024
BAD="배포한 한글 수당명세서의 파일 형식과 구성을 확인하세요."
FIXED="선택한 직종과 한글 명세서의 계약·귀속월·열 이름·고정 항목을 확인하세요."
COLUMNS="한글 명세서의 금액 칸에는 0 이상 1억 원 미만의 정수를 입력하세요."
HP="{http://www.hancom.co.kr/hwpml/2011/paragraph}"
SECTION="Contents/section0.xml"
META="Contents/content.hpf"
HEADER="Contents/header.xml"
# Hancom 2024 removes the unused fourth paragraph style on the first save.
# Pin this one observed representation. An arbitrary style part is never parsed.
RESAVED_HEADER="7b86f2b1436e736bd7eb524af0957ff2d6b2160d682f566f63d63993f3f857eb"
TEXT="Preview/PrvText.txt"
PNG="Preview/PrvImage.png"
PARTS={"mimetype","version.xml",SECTION,HEADER,TEXT,"settings.xml",META,
       "META-INF/container.rdf","META-INF/container.xml","META-INF/manifest.xml"}
MIME=b"application/hwp+zip"
# The file is compared with the reference template authenticated by service.py.
# Only monetary text nodes are writable. Layout and metadata have narrow rules.
UINT=re.compile(r"[0-9]{1,10}")
MONEY=re.compile(r"(?:0|[1-9][0-9]{0,7}|[1-9][0-9]?(?:,[0-9]{3}){2}|[1-9][0-9]{0,2},[0-9]{3})")
ID_PATTERN=re.compile(r"(?<![0-9])[0-9]{6}[\s‐‑–-]*[0-9]{7}(?![0-9])")


class FormError(ValueError):
    pass


def _need(ok,message=BAD):
    if not ok:
        raise FormError(message)


def _contents(raw):
    _need(type(raw) is bytes and 0<len(raw)<=LIMIT and raw.startswith(b"PK\x03\x04"))
    # No prepended executable, multipart archive, ZIP64 trailer, comment or extra record.
    _need(len(raw)>=22 and raw[-22:-18]==b"PK\x05\x06" and raw[-2:]==b"\0\0")
    disk,cd,nd,n,size,pos=struct.unpack_from("<HHHHII",raw,len(raw)-18)
    _need(disk==cd==0 and nd==n and n in (len(PARTS),len(PARTS)+1) and pos+size==len(raw)-22)
    with ZipFile(BytesIO(raw)) as z:
        info=z.infolist()
        _need(len(info)==n and info[0].filename=="mimetype" and info[0].compress_type==ZIP_STORED)
        names={i.filename for i in info}
        _need(len(names)==n and names in (PARTS,PARTS|{PNG}))
        _need(sum(i.file_size for i in info)<=3*LIMIT//2)
        result={}
        offset=0
        for part in info:
            name=part.filename
            _need(name==part.orig_filename and not part.comment and not part.extra)
            _need(part.compress_type in (ZIP_STORED,ZIP_DEFLATED) and not part.flag_bits & ~0x806)
            _need((part.external_attr>>28) in (0,8))
            _need(part.header_offset==offset and 0<part.file_size<=(LIMIT if name==PNG else 512*1024))
            _need(part.file_size<=max(4096,part.compress_size*150))
            # Also check local headers and every byte between members. Nothing
            # is ever expanded into a filesystem path.
            _need(raw[offset:offset+4]==b"PK\x03\x04")
            flags,method=struct.unpack_from("<HH",raw,offset+6)
            crc,compressed,unpacked,fn,extra=struct.unpack_from("<IIIHH",raw,offset+14)
            _need((flags,method,crc,compressed,unpacked)==(part.flag_bits,part.compress_type,part.CRC,
                   part.compress_size,part.file_size) and extra==0 and raw[offset+30:offset+30+fn]==name.encode("ascii"))
            start=offset+30+fn
            offset=start+compressed
            _need(offset<=pos)
            if method==ZIP_DEFLATED:
                stream=zlib.decompressobj(-15)
                data=stream.decompress(raw[start:offset],unpacked+1)
                _need(stream.eof and not stream.unconsumed_tail and not stream.unused_data)
            else:
                data=raw[start:offset]
            _need(len(data)==unpacked and zlib.crc32(data)==crc)
            result[name]=data
        _need(offset==pos and result["mimetype"]==MIME)
        return result


def _xml(data):
    text=data.decode("utf-8-sig")
    _need("\0" not in text and "<!" not in text and text.count("<")<6500)
    _need("<?" not in re.sub(r'^<\?xml version="1\.0" encoding="UTF-8"(?: standalone="yes")? *\?>',"",text))
    _need(not ID_PATTERN.search(text))
    root=ET.fromstring(text)
    _need(sum(1 for _ in root.iter())<=2600)
    return root


def _equal(actual,expected):
    """Match XML names (including namespaces), attributes, text, children and order."""
    stack=[(actual,expected)]
    while stack:
        a,b=stack.pop()
        _need(a.tag==b.tag and a.attrib==b.attrib and (a.text or "")==(b.text or "")
              and not (a.tail or "").strip() and len(a)==len(b),FIXED)
        stack.extend(zip(a,b))


def _document_info(package,reference):
    doc,ref=_xml(package[META]),_xml(reference[META])
    meta=doc.find("{*}metadata")
    expected=ref.find("{*}metadata")
    _need(meta is not None and len(meta)==len(expected))
    for node,original in zip(meta,expected):
        key=node.get("name")
        if key=="lastsaveby":
            # A local Hancom resave adds the current Windows account label.
            # Do not copy it to the response, facts or audit log.
            _need(not node.text or (node.text==os.environ.get("USERNAME") and
                  re.fullmatch(r"[A-Za-z가-힣 ._0-9-]{1,32}",node.text)))
        elif key in ("CreatedDate","ModifiedDate"):
            _need(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ",node.text or ""))
        elif key=="date":
            _need(re.fullmatch(r"[0-9년월일화수목금토요오전후 :.-]{1,48}",node.text or ""))
        else:
            continue
        node.text=original.text
    _equal(doc,ref)
    settings,standard=_xml(package["settings.xml"]),_xml(reference["settings.xml"])
    _need(len(settings)==1 and all(UINT.fullmatch(v) for v in settings[0].attrib.values())
          and settings[0].attrib.keys()==standard[0].attrib.keys())
    settings[0].attrib=standard[0].attrib
    _equal(settings,standard)


def _preview_image(data):
    # Optional Hancom-generated page thumbnail. No embedded files, text
    # chunks or application data. Do not render or persist this stream.
    _need(data.startswith(b"\x89PNG\r\n\x1a\n"))
    p=8
    chunks=[]
    compressed=bytearray()
    while p<len(data):
        n=struct.unpack_from(">I",data,p)[0]
        kind=data[p+4:p+8]
        item=data[p+8:p+8+n]
        _need(len(chunks)<384 and kind in (b"IHDR",b"sRGB",b"gAMA",b"pHYs",b"IDAT",b"IEND"))
        _need(zlib.crc32(kind+item)==struct.unpack_from(">I",data,p+8+n)[0])
        if kind==b"IHDR":
            _need(not chunks and n==13 and item==struct.pack(">IIBBBBB",724,1024,8,2,0,0,0))
        elif kind==b"IDAT":
            compressed.extend(item)
        else:
            _need(n=={b"sRGB":1,b"gAMA":4,b"pHYs":9,b"IEND":0}[kind])
        p+=12+n
        chunks.append(kind)
    _need(p==len(data) and chunks and chunks[0]==b"IHDR" and chunks[-1]==b"IEND"
          and chunks.count(b"IEND")==1 and b"IDAT" in chunks)
    size=(724*3+1)*1024
    stream=zlib.decompressobj()
    pixels=stream.decompress(compressed,size+1)
    _need(len(pixels)==size and stream.eof and not stream.unused_data and not stream.unconsumed_tail
          and all(filter_id<=4 for filter_id in pixels[::724*3+1]))


def _layout(doc):
    # A saved document may carry line positions computed by the editor.
    for p in doc.iter(HP+"p"):
        if len(p) and p[-1].tag==HP+"linesegarray":
            lines=p[-1]
            _need(not lines.attrib and not lines.text and not lines.tail and 1<=len(lines)<=8)
            for line in lines:
                _need(line.tag==HP+"lineseg" and not len(line) and not line.text and not line.tail
                      and set(line.attrib)=={"textpos","vertpos","vertsize","textheight","baseline","spacing",
                                               "horzpos","horzsize","flags"}
                      and all(re.fullmatch("-?[0-9]{1,10}",v) for v in line.attrib.values()))
            p.remove(lines)
    for element in doc.iter():
        if element.tag in (HP+"p",HP+"tbl") and "id" in element.attrib:
            _need(UINT.fullmatch(element.get("id")))
            element.set("id","0")
        if element.tag==HP+"tc":
            _need(element.get("dirty") in ("0","1"))
            element.set("dirty","0")


def _values(root,reference,fixture,preview,template_preview):
    _layout(root)
    _layout(reference)
    tables=list(root.iter(HP+"tbl"))
    _need(len(tables)==1,FIXED)
    rows=tables[0].findall(HP+"tr")
    original=reference.find(".//"+HP+"tbl").findall(HP+"tr")
    _need(len(rows)==len(original),FIXED)
    wage=deepcopy(fixture["지급항목"])
    insurance=deepcopy(fixture["보험고지"])
    selected={4+i:(row,("명세액","기지급액")) for i,row in enumerate(wage)}
    selected.update({5+len(wage)+i:(row,("본인고지액","기관고지액")) for i,row in enumerate(insurance)})
    lines=[]
    for i,(row,refrow) in enumerate(zip(rows,original)):
        _need(len(row)==len(refrow)==4,FIXED)
        values=[]
        for j,(cell,expected) in enumerate(zip(row,refrow)):
            texts=list(cell.iter(HP+"t"))
            _need(len(texts)==1 and not len(texts[0]),FIXED)
            text=texts[0].text or ""
            values.append(text)
            if i in selected and j>=2:
                record,fields=selected[i]
                _need(MONEY.fullmatch(text),COLUMNS)
                record[fields[j-2]]=int(text.replace(",",""))
                texts[0].text=next(expected.iter(HP+"t")).text
        lines.append("".join("<"+v+">" for v in values))
    _equal(root,reference)
    # A stale thumbnail text may still describe the distributed form. It must
    # never supply facts, permit free text or hide additional document content.
    actual=preview.decode("utf-8-sig").splitlines()
    known=template_preview.decode("utf-8-sig").splitlines()
    _need(actual==known or actual==[known[0],*lines],FIXED)
    return {"meta":[*fixture["meta"],"ALLOWANCE"],"지급항목":wage,"보험고지":insurance}


def read(raw,template,fixture):
    """Only the authenticated fixture supplies IDs, labels and payroll links."""
    try:
        doc,reference=_contents(raw),_contents(template)
        _need(doc[HEADER]==reference[HEADER] or sha256(doc[HEADER]).hexdigest()==RESAVED_HEADER)
        for name in PARTS-{SECTION,TEXT,META,HEADER,"settings.xml"}:
            _need(doc[name]==reference[name])
        if PNG in doc:
            _preview_image(doc[PNG])
        _document_info(doc,reference)
        return _values(_xml(doc[SECTION]),_xml(reference[SECTION]),fixture,doc[TEXT],reference[TEXT])
    except FormError:
        raise
    except (ValueError,LookupError,OverflowError,TypeError,AttributeError,struct.error,ET.ParseError,
            BadZipFile,RuntimeError,NotImplementedError,zlib.error,EOFError,OSError):
        raise FormError(BAD) from None
