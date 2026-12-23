"""Morning news: shared helpers, pre-run context for the section jobs, and the page builder.

Standard library only. Network access goes through curl because some Python
installs on this machine have no usable CA bundle.

Layout:
  data/YYYY-MM-DD/<section>.json   written by the four scheduled section jobs
  docs/                            the published site (GitHub Pages)
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DOCS = ROOT / "docs"

CUSTOM_URL = "https://news.alexei-godier.com/"
FALLBACK_URL = "https://alexjonesprogramming.github.io/morning-news/"

# key, title, one-line description shown under the heading
SECTIONS = [
    ("ai", "AI", "New videos from your channels and the day's main stories"),
    ("local", "West View & Pittsburgh", "Things that could affect you, and what's on"),
    ("movies", "Movies", "Theatrical release dates, new and changed"),
    ("anime", "Anime", "New announcements and release dates"),
]

CHANNELS = [
    ("Better Stack", "UCkVfrGwV-iG9bSsgCbrNPxQ"),
    ("Two Minute Papers", "UCbfYPyITQ-7l4upoX8nvctg"),
    ("AI Engineer", "UCLKPca3kwwd-B59HNr-_lvA"),
]

VIDEO_WINDOW_HOURS = 30
TRANSCRIPT_CHARS = 6000


def today() -> dt.date:
    return dt.datetime.now().date()


def curl(url: str, timeout: int = 25) -> str:
    try:
        out = subprocess.run(
            ["curl", "-sL", "-m", str(timeout), "-A", "Mozilla/5.0", url],
            capture_output=True, timeout=timeout + 5,
        )
        return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else ""
    except Exception:
        return ""


# ───────────────────────── pre-run context for section jobs ─────────────────────────

def load_section(date: dt.date, key: str):
    """Return (data, error). data is None when the file is missing or unusable."""
    path = DATA / date.isoformat() / f"{key}.json"
    if not path.is_file():
        return None, "missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, f"invalid JSON ({exc})"
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        return None, "no 'groups' list"
    return data, None


def recent_titles(key: str, days: int = 7) -> list[str]:
    seen: list[str] = []
    for back in range(1, days + 1):
        data, _ = load_section(today() - dt.timedelta(days=back), key)
        if not data:
            continue
        for group in data["groups"]:
            for item in group.get("items", []) if isinstance(group, dict) else []:
                title = str(item.get("title", "")).strip() if isinstance(item, dict) else ""
                if title and title not in seen:
                    seen.append(title)
    return seen


def print_context(key: str) -> None:
    """Stdout is injected into the section job's prompt."""
    day = today()
    out = DATA / day.isoformat() / f"{key}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"TODAY: {day.strftime('%A, %B %-d, %Y')} ({day.isoformat()})")
    print(f"OUTPUT FILE (write your JSON here, overwriting any existing file): {out}")
    titles = recent_titles(key)
    if titles:
        print("\nALREADY REPORTED in the last 7 days (do not repeat unless there is a material update):")
        for title in titles[:80]:
            print(f"- {title}")
    else:
        print("\nALREADY REPORTED in the last 7 days: nothing on record.")


def fetch_transcript(video_id: str) -> str:
    """Best effort, via an isolated uv environment. Empty string when unavailable."""
    code = (
        "import sys\n"
        "from youtube_transcript_api import YouTubeTranscriptApi as A\n"
        "t = A().fetch(sys.argv[1], languages=['en', 'en-US', 'en-GB'])\n"
        "print(' '.join(s.text.replace('\\n', ' ') for s in t))\n"
    )
    try:
        run = subprocess.run(
            ["uv", "run", "--no-project", "--quiet", "--with", "youtube-transcript-api",
             "python", "-c", code, video_id],
            capture_output=True, timeout=60, cwd="/tmp",
        )
        return run.stdout.decode("utf-8", "replace").strip() if run.returncode == 0 else ""
    except Exception:
        return ""


