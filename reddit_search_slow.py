#!/usr/bin/env python3
"""
Meklē Reddit pavedienus caur publisko *.json* endpointu, ar pauzēm starp pieprasījumiem.
Nav nepieciešams OAuth — bet OBLIGĀTI norādi unikālu User-Agent (Reddit prasība).

  export REDDIT_USER_AGENT="python:slow_search:0.1 (by /u/your_username)"

  .venv/bin/python reddit_search_slow.py \\
    -q "trip planning" "solo travel europe" \\
    -s solotravel backpacking \\
    --delay 3.0 \\
    --html reddit_iespejas.html

  Jaunākajai sesijai pievienot jau saglabātajam sarakstam (nevis pārrakstīt):

    ... --html reddit_iespejas.html --append

Ja atgriež 403: Reddit bloķē pieprasījumu — mēģini citu tīklu, labāku User-Agent,
vai oficiālo API (PRAW). Ievēro Reddit Terms un nelieto agresīvi.
"""

from __future__ import annotations

import argparse
import html as html_module
import json
import os
import shlex
import sys
import time
import urllib.parse
import webbrowser
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

try:
    import requests
except ImportError as e:
    print("Trūkst 'requests'. Uzstādi: pip install requests", file=sys.stderr)
    raise SystemExit(1) from e


DEFAULT_UA = "python:reddit_search_slow:0.1 (contact: set REDDIT_USER_AGENT)"


