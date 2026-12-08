#!/usr/bin/env python3
"""
LinkedIn post search by text + duration (personal use, low volume).

Uses Playwright with a persistent browser profile. You log in manually once
(--login); the script never handles your password.

Usage:
  python li_post_search.py --login
  python li_post_search.py --query "OIC gen3" --days 7
  python li_post_search.py --query "Oracle SOA" --hours 36 --max-posts 100 --out results
"""
import argparse
import csv
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# Same browser session as job_hunt.py. Override with --profile or $LINKEDIN_SCOUT_PROFILE.
DATA_DIR = Path(os.environ.get("LINKEDIN_SCOUT_HOME", Path.home() / ".linkedin-scout")).expanduser()
PROFILE_DIR = Path(os.environ.get("LINKEDIN_SCOUT_PROFILE", DATA_DIR / "browser-profile")).expanduser()
SEARCH_URL = "https://www.linkedin.com/search/results/content/?keywords={kw}&datePosted={dp}&sortBy=%22date_posted%22&origin=FACETED_SEARCH"

# JS run in the page. LinkedIn's new DOM has obfuscated class names but stable
# data-view-name attributes, so we anchor on those.
EXTRACT_JS = r"""
() => {
  const REL = /^\s*(\d+)\s*(mo|yr|m|h|d|w)\b/;
  const T = (n) => (n ? (n.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const out = [];
  document.querySelectorAll('[data-view-name="feed-full-update"]').forEach((el) => {
    const keyEl = el.firstElementChild;
    const key = (keyEl && keyEl.getAttribute('componentkey')) || '';
    const actor = el.querySelector('[data-view-name="feed-actor"]');
    const commentary = el.querySelector('[data-view-name="feed-commentary"]');
    const ps = Array.from(el.querySelectorAll('p'));
    let relTime = '', headline = '';
    for (const p of ps) {
      if (commentary && commentary.contains(p)) break;
      const t = T(p);
      if (!t) continue;
      if (!relTime && /^\s*\d+\s*(mo|yr|m|h|d|w)\b.*•/.test(t)) { relTime = t; continue; }
      if (!headline && actor && !actor.contains(p) && !t.startsWith('•') &&
          !/^(Follow|Feed post|Promoted)/.test(t) && t.length > 3) headline = t;
    }
    let comments = '';
    el.querySelectorAll('button, span, p').forEach((n) => {
      const t = T(n);
      if (!comments && /^\d[\d,]*\s+comments?$/i.test(t)) comments = t;
    });
    const likers = el.querySelector('[data-view-name="view-likers"]');
    const text = commentary ? ((commentary.innerText || T(commentary)).replace(/\n{3,}/g, '\n\n').trim()) : '';
    out.push({
      post_key: key || (T(actor) + '|' + text.slice(0, 60)),
      author: actor ? T(actor.querySelector('p') || actor) : '',
      author_url: actor && actor.href ? actor.href.split('?')[0] : '',
      author_headline: headline,
      text: text,
      reactions: likers ? T(likers.querySelector('div') || likers) : '',
      comments: comments,
      rel_time: relTime,
    });
  });
  return out;
}
"""


_UNIT = {"m": timedelta(minutes=1), "h": timedelta(hours=1), "d": timedelta(days=1),
         "w": timedelta(weeks=1), "mo": timedelta(days=30), "yr": timedelta(days=365)}


def parse_age(rel_time: str):
    """'4m • ...' / '2d' / '1w' / '3mo' -> timedelta (LinkedIn rounds down)."""
    m = re.match(r"\s*(\d+)\s*(mo|yr|m|h|d|w)\b", rel_time or "")
    return int(m.group(1)) * _UNIT[m.group(2)] if m else None


def date_filter_for(delta: timedelta) -> str:
    """Nearest LinkedIn server-side filter that covers the window."""
    if delta <= timedelta(hours=24):
        return '"past-24h"'
    if delta <= timedelta(days=7):
        return '"past-week"'
    return '"past-month"'


def human_pause(lo=1.5, hi=3.5):
    time.sleep(random.uniform(lo, hi))


def do_login(ctx):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://www.linkedin.com/login")
    input("Log in in the browser window (complete any 2FA), then press Enter here... ")
    print("Session saved to", PROFILE_DIR)


def is_logged_in(page) -> bool:
    url = page.url
    return not any(x in url for x in ("/login", "/checkpoint", "/authwall", "/uas/"))


