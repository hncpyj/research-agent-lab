"""Run checks independently and retain every exit code."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / ".qa-results"
SAFE = "not real_data and not real_network and not real_model"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("check", choices=["all", "dev", "smoke", "unit", "integration", "regression", "performance", "lint", "typecheck", "build", "e2e", "deps"])
    args = parser.parse_args()
    REPORTS.mkdir(exist_ok=True)
    py = sys.executable
    checks = {
        "dev": [py, str(ROOT / "scripts/dev_smoke.py")],
        "deps": [py, "-m", "pip", "check"],
        "lint": [py, "-m", "ruff", "check", "agents", "memory", "models", "tools", "ui", "tests", "scripts", "config.py", "router.py", "run_ui.py", "main.py"],
        "typecheck": ["pnpm", "--dir", "web", "typecheck"],
        "build": ["pnpm", "--dir", "web", "build"],
        "e2e": ["pnpm", "--dir", "web", "test:e2e"],
    }
    for name in ("smoke", "unit", "integration", "regression", "performance"):
        checks[name] = [py, "-m", "pytest", "-q", "-m", f"({SAFE}) and not performance" if name == "regression" else f"({SAFE}) and {name}",
                        f"--junitxml={REPORTS / (name + '.xml')}"]
    checks["regression"] += ["--cov=agents", "--cov=memory", "--cov=models", "--cov=tools", "--cov=ui", "--cov=config", "--cov=router", "--cov-report=term", f"--cov-report=xml:{REPORTS / 'coverage.xml'}"]
    names = ["deps", "lint", "typecheck", "build", "dev", "smoke", "regression", "performance", "e2e"] if args.check == "all" else [args.check]
    results = {}
    with tempfile.TemporaryDirectory(prefix="ral-qa-") as folder:
        env = os.environ.copy()
        env["RUNNER_PYTHON"] = py
        for key in list(env):
            if any(word in key for word in ("API_KEY", "SMTP_", "RESEND_", "OPENREVIEW_")):
                env.pop(key)
        env.update(DATA_DIR=folder + "/data", EXPERIMENTS_DIR=folder + "/experiments", HOSTED="0", UI_TOKEN="", ALLOW_SIGNUP="0", ALLOW_CODE_EXECUTION="0", RUNNER_ALLOW_PIP="0", USE_API="0", RA_REAL_MODEL="0", RAL_QA_PYTHON=py, COVERAGE_FILE=str(REPORTS / ".coverage"))
        for name in names:
            print(f"\n>>> {name}", flush=True)
            try:
                with (REPORTS / f"{name}.log").open("w") as log:
                    result = subprocess.run(checks[name], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=900)
                results[name] = result.returncode
            except (OSError, subprocess.TimeoutExpired) as exc:
                (REPORTS / f"{name}.log").write_text(str(exc))
                results[name] = 124
            print(f"{name}: {'PASS' if results[name] == 0 else 'FAIL'} ({REPORTS / (name + '.log')})", flush=True)
    (REPORTS / f"{args.check}-summary.json").write_text(json.dumps(results, indent=2) + "\n")
    return int(any(results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
