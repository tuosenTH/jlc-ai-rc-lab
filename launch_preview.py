"""Start the local RC Lab preview."""
import os
from pathlib import Path
import runpy
import sys
ROOT=Path(__file__).resolve().parent
if __name__=='__main__':
    os.chdir(ROOT)
    if len(sys.argv)==1:
        sys.argv += ['--port','8771']
    runpy.run_path(str(ROOT/'server.py'),run_name='__main__')
