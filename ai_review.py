"""CLI: pull CRIP alarms (default smoke/fire), judge via TypeSafe, optionally write status."""

import argparse
import asyncio
import json
import sys

import httpx
import alibaba
from config import Config
from crip import Crip, UpstreamError
from models import Search
import typesafe
from typesafe import alarm_description

KEYWORDS = ("烟火", "smoke")


def parser():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--list-algorithms", action="store_true")
    a.add_argument("--list-tasks", action="store_true")
    a.add_argument("--algorithm", help="algorithm name substring (default: 烟火/smoke)")
    a.add_argument("--algorithm-id")
    a.add_argument("--task")
    a.add_argument("--camera")
    a.add_argument("--start")
    a.add_argument("--end")
    a.add_argument("--limit", type=int, default=5)
    a.add_argument("--max-pages", type=int, default=500)
    a.add_argument("--alert-id")
    a.add_argument("--degree", type=int, choices=(1, 2))
    a.add_argument("--status-path", help="override /gq/log/archived")
    g = a.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", default=True)
    g.add_argument("--apply", action="store_true", help="write status back to platform")
    return a


def pick_algorithm(algorithms, args):
    if args.algorithm_id:
        name = next((x["name"] for x in algorithms if x["id"] == args.algorithm_id), None)
        return args.algorithm_id, name
    needles = [args.algorithm.lower()] if args.algorithm else list(KEYWORDS)
    for x in algorithms:
        if any(n.lower() in x["name"].lower() for n in needles):
            return x["id"], x["name"]
    return None, None


def to_degree(result, args):
    if args.degree:
        return args.degree
    return {"positive": 1, "negative": 2}.get(result["verdict"])


async def run(args, config=None, client=None):
    config = config or Config()
    if not config.crip_configured:
        print("CRIP_CONFIG_REQUIRED (set CRIP_PASSWORD)")
        return 2
    own = client is None
    client = client or httpx.AsyncClient(timeout=60, trust_env=False)
    try:
        crip = Crip(config, client)
        adapter = alibaba if config.provider == "alibaba" else typesafe
        key = config.alibaba_key if config.provider == "alibaba" else config.typesafe_key
        key_required = f"{config.provider.upper()}_KEY_REQUIRED"
        if args.apply and not key and not args.degree:
            print(f"{key_required}: refusing --apply")
            return 2
        algorithms = await crip.algorithms()
        if args.list_algorithms:
            for x in algorithms:
                print(f"{x['id']}\t{x['name']}")
        if args.list_tasks:
            for x in await crip.tasks():
                print(f"{x['id']}\t{x['name']}")
        if args.list_algorithms or args.list_tasks:
            return 0
        aid, aname = pick_algorithm(algorithms, args)
        if not aid:
            print("ALGORITHM_NOT_FOUND; available:")
            for x in algorithms:
                print(f"{x['id']}\t{x['name']}")
            return 1
        print(f"algorithm: {aid} {aname}")
        search = Search(
            limit=args.limit,
            max_pages=args.max_pages,
            start_date=args.start,
            end_date=args.end,
            camera=args.camera,
            algorithm_id=aid,
            algorithm_name=aname,
            task=args.task,
        )
        print(f"scan up to {args.max_pages} pages...")
        rows, total = await crip.search_total(search, alert_id=args.alert_id)
        if args.alert_id:
            rows = [r for r in rows if str(r.get("id") or r.get("alert_id")) == args.alert_id]
        print(f"total={total} fetched={len(rows)} mode={'apply' if args.apply else 'dry-run'}")
        if args.apply and (not args.alert_id or len(rows) != 1):
            print("--apply requires --alert-id matching exactly one fetched alarm")
            return 2
        for row in rows:
            head = [
                f"id={row.get('id')}",
                f"alert_id={row.get('alert_id')}",
                row.get("created_at") or row.get("timepoint"),
                row.get("camera_name"),
                row.get("alert_type"),
                row.get("algorithms"),
            ]
            print(" | ".join(str(h) for h in head))
            result = None
            if not key:
                print(f"  {key_required}")
            else:
                try:
                    photo = await crip.image(row.get("url", ""))
                    result = await adapter.analyze(
                        client, config, key, photo, alarm_description(row)
                    )
                    print(
                        f"  verdict={result['verdict']} confidence={result['confidence']:.2f} "
                        f"box={json.dumps(result['box'])} reason={result.get('scene')}"
                    )
                except (UpstreamError, httpx.HTTPError) as e:
                    print(f"  ERROR {e}")
            if args.apply:
                degree = args.degree or (result and to_degree(result, args))
                if not degree:
                    print("  skip write: no degree (uncertain or no analysis)")
                    continue
                resp = await crip.update_status(row, degree=degree, path=args.status_path)
                print(f"  written degree={degree} status={resp.status_code}")
        return 0
    except UpstreamError as e:
        print(f"UPSTREAM_ERROR {e}")
        return 1
    finally:
        if own:
            await client.aclose()


def main(argv=None):
    return asyncio.run(run(parser().parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
