"""Run the public functional suite from a clean checkout."""
import argparse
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
    for command in checks:
        print('>', sys.executable, *command, flush=True)
        subprocess.run([sys.executable, '-X', 'utf8', *command], cwd=ROOT, check=True)


if __name__ == '__main__':
    main()
