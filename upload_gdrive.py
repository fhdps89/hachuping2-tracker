#!/usr/bin/env python3
"""Update the existing Google Drive HTML tracker file in-place using
either a Service Account JSON (GDRIVE_SERVICE_ACCOUNT_JSON) or an OAuth
refresh token JSON (GDRIVE_OAUTH_JSON) in environment variables.
"""

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_FILE_ID = "1VUljpNdcNxExJYc51Dw_6etVj4ZSxaJQ"
BASE_DIR = Path(__file__).resolve().parent
HTML_PATH = BASE_DIR / "hachuping2_maoyan_tracker.html"


def get_access_token() -> str | None:
    sa_raw = (os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON") or "").strip()
    if sa_raw:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account

        try:
            info = json.loads(sa_raw)
        except json.JSONDecodeError:
            try:
                decoded = base64.b64decode(sa_raw, validate=True).decode("utf-8")
                info = json.loads(decoded)
            except Exception:
                print(
                    "[error] GDRIVE_SERVICE_ACCOUNT_JSON is not valid JSON "
                    "(expected the full downloaded .json file contents starting with '{' and ending with '}').",
                    file=sys.stderr,
                )
                raise SystemExit(1)

        if not isinstance(info, dict) or info.get("type") != "service_account" or "private_key" not in info:
            print(
                "[error] GDRIVE_SERVICE_ACCOUNT_JSON must be a Google Service Account key JSON "
                "containing 'type': 'service_account' and 'private_key'.",
                file=sys.stderr,
            )
            raise SystemExit(1)

        creds = service_account.Credentials.from_service_account_info(
            info,
            scopes=[
                "https://www.googleapis.com/auth/drive.file",
                "https://www.googleapis.com/auth/drive",
            ],
        )
        creds.refresh(Request())
        return creds.token

    oauth_raw = (os.environ.get("GDRIVE_OAUTH_JSON") or "").strip()
    if oauth_raw:
        info = json.loads(oauth_raw)
        body = urllib.parse.urlencode(
            {
                "client_id": info["client_id"],
                "client_secret": info["client_secret"],
                "refresh_token": info["refresh_token"],
                "grant_type": "refresh_token",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            token_data = json.loads(resp.read().decode("utf-8"))
            return token_data["access_token"]

    return None


def main() -> int:
    token = get_access_token()
    if not token:
        print("[skip] Google Drive credentials not configured yet.")
        return 0

    file_id = (os.environ.get("GDRIVE_FILE_ID") or DEFAULT_FILE_ID).strip()
    if not HTML_PATH.exists():
        print(f"[error] HTML file not found: {HTML_PATH}", file=sys.stderr)
        return 1

    content = HTML_PATH.read_bytes()
    url = f"https://www.googleapis.com/upload/drive/v3/files/{file_id}?uploadType=media"

    for attempt in range(3):
        req = urllib.request.Request(
            url,
            data=content,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "text/html; charset=utf-8",
            },
            method="PATCH",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                res = json.loads(resp.read().decode("utf-8", "replace"))
                print(f"[ok] Updated Google Drive file {res.get('name')} (ID: {res.get('id')})")
                return 0
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", "replace")
            if err.code in (403, 429, 500, 503) and attempt < 2:
                print(f"[warn] Drive API HTTP {err.code}, retrying in 15s...", file=sys.stderr)
                time.sleep(15)
                continue
            print(f"[error] Drive API HTTP {err.code}: {body}", file=sys.stderr)
            return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