def _utc_label(created_utc: float) -> str:
    return datetime.fromtimestamp(created_utc, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def fetch_search(
    session: requests.Session,
    *,
    subreddit: str,
    query: str,
    limit: int,
    sort: str,
    time_filter: str,
) -> list[dict]:
    """Atgriež sarakstu ar 'children' data objektiem (postiem)."""
    sub = subreddit.strip().removeprefix("r/").removeprefix("/")
    url = f"https://www.reddit.com/r/{urllib.parse.quote(sub)}/search.json"
    params = {
        "q": query,
        "restrict_sr": "on",
        "limit": str(min(limit, 100)),
        "sort": sort,
        "t": time_filter,
        "raw_json": "1",
    }
    r = session.get(url, params=params, timeout=45)
    if r.status_code == 403:
        raise RuntimeError(
            "HTTP 403 — Reddit noraidīja pieprasījumu. "
            "Uzstādi REDDIT_USER_AGENT ar savu /u/vārdu; ja joprojām 403, "
            "izmanto oficiālo API (PRAW) vai meklē ar roku."
        )
    r.raise_for_status()
    data = r.json()
    children = data.get("data", {}).get("children", [])
    out = []
    for ch in children:
        if ch.get("kind") != "t3":
            continue
        out.append(ch.get("data") or {})
    return out


def fetch_comment_search(
    session: requests.Session,
    *,
    subreddit: str,
    query: str,
    limit: int,
    sort: str,
    time_filter: str,
) -> list[tuple[str, dict]]:
    """Reddit meklēšana ar type=comment. Atgriež (kind, data) — t1 vai t3.

    Reddit bieži atgriež tikai pavedienus (t3), pat ja prasa komentārus.
    """
    sub = subreddit.strip().removeprefix("r/").removeprefix("/")
    url = f"https://www.reddit.com/r/{urllib.parse.quote(sub)}/search.json"
    params = {
        "q": query,
        "restrict_sr": "on",
        "type": "comment",
        "limit": str(min(limit, 100)),
        "sort": sort,
        "t": time_filter,
        "raw_json": "1",
    }
    r = session.get(url, params=params, timeout=45)
    if r.status_code == 403:
        raise RuntimeError(
            "HTTP 403 — Reddit noraidīja pieprasījumu. "
            "Uzstādi REDDIT_USER_AGENT ar savu /u/vārdu."
        )
    r.raise_for_status()
    data = r.json()
    children = data.get("data", {}).get("children", [])
    out: list[tuple[str, dict]] = []
    for ch in children:
        kind = ch.get("kind")
        if kind not in ("t1", "t3"):
            continue
        out.append((kind, ch.get("data") or {}))
    return out


@dataclass
class PostHit:
    post_id: str
    title: str
    url: str
    subreddit: str
    score: int | None
    num_comments: int | None
    created_utc: float
    matched_queries: list[str] = field(default_factory=list)
    snippet: str | None = None

    def matched_query_label(self) -> str:
        """Viens teksta lauks HTML / konsolē."""
        parts = list(dict.fromkeys(self.matched_queries))
        return ", ".join(f"«{p}»" for p in parts) if parts else "—"


@dataclass
class CommentHit:
    comment_id: str
    body: str
    url: str
    subreddit: str
    author: str | None
    score: int | None
    created_utc: float
    matched_queries: list[str] = field(default_factory=list)
    link_title: str | None = None  # pavediena virsraksts (t1 vai t3)
    is_thread: bool = False  # True = pavediens (t3), Reddit bieži neatgriež t1


def _snippet_from_post(d: dict, max_len: int = 220) -> str | None:
    st = (d.get("selftext") or "").strip()
    if not st or st == "[removed]":
        return None
    one = " ".join(st.split())
    if len(one) <= max_len:
        return one
    return one[: max_len - 1] + "…"


def _merge_post_hits(a: PostHit, b: PostHit) -> PostHit:
    """Apvieno divus ierakstus ar vienu post_id."""
    mq = list(dict.fromkeys(a.matched_queries + b.matched_queries))
    na, nb = a.num_comments or 0, b.num_comments or 0
    sa, sb = a.score, b.score
    if sa is not None and sb is not None:
        merged_score = max(sa, sb)
    elif sb is not None:
        merged_score = sb
    else:
        merged_score = sa
    return PostHit(
        post_id=a.post_id,
        title=b.title or a.title,
        url=a.url or b.url,
        subreddit=b.subreddit or a.subreddit,
        score=merged_score,
        num_comments=max(na, nb) if (na or nb) else None,
        created_utc=max(a.created_utc, b.created_utc),
        matched_queries=mq,
        snippet=b.snippet or a.snippet,
    )


def merge_hit_lists(existing: list[PostHit], incoming: list[PostHit]) -> list[PostHit]:
    by_id: dict[str, PostHit] = {h.post_id: h for h in existing if h.post_id}
    for h in incoming:
        if not h.post_id:
            continue
        if h.post_id not in by_id:
            by_id[h.post_id] = h
        else:
            by_id[h.post_id] = _merge_post_hits(by_id[h.post_id], h)
    out = list(by_id.values())
    out.sort(key=lambda x: x.created_utc, reverse=True)
    return out


def _state_json_path(html_path: Path) -> Path:
    return html_path.with_suffix(".json")


def load_hits_from_json(path: Path) -> list[PostHit]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(raw, dict) and "hits" in raw:
        items = raw["hits"]
    elif isinstance(raw, list):
        items = raw
    else:
        return []
    out: list[PostHit] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        mq = row.get("matched_queries")
        if mq is None and "matched_query" in row:
            mq = [row["matched_query"]] if row.get("matched_query") else []
        if not isinstance(mq, list):
            mq = []
        pid = str(row.get("post_id") or row.get("id") or "").strip()
        if not pid:
            pid = str(row.get("url") or "")
        if not pid:
            continue
        sc = row.get("score")
        nc = row.get("num_comments")
        out.append(
            PostHit(
                post_id=pid,
                title=str(row.get("title") or ""),
                url=str(row.get("url") or ""),
                subreddit=str(row.get("subreddit") or ""),
                score=int(sc) if sc is not None else None,
                num_comments=int(nc) if nc is not None else None,
                created_utc=float(row.get("created_utc") or 0),
                matched_queries=[str(x) for x in mq],
                snippet=(str(row["snippet"]) if row.get("snippet") else None),
            )
        )
    return out


def build_rerun_terminal_command(args: argparse.Namespace) -> str:
    """Komanda, ko Start poga nokopē (shell)."""
    script = Path(__file__).resolve()
    parts = [sys.executable, str(script)]
    parts += ["-q", *args.queries]
    parts += ["-s", *args.subreddits]
    parts += ["-n", str(args.limit)]
    parts += ["--delay", str(args.delay)]
    parts += ["--sort", args.sort]
    parts += ["-t", args.time]
    if args.snippet:
        parts.append("--snippet")
    if args.quiet:
        parts.append("--quiet")
    if args.html:
        parts += ["--html", str(Path(args.html).expanduser().resolve())]
    if args.append:
        parts.append("--append")
    line = shlex.join(parts)
    ua = os.environ.get("REDDIT_USER_AGENT", "").strip()
    if ua:
        return f"export REDDIT_USER_AGENT={shlex.quote(ua)}\n{line}"
    return (
        "# Pievieno: export REDDIT_USER_AGENT=\"python:... (by /u/tavs_niks)\"\n"
        f"{line}"
    )


def _start_panel_html(cmd: str) -> str:
    cmd_esc = html_module.escape(cmd)
    return f"""
  <section class="start-panel" aria-labelledby="start-h">
    <h2 id="start-h">Palaist vēlreiz</h2>
    <p class="start-hint">Poga <strong>Start</strong> nokopē zemāk esošo komandu — ielīmē to Termināļā un spied Enter.
    No statiskas HTML lapas Python nevar palaist tieši no pārlūka.</p>
    <button type="button" class="btn-start" id="btn-start">Start</button>
    <p class="start-status" id="start-status" role="status" aria-live="polite"></p>
    <pre class="cmd-pre" id="cmd-pre">{cmd_esc}</pre>
    <textarea id="rerun-cmd-store" hidden readonly>{cmd_esc}</textarea>
    <script>
    (function () {{
      var btn = document.getElementById("btn-start");
      var st = document.getElementById("start-status");
      var ta = document.getElementById("rerun-cmd-store");
      if (!btn || !ta) return;
      btn.addEventListener("click", function () {{
        var cmd = ta.value;
        function ok(msg) {{ st.textContent = msg; st.style.color = "#8899a6"; }}
        function copyFallback() {{
          ta.removeAttribute("hidden");
          ta.style.position = "fixed";
          ta.style.left = "-9999px";
          ta.select();
          try {{
            document.execCommand("copy");
            ok("Kopēts. Ielīmē Termināļā.");
          }} catch (e) {{
            ok("Atlasiet tekstu zemāk un kopējiet ar Cmd+C.");
          }}
          ta.setAttribute("hidden", "hidden");
          ta.style.position = "";
        }}
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(cmd).then(function () {{
            ok("Komanda nokopēta. Ielīmē Termināļā un Enter.");
          }}).catch(function () {{ copyFallback(); }});
        }} else {{
          copyFallback();
        }}
      }});
    }})();
    </script>
  </section>
"""


def save_hits_json(path: Path, hits: list[PostHit]) -> None:
    payload = {
        "version": 1,
        "updated": datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hits": [asdict(h) for h in hits],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def build_html(
    hits: list[PostHit],
    *,
    queries: list[str],
    subreddits: list[str],
    generated_path: str,
    append_mode: bool = False,
    rerun_command: str | None = None,
) -> str:
    when = datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    all_q = list(dict.fromkeys(q for h in hits for q in h.matched_queries))
    if not all_q:
        all_q = queries
    all_subs = sorted({h.subreddit for h in hits if h.subreddit})
    if not all_subs:
        all_subs = list(subreddits)
    q_esc = html_module.escape(", ".join(all_q))
    s_esc = html_module.escape(", ".join(all_subs))
    mode_note = (
        "<p class=\"note\">Režīms: saraksts papildināts no JSON — jaunākie augšā.</p>"
        if append_mode
        else ""
    )
    start_block = _start_panel_html(rerun_command) if rerun_command else ""
    rows = []
    for i, h in enumerate(hits, 1):
        title_e = html_module.escape(h.title)
        url_e = html_module.escape(h.url, quote=True)
        mq_e = html_module.escape(h.matched_query_label())
        snip = ""
        if h.snippet:
            snip_e = html_module.escape(h.snippet)
            snip = f'<p class="snippet">{snip_e}</p>'
        rows.append(
            f"""
    <article class="card">
      <div class="num">{i}</div>
      <div class="body">
        <h2><a href="{url_e}" target="_blank" rel="noopener noreferrer">{title_e}</a></h2>
        <p class="meta">r/{html_module.escape(h.subreddit)} · score {h.score} · {h.num_comments} komentāri · {_utc_label(h.created_utc)} · meklēšana: {mq_e}</p>
        {snip}
        <p class="link"><a href="{url_e}" target="_blank" rel="noopener noreferrer">Atvērt Reddit →</a></p>
      </div>
    </article>"""
        )
    body_rows = "\n".join(rows) if rows else '<p class="empty">Nav rezultātu.</p>'
    return f"""<!DOCTYPE html>
<html lang="lv">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Reddit — atlasītie pavedieni</title>
  <style>
    :root {{
      font-family: system-ui, -apple-system, sans-serif;
      background: #0f1419;
      color: #e7e9ea;
      line-height: 1.45;
    }}
    body {{ max-width: 46rem; margin: 0 auto; padding: 1.5rem 1rem 3rem; }}
    h1 {{ font-size: 1.35rem; font-weight: 600; margin: 0 0 0.5rem; }}
    .sub {{ color: #8b98a5; font-size: 0.9rem; margin: 0 0 1.25rem; }}
    .file {{ font-size: 0.8rem; color: #536471; word-break: break-all; margin-bottom: 1.5rem; }}
    .card {{
      display: flex; gap: 1rem;
      background: #16181c;
      border: 1px solid #2f3336;
      border-radius: 12px;
      padding: 1rem 1rem 1rem 0.85rem;
      margin-bottom: 0.85rem;
    }}
    .num {{
      flex: 0 0 1.75rem;
      font-size: 0.85rem;
      font-weight: 600;
      color: #71767b;
      text-align: right;
      padding-top: 0.15rem;
    }}
    .body {{ flex: 1; min-width: 0; }}
    h2 {{ font-size: 1.05rem; font-weight: 600; margin: 0 0 0.4rem; line-height: 1.35; }}
    h2 a {{ color: #1d9bf0; text-decoration: none; }}
    h2 a:hover {{ text-decoration: underline; }}
    .meta {{ font-size: 0.8rem; color: #8b98a5; margin: 0 0 0.5rem; }}
    .snippet {{ font-size: 0.88rem; color: #c4cdd2; margin: 0.35rem 0 0.5rem; }}
    .link {{ font-size: 0.85rem; margin: 0.25rem 0 0; }}
    .link a {{ color: #1d9bf0; }}
    .empty {{ color: #8b98a5; }}
    .note {{ color: #8899a6; font-size: 0.85rem; margin: -0.5rem 0 1rem; }}
    .count {{ font-size: 0.9rem; color: #c4cdd2; margin: 0 0 1rem; }}
    .start-panel {{
      background: #16181c;
      border: 1px solid #2f3336;
      border-radius: 12px;
      padding: 1rem 1.1rem 1.1rem;
      margin-bottom: 1.5rem;
    }}
    .start-panel h2 {{ font-size: 1rem; font-weight: 600; margin: 0 0 0.5rem; }}
    .start-hint {{ font-size: 0.85rem; color: #8b98a5; margin: 0 0 0.75rem; line-height: 1.4; }}
    .btn-start {{
      background: #1d9bf0;
      color: #fff;
      border: none;
      padding: 0.55rem 1.4rem;
      border-radius: 999px;
      font-size: 1rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .btn-start:hover {{ filter: brightness(1.08); }}
    .start-status {{ font-size: 0.85rem; margin: 0.65rem 0 0; min-height: 1.2em; }}
    .cmd-pre {{
      margin: 0.75rem 0 0;
      padding: 0.75rem 1rem;
      background: #0f1419;
      border: 1px solid #2f3336;
      border-radius: 8px;
      font-size: 0.78rem;
      overflow-x: auto;
      white-space: pre-wrap;
      word-break: break-word;
      color: #c4cdd2;
    }}
  </style>
</head>
<body>
  <h1>Atlasītie pavedieni</h1>
  {start_block}
  <p class="count">Kopā: {len(hits)} pavedieni</p>
  <p class="sub">Meklēšana (akumulēts): {q_esc}<br />Subredditi: {s_esc}<br />Ģenerēts: {html_module.escape(when)}</p>
  <p class="file">HTML: {html_module.escape(generated_path)}<br />JSON: {html_module.escape(str(Path(generated_path).with_suffix(".json")))}</p>
  {mode_note}
  {body_rows}
</body>
</html>
"""


def run_search(
    session: requests.Session,
    *,
    queries: list[str],
    subreddits: list[str],
    limit: int,
    delay: float,
    sort: str,
    time_filter: str,
    include_snippets: bool,
) -> tuple[list[PostHit], int]:
    seen: set[str] = set()
    hits: list[PostHit] = []
    n_req = 0

    for sub in subreddits:
        sub_clean = sub.strip().removeprefix("r/")
        for q in queries:
            if n_req > 0:
                time.sleep(max(0.5, delay))
            n_req += 1
            try:
                posts = fetch_search(
                    session,
                    subreddit=sub_clean,
                    query=q.strip(),
                    limit=limit,
                    sort=sort,
                    time_filter=time_filter,
                )
            except Exception as e:
                print(f"[kļūda] r/{sub_clean} q={q!r}: {e}", file=sys.stderr)
                continue

            for d in posts:
                rid = str(d.get("id") or "").strip()
                if not rid and d.get("name"):
                    rid = str(d.get("name")).removeprefix("t3_")
                if not rid:
                    continue
                if rid in seen:
                    continue
                seen.add(rid)
                title = (d.get("title") or "").replace("\n", " ")
                permalink = d.get("permalink") or ""
                url = "https://www.reddit.com" + permalink if permalink else (d.get("url") or "")
                sub_name = d.get("subreddit") or sub_clean
                score = d.get("score")
                num = d.get("num_comments")
                created = float(d.get("created_utc") or 0)
                snip = _snippet_from_post(d) if include_snippets else None
                hits.append(
                    PostHit(
                        post_id=rid,
                        title=title,
                        url=url,
                        subreddit=str(sub_name),
                        score=int(score) if score is not None else None,
                        num_comments=int(num) if num is not None else None,
                        created_utc=created,
                        matched_queries=[q.strip()],
                        snippet=snip,
                    )
                )
    return hits, n_req


def run_comment_search(
    session: requests.Session,
    *,
    queries: list[str],
    subreddits: list[str],
    limit: int,
    delay: float,
    sort: str,
    time_filter: str,
) -> tuple[list[CommentHit], int]:
    seen: set[str] = set()
    hits: list[CommentHit] = []
    n_req = 0

    for sub in subreddits:
        sub_clean = sub.strip().removeprefix("r/")
        for q in queries:
            q = q.strip()
            if not q:
                continue
            if n_req > 0:
                time.sleep(max(0.5, delay))
            n_req += 1
            try:
                rows = fetch_comment_search(
                    session,
                    subreddit=sub_clean,
                    query=q,
                    limit=limit,
                    sort=sort,
                    time_filter=time_filter,
                )
            except Exception as e:
                print(f"[kļūda] komentāri r/{sub_clean} q={q!r}: {e}", file=sys.stderr)
                continue

            for kind, d in rows:
                if kind == "t1":
                    cid = str(d.get("id") or "").strip()
                    if not cid and d.get("name"):
                        cid = str(d.get("name")).removeprefix("t1_")
                    if not cid:
                        continue
                    dedupe = cid
                    if dedupe in seen:
                        continue
                    seen.add(dedupe)
                    body = (d.get("body") or "").replace("\n", " ").strip()
                    permalink = d.get("permalink") or ""
                    url = "https://www.reddit.com" + permalink if permalink else ""
                    sub_name = d.get("subreddit") or sub_clean
                    author = d.get("author")
                    score = d.get("score")
                    created = float(d.get("created_utc") or 0)
                    link_title = d.get("link_title")
                    hits.append(
                        CommentHit(
                            comment_id=cid,
                            body=body,
                            url=url,
                            subreddit=str(sub_name),
                            author=str(author) if author else None,
                            score=int(score) if score is not None else None,
                            created_utc=created,
                            matched_queries=[q],
                            link_title=str(link_title) if link_title else None,
                            is_thread=False,
                        )
                    )
                elif kind == "t3":
                    rid = str(d.get("id") or "").strip()
                    if not rid and d.get("name"):
                        rid = str(d.get("name")).removeprefix("t3_")
                    if not rid:
                        continue
                    dedupe = "post:" + rid
                    if dedupe in seen:
                        continue
                    seen.add(dedupe)
                    title = (d.get("title") or "").strip()
                    st = (d.get("selftext") or "").strip()
                    if st in ("", "[removed]"):
                        st = ""
                    if st:
                        one = " ".join(st.split())
                        if len(one) > 400:
                            one = one[:399] + "…"
                        body = title + "\n\n" + one
                    else:
                        body = title
                    permalink = d.get("permalink") or ""
                    url = "https://www.reddit.com" + permalink if permalink else (d.get("url") or "")
                    sub_name = d.get("subreddit") or sub_clean
                    author = d.get("author")
                    score = d.get("score")
                    created = float(d.get("created_utc") or 0)
                    hits.append(
                        CommentHit(
                            comment_id=dedupe,
                            body=body,
                            url=url,
                            subreddit=str(sub_name),
                            author=str(author) if author else None,
                            score=int(score) if score is not None else None,
                            created_utc=created,
                            matched_queries=[q],
                            link_title=title or None,
                            is_thread=True,
                        )
                    )
    return hits, n_req


def main() -> None:
    p = argparse.ArgumentParser(
        description="Reddit meklēšana lēni, bez OAuth (json + pauzes).",
    )
    p.add_argument(
        "--queries",
        "-q",
        nargs="+",
        required=True,
        help='Meklēšanas frāzes, piem. -q "visa help" "first solo trip"',
    )
    p.add_argument(
        "--subreddits",
        "-s",
        nargs="+",
        required=True,
        help='Subreddit nosaukumi bez "r/", piem. -s solotravel',
    )
    p.add_argument(
        "--limit",
        "-n",
        type=int,
        default=15,
        help="Maks. rezultāti uz vienu vaicājumu (max 100, noklusējums 15).",
    )
    p.add_argument(
        "--delay",
        type=float,
        default=3.0,
        help="Pauze sekundēs starp katru API pieprasījumu (noklusējums 3).",
    )
    p.add_argument(
        "--sort",
        choices=("relevance", "hot", "top", "new", "comments"),
        default="new",
        help="Kārtošana (noklusējums new — nesenākie).",
    )
    p.add_argument(
        "--time",
        "-t",
        choices=("hour", "day", "week", "month", "year", "all"),
        default="week",
        help="Laika logs 'top' kārtošanai; meklētājs bieži ņem vērā arī citos režīmos.",
    )
    p.add_argument(
        "--html",
        metavar="PATH",
        help="Ieraksta rezultātus HTML failā (statiska lapa ar saitēm).",
    )
    p.add_argument(
        "--append",
        action="store_true",
        help="Pievieno jaunos pavedienus jau saglabātajam sarakstam (blakus .json). Lieto ar --html.",
    )
    p.add_argument(
        "--open",
        action="store_true",
        help="Pēc ģenerēšanas atver HTML pārlūkā (kopā ar --html).",
    )
    p.add_argument(
        "--quiet",
        action="store_true",
        help="Neizdrukā konsolē (noderīgi, ja tikai --html).",
    )
    p.add_argument(
        "--snippet",
        action="store_true",
        help="HTML iekļauj īsu teksta priekšskatījumu (ja postam ir selftext).",
    )
    args = p.parse_args()
    if args.append and not args.html:
        print("Kļūda: --append der tikai kopā ar --html", file=sys.stderr)
        raise SystemExit(2)

    ua = os.environ.get("REDDIT_USER_AGENT", "").strip() or DEFAULT_UA
    if "set REDDIT_USER_AGENT" in ua or not ua.startswith("python:"):
        print(
            "Brīdinājums: iestatiet REDDIT_USER_AGENT, piem.\n"
            '  export REDDIT_USER_AGENT="python:slow_search:0.1 (by /u/your_username)"\n',
            file=sys.stderr,
        )

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": ua,
            "Accept": "application/json",
        }
    )

    hits, n_req = run_search(
        session,
        queries=args.queries,
        subreddits=args.subreddits,
        limit=args.limit,
        delay=args.delay,
        sort=args.sort,
        time_filter=args.time,
        include_snippets=args.snippet,
    )

    merged = hits
    state_path: Path | None = None
    if args.html:
        html_path = Path(args.html).expanduser().resolve()
        state_path = _state_json_path(html_path)
        if args.append:
            merged = merge_hit_lists(load_hits_from_json(state_path), hits)
        else:
            merged = sorted(hits, key=lambda x: x.created_utc, reverse=True)

    if not args.quiet:
        for i, h in enumerate(hits, 1):
            print(f"{i}. r/{h.subreddit}")
            print(f"   {h.title}")
            print(f"   {h.url}")
            print(
                f"   score={h.score}  comments={h.num_comments}  "
                f"{_utc_label(h.created_utc)}  {h.matched_query_label()}"
            )
            print()
        print(f"--- Šī sesija: {len(hits)} | pieprasījumi: {n_req} ---")
        if args.html and args.append:
            print(f"--- Kopā ar iepriekšējo sarakstu: {len(merged)} (HTML + JSON) ---")

    if args.html:
        path = Path(args.html).expanduser().resolve()
        sp = state_path or _state_json_path(path)
        html_out = build_html(
            merged,
            queries=args.queries,
            subreddits=args.subreddits,
            generated_path=str(path),
            append_mode=args.append,
            rerun_command=build_rerun_terminal_command(args),
        )
        path.write_text(html_out, encoding="utf-8")
        save_hits_json(sp, merged)
        if not args.quiet:
            print(f"\nHTML: {path}\nJSON: {sp}", file=sys.stderr)
        if args.open:
            webbrowser.open(path.as_uri())

    elif args.open:
        print("--open ir jēdzīgs kopā ar --html", file=sys.stderr)


if __name__ == "__main__":
    main()
