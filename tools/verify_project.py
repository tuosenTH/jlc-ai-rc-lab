"""Run the public functional suite from a clean checkout."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full-models', action='store_true')
    args = parser.parse_args()
    checks = [
        ('-m', 'unittest', 'discover', '-p', 'verify*.py'),
        ('verification/contest-circuit/test_measurements.py',),
        ('verification/contest-eda/test_contest_eda.py',),
        ('verification/contest-divider/guards.py',),
        ('tools/verify_public_models.py', *(['--full'] if args.full_models else [])),
    ]
    local=os.environ.get('RC_LAB_TEST_ROOT')
    local_config=ROOT/'work'/'regression-root.txt'
    if not local and local_config.is_file():
        local=local_config.read_text('utf-8-sig').strip()
    if local:
        baseline=ROOT/'work'/'regression-baseline.json'
        checks.append(('tools/check_mcp.py',local,'--out',str(ROOT/'runs'/'local-regression'),
                       *(['--baseline',str(baseline)] if baseline.is_file() and not os.environ.get('RC_LAB_TEST_ROOT') else [])))
    for command in checks:
        print('>', sys.executable, *command, flush=True)
        subprocess.run([sys.executable, '-X', 'utf8', *command], cwd=ROOT, check=True)


if __name__ == '__main__':
    main()
