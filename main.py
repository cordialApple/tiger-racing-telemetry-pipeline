import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import uvicorn

import config
from analysis.evidence import build_evidence
from checks.base import SEVERITIES, CheckContext, run_checks
from checks.render import report as findings_report
from db.connection import Database
from db.repository import ReadingRepository
from db.schema_manager import SchemaManager
from loader.pipeline import Pipeline
from parser.registry import default_registry
from parser.specs import SpecLoader
from parser.validator import SensorValidator
from profiling.profiler import Profiler
from profiling.recordings import load_recordings
from profiling.render import draft_specs, report


def build_pipeline(db):
    specs = SpecLoader().load()
    return Pipeline(
        db, config.RAW_DIR, config.PROCESSED_DIR,
        default_registry(), SensorValidator(specs),
        ReadingRepository(), specs, config.ARCHIVE_PROCESSED,
    )


def ingest(db):
    sm = SchemaManager(db)
    sm.apply()
    results = build_pipeline(db).run()
    if any(r.status == "loaded" for r in results):
        sm.refresh_views()
    for r in results:
        detail = (
            r.error if r.status == "error"
            else f"{r.readings} readings, {r.out_of_range} out of range"
        )
        print(f"{r.source_file}: {r.status} ({detail})")


def drop_dirs(path=None) -> list:
    if path:
        return [Path(path)]
    return sorted(d for d in config.RAW_DIR.iterdir() if d.is_dir())


def profile(path=None):
    config.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    for drop in drop_dirs(path):
        result = Profiler().run(drop)
        (config.PROFILES_DIR / f"{drop.name}.json").write_text(
            result.to_json(), encoding="utf-8"
        )
        (config.REPORTS_DIR / f"profile-{drop.name}.md").write_text(
            report(result), encoding="utf-8"
        )
        for platform in sorted({f.platform for f in result.files}):
            (config.DOCS_DIR / f"sensorspecs-{platform}.draft.md").write_text(
                draft_specs(result, platform), encoding="utf-8"
            )
        print(
            f"{drop.name}: {result.file_count} files, {len(result.schemas)} schemas, "
            f"{len(result.channels)} channels, {len(result.unreadable)} unreadable"
        )


def check(path=None) -> int:
    drops = drop_dirs(path)
    findings = run_checks(CheckContext(
        profiles={drop.name: Profiler().run(drop) for drop in drops},
        specs=SpecLoader().load(),
        recordings={drop.name: load_recordings(drop) for drop in drops},
    ))
    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (config.REPORTS_DIR / "findings.json").write_text(
        json.dumps([asdict(f) for f in findings], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (config.REPORTS_DIR / "findings.md").write_text(
        findings_report(findings), encoding="utf-8"
    )
    counts = Counter(f.severity for f in findings)
    print(", ".join(f"{severity}: {counts.get(severity, 0)}" for severity in SEVERITIES))
    return 1 if counts.get("error") else 0


def evidence():
    result = build_evidence(*(load_recordings(config.RAW_DIR / drop) for drop in ("2023", "2026")))
    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (config.REPORTS_DIR / "evidence.json").write_text(
        json.dumps(result, indent=2, default=float) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(result)} findings to reports/evidence.json")


def serve():
    uvicorn.run("api.app:app", host=config.API_HOST, port=config.API_PORT)


def main():
    parser = argparse.ArgumentParser(description="FSAE telemetry pipeline")
    parser.add_argument("command", nargs="?", default="all",
                        choices=["profile", "check", "evidence", "ingest", "serve", "all"])
    parser.add_argument("path", nargs="?",
                        help="drop directory (default: every one under data/raw)")
    args = parser.parse_args()
    if args.command == "profile":
        profile(args.path)
        return
    if args.command == "check":
        sys.exit(check(args.path))
    if args.command == "evidence":
        evidence()
        return
    if args.command in ("ingest", "all"):
        ingest(Database())
    if args.command in ("serve", "all"):
        serve()


if __name__ == "__main__":
    main()
