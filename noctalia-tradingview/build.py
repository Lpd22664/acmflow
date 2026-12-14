#!/usr/bin/env python3
"""Build a private, reversible copy of TradingView with the Noctalia hook."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct

source = Path('/usr/lib/tradingview')
target = Path.home() / '.cache/noctalia-tradingview/app'
project = Path(__file__).resolve().parent
asar = source / 'resources/app.asar'
target.mkdir(parents=True, exist_ok=True)
for item in source.iterdir():
    dest = target / item.name
    if item.name in ('tradingview', 'resources'):
        continue
    if not dest.exists():
        dest.symlink_to(item, target_is_directory=item.is_dir())
shutil.copy2(source / 'tradingview', target / 'tradingview')
resources = target / 'resources'
resources.mkdir(exist_ok=True)
for item in (source / 'resources').iterdir():
    if item.name != 'app.asar' and not (resources / item.name).exists():
        (resources / item.name).symlink_to(item, target_is_directory=item.is_dir())
raw = asar.read_bytes()
_, header_len, _, json_len = struct.unpack_from('<4I', raw)
header = json.loads(raw[16:16 + json_len])
data = raw[8 + header_len:]
entry = header['files']['index.js']
start, size = int(entry['offset']), entry['size']
original = data[start:start + size]
hook = ('require(' + json.dumps(str(project / 'injector.cjs')) + ');\n').encode()
updated = hook + original
entry['offset'] = str(len(data))
entry['size'] = len(updated)
if 'integrity' in entry:
    blocksize = entry['integrity']['blockSize']
    digest = lambda b: hashlib.sha256(b).hexdigest()
    entry['integrity']['hash'] = digest(updated)
    entry['integrity']['blocks'] = [digest(updated[i:i + blocksize]) for i in range(0, len(updated), blocksize)]
encoded = json.dumps(header, separators=(',', ':'), ensure_ascii=False).encode()
padding = (-len(encoded)) % 4
pickle = struct.pack('<II', len(encoded) + padding + 4, len(encoded)) + encoded + b'\0' * padding
out = resources / 'app.asar.tmp'
with out.open('wb') as f:
    f.write(struct.pack('<II', 4, len(pickle)))
    f.write(pickle)
    f.write(data)
    f.write(updated)
os.replace(out, resources / 'app.asar')
print('Private copy built:', target)
