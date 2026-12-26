"""CLI voice benchmark runner for VoxOps multi-tenant AI receptionist."""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.routes import run_voice_evals  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db.database import Database  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description="Run VoxOps 10-case multi-tenant benchmark.")
    parser.add_argument("--ci", action="store_true", help="Fail non-zero if pass_rate < 1.0.")
    parser.add_argument("--live", action="store_true", help="Run against configured Groq LLM.")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp_dir:
        db = Database(Path(tmp_dir) / "voice_eval.db")
        db.seed_demo_data(force=True)
        try:
            settings = Settings(_env_file=None if args.ci else PROJECT_ROOT / ".env")
            summary = await run_voice_evals(
                use_live_llm=args.live and not args.ci,
                db=db,
                settings=settings,
            )
        finally:
            db.close()

    print("\n=== VoxOps Multi-Tenant Benchmark Summary ===")
    print(f"Provider / Model : {summary.provider} / {summary.model}")
    print(f"Passed Cases     : {summary.passed_cases} / {summary.total_cases} ({summary.pass_rate * 100:.1f}%)")
    print(f"Avg Turn Latency : {summary.avg_total_ms} ms\n")

    for r in summary.results:
        tag = "PASS" if r.passed else "FAIL"
        print(
            f"[{tag}] {r.id:28s} tenant={r.tenant_id:16s} "
            f"tools={r.called_tools} -> {r.reason}"
        )

    if args.ci and summary.pass_rate < 1.0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
