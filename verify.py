#!/usr/bin/env python3
"""Check a season's record against the codes published in this repository.

Needs Python 3.9 or newer and nothing else. ROW_FORMAT.md explains the method.

    python verify.py record-2027.jsonl.gz --repo colinegerter-dotcom/castellanos-chain-heads
    python verify.py sample/record.jsonl --heads sample/heads.csv --first-pitch sample/first_pitch.csv

It answers three questions:
  1. Is the record complete and unchanged? Every row must match its hash, every
     hash must link to the one before, and every published code must be in it.
  2. Was every locked game on record before it was played? The code covering it
     must have been public before the first pitch.
  3. What is NOT proven? Rows held back, and rows newer than the last code.

Exit code: 0 all good, 1 the record was changed or is incomplete, 2 the record is
intact but some games were not public before first pitch (or that wasn't checked).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from bisect import bisect_left
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

ZERO = "00" * 32
# Rows of these tables may not be held back: they are the record itself
MUST_SHOW = ("bets", "predictions", "grades", "misses", "freezes", "rule_settings")
MESSAGE = re.compile(r"chain head ([0-9a-f]{64})")


def when(text: str) -> datetime:
    t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError(f"time without a time zone: {text}")
    return t


def sha(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


# ---------- reading ----------

def read_record(path: str) -> list[dict]:
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def fetch(url: str, token: str | None = None):
    req = urllib.request.Request(url, headers={"User-Agent": "chain-verifier"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def commits_to_heads(commits: list[dict]) -> tuple[list[tuple[datetime, str]], int]:
    """GitHub's commit list -> [(time, code)], and how many codes GitHub didn't verify.

    The time is GitHub's own: verified_at when it is later than the commit's date.
    A commit's date can be made up by whoever pushes it, verified_at can't."""
    heads, unverified = [], 0
    for c in commits:
        m = MESSAGE.fullmatch(c["commit"]["message"])
        if not m:
            continue
        v = c["commit"].get("verification") or {}
        if not v.get("verified"):
            unverified += 1
            continue
        t = when(c["commit"]["committer"]["date"])
        if v.get("verified_at"):
            t = max(t, when(v["verified_at"]))
        heads.append((t, m[1]))
    return heads, unverified


def github_heads(repo: str) -> tuple[list[tuple[datetime, str]], int]:
    token, commits, page = os.environ.get("GITHUB_TOKEN"), [], 1
    while True:
        got = fetch(f"https://api.github.com/repos/{repo}/commits?path=heads&per_page=100&page={page}", token)
        commits += got
        if len(got) < 100:
            return commits_to_heads(commits)
        page += 1


def file_heads(path: str) -> list[tuple[datetime, str]]:
    with open(path, newline="") as f:
        return [(when(r["time"]), r["code"]) for r in csv.DictReader(f)]


def mlb_first_pitches(games: list[int]) -> dict[int, datetime]:
    """Actual first pitch from MLB's public feed. A game without one is left out."""
    def one(g):
        d = fetch(f"https://statsapi.mlb.com/api/v1.1/game/{g}/feed/live?fields=gameData,gameInfo,firstPitch")
        t = ((d.get("gameData") or {}).get("gameInfo") or {}).get("firstPitch")
        return g, when(t) if t else None
    with ThreadPoolExecutor(6) as pool:
        return {g: t for g, t in pool.map(one, games) if t}


def file_first_pitches(path: str) -> dict[int, datetime]:
    with open(path, newline="") as f:
        return {int(r["game_id"]): when(r["first_pitch"]) for r in csv.DictReader(f) if r["first_pitch"].strip()}


# ---------- checking ----------

def check_chain(rows: list[dict]) -> list[str]:
    """Every row against its hash, every link against the one before."""
    bad, prev, last_seq, seen = [], ZERO, 0, set()
    for r in rows:
        name = f"link {r['seq']} ({r['tbl']} {r['row_id']})"
        if r["seq"] <= last_seq:
            bad.append(f"{name}: out of order")
        if r["prev_hash"] != prev:
            bad.append(f"{name}: doesn't follow the link before it")
        if sha(bytes.fromhex(r["prev_hash"]) + bytes.fromhex(r["row_hash"])).hex() != r["chain_hash"]:
            bad.append(f"{name}: the link's own code is wrong")
        if (r["tbl"], r["row_id"]) in seen:
            bad.append(f"{name}: the same row is linked twice")
        seen.add((r["tbl"], r["row_id"]))
        if r.get("row") is None:
            if r["tbl"] in MUST_SHOW:
                bad.append(f"{name}: held back, but this kind of row must be shown")
        else:
            if sha(bytes.fromhex(r["salt"]) + r["row"].encode("utf-8")).hex() != r["row_hash"]:
                bad.append(f"{name}: the row was changed")
            if json.loads(r["row"]).get("id") != r["row_id"]:
                bad.append(f"{name}: the row belongs to another link")
        prev, last_seq = r["chain_hash"], r["seq"]
    return bad


