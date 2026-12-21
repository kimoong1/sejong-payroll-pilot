"""P79/P80. Only the transport layer sees workbook passwords, never the ledger."""
from base64 import b64encode
from io import BytesIO
import re
from msoffcrypto.format.ooxml import OOXMLFile
from service import Problem, need, blob, LIMIT

CFB = bytes.fromhex('d0cf11e0a1b11ae1')
FIELDS = {'upload': ('attendance', 'allowance'), 'correct': ('workbook',),
          'hwpx-preview': ('attendance',), 'hwpx-submit': ('attendance',)}
BULK = ('bulk-preview', 'bulk-submit')
BAD = "파일을 열 수 없습니다. 엑셀 열기 암호와 파일을 확인하세요."


def export_password(body):
    pw = body.pop('xlsxPassword', None)
    need(type(pw) is str and re.fullmatch(r'[!-~]{12,15}', pw)
         and all(re.search(rule, pw) for rule in ('[a-z]', '[A-Z]', '[0-9]', '[^a-zA-Z0-9]')),
         '영문 대문자·소문자, 숫자, 특수문자를 모두 포함해 공백 없이 12~15자로 입력하세요.', 400)
    return pw


def decrypt(cipher, pw):
    need(type(pw) is str and 1 <= len(pw) <= 255 and pw.isprintable(), BAD, 400)
    try:
        if not cipher.startswith(CFB) or len(cipher) > LIMIT:
            raise ValueError
        doc = OOXMLFile(BytesIO(cipher))
        if doc.type != 'agile' or not (1 <= doc.info['spinValue'] <= 600000):
            raise ValueError
        doc.load_key(password=pw, verify_password=True)
        out = BytesIO()
        doc.decrypt(out, verify_integrity=True)
        if not 0 < out.tell() <= LIMIT:
            raise ValueError
        return out.getvalue()
    except Exception:
        raise Problem(BAD, 400) from None


def encrypt(raw, pw):
    # Do not return an unprotected fallback. Verify every generated OOXML package.
    try:
        out = BytesIO()
        OOXMLFile(BytesIO(raw)).encrypt(pw, out)
        result = out.getvalue()
        if decrypt(result, pw) != raw:
            raise ValueError
        return result
    except Exception:
        raise Problem('엑셀 암호화 확인에 실패해 다운로드를 중단했습니다.', 500) from None


def unwrap(op, body):
    if op not in FIELDS and op not in BULK:
        return
    passwords = body.pop('xlsxPasswords', {})
    need(type(passwords) is dict, BAD, 400)
    if op in BULK:
        target = body.get('files')
        need(type(target) is list and 2 <= len(target) <= 4,
             '근태표와 수당명세서를 한 쌍 또는 두 쌍 선택하세요.', 400)
        keys = range(len(target))
    else:
        target = body
        keys = FIELDS[op]
    for key in keys:
        if key not in body and target is body:
            continue
        raw = blob(target[key])
        if raw.startswith(CFB):
            plain = decrypt(raw, passwords.pop(str(key), None))
            target[key] = b64encode(plain).decode('ascii')
        elif op == 'correct':
            raise Problem('정정 파일은 열기 암호를 유지해 저장한 뒤 다시 선택하세요.', 400)
    need(not passwords, BAD, 400)
