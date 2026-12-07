"""Serve the existing Gmail module behind an explicitly configured HTTPS tunnel."""

import argparse
import os
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-url", required=True)
    parser.add_argument("--tunnel-url", required=True)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    os.environ.update({
        "APP_BASE_URL": args.public_url,
        "DASHBOARD_URL": args.public_url,
        "TUNNEL_BASE_URL": args.tunnel_url,
        "PUBLIC_HTTPS_ENABLED": "true",
    })
    log_dir = root / "artifacts"
    log_dir.mkdir(exist_ok=True)
    log = (log_dir / "server.public.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = log
    sys.stderr = log
    import uvicorn

    uvicorn.run("prodog_gmail.app:app", host="127.0.0.1", port=args.port,
                access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