def search(ctx, query: str, delta: timedelta, max_posts: int, max_scrolls: int):
    cutoff = datetime.now(timezone.utc) - delta
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    url = SEARCH_URL.format(kw=quote(query), dp=quote(date_filter_for(delta)))
    page.goto(url, wait_until="domcontentloaded")
    human_pause(3, 5)

    if not is_logged_in(page):
        sys.exit("Not logged in / checkpoint hit. Run with --login first (or solve the checkpoint in the browser).")

    try:
        page.wait_for_selector('[data-view-name="feed-full-update"]', timeout=20000)
    except PWTimeout:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "debug_page.html").write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(DATA_DIR / "debug.png"), full_page=False)
        print("URL:", page.url, "| TITLE:", page.title(), file=sys.stderr)
        print("Saved debug_page.html and debug.png", file=sys.stderr)
        sys.exit("No posts found (no results, or LinkedIn changed its DOM / showed a challenge).")

    results = {}
    stale_rounds = 0
    for i in range(max_scrolls):
        batch = page.evaluate(EXTRACT_JS)
        before = len(results)
        older_seen = False
        for p in batch:
            age = parse_age(p["rel_time"])
            if age is None:
                continue  # promoted / undated item
            if age > delta:
                older_seen = True
                continue
            p["posted_approx_utc"] = (datetime.now(timezone.utc) - age).strftime("%Y-%m-%d %H:%M")
            p["age"] = p["rel_time"].split("•")[0].strip()
            results.setdefault(p["post_key"], p)

        print(f"scroll {i + 1}: {len(results)} posts in window", file=sys.stderr)
        if len(results) >= max_posts:
            break
        # Results are sorted by date: once posts older than the cutoff show up
        # and nothing new arrives, we are done.
        stale_rounds = stale_rounds + 1 if len(results) == before else 0
        if older_seen and stale_rounds >= 1:
            break
        if stale_rounds >= 3:
            break

        page.mouse.wheel(0, random.randint(2500, 4000))
        human_pause()
        # "Show more results" button, if present
        btn = page.query_selector("button.scaled-height-button:has-text('Show more results'), button:has-text('Show more results')")
        if btn:
            btn.click()
            human_pause()

    posts = sorted(results.values(), key=lambda p: parse_age(p["rel_time"]) or timedelta(0))
    return posts[:max_posts]


def save(posts, out_base: str):
    base = Path(out_base)
    base.parent.mkdir(parents=True, exist_ok=True)
    json_path, csv_path = base.with_suffix(".json"), base.with_suffix(".csv")
    json_path.write_text(json.dumps(posts, indent=2, ensure_ascii=False), encoding="utf-8")
    fields = ["posted_approx_utc", "age", "author", "author_headline", "author_url",
              "text", "reactions", "comments", "post_key"]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(posts)
    print(f"Saved {len(posts)} posts -> {json_path}, {csv_path}")


def main():
    ap = argparse.ArgumentParser(description="Search LinkedIn posts by text for a time window.")
    ap.add_argument("--login", action="store_true", help="Open browser to log in once; session is persisted")
    ap.add_argument("--query", help="Search text, e.g. 'OIC gen3'")
    ap.add_argument("--days", type=float, default=0, help="Look-back window in days")
    ap.add_argument("--hours", type=float, default=0, help="Look-back window in hours (added to --days)")
    ap.add_argument("--max-posts", type=int, default=50)
    ap.add_argument("--max-scrolls", type=int, default=25, help="Hard cap on scrolls (keeps volume low)")
    ap.add_argument("--out", default="linkedin_posts", help="Output base name (no extension)")
    ap.add_argument("--headless", action="store_true", help="Run without a visible window (more likely to be flagged)")
    ap.add_argument("--profile", help="Browser profile folder (default: ~/.linkedin-scout/browser-profile)")
    args = ap.parse_args()
    global PROFILE_DIR
    if args.profile:
        PROFILE_DIR = Path(args.profile).expanduser()
    if args.max_scrolls > 40:
        ap.error("--max-scrolls above 40 is not allowed (account safety)")

    delta = timedelta(days=args.days, hours=args.hours)
    if not args.login and (not args.query or delta <= timedelta(0)):
        ap.error("--query and a duration (--days/--hours) are required")

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=args.headless and not args.login,
            viewport={"width": 1280, "height": 900},
        )
        try:
            if args.login:
                do_login(ctx)
            else:
                posts = search(ctx, args.query, delta, args.max_posts, args.max_scrolls)
                save(posts, args.out)
        finally:
            ctx.close()


if __name__ == "__main__":
    main()