def check_heads(rows: list[dict], heads: list[tuple[datetime, str]]) -> tuple[list[str], list[tuple[int, datetime]]]:
    """Every published code must be in the record, in the order it was published.
    Returns the problems and [(position in the record, time)], sorted by both."""
    where = {r["chain_hash"]: i for i, r in enumerate(rows)}
    bad, points, last = [], [], -1
    for t, code in sorted(heads):
        if code not in where:
            bad.append(f"code {code[:12]}... published {t:%Y-%m-%d %H:%M} UTC is not in the record")
            continue
        if where[code] < last:
            bad.append(f"code {code[:12]}... published {t:%Y-%m-%d %H:%M} UTC is older than the one before it")
            continue
        last = where[code]
        points.append((last, t))
    return bad, points


def check_times(rows: list[dict], points: list[tuple[int, datetime]],
                first_pitch: dict[int, datetime]) -> tuple[int, list[str], list[str]]:
    """Each locked game: was its code public before the first pitch?
    Returns how many were, those that weren't, and those that can't be judged."""
    good, late, unknown = 0, [], []
    positions = [p for p, _ in points]
    for i, r in enumerate(rows):
        if r["tbl"] != "bets" or r.get("row") is None:
            continue
        game = json.loads(r["row"])["game_id"]
        k = bisect_left(positions, i)                    # the first code published at or after this row
        public = points[k][1] if k < len(points) else None
        start = first_pitch.get(game)
        if public is None:
            late.append(f"game {game} (bets {r['row_id']}): never covered by a published code")
        elif start is None:
            unknown.append(f"game {game} (bets {r['row_id']}): no first pitch time")
        elif public >= start:
            late.append(f"game {game} (bets {r['row_id']}): public {public:%Y-%m-%d %H:%M:%S}, first pitch {start:%H:%M:%S} UTC")
        else:
            good += 1
    return good, late, unknown


def show(title: str, items: list[str], limit: int = 20) -> None:
    print(f"{title}: {len(items)}")
    for x in items[:limit]:
        print(f"  {x}")
    if len(items) > limit:
        print(f"  ... and {len(items) - limit} more")


def main() -> int:
    ap = argparse.ArgumentParser(description="Check a season's record against the published codes")
    ap.add_argument("record", help="the record published after the season (.jsonl or .jsonl.gz)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--repo", help="read the published codes from this GitHub repository (owner/name)")
    src.add_argument("--heads", help="read them from a CSV file instead (columns time, code); proves nothing about the times")
    ap.add_argument("--first-pitch", help="CSV file (columns game_id, first_pitch). Left out: MLB's public feed is asked")
    ap.add_argument("--no-times", action="store_true", help="skip the first-pitch check")
    a = ap.parse_args()

    rows = read_record(a.record)
    if a.repo:
        heads, unverified = github_heads(a.repo)
    else:
        heads, unverified = file_heads(a.heads), 0
    print(f"{len(rows)} rows, {len(heads)} published codes")
    if not rows or not heads:
        print("CHANGED OR INCOMPLETE: nothing to check against")
        return 1

    bad = check_chain(rows)
    more, points = check_heads(rows, heads)
    bad += more
    if unverified:
        bad.append(f"{unverified} published codes don't have a signature GitHub verified")
    if bad:
        show("CHANGED OR INCOMPLETE. Problems", bad)
        return 1
    print("Record: unchanged and complete up to the last published code")
    held = Counter(r["tbl"] for r in rows if r.get("row") is None)
    if held:
        print("Held back (their hashes are checked, their content is not): "
              + ", ".join(f"{n} {t}" for t, n in sorted(held.items())))
    print(f"Rows newer than the last published code, not proven: {len(rows) - 1 - points[-1][0]}")

    if a.no_times:
        print("First-pitch check skipped")
        return 2
    games = sorted({json.loads(r["row"])["game_id"] for r in rows if r["tbl"] == "bets"})
    first = file_first_pitches(a.first_pitch) if a.first_pitch else mlb_first_pitches(games)
    good, late, unknown = check_times(rows, points, first)
    print(f"Locked games public before first pitch: {good}")
    if late:
        show("NOT public before first pitch", late)
    if unknown:
        show("Can't tell", unknown)
    return 2 if late or unknown else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.URLError as e:
        sys.exit(f"could not reach a website this check needs: {e}")
