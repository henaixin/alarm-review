"""Live smoke: login to CRIP (read-only), list alarms, download + verify the first photo.

Reads the login credential from the first line of /tmp/crip_test.env (shell style
``CRIP_PASSWORD='...'``). The value is never printed. FINGERPRINT_SECRET is extracted
from ../../src/coglink/actions/crip_call.py with ``ast`` and passed to Config.
"""

import ast
import asyncio
import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from config import Config  # noqa: E402
from crip import Crip, UpstreamError, is_jpeg  # noqa: E402
from models import DATE_FORMAT, Search  # noqa: E402
from typesafe import alarm_description, analyze  # noqa: E402

ENV_FILE = Path("/tmp/crip_test.env")
CRIP_CALL = ROOT / "../../src/coglink/actions/crip_call.py"


def read_password():
    with ENV_FILE.open() as source:
        line = source.readline().strip()
    name, sep, value = line.partition("=")
    if not sep or name.strip() != "CRIP_PASSWORD":
        raise ValueError("CRIP_PASSWORD_LINE_INVALID")
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == "'":
        value = value[1:-1]
    return value


def read_fingerprint_secret():
    tree = ast.parse(CRIP_CALL.read_text())
    for node in ast.walk(tree):
        target = None
        if isinstance(node, ast.AnnAssign) and node.value is not None:
            target = node.target
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == "FINGERPRINT_SECRET":
            return ast.literal_eval(node.value)
    raise ValueError("FINGERPRINT_SECRET_NOT_FOUND")


async def main():
    try:
        password = read_password()
        secret = read_fingerprint_secret()
    except (OSError, ValueError, SyntaxError) as exc:
        print(f"PROBE_SETUP_FAILED {type(exc).__name__}")
        return 1
    config = replace(Config(), password=password, fingerprint_key=secret)
    async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
        crip = Crip(config, client)
        now = datetime.now(timezone(timedelta(hours=8)))
        rows = await crip.search(
            Search(
                limit=3,
                start_date=(now - timedelta(days=7)).strftime(DATE_FORMAT),
                end_date=now.strftime(DATE_FORMAT),
            )
        )
        if not rows:
            rows = await crip.search(Search(limit=3))
        print("登录成功，报警条数:", len(rows))
        print("序号 | 摄像头 | 时间 | 类型")
        for index, row in enumerate(rows, 1):
            camera = row.get("camera_name") or row.get("camera_id")
            when = row.get("created_at") or row.get("timepoint")
            print(f"{index} | {camera} | {when} | {row.get('alert_type')}")
        if len(rows) < 3:
            return 1
        photo = await crip.image(rows[0]["url"])
        if not is_jpeg(photo):
            print("JPEG_INVALID")
            return 1
        output = ROOT / ".data" / "live-first.jpg"
        output.parent.mkdir(exist_ok=True)
        output.write_bytes(photo)
        print(f"JPEG 已验证并保存 {output.relative_to(ROOT)}，{len(photo)} 字节")
        key = os.getenv("TYPESAFE_API_KEY", "")
        if key:
            result = await analyze(client, config, key, photo, alarm_description(rows[0]))
            print("verdict", result["verdict"], "box", result["box"])
        else:
            print("TYPESAFE_KEY_REQUIRED")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except (UpstreamError, httpx.HTTPError, ValueError, KeyError) as exc:
        print(str(exc) if isinstance(exc, UpstreamError) else type(exc).__name__)
        raise SystemExit(1) from None
