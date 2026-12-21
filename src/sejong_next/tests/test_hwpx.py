"""P35 synthetic Hancom allowance records. All invalid variants stay in memory."""
from io import BytesIO
from pathlib import Path
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
import base64
import json
import os
import struct
import unittest
import warnings
import zlib
import excelio
import hwpxio as h
import service


def build(items,comment=b""):
    output=BytesIO()
    with warnings.catch_warnings(), ZipFile(output,"w") as z:
        warnings.simplefilter("ignore",UserWarning)
        for name,data in items:
            z.writestr(name,data,compress_type=ZIP_STORED if name=="mimetype" else ZIP_DEFLATED)
        z.comment=comment
    return output.getvalue()


def replace(data,original,replacement):
    assert original in data
    return data.replace(original,replacement,1)


def txt(value):
    return ("<hp:t>"+str(value)+"</hp:t>").encode()


class TestHwpx(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template=next((service.ROOT/"samples").glob("03_*.hwpx")).read_bytes()
        cls.fixture=excelio.read_pair(*service.sample("A01"))
        with ZipFile(BytesIO(cls.template)) as z:
            cls.parts={n:z.read(n) for n in z.namelist()}

    def variant(self,part,old,new):
        return build({**self.parts,part:replace(self.parts[part],old,new)}.items())

    def read(self,raw):
        return h.read(raw,self.template,self.fixture)

    def blocked(self,raw):
        with self.assertRaises(h.FormError) as caught:
            self.read(raw)
        self.assertIn(str(caught.exception),(h.BAD,h.FIXED,h.COLUMNS))

    def test_only_supported_fields_are_copied_and_fixture_stays_immutable(self):
        before=service.dump(self.fixture)
        s=self.parts[h.SECTION]
        for src,dst in [(2144500,"2,144,501"),(0,5000),(142500,142501),(28800,29900)]:
            s=replace(s,txt(src),txt(dst))
        parsed=self.read(build({**self.parts,h.SECTION:s}.items()))
        self.assertEqual(set(parsed),{"meta","지급항목","보험고지"})
        self.assertEqual((parsed["지급항목"][0]["명세액"],parsed["지급항목"][0]["기지급액"]),(2144501,5000))
        self.assertEqual((parsed["보험고지"][0]["본인고지액"],parsed["보험고지"][-1]["기관고지액"]),(142501,29900))
        self.assertEqual(before,service.dump(self.fixture))

    def test_boundaries_and_non_numeric_content(self):
        for amount in (0,99999999,"99,999,999","1,000"):
            parsed=self.read(self.variant(h.SECTION,txt(2144500),txt(amount)))
            self.assertEqual(parsed["지급항목"][0]["명세액"],int(str(amount).replace(",","")))
        for bad in ("","00","100000000","-1","1.0","=10","1E6","2,14,500","2 144 500","가상성명","000000-0000000"):
            self.blocked(self.variant(h.SECTION,txt(2144500),txt(bad)))
        self.blocked(self.variant(h.SECTION,txt(28800),txt("")))

    def test_contract_period_labels_and_column_order(self):
        for src,dst in [("A01","C01"),("S01","S02"),("2026-12","2027-01"),("DEMO-1","DEMO-2"),
                        ("B202612A","B202612B"),("ALLOWANCE","ATTENDANCE"),("지급 항목","성명"),
                        ("L01","L02"),("N01","N99"),("근속수당","상여금"),("명세액 (원)","기지급액 (원)")]:
            self.blocked(self.variant(h.SECTION,txt(src),txt(dst)))
        self.blocked(self.variant(h.SECTION,b'colAddr="0"',b'colAddr="3"'))
        self.blocked(self.variant(h.SECTION,b'colSpan="1"',b'colSpan="2"'))

    def test_active_and_unknown_objects_never_reach_payroll(self):
        for node in ("script","pic","ole","fieldBegin","ctrl","tbl","equation","hyperlink","subList"):
            self.blocked(self.variant(h.SECTION,txt(2144500),txt(2144500)+("<hp:"+node+"/>").encode()))
        self.blocked(self.variant(h.SECTION,txt(2144500),txt(2144500)+txt("숨은내용")))
        self.blocked(self.variant(h.SECTION,b'<hp:t>',b'<hp:t href="https://example.invalid/">'))
        self.blocked(self.variant(h.META,b'href="Contents/header.xml"',b'href="https://example.invalid/file"'))
        self.blocked(self.variant(h.HEADER,b"<hh:head ",b'<hh:head script="embedded" '))

    def test_script_attachments_unknown_parts_and_ambiguous_names(self):
        for name in ("Scripts/DefaultJScript","BinData/photo.png","BinData/ole.bin","Contents/section1.xml",
                     "META-INF/signatures.xml","../file","/doc","preview/prvtext.txt",h.SECTION,"hidden.txt",h.PNG):
            self.blocked(build([*self.parts.items(),(name,b"sample")]))

    def test_package_envelope_and_local_directory_must_agree(self):
        raw=self.template
        for bad in (None,b"",b"PK",raw[:-1],raw+b"!",b"stub"+raw,bytes(h.LIMIT+1),
                    build(list(self.parts.items())[::-1]),build(list(self.parts.items())[1:]),
                    build(self.parts.items(),b"comment"),replace(raw,h.MIME,b"x"*len(h.MIME)),
                    replace(raw,h.SECTION.encode(),b"z"*len(h.SECTION)),
                    build({**self.parts,h.SECTION:b"A"*(600*1024)}.items())):
            self.blocked(bad)
        for bit in (1,8,64):
            b=bytearray(raw)
            b[6]|=bit
            self.blocked(bytes(b))

    def test_processing_instructions_dtd_and_malformed_xml(self):
        for injected in [b'<!DOCTYPE x>',b'<?injected?>',b'<!--hidden-->',b'\0',b'\xff',b'</unexpected>']:
            self.blocked(self.variant(h.SECTION,b"<hs:sec ",injected+b"<hs:sec "))
        self.blocked(self.variant(h.META,b"</opf:metadata>",b'<opf:extra/></opf:metadata>'))

    def test_author_identifiers_and_preview_are_not_an_alternate_input(self):
        for part,old,new in [(h.TEXT,b'2144500',b'000000-0000000'),(h.TEXT,b'L01',b'OTHER'),
                             (h.META,b'content="text"/>',b'content="text">000000-0000000</opf:meta>'),
                             (h.META,b'lastsaveby" content="text">',b'lastsaveby" content="text">UnknownAuthor'),
                             ("settings.xml",b'pos="0"',b'pos="000000-0000000"')]:
            self.blocked(self.variant(part,old,new))
        raw=self.variant(h.META,b'lastsaveby" content="text">',b'lastsaveby" content="text">FixtureOperator')
        with patch.dict(os.environ,{"USERNAME":"FixtureOperator"}):
            self.assertNotIn("FixtureOperator",service.dump(self.read(raw)))

    def test_untrusted_layout_cannot_hide_extra_fields(self):
        start=b"</hp:run></hp:p>"
        for extra in (b'<hp:linesegarray/>',b'<hp:linesegarray><hp:lineseg target="file"/></hp:linesegarray>',
                      b'<hp:linesegarray><hp:t>secret</hp:t></hp:linesegarray>'):
            self.blocked(self.variant(h.SECTION,start,b"</hp:run>"+extra+b"</hp:p>"))
        self.blocked(self.variant(h.SECTION,b'dirty="0"',b'dirty="2"'))

    def test_thumbnail_only_accepts_bounded_page_pixels(self):
        def chunk(kind,content):
            return struct.pack(">I",len(content))+kind+content+struct.pack(">I",zlib.crc32(kind+content))
        head=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",724,1024,8,2,0,0,0))
        compressed=zlib.compress(bytes(1024*(724*3+1)))
        image=head+chunk(b"IDAT",compressed)+chunk(b"IEND",b"")
        h._preview_image(image)
        for data in (head+chunk(b"tEXt",b"extra")+image[len(head):],image+b"x",image[:-2],
                     head+chunk(b"IDAT",compressed+b"tail")+chunk(b"IEND",b"")):
            self.blocked(build({**self.parts,h.PNG:data}.items()))

    def test_changed_amount_holds_preview_and_no_partial_record(self):
        bad=self.variant(h.SECTION,txt(2144500),txt(2144501))
        with TemporaryDirectory() as home:
            s=PilotFixture(home)
            body={"contract":"A01","attendance":base64.b64encode(service.sample("A01")[0]).decode(),
                  "allowance":base64.b64encode(bad).decode()}
            v=s.hwpx("editor","hwpx-preview",body)
            self.assertEqual(v["issues"],["L01 기본급 명세 차이 -1원"])
            self.assertFalse(v["ok"])
            self.assertIsNone(v["snapshot"])
            with self.assertRaises(service.Problem):
                s.hwpx("editor","hwpx-submit",dict(body,snapshot="0"*64,request="1"*32))
            self.assertFalse(s.status("editor")["history"])
            with patch.dict(service.FORM_HASH,{"A01":"0"*64}):
                with self.assertRaises(service.Problem) as denied:
                    s.hwpx("editor","hwpx-form",{"contract":"A01"})
                self.assertEqual(denied.exception.status,412)
