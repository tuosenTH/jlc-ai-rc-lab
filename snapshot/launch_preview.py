"""Start the isolated, local preview; borrow the optional existing AI reader read-only."""
import os
from pathlib import Path
import runpy
import sys
ROOT=Path(__file__).resolve().parent
if __name__=='__main__':
    os.chdir(ROOT)
    existing=Path.home()/'Documents'/'ChatGPT'/'嘉立创 AI'/'work'/'model-reader'
    if 'RC_LAB_READER' not in os.environ and (existing/'model.safetensors').is_file():
        os.environ['RC_LAB_READER']=str(existing)
    if len(sys.argv)==1:
        sys.argv += ['--port','8771']
    runpy.run_path(str(ROOT/'server.py'),run_name='__main__')
