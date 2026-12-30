"""Check actual development entrypoints without starting a research run."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    checks = [
        ([sys.executable, 'run_ui.py', '--host', '127.0.0.1', '--port', '8786', '--no-browser'], 'http://127.0.0.1:8786/health', b'"database":"ok"'),
        (['pnpm', '--dir', 'web', 'dev', '--host', '127.0.0.1', '--port', '5174', '--strictPort'], 'http://127.0.0.1:5174/src/main.tsx', b'createRoot'),
    ]
    for index, (command, url, expected) in enumerate(checks):
        with (ROOT / '.qa-results' / f'dev-service-{index}.log').open('w') as log:
            process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f'{command[0]} exited before readiness')
                    try:
                        with urllib.request.urlopen(url, timeout=1) as response:
                            assert expected in response.read()
                        print(f'PASS {url}', flush=True)
                        break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise TimeoutError(url)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=10)


if __name__ == '__main__':
    main()
