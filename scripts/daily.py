"""Build a validated snapshot, retaining immutable local runs for comparison."""
import hashlib
import importlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

extract = importlib.import_module("extract-secop-to-datalake")
incremental = importlib.import_module("incremental")
longitudinal_analytics = importlib.import_module("longitudinal_analytics")

INCREMENTAL_SEED_FILES = (
    "incremental_state.json",
    "contracts_ledger.json",
    "tenders_ledger.json",
)


def daily():
    target = extract.OUTPUT_DIR.resolve()
    target.mkdir(exist_ok=True, parents=True)
    now = datetime.now(timezone.utc)
    archive = target / "history" / now.strftime("%Y-%m-%d") / now.strftime("%H%M%S%f")
    with TemporaryDirectory(dir=target) as tmp:
        stage = Path(tmp)
        for seed_name in INCREMENTAL_SEED_FILES:
            seed_path = target / seed_name
            if seed_path.exists():
                shutil.copy2(seed_path, stage / seed_name)
        extract.OUTPUT_DIR = stage
        try:
            amounts, raw_contracts, raw_tenders = extract.main()
        finally:
            extract.OUTPUT_DIR = target
        metrics = dict(rawContracts=raw_contracts, rawProcesses=raw_tenders, contracts=len(amounts))
        for name, key in [("entity_risk_summary", "entities"), ("price_benchmarks", "benchmarks"),
                          ("tenders_latest", "tenders")]:
            payload = json.loads((stage / (name + ".json")).read_bytes())
            metrics[key] = len(payload[key])
            if not metrics[key]:
                raise ValueError("Empty output: " + name)
            if key == "entities" and sum(e["contractCount"] for e in payload[key].values()) != len(amounts):
                raise ValueError("Contract counts differ")
        cmd = ["cargo", "run", "--quiet", "--locked", "--manifest-path",
               str(extract.REPO_ROOT / "backend/Cargo.toml"), "--bin", "benford"]
        analysis = json.loads(subprocess.check_output(cmd, input="".join(f"{a}\n" for a in amounts), text=True))
        if analysis["sample_size"] + analysis["excluded"] != len(amounts):
            raise ValueError("Analysis counts differ")
        (stage / "analysis.json").write_text(json.dumps(analysis, indent=2), encoding="utf8")

        inc_summary = incremental.run_incremental(output_dir=stage, now=now)
        metrics["ledgerContracts"] = inc_summary["datasets"]["secop_ii"]["counts"]["total"]
        metrics["ledgerTenders"] = inc_summary["datasets"]["secop_procesos"]["counts"]["total"]

        longitudinal = longitudinal_analytics.run_longitudinal_analytics(
            input_dir=stage,
            output_path=stage / "longitudinal_analytics.json",
        )
        metrics["longitudinalEntities"] = longitudinal["entityValidation"]["uniqueEntities"]
        metrics["comparableSegments"] = longitudinal["segmentation"]["comparableSegmentCount"]
        metrics["omittedSmallGroups"] = longitudinal["segmentation"]["omittedSmallGroupCount"]

        files = sorted(stage.glob("*.json"))
        manifest = dict(startedAt=now.isoformat(), generatedAt=datetime.now(timezone.utc).isoformat(),
                        counts=metrics, sha256={f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
        marker = stage / "manifest.json"
        marker.write_text(json.dumps(manifest, indent=2), encoding="utf8")
        shutil.copytree(stage, archive)
        for f in [*files, marker]:
            os.replace(f, target / f.name)
        print(json.dumps(metrics))


if __name__ == "__main__":
    daily()
