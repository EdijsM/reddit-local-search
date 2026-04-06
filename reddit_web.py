#!/usr/bin/env python3
"""
Lokāla weblapa Reddit komentāru meklēšanai (tikai localhost).

  export REDDIT_USER_AGENT="python:reddit_web:1.0 (by /u/your_username)"
  .venv/bin/python reddit_web.py

Atvērt: http://127.0.0.1:8767/

Poga «Start» nosūta pieprasījumu šim pašam Python procesam.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import traceback
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import requests

from reddit_search_slow import DEFAULT_UA, _utc_label, run_comment_search

PORT = 8767


class ThreadingHTTPServerDualStack(ThreadingHTTPServer):
    """IPv6 (::) ar IPv4 — `localhost` un 127.0.0.1 abi strādā (mazāk -102 kļūdu)."""

    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def _parse_queries(text: str) -> list[str]:
    out: list[str] = []
    for line in text.replace(",", "\n").splitlines():
        q = line.strip()
        if q:
            out.append(q)
    return out


def _parse_subs(text: str) -> list[str]:
    return [s.strip().removeprefix("r/") for s in text.split(",") if s.strip()]


def _json_response(handler: BaseHTTPRequestHandler, status: int, obj: dict) -> None:
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


INDEX_HTML = """<!DOCTYPE html>
<html lang="lv">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Reddit komentāru meklētājs</title>
  <style>
    :root {
      font-family: system-ui, -apple-system, sans-serif;
      background: #000; color: #e7e9ea; line-height: 1.45;
    }
    * { box-sizing: border-box; }
    body { margin: 0; min-height: 100vh; padding: 1.5rem 1rem 3rem; max-width: 44rem; margin-inline: auto; }
    h1 { font-size: 1.35rem; font-weight: 600; margin: 0 0 0.5rem; letter-spacing: -0.02em; }
    .lead { color: #8b98a5; font-size: 0.9rem; margin: 0 0 1.5rem; }
    .panel {
      background: #0a0a0a; border: 1px solid #1f1f1f; border-radius: 14px;
      padding: 1rem 1.1rem 1.15rem; margin-bottom: 1.25rem;
    }
    label { display: block; font-size: 0.8rem; font-weight: 600; color: #a8b0b6; margin-bottom: 0.35rem; }
    textarea, input[type="text"], select {
      width: 100%; background: #111; border: 1px solid #2a2a2a; border-radius: 10px;
      color: #e7e9ea; font-size: 0.95rem; padding: 0.65rem 0.75rem;
    }
    textarea { min-height: 6.5rem; resize: vertical; font-family: inherit; }
    textarea:focus, input:focus, select:focus { outline: 2px solid #1d9bf0; outline-offset: 0; }
    .row { margin-bottom: 1rem; }
    .row:last-child { margin-bottom: 0; }
    .row-inline { display: flex; gap: 1rem; flex-wrap: wrap; align-items: flex-end; }
    .row-inline .row { flex: 1; min-width: 8rem; }
    input[type="range"] { width: 100%; accent-color: #1d9bf0; }
    .metric { font-size: 0.85rem; color: #8b98a5; margin-top: 0.4rem; }
    .metric strong { color: #e7e9ea; font-variant-numeric: tabular-nums; }
    button.btn {
      background: #1d9bf0; color: #fff; border: none; padding: 0.65rem 1.6rem;
      border-radius: 999px; font-size: 1rem; font-weight: 600; cursor: pointer;
      width: 100%; margin-top: 0.25rem;
    }
    button.btn:hover:not(:disabled) { filter: brightness(1.08); }
    button.btn:disabled { opacity: 0.45; cursor: not-allowed; }
    button.btn-clear {
      background: transparent; color: #8b98a5; border: 1px solid #333;
      padding: 0.45rem 1rem; border-radius: 999px; font-size: 0.85rem; cursor: pointer;
      width: 100%; margin-top: 0.5rem;
    }
    button.btn-clear:hover { color: #e7e9ea; border-color: #555; }
    .status { font-size: 0.85rem; color: #8899a6; min-height: 1.25rem; margin-top: 0.6rem; }
    .status.err { color: #f4212e; }
    .results-h { font-size: 1rem; font-weight: 600; margin: 2rem 0 0.75rem; color: #c4cdd2; }
    .card {
      background: #0f0f0f; border: 1px solid #222; border-radius: 14px;
      padding: 1rem 1.05rem; margin-bottom: 0.85rem;
    }
    .card .post { font-size: 0.8rem; color: #8b98a5; margin: 0 0 0.5rem; }
    .card .post strong { color: #c4cdd2; font-weight: 500; }
    .card .body { font-size: 0.95rem; white-space: pre-wrap; word-break: break-word; margin: 0 0 0.65rem; }
    .card .meta { font-size: 0.78rem; color: #6e767d; margin: 0 0 0.5rem; }
    .card a { color: #1d9bf0; text-decoration: none; font-size: 0.9rem; font-weight: 500; }
    .card a:hover { text-decoration: underline; }
    .empty { color: #6e767d; font-size: 0.9rem; padding: 1rem 0; }
  </style>
</head>
<body>
  <h1>Reddit komentāru meklētājs</h1>
  <p class="lead">Lokāli — tikai šajā datorā. Iestatiet REDDIT_USER_AGENT pirms palaišanas.
  Reddit JSON meklētājs bieži atgriež <strong>pavedienus</strong>, ne atsevišķus komentārus — rādām abus, ja ir.</p>

  <div class="panel">
    <div class="row">
      <label for="keywords">Atslēgvārdi (rinda vai komats)</label>
      <textarea id="keywords" placeholder="solo travel europe"></textarea>
    </div>
    <div class="row">
      <label for="subs">Subredditi (ar komatu)</label>
      <input type="text" id="subs" value="solotravel, backpacking, digitalnomad" />
    </div>
    <div class="row">
      <label for="delay">Pauze starp pieprasījumiem</label>
      <input type="range" id="delay" min="0.5" max="30" step="0.5" value="3" />
      <p class="metric">Pauze: <strong id="delayShow">3</strong> s</p>
    </div>
    <div class="row-inline">
      <div class="row">
        <label for="limit">Limits (uz vaicājumu / subreddit)</label>
        <input type="range" id="limit" min="5" max="50" step="5" value="15" />
        <p class="metric">Limits: <strong id="limitShow">15</strong></p>
      </div>
      <div class="row">
        <label for="time">Laiks</label>
        <select id="time">
          <option value="hour">hour</option>
          <option value="day">day</option>
          <option value="week" selected>week</option>
          <option value="month">month</option>
          <option value="year">year</option>
          <option value="all">all</option>
        </select>
      </div>
      <div class="row">
        <label for="sort">Kārtošana</label>
        <select id="sort">
          <option value="new" selected>new</option>
          <option value="relevance">relevance</option>
          <option value="top">top</option>
          <option value="comments">comments</option>
        </select>
      </div>
    </div>
    <button type="button" class="btn" id="btn">Start</button>
    <button type="button" class="btn-clear" id="btn-clear">Notīrīt sarakstu</button>
    <p class="status" id="status" role="status"></p>
  </div>

  <h2 class="results-h">Rezultāti <span style="font-weight:400;color:#6e767d;font-size:0.85rem">(katrs Start pievieno klāt; dublikāti netiek atkārtoti)</span></h2>
  <div id="out"></div>

  <script>
(function () {
  var LS = "reddit_web_hits_v1";
  var delay = document.getElementById("delay");
  var delayShow = document.getElementById("delayShow");
  var limit = document.getElementById("limit");
  var limitShow = document.getElementById("limitShow");
  var btn = document.getElementById("btn");
  var btnClear = document.getElementById("btn-clear");
  var statusEl = document.getElementById("status");
  var out = document.getElementById("out");

  function sync() {
    delayShow.textContent = delay.value;
    limitShow.textContent = limit.value;
  }
  delay.addEventListener("input", sync);
  limit.addEventListener("input", sync);
  sync();

  function loadStored() {
    try {
      var raw = localStorage.getItem(LS);
      if (!raw) return [];
      var a = JSON.parse(raw);
      return Array.isArray(a) ? a : [];
    } catch (e) {
      return [];
    }
  }

  function saveStored(arr) {
    try {
      localStorage.setItem(LS, JSON.stringify(arr));
    } catch (e) {}
  }

  function mergeHits(prev, incoming) {
    var byId = {};
    prev.forEach(function (c) {
      if (c && c.comment_id) byId[c.comment_id] = c;
    });
    var added = 0;
    (incoming || []).forEach(function (c) {
      if (c && c.comment_id && !byId[c.comment_id]) {
        byId[c.comment_id] = c;
        added++;
      }
    });
    var arr = Object.keys(byId).map(function (k) { return byId[k]; });
    arr.sort(function (a, b) {
      return (b.created_utc || 0) - (a.created_utc || 0);
    });
    return { list: arr, added: added };
  }

  function renderCards(comments) {
    while (out.firstChild) out.removeChild(out.firstChild);
    if (!comments || !comments.length) {
      var emp = document.createElement("p");
      emp.className = "empty";
      emp.textContent = "Vēl nav ierakstu — spied Start vai saglabātie tukši.";
      out.appendChild(emp);
      return;
    }
    for (var i = 0; i < comments.length; i++) {
      var c = comments[i];
      var article = document.createElement("article");
      article.className = "card";
      var postLine = document.createElement("p");
      postLine.className = "post";
      var lbl = c.is_thread ? "Pavediens: " : "Komentārs pie pavediena: ";
      postLine.appendChild(document.createTextNode(lbl));
      if (c.link_title) {
        var st = document.createElement("strong");
        st.textContent = c.link_title;
        postLine.appendChild(st);
      } else {
        postLine.appendChild(document.createTextNode("—"));
      }
      article.appendChild(postLine);
      var body = document.createElement("p");
      body.className = "body";
      body.textContent = c.body || "";
      article.appendChild(body);
      var meta = document.createElement("p");
      meta.className = "meta";
      meta.textContent = "r/" + (c.subreddit || "") + " · @" + (c.author || "—") +
        " · score " + (c.score != null ? c.score : "—") + " · " + (c.created_label || "") +
        " · " + (c.matched_label || "");
      article.appendChild(meta);
      var a = document.createElement("a");
      a.href = c.url || "#";
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "Atvērt Reddit →";
      article.appendChild(a);
      out.appendChild(article);
    }
  }

  btnClear.addEventListener("click", function () {
    try { localStorage.removeItem(LS); } catch (e) {}
    statusEl.className = "status";
    statusEl.textContent = "Saraksts notīrīts.";
    renderCards([]);
  });

  btn.addEventListener("click", function () {
    var kw = document.getElementById("keywords").value;
    var subs = document.getElementById("subs").value;
    if (!kw.trim()) {
      statusEl.textContent = "Ievadi vismaz vienu atslēgvārdu.";
      statusEl.className = "status err";
      return;
    }
    btn.disabled = true;
    btnClear.disabled = true;
    statusEl.className = "status";
    statusEl.textContent = "Meklē…";

    fetch("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        keywords: kw,
        subreddits: subs,
        delay: parseFloat(delay.value),
        limit: parseInt(limit.value, 10),
        time_filter: document.getElementById("time").value,
        sort: document.getElementById("sort").value
      })
    })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        if (!x.j.ok) {
          statusEl.className = "status err";
          statusEl.textContent = x.j.error || "Kļūda";
          return;
        }
        var incoming = x.j.comments || [];
        var prev = loadStored();
        var m = mergeHits(prev, incoming);
        saveStored(m.list);
        statusEl.className = "status";
        var req = x.j.requests != null ? x.j.requests : 0;
        if (!incoming.length) {
          statusEl.textContent =
            "Šajā reizē nekas jauns netika atrasts. Kopā sarakstā: " + m.list.length + ".";
        } else if (m.added === 0) {
          statusEl.textContent =
            "Atrasti " + incoming.length + ", bet visi jau bija sarakstā. Kopā: " + m.list.length +
            " (pieprasījumi: " + req + ").";
        } else {
          statusEl.textContent =
            "Pievienoti " + m.added + " jauni; kopā sarakstā: " + m.list.length +
            " (pieprasījumi: " + req + ").";
        }
        renderCards(m.list);
      })
      .catch(function (e) {
        statusEl.className = "status err";
        statusEl.textContent = "Tīkla kļūda: " + (e && e.message ? e.message : String(e));
      })
      .finally(function () {
        btn.disabled = false;
        btnClear.disabled = false;
      });
  });

  var initial = loadStored();
  renderCards(initial);
  if (initial.length) {
    statusEl.textContent =
      "Ielādēts saglabātais saraksts (" + initial.length + "). Spied Start, lai pievienotu klāt.";
  }
})();
  </script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        print(f"[{self.address_string()}] {format % args}")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(INDEX_HTML.encode("utf-8"))
            return
        self.send_error(404)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/search":
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n) if n else b"{}"
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            _json_response(self, 400, {"ok": False, "error": "Nederīgs JSON"})
            return

        keywords = str(data.get("keywords") or "")
        queries = _parse_queries(keywords)
        subs = _parse_subs(str(data.get("subreddits") or "solotravel"))
        if not subs:
            subs = ["solotravel"]
        if not queries:
            _json_response(self, 400, {"ok": False, "error": "Nav atslēgvārdu"})
            return

        try:
            delay = float(data.get("delay") or 3.0)
        except (TypeError, ValueError):
            delay = 3.0
        delay = max(0.5, min(60.0, delay))

        try:
            limit = int(data.get("limit") or 15)
        except (TypeError, ValueError):
            limit = 15
        limit = max(1, min(100, limit))

        time_filter = str(data.get("time_filter") or "week")
        if time_filter not in ("hour", "day", "week", "month", "year", "all"):
            time_filter = "week"
        sort = str(data.get("sort") or "new")
        if sort not in ("relevance", "hot", "top", "new", "comments"):
            sort = "new"

        ua = os.environ.get("REDDIT_USER_AGENT", "").strip() or DEFAULT_UA
        session = requests.Session()
        session.headers.update({"User-Agent": ua, "Accept": "application/json"})

        try:
            hits, n_req = run_comment_search(
                session,
                queries=queries,
                subreddits=subs,
                limit=limit,
                delay=delay,
                sort=sort,
                time_filter=time_filter,
            )
        except Exception as e:
            traceback.print_exc()
            _json_response(
                self,
                500,
                {"ok": False, "error": str(e) or type(e).__name__},
            )
            return

        comments_out = []
        for h in hits:
            d = asdict(h)
            d["created_label"] = _utc_label(h.created_utc)
            parts = list(dict.fromkeys(h.matched_queries))
            d["matched_label"] = ", ".join("«" + p + "»" for p in parts) if parts else "—"
            comments_out.append(d)

        _json_response(
            self,
            200,
            {
                "ok": True,
                "comments": comments_out,
                "requests": n_req,
            },
        )


def main() -> None:
    if not os.environ.get("REDDIT_USER_AGENT", "").strip():
        print(
            "Brīdinājums: iestatiet REDDIT_USER_AGENT, piem.\n"
            '  export REDDIT_USER_AGENT="python:reddit_web:1.0 (by /u/your_username)"\n',
            file=sys.stderr,
        )
    try:
        server = ThreadingHTTPServerDualStack(("::", PORT), Handler)
        print(f"Atvērt: http://127.0.0.1:{PORT}/ vai http://localhost:{PORT}/")
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        print(f"Atvērt: http://127.0.0.1:{PORT}/")
    print("Apstādināt: Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBeidz.")


if __name__ == "__main__":
    main()
