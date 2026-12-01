import json
import sys

from agent import run_mail
from events import Events
from tools import Tools

MAX_JOB_BYTES = 4 * 1024 * 1024


def main():
    # Exactly one bounded JSON line. Do not echo stdin, tokens or exception bodies.
    try:
        line = sys.stdin.buffer.readline(MAX_JOB_BYTES + 1)
        if len(line) > MAX_JOB_BYTES:
            print("Job input exceeds the 4 MiB limit", file=sys.stderr)
            return 1
        job = json.loads(line)
        events = Events(job["run_id"], job["token"])
        result = run_mail(job, Tools(job["email"], job["work_dir"], job["receiver_url"]), events)
        return 0 if result == "completed" else 1
    except (ValueError, KeyError, TypeError, OSError):
        print("Invalid job input", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())

