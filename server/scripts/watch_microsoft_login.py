"""Open new Microsoft sign-in URLs from the Compose backend on the host."""

import re
import subprocess
import sys
import webbrowser
from datetime import UTC, datetime
from pathlib import Path
from time import sleep

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
MICROSOFT_LOGIN_URL = re.compile(
    r"https://login\.microsoftonline\.com/[\w.-]+/oauth2/v2\.0/authorize\?\S+",
    re.ASCII,
)


def watch_microsoft_login() -> None:
    since = datetime.now(UTC).isoformat()
    seen_urls: set[str] = set()
    print(
        "Watching han-backend for new Microsoft sign-ins. Press Ctrl+C to stop.",
        flush=True,
    )

    while True:
        with subprocess.Popen(
            [
                "docker",
                "compose",
                "logs",
                "--follow",
                "--no-color",
                "--no-log-prefix",
                "--timestamps",
                "--since",
                since,
                "han-backend",
            ],
            cwd=REPOSITORY_ROOT,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as logs:
            assert logs.stdout is not None
            try:
                for line in logs.stdout:
                    timestamp, _, message = line.partition(" ")
                    if not timestamp.endswith("Z"):
                        continue
                    since = timestamp
                    url = message.strip()
                    if not MICROSOFT_LOGIN_URL.fullmatch(url) or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    if webbrowser.open_new_tab(url):
                        print(
                            "Opened Microsoft sign-in in the host browser.", flush=True
                        )
                    else:
                        print(
                            f"Open this Microsoft sign-in URL in the host browser: {url}",
                            file=sys.stderr,
                        )
            finally:
                logs.terminate()
        sleep(2)


if __name__ == "__main__":
    try:
        watch_microsoft_login()
    except KeyboardInterrupt:
        pass
    except FileNotFoundError as error:
        sys.exit(f"Could not start Docker Compose: {error}")
