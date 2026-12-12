"""Rebuild the original simulator-only firmware using Zig 0.14.1's LLVM toolchain."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parent
zig=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else 'zig'
name=sys.argv[2] if len(sys.argv)>2 else 'control'
if name not in ('control','capture'):
    raise ValueError('choose control or capture')
src=root/(name+'.c')
with tempfile.TemporaryDirectory() as td:
    obj=Path(td)/'control.o'
    image=Path(td)/'control.elf'
    binary=Path(td)/'control.bin'
    subprocess.run([zig,'cc','-target','thumb-freestanding-eabi','-mcpu=cortex_m0plus','-Oz',
                    '-ffreestanding','-fno-stack-protector','-c',src,'-o',obj],check=True)
    subprocess.run([zig,'cc','-target','thumb-freestanding-eabi','-mcpu=cortex_m0plus','-nostdlib',
                    '-Wl,-e,entry','-Wl,--gc-sections','-Wl,-T,'+str(root/'layout.ld'),obj,'-o',image],check=True)
    subprocess.run([zig,'objcopy','-O','binary',image,binary],check=True)
    raw=binary.read_bytes()
    addr=int.from_bytes(image.read_bytes()[24:28],'little')
    if (addr&~1)!=0x10000000 or not 32<=len(raw)<=2048:
        raise RuntimeError(f'unexpected flash entry {addr:#x} / length {len(raw)}')
    data=dict(cpu='cortex-m0plus',entry=0x10000000,hex=raw.hex(),source_sha256=hashlib.sha256(src.read_bytes()).hexdigest(),
              sha256=hashlib.sha256(raw).hexdigest())
    (root/(name+'.json')).write_bytes((json.dumps(data,indent=2)+'\n').encode())
    if len(sys.argv)>3:
        # Optional local ELF for the independent external-loader regression.
        Path(sys.argv[3]).write_bytes(image.read_bytes())
    print(len(raw),data['sha256'])
