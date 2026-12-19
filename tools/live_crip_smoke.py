"""Read-only CRIP login and metadata smoke check for GitHub Actions."""

import asyncio
import os

import httpx

from alarm_review.crip import CripAdapter
from old_project.config import FINGERPRINT_SECRET


class Config:
    base = os.environ["CRIP_URL"]
    username = os.environ["CRIP_USER"]
    password = os.environ["CRIP_PASSWD"]
    fingerprint_key = os.environ.get("CRIP_FINGERPRINT", FINGERPRINT_SECRET)


async def main():
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        adapter = CripAdapter(Config(), client)
        await adapter.login()
        cameras, algorithms, tasks = await asyncio.gather(
            adapter.cameras(), adapter.algorithms(), adapter.tasks()
        )
        alarms, total = await adapter.search({"current": 1, "page_size": 1})
    print(
        "CRIP smoke passed "
        f"cameras={len(cameras)} algorithms={len(algorithms)} "
        f"tasks={len(tasks)} alarms_page={len(alarms)} total={total}"
    )


if __name__ == "__main__":
    asyncio.run(main())
