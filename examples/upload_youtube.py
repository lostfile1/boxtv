#!/usr/bin/env python3
"""EXAMPLE: upload finished boxtv episodes from the outbox to YouTube.

This is a starting point to adapt, not part of boxtv itself. boxtv only drops
files in the outbox; anything that publishes them is yours to wire up.

What it does
    For every outbox/NAME.mp4 that has no NAME.youtube.json beside it, it reads
    NAME.json (written by boxtv) for the title and description, uploads the
    video, and writes NAME.youtube.json with the link. A failed upload leaves
    no marker, so the next run tries again.

Before the first run
    1. pip install -r examples/requirements-youtube.txt
    2. In the Google Cloud console: create a project, enable "YouTube Data API v3",
       and create an OAuth client of type "Desktop app". Download it as client_secret.json.
    3. Sign in once as the show's channel:
           python examples/upload_youtube.py --auth
       This saves token.json. On a machine with no browser, run that step on your
       desktop and copy token.json over.

Things to know
    * Until your Google Cloud project passes YouTube's API audit, every video it
      uploads is locked to private, whatever --privacy says.
    * While the OAuth app is in "Testing" status its sign-in expires after about
      a week. Set it to "In production" on the OAuth consent screen for a long run.
    * client_secret.json and token.json are credentials. Keep them out of git.

Run it after boxtv, for example in cron:
    7 * * * * cd /opt/boxtv && ./venv/bin/python -m boxtv; ./venv/bin/python examples/upload_youtube.py
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
COMEDY = "23"   # YouTube's category id for Comedy


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] youtube: {msg}", flush=True)


def pending(outbox):
    """Episodes that have a video and a description file but no upload marker yet, oldest first."""
    found = []
    for video in sorted(outbox.glob("*.mp4")):
        info = video.with_suffix(".json")
        marker = video.with_name(video.stem + ".youtube.json")
        if info.exists() and not marker.exists():
            found.append((video, info, marker))
    return found


def clean(text, limit):
    """YouTube rejects angle brackets and over-long titles and descriptions."""
    return text.replace("<", "").replace(">", "").strip()[:limit]


def credentials(args, interactive):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    token = Path(args.token)
    creds = Credentials.from_authorized_user_file(str(token), SCOPES) if token.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    elif not creds or not creds.valid:
        if not interactive:
            raise SystemExit("Not signed in. Run once with --auth (see the notes at the top of this file).")
        flow = InstalledAppFlow.from_client_secrets_file(args.client_secret, SCOPES)
        creds = flow.run_local_server(port=0)
    token.write_text(creds.to_json())
    os.chmod(token, 0o600)
    return creds


def upload(youtube, video, meta, privacy):
    from googleapiclient.http import MediaFileUpload

    body = {
        "snippet": {
            "title": clean(meta["title"], 100),
            "description": clean(meta["description"], 4900),
            "categoryId": COMEDY,
            "tags": ["boxtv", "animation", "comedy"],
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    request = youtube.videos().insert(
        part="snippet,status", body=body,
        media_body=MediaFileUpload(str(video), mimetype="video/mp4", chunksize=-1, resumable=True))
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response["id"]


def main():
    ap = argparse.ArgumentParser(description="Example: upload boxtv episodes from the outbox to YouTube.")
    ap.add_argument("--outbox", default="outbox", help="folder boxtv drops episodes in")
    ap.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])
    ap.add_argument("--client-secret", default="client_secret.json")
    ap.add_argument("--token", default="token.json")
    ap.add_argument("--auth", action="store_true", help="sign in through a browser and save token.json")
    ap.add_argument("--dry-run", action="store_true", help="show what would be uploaded; contact nothing")
    args = ap.parse_args()

    if args.auth:
        credentials(args, interactive=True)
        log(f"signed in; saved {args.token}")
        return 0

    todo = pending(Path(args.outbox))
    if not todo:
        return 0
    if args.dry_run:
        for video, info, _ in todo:
            meta = json.loads(info.read_text(encoding="utf-8"))
            log(f"would upload {video.name} as '{clean(meta['title'], 100)}' ({args.privacy})")
        return 0

    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    youtube = build("youtube", "v3", credentials=credentials(args, interactive=False), cache_discovery=False)
    for video, info, marker in todo:
        meta = json.loads(info.read_text(encoding="utf-8"))
        try:
            video_id = upload(youtube, video, meta, args.privacy)
        except HttpError as exc:
            # Out of quota, a rejected title, an expired sign-in: stop here and try again next run.
            log(f"upload of {video.name} failed: {exc}")
            return 1
        url = f"https://www.youtube.com/watch?v={video_id}"
        marker.write_text(json.dumps({"id": video_id, "url": url, "uploaded": time.strftime("%Y-%m-%dT%H:%M:%S")},
                                     indent=2))
        log(f"uploaded {video.name}: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
