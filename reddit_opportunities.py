#!/usr/bin/env python3
"""
Atrod Reddit pavedienus, kur varētu būt piemērots konteksts komentāram par tavu produktu
(piem., beta testeru aicinājums). Izmanto oficiālo Reddit API caur PRAW.

Uzstādīšana:
  1. https://www.reddit.com/prefs/apps → Create App vai Create Another App
     - tips: "script" vai "personal use script"
  2. Eksportē vidi:
     REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USER_AGENT

Piemērs:
  export REDDIT_CLIENT_ID=...
  export REDDIT_CLIENT_SECRET=...
  export REDDIT_USER_AGENT="python:beta_finder:v1.0 (by /u/your_username)"

  .venv/bin/python reddit_opportunities.py \\
    --queries "travel app" "trip planning" "backpacking europe" \\
    --subreddits solotravel backpacking digitalnomad \\
    --limit 15

Piezīme: ievēro katra subreddita noteikumus un Reddit self-promotion vadlīnijas.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterable
from datetime import UTC, datetime


def _require_praw():
    try:
        import praw  # type: ignore
    except ImportError as e:
        print(
            "Trūkst pakotnes 'praw'. Uzstādi: pip install praw",
            file=sys.stderr,
        )
        raise SystemExit(1) from e
    return praw


def _reddit_from_env(praw):
    cid = os.environ.get("REDDIT_CLIENT_ID", "").strip()
    secret = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
    ua = os.environ.get("REDDIT_USER_AGENT", "").strip()
    if not cid or not secret or not ua:
        print(
            "Norādi vidi: REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USER_AGENT",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return praw.Reddit(
        client_id=cid,
        client_secret=secret,
        user_agent=ua,
    )


def _utc_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def search_subreddit(
    reddit,
    sub: str,
    query: str,
    *,
    limit: int,
    time_filter: str,
) -> list:
    """Atgriež Submission objektus (vienkāršots saraksts zemāk)."""
    subreddit = reddit.subreddit(sub)
    return list(
        subreddit.search(
            query,
            limit=limit,
            syntax="lucene",
            time_filter=time_filter,
        )
    )


def dedupe_by_id(items: Iterable) -> list:
    seen: set[str] = set()
    out = []
    for s in items:
        sid = getattr(s, "id", None)
        if not sid or sid in seen:
            continue
        seen.add(sid)
        out.append(s)
    return out


def print_hits(submissions, *, max_body_lines: int = 0) -> None:
    for i, s in enumerate(submissions, 1):
        url = f"https://www.reddit.com{s.permalink}"
        print(f"{i}. r/{s.subreddit.display_name}")
        print(f"   {s.title}")
        print(f"   {url}")
        print(f"   score={s.score}  comments={s.num_comments}  {_utc_ts(s.created_utc)}")
        if max_body_lines and getattr(s, "selftext", ""):
            body = (s.selftext or "").strip().splitlines()
            for line in body[:max_body_lines]:
                print(f"   | {line[:200]}")
        print()


def main() -> None:
    p = argparse.ArgumentParser(
        description="Meklē Reddit pavedienus pēc vaicājumiem (lead saraksts komentāriem).",
    )
    p.add_argument(
        "--queries",
        "-q",
        nargs="+",
        required=True,
        help='Atslēgvārdi frāzes, piem. -q "solo travel" "visa problem"',
    )
    p.add_argument(
        "--subreddits",
        "-s",
        nargs="+",
        default=["all"],
        help='Subreddit nosaukumi bez "r/", piem. -s solotravel backpacking. Noklusējums: all',
    )
    p.add_argument(
        "--limit",
        "-n",
        type=int,
        default=10,
        help="Maks. rezultātu skaits uz vienu vaicājumu katrā subredditā (noklusējums 10).",
    )
    p.add_argument(
        "--time",
        "-t",
        choices=("hour", "day", "week", "month", "year", "all"),
        default="week",
        help="Reddit search laika filtrs (noklusējums week).",
    )
    p.add_argument(
        "--snippet",
        action="store_true",
        help="Īss selftext priekšskatījums (ja ir).",
    )
    args = p.parse_args()

    praw = _require_praw()
    reddit = _reddit_from_env(praw)
    all_subs: list = []

    for sub in args.subreddits:
        sub_clean = sub.strip().removeprefix("r/")
        for q in args.queries:
            try:
                found = search_subreddit(
                    reddit,
                    sub_clean,
                    q.strip(),
                    limit=args.limit,
                    time_filter=args.time,
                )
            except Exception as e:
                print(f"[kļūda] r/{sub_clean} query={q!r}: {e}", file=sys.stderr)
                continue
            all_subs.extend(found)

    unique = dedupe_by_id(all_subs)
    # Jaunākie augšā
    unique.sort(key=lambda x: x.created_utc, reverse=True)

    print(
        f"--- Atrasti {len(unique)} unikāli pavedieni "
        f"(time={args.time}, subreddits={args.subreddits}) ---\n",
    )
    print_hits(unique, max_body_lines=3 if args.snippet else 0)

    print(
        "--- Atgādinājums tekstam (pielāgo pēc pavediena) ---\n"
        "Klau, esmu tieši izstrādājis platformu, kas saistīta ar tavu problēmu — "
        "varbūt tev interesētu to notestēt un pateikt savas domas? "
        "Šobrīd beta, meklēju ceļotājus, kas varētu palīdzēt ar atsauksmēm.\n",
    )


if __name__ == "__main__":
    main()
