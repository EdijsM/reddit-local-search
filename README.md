# Reddit search (local)

Search Reddit threads and context using the **public JSON API** (no OAuth required for the main flow), export **HTML reports**, or use a **local web UI** in your browser.

> **Disclaimer:** You are responsible for complying with [Reddit’s Developer Terms](https://www.reddit.com/wiki/api), [Data API Terms](https://support.reddithelp.com/), subreddit rules, and anti-spam guidelines. This tool is for **personal, low-volume research**. Do not use it for bulk scraping, ban evasion, or harassment.

---

## What’s included

| File | Description |
|------|-------------|
| `reddit_web.py` | Local server at `127.0.0.1:8767` — dark UI, keywords, subreddits, delay slider. Each **Start** **merges** new results with the list in the browser (`localStorage`; duplicates by `comment_id` are skipped). |
| `reddit_search_slow.py` | CLI using `requests`; optional `--html` / `--append`; writes static HTML + JSON state. |
| `reddit_opportunities.py` | Optional CLI with **PRAW** if you have Reddit OAuth app credentials. |
| `requirements.txt` | Dependencies: `requests`, `praw`. |

---

## Prerequisites

- Python **3.10+**
- A unique [Reddit `User-Agent`](https://github.com/reddit-archive/reddit/wiki/API) string (set via environment variable below).

---

## Setup

```bash
git clone <your-repo-url>.git
cd <repo-folder>
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

---

## Environment variable

Required for Reddit HTTP requests:

```bash
export REDDIT_USER_AGENT="python:your_project:1.0.0 (by /u/your_reddit_username)"
```

Include your Reddit username in the form `by /u/...`.

---

## Run — web UI

```bash
export REDDIT_USER_AGENT="python:reddit_web:1.0 (by /u/your_username)"
.venv/bin/python reddit_web.py
```

Open **http://127.0.0.1:8767/**

- **Start** — run a search; new hits are **appended** (existing rows kept; duplicates skipped).
- **Clear list** — clear stored results in this browser.

Stop the server with **Ctrl+C**.

---

## Run — CLI (HTML export)

```bash
export REDDIT_USER_AGENT="python:slow_search:1.0 (by /u/your_username)"

.venv/bin/python reddit_search_slow.py \
  -q "solo travel" "trip planning" \
  -s solotravel backpacking \
  --delay 4 \
  --html ./reddit_iespejas.html \
  --snippet
```

Append to the same report on a later run (same `-q` / `-s` as you like):

```bash
.venv/bin/python reddit_search_slow.py \
  -q "visa" \
  -s backpacking \
  --delay 4 \
  --html ./reddit_iespejas.html \
  --append
```

A **`reddit_iespejas.json`** file is written next to the HTML for merge state.

**PRAW (optional):** if you register a Reddit app, configure `reddit_opportunities.py` per the official PRAW docs.

---

## Dependencies

See `requirements.txt`. **`requests`** is required for the web app and slow search. **`praw`** is only needed for `reddit_opportunities.py`.

---

## Limitations

- Reddit’s search often returns **posts** (`t3`) even when asking for comments — the code supports both.
- Access may fail with **403**; fix `User-Agent`, increase delays, or use the official API with credentials.
- Reddit may change endpoints or rules without notice.

---

## License

Add a `LICENSE` file of your choice (e.g. MIT) if you publish this repository.
