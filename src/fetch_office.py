"""Pinned, build-only vendor fetch. The installed app never fetches packages."""
import hashlib, json, sys, urllib.request, zipfile
from pathlib import Path, PurePosixPath
BASE = Path(__file__).resolve().parent


def packages(fetch=False):
    folder = BASE/'office-wheels'
    if fetch:
        folder.mkdir(exist_ok=True)
    for name, pin in json.loads((BASE/'office-wheels.json').read_text('utf8')).items():
        dest = folder/name
        if not dest.is_file() and fetch:
            if not pin['url'].startswith('https://files.pythonhosted.org/') or dest.name != name:
                raise ValueError('Invalid package URL')
            with urllib.request.urlopen(pin['url'], timeout=90) as r:
                data = r.read(32*1024*1024)
            if hashlib.sha256(data).hexdigest() != pin['sha256']:
                raise ValueError('Unexpected package content')
            dest.write_bytes(data)
        data = dest.read_bytes()
        if hashlib.sha256(data).hexdigest() != pin['sha256']:
            raise ValueError('Unverified package')
        from io import BytesIO
        with zipfile.ZipFile(BytesIO(data)) as z:
            for n in z.namelist():
                path = PurePosixPath(n)
                if not (n.endswith(('.py','.pyd')) or path.name.upper().startswith(('LICENSE','COPYING','NOTICE'))):
                    continue
                if path.is_absolute() or '..' in path.parts or ':' in n or '\\' in n:
                    raise ValueError('Bad wheel member')
                yield 'runtime/'+n, z.read(n)


if __name__ == '__main__':
    print('Verified Office runtime files', sum(1 for _ in packages(fetch=True)))