def print_youtube() -> None:
    ns = {"a": "http://www.w3.org/2005/Atom", "m": "http://search.yahoo.com/mrss/",
          "yt": "http://www.youtube.com/xml/schemas/2015"}
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=VIDEO_WINDOW_HOURS)
    print(f"\nNEW VIDEOS from Alexei's three channels in the last {VIDEO_WINDOW_HOURS} hours:")
    found = 0
    for name, channel_id in CHANNELS:
        feed = curl(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}")
        try:
            root = ET.fromstring(feed)
        except Exception:
            print(f"\n[FEED FAILED: {name}] report this as a gap.")
            continue
        for entry in root.findall("a:entry", ns):
            published = entry.findtext("a:published", "", ns)
            try:
                when = dt.datetime.fromisoformat(published)
            except ValueError:
                continue
            if when < cutoff:
                continue
            video_id = entry.findtext("yt:videoId", "", ns)
            link = entry.find("a:link", ns)
            url = (link.get("href") if link is not None else None) or f"https://www.youtube.com/watch?v={video_id}"
            if "/shorts/" in url:
                continue
            title = entry.findtext("a:title", "", ns)
            desc = (entry.findtext("m:group/m:description", "", ns) or "").strip()
            transcript = fetch_transcript(video_id)
            found += 1
            print(f"\n--- VIDEO ---\nchannel: {name}\ntitle: {title}\nurl: {url}\npublished: {published}")
            print(f"description: {desc[:1200]}")
            if transcript:
                print(f"transcript (first {TRANSCRIPT_CHARS} chars): {transcript[:TRANSCRIPT_CHARS]}")
            else:
                print("transcript: UNAVAILABLE (summarise from the title and description only, and say less)")
    if not found:
        print("(none)")


# ───────────────────────────────── page builder ─────────────────────────────────

CSS = """
:root{--bg:#faf8f4;--card:#fff;--ink:#1c1b19;--muted:#6b6760;--line:#e7e2d9;--accent:#b4451f;--chip:#f1ece3}
@media(prefers-color-scheme:dark){:root{--bg:#141413;--card:#1d1c1a;--ink:#ece8e1;--muted:#9a958c;--line:#2e2c29;--accent:#f0865c;--chip:#262421}}
*{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
.wrap{max-width:720px;margin:0 auto;padding:0 20px 64px}
header.top{padding:40px 0 18px;border-bottom:1px solid var(--line)}
.kicker{font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:var(--accent);font-weight:600}
h1{font:700 38px/1.1 Georgia,"Times New Roman",serif;margin:6px 0 0;letter-spacing:-.01em}
nav{position:sticky;top:0;background:var(--bg);padding:12px 0;display:flex;gap:8px;flex-wrap:wrap;border-bottom:1px solid var(--line);z-index:2}
nav a{font-size:14px;text-decoration:none;color:var(--ink);background:var(--chip);padding:6px 12px;border-radius:999px}
nav a .n{color:var(--muted);margin-left:4px}
section{padding-top:34px;scroll-margin-top:52px}
h2{font:700 26px/1.2 Georgia,"Times New Roman",serif;margin:0}
.sub{color:var(--muted);font-size:14px;margin:2px 0 14px}
h3{font-size:13px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted);font-weight:600;margin:22px 0 8px}
.item{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:0 0 10px}
.item a.t{font-weight:600;color:var(--ink);text-decoration:none;font-size:17px;line-height:1.35}
.item a.t:hover{color:var(--accent);text-decoration:underline}
.item .t{font-weight:600;font-size:17px;line-height:1.35}
.meta{font-size:13px;color:var(--accent);font-weight:600;margin-top:3px}
.item p{margin:6px 0 0;font-size:15.5px;color:var(--ink)}
.src{font-size:13px;color:var(--muted);margin-top:6px}
.empty,.gap{font-size:15px;color:var(--muted);border:1px dashed var(--line);border-radius:12px;padding:12px 16px;margin:0 0 10px}
.gap{border-style:solid}
footer{margin-top:44px;padding-top:16px;border-top:1px solid var(--line);font-size:13px;color:var(--muted)}
footer a,.list a{color:var(--accent)}
.list{list-style:none;padding:0}.list li{padding:8px 0;border-bottom:1px solid var(--line)}
"""


