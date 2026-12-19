import argparse
import json
import os
from pathlib import Path
from .collectors import collect
from .core import identity, message, score
from . import __version__
from .tencent import LoginRequired
from .corexpert import CoreSessionRequired
from .ai_analysis import enrich_jobs
from .details import deadline_at
from datetime import datetime, timezone


def run(config, rules, state_path, record=False, demo=False):
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else []
    seen = set(state)
    pending = {}
    statuses = []
    failed = False
    for platform in config:
        name = platform.get("name", platform["id"])
        if not platform.get("enabled"):
            statuses.append(name + ": " + platform.get("review_status", "待提供链接/审核接入"))
            continue
        try:
            rows = collect(platform)
            statuses.append(f"{name}: 读取 {len(rows)} 条")
            for row in rows:
                deadline = deadline_at(row)
                if deadline and deadline <= datetime.now(timezone.utc):
                    continue
                points, reasons = score(row, rules)
                key = identity(row)
                if points >= rules["threshold"] and key not in seen:
                    pending[key] = dict(row, score=points, reasons=reasons, platform_name=name)
        except CoreSessionRequired:
            failed = True
            statuses.append(name + ": 采集失败，会话失效或访问受限，请检查 GitHub Secret COREXPERT_COOKIE")
        except LoginRequired:
            failed = True
            statuses.append(name + ": 采集失败，请重新登录腾讯并更新 GitHub Secret TLABEL_COOKIE")
        except Exception as error:
            failed = True
            print(f"{name}: error_type={type(error).__name__}", flush=True)
            statuses.append(name + ": 采集失败（不是无任务）")
    if record:
        for status in statuses:
            print(status, flush=True)
    ordered = sorted(pending.items(), key=lambda item: (item[1]["platform_name"], -item[1]["score"]))
    enriched = enrich_jobs([job for _, job in ordered])
    ordered = [(key, job) for (key, _), job in zip(ordered, enriched)]
    report = message([job for _, job in ordered], statuses, demo=demo)["content"]["text"]
    print(report, flush=True)
    if record:
        seen.update(key for key, _ in ordered)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(sorted(seen)), encoding="utf-8")
        temporary.replace(state_path)
        print(f"REPORT_GENERATED jobs={len(ordered)} collector_failures={int(failed)}", flush=True)
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--no-record", action="store_true", help="Generate report without updating dedup state")
    args = parser.parse_args()
    config = json.loads(Path("config/platforms.json").read_text(encoding="utf-8"))
    if args.demo:
        config = [{"id": "demo", "enabled": True, "method": "local_json", "path": "examples/jobs.json"}]
    rules = json.loads(Path("config/matching.json").read_text(encoding="utf-8"))
    try:
        return run(config, rules, Path("state/seen.json"), not args.no_record and not args.demo, args.demo)
    except Exception:
        print("Run failed; check configuration, credentials or network. Secrets omitted.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

