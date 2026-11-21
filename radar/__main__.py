import argparse
import json
import os
from pathlib import Path
from .collectors import collect
from .core import identity, message, score
from .feishu import send
from . import __version__
from .tencent import LoginRequired
from .corexpert import CoreSessionRequired
from .ai_analysis import enrich_jobs
from .details import deadline_at
from .cards import card_message
from datetime import datetime, timezone


def run(config, rules, state_path, push=False, demo=False, test_send=False):
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() and not test_send else []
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
    if push:
        for status in statuses:
            print(status, flush=True)
    ordered = sorted(pending.items(), key=lambda item: (item[1]["platform_name"], -item[1]["score"]))
    enriched = enrich_jobs([job for _, job in ordered])
    ordered = [(key, job) for (key, _), job in zip(ordered, enriched)]
    batch_size = min(rules.get("batch_size", 10), 3)
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    batches = []
    for entry in ordered:
        candidate = (batches[-1] if batches else []) + [entry]
        oversized = len(json.dumps(card_message([job for _, job in candidate], statuses), ensure_ascii=False).encode()) > 17500
        if (not batches or len(batches[-1]) >= batch_size
                or batches[-1][-1][1]["platform_name"] != entry[1]["platform_name"] or oversized):
            batches.append([])
        batches[-1].append(entry)
    batches = batches or [[]]
    for batch in batches:
        payload = card_message([row for _, row in batch], statuses, test=test_send)
        if push:
            send(payload)
            if test_send:
                continue
            seen.update(key for key, _ in batch)
            state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = state_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(sorted(seen)), encoding="utf-8")
            temporary.replace(state_path)
        else:
            print(json.dumps(payload, ensure_ascii=True, indent=2))
    if push:
        print(f"FEISHU_DELIVERY_CONFIRMED messages={len(batches)} jobs={len(ordered)} collector_failures={int(failed)}", flush=True)
        if not test_send and os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write("delivered=true\n")
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--test-send", action="store_true", help="Send real jobs without modifying daily delivery state")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    if args.demo and (args.send or args.test_send):
        parser.error("Demo data cannot be sent")
    config = json.loads(Path("config/platforms.json").read_text(encoding="utf-8"))
    if args.demo:
        config = [{"id": "demo", "enabled": True, "method": "local_json", "path": "examples/jobs.json"}]
    rules = json.loads(Path("config/matching.json").read_text(encoding="utf-8"))
    if args.send and not any(platform.get("enabled") for platform in config):
        parser.error("No enabled platforms; configure and review sources first")
    try:
        return run(config, rules, Path("state/sent.json"), args.send or args.test_send, args.demo, args.test_send)
    except Exception:
        print("Run failed; check configuration, credentials or network. Secrets omitted.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

