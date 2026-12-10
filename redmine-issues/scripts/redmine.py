#!/usr/bin/env python3
"""Call the configured Redmine issue API without exposing the API key."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def load_config(*names):
    values = {name: os.environ[name] for name in names if os.environ.get(name)}
    config = Path.home() / ".env"
    if len(values) < len(names) and config.is_file():
        file_values = {}
        for line in config.read_text().splitlines():
            match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)", line)
            if match and match[1] in names and match[1] not in values:
                parts = shlex.split(match[2], comments=True)
                if len(parts) == 1:
                    file_values[match[1]] = parts[0]
        values = file_values | values
    if not all(values.get(name) for name in names):
        raise ValueError("Missing configuration.")
    return values


def https_url(value):
    if any(char.isspace() or char == "\\" for char in value):
        raise ValueError("Invalid URL.")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.query or url.fragment:
        raise ValueError("Expected an HTTPS URL without credentials, query, or fragment.")
    if url.port == 0:
        raise ValueError("Invalid port.")
    return url


def matches_remote():
    try:
        config = load_config("REDMINE_GIT_URL")
        expected = https_url(config["REDMINE_GIT_URL"])
        if expected.path not in ("", "/"):
            raise ValueError("Expected a Git server origin.")
    except (OSError, ValueError):
        sys.exit("Set REDMINE_GIT_URL to the Git server's HTTPS origin in the environment or ~/.env.")

    try:
        remote = urlsplit(sys.stdin.read().strip())
        return (
            remote.scheme == expected.scheme
            and remote.hostname == expected.hostname
            and (443 if remote.port is None else remote.port) == (expected.port or 443)
        )
    except ValueError:
        return False


def main():
    if sys.argv[1:] == ["matches-remote"]:
        sys.exit(0 if matches_remote() else 1)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.epilog = "Use matches-remote with the effective Git push URL on stdin to check the configured Git origin."
    parser.add_argument("method", choices=("GET", "POST", "PUT"))
    parser.add_argument("endpoint", help="Relative Redmine JSON API endpoint")
    parser.add_argument("--query", action="append", default=[], metavar="KEY=VALUE")
    args = parser.parse_args()

    issue = r"issues/[1-9][0-9]*\.json"
    allowed = {
        "GET": rf"{issue}|(?:issues|projects|trackers|issue_statuses|users/current)\.json",
        "POST": r"issues\.json",
        "PUT": issue,
    }
    if not re.fullmatch(allowed[args.method], args.endpoint):
        parser.error("Unsupported endpoint for this method.")
    query = [item.partition("=") for item in args.query]
    if any(not key or not separator for key, separator, _ in query):
        parser.error("Use --query KEY=VALUE.")

    try:
        config = load_config("REDMINE_URL", "TOKEN_REDMINE")
        base_url = https_url(config["REDMINE_URL"]).geturl().rstrip("/")
        token = config["TOKEN_REDMINE"]
    except (OSError, ValueError):
        parser.exit(1, "Could not load Redmine credentials. Check REDMINE_URL and TOKEN_REDMINE.\n")

    url = f"{base_url}/{args.endpoint}"
    if query:
        url += "?" + urlencode([(key, value) for key, _, value in query])
    headers = {"Accept": "application/json", "X-Redmine-API-Key": token}
    data = None
    if args.method != "GET":
        try:
            body = json.load(sys.stdin)
        except ValueError:
            parser.error("Pass a JSON issue object on stdin.")
        if not isinstance(body, dict) or not isinstance(body.get("issue"), dict):
            parser.error('Pass a JSON object with an "issue" field on stdin.')
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"

    request = Request(url, data=data, headers=headers, method=args.method)
    try:
        with build_opener(NoRedirect).open(request, timeout=15) as response:
            raw = response.read()
        if raw:
            print(json.dumps(json.loads(raw), ensure_ascii=False))
    except HTTPError as error:
        parser.exit(1, f"Redmine returned HTTP {error.code}.\n")
    except (URLError, OSError, ValueError):
        parser.exit(1, "Could not complete the Redmine request or decode its response.\n")


if __name__ == "__main__":
    main()