def esc(value) -> str:
    return html.escape(str(value if value is not None else "").strip(), quote=True)


def safe_url(value) -> str:
    url = str(value or "").strip()
    return url if re.match(r"^https?://[^\s\"'<>]+$", url) else ""


def clean_items(group) -> list[dict]:
    items = group.get("items") if isinstance(group, dict) else None
    return [i for i in (items or []) if isinstance(i, dict) and str(i.get("title", "")).strip()]


def render_item(item: dict) -> str:
    url = safe_url(item.get("url"))
    title = esc(item.get("title"))
    head = f'<a class="t" href="{esc(url)}" rel="noopener">{title}</a>' if url else f'<span class="t">{title}</span>'
    parts = [head]
    if str(item.get("meta") or "").strip():
        parts.append(f'<div class="meta">{esc(item["meta"])}</div>')
    if str(item.get("summary") or "").strip():
        parts.append(f"<p>{esc(item['summary'])}</p>")
    if str(item.get("source") or "").strip():
        parts.append(f'<div class="src">{esc(item["source"])}</div>')
    return '<div class="item">' + "".join(parts) + "</div>"


def render_section(key: str, title: str, sub: str, data, error) -> tuple[str, int, str]:
    """Return (html, item count, first headline)."""
    body: list[str] = []
    count, first = 0, ""
    if data is None:
        body.append(f'<div class="gap">This section did not arrive today ({esc(error)}). '
                    "It is missing, which is different from there being no news.</div>")
    else:
        for group in data["groups"]:
            items = clean_items(group)
            if not items:
                continue
            heading = esc(group.get("heading"))
            if heading:
                body.append(f"<h3>{heading}</h3>")
            for item in items:
                body.append(render_item(item))
                count += 1
                first = first or str(item["title"]).strip()
        if not count:
            body.append('<div class="empty">Nothing new today.</div>')
        gaps = [g for g in (data.get("gaps") or []) if str(g).strip()]
        if gaps:
            body.append('<div class="gap">Not checked today: ' + "; ".join(esc(g) for g in gaps) + "</div>")
    block = f'<section id="{key}"><h2>{esc(title)}</h2><div class="sub">{esc(sub)}</div>{"".join(body)}</section>'
    return block, count, first


def page(title: str, kicker: str, heading: str, nav: str, body: str, footer: str, date_attr: str = "") -> str:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<meta name=\"robots\" content=\"noindex\">"
        f"<title>{esc(title)}</title><style>{CSS}</style></head>"
        f"<body data-date=\"{esc(date_attr)}\"><div class=\"wrap\">"
        f"<header class=\"top\"><div class=\"kicker\">{esc(kicker)}</div><h1>{esc(heading)}</h1></header>"
        f"{nav}{body}<footer>{footer}</footer></div></body></html>"
    )


def build_day(day: dt.date) -> tuple[str, list[tuple[str, int, str]]]:
    blocks, nav, summary = [], [], []
    for key, title, sub in SECTIONS:
        data, error = load_section(day, key)
        block, count, first = render_section(key, title, sub, data, error)
        blocks.append(block)
        label = "–" if data is None else str(count)
        nav.append(f'<a href="#{key}">{esc(title)}<span class="n">{label}</span></a>')
        summary.append((title, -1 if data is None else count, first))
    return "<nav>" + "".join(nav) + "</nav>" + "".join(blocks), summary


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=120)


def live_url(build_id: str) -> tuple[str, bool]:
    """Pick the URL to send and say whether THIS build is confirmed live there."""
    marker = f'data-date="{build_id}"'
    deadline = time.time() + 150
    while True:
        for url in (CUSTOM_URL, FALLBACK_URL):
            if marker in curl(f"{url}?b={int(time.time())}", timeout=15):
                return url, True
        if time.time() > deadline:
            return FALLBACK_URL, False
        time.sleep(10)


