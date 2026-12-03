#!/usr/bin/env python3
"""
A hermetic gateway for working on the Desk app: the THROWAWAY demo database
(scripts/desk-demo-seed.py) and an in-memory Redis. Nothing it does can reach
the real ledger, the real queue or a model.

    POSTGRES_DSN='postgresql+asyncpg://<user>@localhost:5432/aiserver_desk_demo_ui' \
        python scripts/desk-demo-server.py 8097
    # then open the address it serves, path /desk

Refuses to start unless the database named by POSTGRES_DSN starts with
`aiserver_desk_demo_`. No login is asked for (it binds to loopback only).
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

_name = urlparse(os.environ.get("POSTGRES_DSN", "")).path.lstrip("/")
if not _name.startswith("aiserver_desk_demo_"):
    print(f"refusing: POSTGRES_DSN names database {_name!r}; the demo gateway only serves "
          f"a database whose name starts with 'aiserver_desk_demo_'", file=sys.stderr)
    sys.exit(2)
if len(sys.argv) != 2 or not sys.argv[1].isdigit():
    print("usage: python scripts/desk-demo-server.py <port>", file=sys.stderr)
    sys.exit(2)
os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"      # never the real queue
os.environ["WEB_AUTH_TOKEN"] = ""
os.environ.setdefault("SERVER_ROOT", str(REPO))

import fakeredis.aioredis as fake_aio  # noqa: E402

import src.db as db  # noqa: E402

db.redis = fake_aio.FakeRedis(decode_responses=True)

from src.desk import actions  # noqa: E402
from src.gateway import desk_api, web  # noqa: E402
from src.runner import quota  # noqa: E402

for module in (actions, desk_api, quota, web):
    if hasattr(module, "redis"):
        module.redis = db.redis

import uvicorn  # noqa: E402

uvicorn.run(web.app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
