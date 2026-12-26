"""Build or check a local dynamic validation bundle without an HTTP server."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from designlab.dynamic_suite import DEFAULT, build, catalog, check_bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder',type=Path,default=DEFAULT,help='Local collection and snapshot directory.')
    parser.add_argument('--out',type=Path,help='Empty destination, defaults to reports under the collection.')
    parser.add_argument('--check',action='store_true',help='Reopen and verify an existing export, without solving.')
    args = parser.parse_args()
    out = args.out or args.folder/'reports'
    specs = catalog(args.folder)
    if args.check:
        result = check_bundle(specs,args.folder,out)
    else:
        record = build(specs,args.folder,out)
        result = dict(reports=len(record['records']),files=len(record['files']),summary=record['summary'])
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