def wait_for_sections(day: dt.date, seconds: int = 240) -> None:
    """Section jobs normally finish first; after a wake-from-sleep catch-up they may still be running."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if all((DATA / day.isoformat() / f"{key}.json").is_file() for key, _, _ in SECTIONS):
            return
        time.sleep(10)


def build(publish: bool = True) -> None:
    day = today()
    if publish:
        wait_for_sections(day)
    stamp = dt.datetime.now().strftime("%-I:%M %p").lower()
    long_date = day.strftime("%A, %B %-d, %Y")
    # Unique per build, so a stale copy of today's page never passes the live check.
    build_id = dt.datetime.now().strftime("%Y-%m-%dT%H%M%S")
    body, summary = build_day(day)

    DOCS.joinpath("archive").mkdir(parents=True, exist_ok=True)
    DOCS.joinpath(".nojekyll").write_text("", encoding="utf-8")
    DOCS.joinpath("index.html").write_text(
        page(f"Morning news: {long_date}", "Morning news", long_date, "", body,
             f'Built at {stamp} Eastern. <a href="archive/">Earlier days</a>', build_id),
        encoding="utf-8")
    DOCS.joinpath("archive", f"{day.isoformat()}.html").write_text(
        page(f"Morning news: {long_date}", "Morning news", long_date, "", body,
             f'Built at {stamp} Eastern. <a href="./">Earlier days</a> · <a href="../">Today</a>', day.isoformat()),
        encoding="utf-8")
    days = sorted((p.stem for p in DOCS.joinpath("archive").glob("20*.html")), reverse=True)
    links = "".join(
        f'<li><a href="{d}.html">{esc(dt.date.fromisoformat(d).strftime("%A, %B %-d, %Y"))}</a></li>' for d in days)
    DOCS.joinpath("archive", "index.html").write_text(
        page("Morning news: earlier days", "Morning news", "Earlier days", "",
             f'<ul class="list">{links}</ul>', '<a href="../">Today</a>'),
        encoding="utf-8")

    problems: list[str] = []
    url, confirmed = FALLBACK_URL, False
    if publish:
        git("add", "-A")
        if git("diff", "--cached", "--quiet").returncode != 0:
            commit = git("commit", "-q", "-m", f"Morning news {day.isoformat()}")
            if commit.returncode != 0:
                problems.append("commit failed: " + (commit.stderr or commit.stdout).strip()[:200])
        push = git("push", "-q", "origin", "main")
        if push.returncode != 0:
            problems.append("push to GitHub failed: " + push.stderr.strip()[:200])
        else:
            url, confirmed = live_url(build_id)
            if not confirmed:
                problems.append("the page was pushed but had not gone live after 2.5 minutes; it may be a minute behind")

    # A short, conversational note: the link, plus only what he needs to know
    # about (a section that could not be built, or a publishing problem).
    lines = [f"Good morning, Alexei! {day.strftime('%A')}'s news is ready whenever you are:", url]
    missing = [title for title, count, _ in summary if count < 0]
    if len(missing) == 1:
        lines.append(f"One thing to know: I couldn't put the {missing[0]} section together today, so it shows as missing.")
    elif missing:
        names = ", ".join(missing[:-1]) + f" and {missing[-1]}"
        lines.append(f"One thing to know: I couldn't put the {names} sections together today, so they show as missing.")
    if summary and all(count == 0 for _, count, _ in summary):
        lines.append("It's a quiet one: nothing new in any section.")
    for problem in problems:
        lines.append(f"Problem: {problem}")
    print("\n".join(lines))


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "context":
        print_context(sys.argv[2])
        if sys.argv[2] == "ai":
            print_youtube()
    elif command == "build":
        build(publish="--no-publish" not in sys.argv)
    else:
        sys.exit("usage: mn.py context <ai|local|movies|anime> | build [--no-publish]")
