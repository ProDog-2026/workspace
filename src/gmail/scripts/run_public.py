"""Serve the existing Gmail module behind an explicitly configured HTTPS tunnel."""

import argparse
import os
import sys
from pathlib import Path


def verify_contract(application):
    required = {("PUT", "/api/mails/{message_id}/verdict"),
                ("GET", "/api/static-scan/status"), ("GET", "/api/session")}
    actual = {(method, route.path) for route in application.routes
              for method in (getattr(route, "methods", None) or ())}
    missing = required - actual
    if missing:
        raise RuntimeError("Backend API version mismatch: " + repr(sorted(missing)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-url", required=True)
    parser.add_argument("--tunnel-url", required=True)
    parser.add_argument("--port", type=int, default=18766)
    parser.add_argument("--config-dir", type=Path,
                        help="Directory containing .env and local data (default: this module)")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config_dir = args.config_dir.resolve() if args.config_dir else root
    os.chdir(config_dir)
    sys.path.insert(0, str(root / "src"))
    os.environ.update({
        "APP_BASE_URL": args.public_url,
        "DASHBOARD_URL": args.public_url,
        "TUNNEL_BASE_URL": args.tunnel_url,
        "PUBLIC_HTTPS_ENABLED": "true",
    })
    log_dir = config_dir / "artifacts"
    log_dir.mkdir(exist_ok=True)
    log = (log_dir / "server.public.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = log
    sys.stderr = log
    import uvicorn

    from prodog_gmail.app import app

    verify_contract(app)

    uvicorn.run("prodog_gmail.app:app", host="127.0.0.1", port=args.port,
                access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
