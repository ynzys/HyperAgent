"""Launch a Windows Web service without allocating a console window."""

import argparse
from datetime import datetime
import json
import os
import subprocess


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--working-directory", required=True)
    parser.add_argument("--stdout", required=True)
    parser.add_argument("--stderr", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if os.name != "nt":
        parser.error("This launcher requires Windows")
    if not command:
        parser.error("A service command is required")

    # File handles belong to the service after this short-lived launcher exits.
    # Unlike SW_HIDE, CREATE_NO_WINDOW prevents console allocation altogether.
    with open(args.stdout, "wb") as stdout, open(args.stderr, "wb") as stderr:
        started_at = datetime.now().astimezone().isoformat()
        process = subprocess.Popen(
            command,
            cwd=args.working_directory,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            creationflags=subprocess.CREATE_NO_WINDOW,
            close_fds=True,
        )
    print(json.dumps({"id": process.pid, "started_at": started_at}))


if __name__ == "__main__":
    main()
