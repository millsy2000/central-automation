"""Refresh Aruba Central Classic OAuth credentials and persist in GitHub environment secrets.

Requires central_auth.py on PYTHONPATH (normally alongside this file), GH_TOKEN,
GITHUB_REPOSITORY, GITHUB_ENV, and CENTRAL_* environment credentials.
Run only in a trusted, serialized GitHub Actions deployment job.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from central_auth import CentralAuth


def update_secret(name: str, value: str, environment: str, repository: str) -> None:
    result = subprocess.run(
        ["gh", "secret", "set", name, "--env", environment, "--repo", repository],
        input=value,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        # Do not echo gh stderr: errors can inadvertently contain sensitive data.
        raise RuntimeError(f"GitHub rejected update of {name} (exit {result.returncode}).")


def append_job_env(access_token: str, refresh_token: str) -> None:
    env_file = os.environ.get("GITHUB_ENV")
    if not env_file:
        raise RuntimeError("GITHUB_ENV is missing; run inside GitHub Actions.")
    # Values are opaque tokens; reject line breaks to avoid workflow-file injection.
    for token in (access_token, refresh_token):
        if not token or "\n" in token or "\r" in token:
            raise RuntimeError("Invalid token format")
    with open(env_file, "a", encoding="utf-8") as stream:
        stream.write(f"CENTRAL_ACCESS_TOKEN={access_token}\n")
        stream.write(f"CENTRAL_REFRESH_TOKEN={refresh_token}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--environment", choices=("nonprod", "prod"), required=True)
    args = parser.parse_args()

    print("[DEBUG] Starting environment validation", flush=True)
    
    required = [
        "GITHUB_REPOSITORY",
        "GH_TOKEN",
        "GITHUB_ENV",
        "CENTRAL_BASE_URL",
        "CENTRAL_CLIENT_ID",
        "CENTRAL_CLIENT_SECRET",
        "CENTRAL_ACCESS_TOKEN",
        "CENTRAL_REFRESH_TOKEN"
    ]
    
    for name in required:
        value = os.environ.get(name)
    
        print(
            f"[DEBUG] {name}: "
            f"{'SET' if value else 'MISSING'}",
            flush=True
        )

    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not repository or "/" not in repository:
        raise RuntimeError("GITHUB_REPOSITORY is missing or invalid")
    if not os.environ.get("GH_TOKEN"):
        raise RuntimeError("GH_TOKEN is missing")
    if not os.environ.get("GITHUB_ENV"):
        raise RuntimeError("GITHUB_ENV is missing")

    auth = CentralAuth()
    auth.refresh()  # This rotates the token pair at Central.
    access_token, refresh_token = auth.access_token, auth.refresh_token
    if not access_token or not refresh_token:
        raise RuntimeError("Central returned an incomplete token pair")

    # Mask tokens in subsequent workflow log output before passing them on.
    print(f"::add-mask::{access_token}")
    print(f"::add-mask::{refresh_token}")

    # Neither update is atomic. If one fails, manual recovery may be required.
    update_secret("CENTRAL_REFRESH_TOKEN", refresh_token, args.environment, repository)
    update_secret("CENTRAL_ACCESS_TOKEN", access_token, args.environment, repository)
    append_job_env(access_token, refresh_token)
    print(f"OAuth refresh and GitHub secret persistence succeeded for {args.environment}.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:

        message = str(error)

    # Only display errors explicitly sanitised by CentralAuth.
        if message.startswith("OAuth refresh failed"):
            print(f"[OAUTH ERROR] {message}", file=sys.stderr)
        else:
            print(
                "[ERROR] Token refresh or persistence failed.",
                file=sys.stderr
            )

        sys.exit(1)

    except Exception:
        print(
            "[ERROR] Unexpected authentication failure.",
            file=sys.stderr
        )
        sys.exit(1)
