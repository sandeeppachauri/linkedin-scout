#!/usr/bin/env python3
"""
On-demand LinkedIn job-post hunter (personal use, low volume).

Searches LinkedIn posts from the LAST 24 HOURS for Oracle SOA / OIC / Integration /
Enterprise / Solution Architect hiring posts, scores them against your resume,
drafts a reply for each, and shows a table:  Original post | Reply text | Reply to.

Posts already seen in any earlier run are skipped (tracked in seen_posts.db).
Nothing is ever sent for you - replies are drafts you copy / open as email drafts.

Part of the linkedin-scout plugin. All settings come from a config file:
  --config PATH  >  $LINKEDIN_SCOUT_CONFIG  >  ~/.linkedin-scout/config.json

Usage:
  python job_hunt.py init         # create a starter config from config.example.json
  python job_hunt.py validate     # check the config and print a summary
  python job_hunt.py login        # once, if the saved session expired
  python job_hunt.py run          # run now (--dry-run: do not mark posts as seen)
  python job_hunt.py history      # past runs + how many posts are tracked
  python job_hunt.py reset --yes  # forget everything seen so far
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import os
import random
import shutil
import re
import sqlite3
import sys
import time
import webbrowser
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
EXAMPLE_CONFIG = HERE.parent / "config" / "config.example.json"
DEFAULT_HOME = Path(os.environ.get("LINKEDIN_SCOUT_HOME", Path.home() / ".linkedin-scout")).expanduser()
CONFIG_PATH = Path(os.environ.get("LINKEDIN_SCOUT_CONFIG", DEFAULT_HOME / "config.json")).expanduser()
# Resolved from the config in apply_paths():
DATA_DIR = DEFAULT_HOME
PROFILE_DIR = DEFAULT_HOME / "browser-profile"
WINDOW = timedelta(hours=24)
SEARCH_URL = ("https://www.linkedin.com/search/results/content/?keywords={kw}"
              "&datePosted={dp}&sortBy=%22date_posted%22&origin=FACETED_SEARCH")


def date_filter_for(delta):
    if delta <= timedelta(hours=24):
        return quote('"past-24h"')
    if delta <= timedelta(days=7):
        return quote('"past-week"')
    return quote('"past-month"')

DEFAULT_CONFIG = {
    "queries": [
        '"Oracle SOA" hiring',
        '"Oracle Integration Cloud" hiring',
        'OIC hiring architect',
        '"Integration Architect" hiring',
        '"Enterprise Architect" hiring',
        '"Solution Architect" hiring Oracle',
        '"SOA Architect" hiring',
        'Oracle C2M hiring',
    ],
    "min_score": 3,
    "max_posts_per_query": 40,
    "max_scrolls": 8,
    "resume": "",
    "candidate": {"name": "", "email": ""},
    "pitch": "",
    "window_hours": 24,
    "min_experience_years": 0,
    "drop_unstated_experience": False,
    "throttle": {"page_pause": [1.5, 3.5], "query_pause": [6, 12], "max_queries_per_run": 25},
    "paths": {"data_dir": "", "browser_profile": "", "output_dir": ""},
    "filters": {},
    "reply_template": ("Hi {first_name},\n\nI came across your post about the {role}. {pitch}\n\n"
                       "My closest overlap with your requirement: {skills}.\n\n"
                       "I'd be glad to share my resume and discuss. You can reach me at {email}.\n\n"
                       "Regards,\n{name}"),
}

# ---------------------------------------------------------------- relevance model
# (label, regex, is_core). Only labels that appear in YOUR resume are used for matching.
SKILLS = [
    ("Oracle SOA Suite", r"(?i:oracle\s+soa|soa\s+suite|fusion middleware|\bbpel\b|"
     r"\bsoa\s+(?:administrators?|developers?|consultants?|architects?|leads?|engineers?|integration|osb|11g|12c|14c))", True),
    ("SOA", r"\bSOA\b", False),   # bare 'SOA' is ambiguous (Teamcenter, mining safety...) -> weak signal only
    ("OSB", r"\bOSB\b|(?i:oracle service bus)", True),
    ("OIC", r"\bOIC\b|\bICS\b|(?i:oracle integration)", True),
    ("Oracle Utilities / C2M", r"(?i:\bC2M\b|CC&B|oracle utilities|customer to meter|\bOUAF\b)", True),
    ("WebLogic", r"(?i:weblogic)", False),
    ("Oracle BPM", r"(?i:\bbpm\b)", False),
    ("MuleSoft / WSO2", r"(?i:mulesoft|wso2)", False),
    ("API management", r"(?i:api gateway|api management|apigee|openapi|swagger)", False),
    ("REST/SOAP services", r"(?i:\brest(?:ful)?\b|\bsoap\b|web services)", False),
    ("Integration / middleware", r"(?i:integrations?\b|\bmiddleware\b|\besb\b|\bipaas\b)", False),
    ("Messaging (Kafka/JMS/MQ)", r"(?i:kafka|\bjms\b|rabbitmq|\bmq\b)", False),
    ("OAuth / API security", r"(?i:oauth|saml)", False),
    ("OCI", r"(?i:\boci\b|oracle cloud)", False),
    ("AWS", r"\bAWS\b", False),
    ("Azure", r"(?i:\bazure\b)", False),
    ("Kubernetes / Docker", r"(?i:kubernetes|\bk8s\b|docker)", False),
    ("CI/CD", r"(?i:ci/cd|jenkins|devops)", False),
    ("Java", r"(?i:\bjava\b|j2ee)", False),
    ("PL/SQL / Oracle DB", r"(?i:pl/?sql|oracle (?:database|db))", False),
    ("Python", r"(?i:\bpython\b)", False),
    ("VBCS / ADF", r"(?i:\bvbcs\b|\badf\b)", False),
    ("Oracle Fusion / ERP Cloud", r"(?i:oracle fusion|erp cloud|oracle erp)", False),
    ("Gen AI / MCP", r"(?i:generative ai|gen ?ai|\bllm\b|agentic|\bmcp\b|claude)", False),
    ("TOGAF / Enterprise Architecture", r"(?i:togaf|enterprise architecture)", False),
    ("Pre-sales / RFP", r"(?i:pre-?sales|\brfp\b)", False),
]
TITLES = [
    ("Integration Architect", r"(?i)\bintegrations?\s+(?:solutions?\s+)?architect"),
    ("Enterprise Architect", r"(?i)\benterprise\s+(?:solutions?\s+)?architect"),
    ("Solution Architect", r"(?i)\bsolutions?\s+architect"),
    ("SOA Architect", r"(?i)\b(?:SOA|OSB|OIC|middleware)\s+(?:solutions?\s+)?architect"),
    ("Technical Architect", r"(?i)\b(?:technical|technology)\s+architect"),
]
ROLE_FALLBACK = re.compile(
    r"(?i)\b(?:oracle\s+)?(?:soa|osb|oic|integration)\s+(?:\w+\s+)?"
    r"(?:developer|consultant|lead|administrator|engineer|specialist|manager)\b")
HIRING = re.compile(
    r"(?i)#hiring|\b(?:hiring|we(?:'re| are) looking|looking for|vacanc(?:y|ies)|job opening|openings?|"
    r"requirements?|immediate joiners?|walk-?in|positions?|send (?:your )?(?:cv|resume)|"
    r"share (?:your )?(?:cv|resume)|apply)\b")
NOT_A_JOB = re.compile(
    r"(?i)open to work|#opentowork|seeking (?:new )?(?:opportunit|role)|"
    r"looking for (?:a |an )?(?:new )?(?:job|role|opportunit)|"
    r"\b(?:online|corporate) training\b|\bdemo class\b")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
URL_RE = re.compile(r"https?://[^\s<>\"']+|\b(?:lnkd\.in|bit\.ly|forms\.gle|tinyurl\.com)/[^\s<>\"']+")
LI_INTERNAL = re.compile(r"linkedin\.com/(?:in|company|school|search|feed|hashtag|pulse|posts)\b")

# ---------------------------------------------------------------- browser JS
EXTRACT_JS = r"""
() => {
  // Dec 2026 layout: obfuscated classes, no data-view-name. Each post sits under a hidden <h2>Feed post</h2>.
  const T = (n) => (n ? (n.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const INTERNAL = /linkedin\.com\/(in|company|school|search|feed|hashtag|pulse|posts)\b/;
  const out = [];
  Array.from(document.querySelectorAll('h2')).filter((h) => T(h) === 'Feed post').forEach((h) => {
    const el = h.parentElement;
    const ps = Array.from(el.querySelectorAll('p'));
    const actorA = el.querySelector('a[href*="/in/"], a[href*="/company/"]');
    let rel = '', ti = -1;
    ps.forEach((p, i) => { const t = T(p); if (ti < 0 && /^\d+\s*(mo|yr|m|h|d|w)\b.*•/.test(t)) { rel = t; ti = i; } });
    const head = ps.slice(0, ti < 0 ? 3 : ti).map(T).filter((t) => t && !t.startsWith('•'));
    const name = head[0] || '';
    const headline = head.slice(1).find((t) => t !== name && t.length > 3) || '';
    let com = null, best = 0;
    ps.slice(ti + 1).forEach((p) => { const l = T(p).length; if (l > best) { best = l; com = p; } });
    const text = com ? (com.innerText || T(com)).replace(/…\s*more\s*$/, '').replace(/\n{3,}/g, '\n\n').trim() : '';
    const links = com ? Array.from(com.querySelectorAll('a[href]')).map((a) => a.href).filter((x) => !INTERNAL.test(x)) : [];
    const url = actorA ? actorA.href.split('?')[0] : '';
    out.push({ post_key: url + '|' + text.slice(0, 80), author: name, author_url: url, author_headline: headline,
               text: text, links: links, rel_time: rel });
  });
  return out;
}
"""
EXPAND_JS = """() => { document.querySelectorAll('[data-testid="expandable-text-button"]').forEach((b) => { try { b.click(); } catch (e) {} });
  Array.from(document.querySelectorAll('button')).filter((b) => /^…\\s*more$/.test((b.textContent || '').trim()))
  .forEach((b) => { try { b.click(); } catch (e) {} }); }"""

_UNIT = {"m": timedelta(minutes=1), "h": timedelta(hours=1), "d": timedelta(days=1),
         "w": timedelta(weeks=1), "mo": timedelta(days=30), "yr": timedelta(days=365)}


def parse_age(rel_time):
    m = re.match(r"\s*(\d+)\s*(mo|yr|m|h|d|w)\b", rel_time or "")
    return int(m.group(1)) * _UNIT[m.group(2)] if m else None


def pause(lo=1.5, hi=3.5):
    time.sleep(random.uniform(lo, hi))


# ---------------------------------------------------------------- profile / resume
def _xp(v):
    return Path(os.path.expandvars(str(v))).expanduser()


def validate_config(cfg):
    """Return a list of problems (empty = OK). Kept dependency-free on purpose."""
    errs = []
    def need(key, typ, name=None):
        if not isinstance(cfg.get(key), typ):
            errs.append(f"'{name or key}' must be {typ.__name__ if isinstance(typ, type) else 'a number'}")
    need("queries", list)
    if isinstance(cfg.get("queries"), list) and not all(isinstance(q, str) and q.strip() for q in cfg["queries"]):
        errs.append("'queries' must be a list of non-empty strings")
    if not cfg.get("queries"):
        errs.append("'queries' is empty: add at least one search phrase")
    for k in ("min_score", "max_posts_per_query", "max_scrolls", "min_experience_years"):
        need(k, (int, float), k)
    wh = cfg.get("window_hours")
    if not isinstance(wh, (int, float)) or not (1 <= wh <= 720):
        errs.append("'window_hours' must be a number between 1 and 720 (30 days)")
    need("reply_template", str)
    need("candidate", dict)
    t = cfg.get("throttle") or {}
    for k in ("page_pause", "query_pause"):
        v = t.get(k)
        if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) for x in v) and v[0] <= v[1]):
            errs.append(f"'throttle.{k}' must be [min_seconds, max_seconds]")
    if (t.get("query_pause") or [6])[0] < 3:
        errs.append("'throttle.query_pause' minimum below 3s is not allowed (account safety)")
    if cfg.get("resume") and not _xp(cfg["resume"]).exists():
        errs.append(f"'resume' file not found: {cfg['resume']}")
    for i, sk in enumerate(cfg.get("skills") or []):
        try:
            re.compile(sk["regex"])
            sk["label"]
        except Exception as ex:
            errs.append(f"'skills[{i}]' invalid ({ex})")
    return errs


def apply_paths(cfg):
    global DATA_DIR, PROFILE_DIR, WINDOW, SKILLS, TITLES
    p = cfg.get("paths") or {}
    DATA_DIR = _xp(p["data_dir"]) if p.get("data_dir") else DEFAULT_HOME
    PROFILE_DIR = _xp(p["browser_profile"]) if p.get("browser_profile") else DATA_DIR / "browser-profile"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    WINDOW = timedelta(hours=float(cfg.get("window_hours", 24)))
    if cfg.get("skills"):
        SKILLS = [(s["label"], s["regex"], bool(s.get("core"))) for s in cfg["skills"]]
    if cfg.get("titles"):
        TITLES = [(t["label"], t["regex"]) for t in cfg["titles"]]


def load_config(path=None, quiet=False):
    path = _xp(path) if path else CONFIG_PATH
    if not path.exists():
        sys.exit(f"No config at {path}. Run: python job_hunt.py init   (or pass --config PATH)")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as ex:
        sys.exit(f"Config {path} is not valid JSON: {ex}")
    for k, v in DEFAULT_CONFIG.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k] = {**v, **cfg[k]}
        else:
            cfg.setdefault(k, v)
    errs = validate_config(cfg)
    if errs:
        sys.exit("Config problems in " + str(path) + ":\n  - " + "\n  - ".join(errs))
    apply_paths(cfg)
    if not quiet:
        print(f"Config: {path} | data: {DATA_DIR}")
    return cfg


def read_docx_text(path):
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def load_profile(cfg):
    path = _xp(cfg["resume"]) if cfg.get("resume") else None
    text = read_docx_text(path) if path and path.exists() else ""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    name = cfg["candidate"].get("name") or (lines[0].title() if lines else "")
    m = EMAIL_RE.search(text)
    email = cfg["candidate"].get("email") or (m.group(0) if m else "")
    skills = [(lab, re.compile(rx), core) for lab, rx, core in SKILLS
              if not text or re.search(rx, text)]
    return {"name": name, "email": email, "skills": skills, "resume": path.name if path else "(none)"}


# ---------------------------------------------------------------- analysis
def clean_text(t):
    return re.sub(r"\s*…\s*more\s*$", "", (t or "").strip())


def fingerprint(p):
    t = re.sub(r"[^a-z0-9]+", "", (p.get("text") or "").lower())[:400]
    base = t if len(t) >= 40 else (p.get("author_url", "") + t)
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def reply_targets(p, text):
    t = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text, flags=re.I)
    t = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", t, flags=re.I)
    emails = [e.lower().rstrip(".") for e in EMAIL_RE.findall(t)]
    links = []
    for h in list(p.get("links") or []) + URL_RE.findall(text):
        h = h.rstrip(".,;:)]")
        if h.startswith("mailto:"):
            emails.append(h[7:].split("?")[0].lower())
        elif not LI_INTERNAL.search(h):
            links.append(h)
    seen, out = set(), []
    for kind, vals in (("Email", emails), ("Link", links)):
        for v in vals:
            if v not in seen:
                seen.add(v)
                out.append((kind, v))
    if p.get("author_url"):
        out.append(("LinkedIn DM / comment", p["author_url"]))
    return out


EXP_RE = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|\u2013|\u2014|to)\s*(\d{1,2})\s*\+?)?\s*(?:years?|yrs?|yoe)\b", re.I)


def max_experience_years(text):
    """Highest experience figure stated in the post ('10+ years' -> 10, '8-12 yrs' -> 12); None if none stated."""
    vals = []
    for m in EXP_RE.finditer(text or ""):
        n = max(int(m.group(1)), int(m.group(2) or 0))
        if n <= 40:                       # ignore things like '2026 years'
            vals.append(n)
    return max(vals) if vals else None



# ---------------------------------------------------------------- location / contract filter
def _rx(words):
    return re.compile(r"\b(?:" + "|".join(words) + r")\b", re.I) if words else None


def location_verdict(text, cfg):
    """Return '' if the post passes, else a reason: 'contract' or 'location'."""
    f = cfg.get("filters") or {}
    if f.get("exclude_contract", False):
        rx = _rx(f.get("contract_terms", []))
        ft = _rx(f.get("fulltime_terms", []))
        if rx and rx.search(text) and not (ft and ft.search(text)):
            return "contract"
    allow = _rx(f.get("allowed_locations", []))
    remote = _rx(f.get("remote_terms", []))
    block = _rx(f.get("blocked_locations", []))
    is_remote = bool(remote and remote.search(text))
    has_allowed = bool(allow and allow.search(text))
    has_blocked = bool(block and block.search(text))
    if has_blocked and not (is_remote or has_allowed):
        return "location"
    if f.get("require_allowed_location", True) and not (is_remote or has_allowed):
        known = _rx(f.get("other_known_locations", []))
        if has_blocked or (known and known.search(text)):
            return "location"
    return ""


def analyse(p, profile, cfg):
    text = clean_text(p.get("text"))
    hiring = (p.get("source") == "job") or (bool(HIRING.search(text)) and not NOT_A_JOB.search(text))
    matched = [(lab, core) for lab, rx, core in profile["skills"] if rx.search(text)]
    core = [lab for lab, c in matched if c]
    other = [lab for lab, c in matched if not c]
    title = next((name for name, rx in TITLES if re.search(rx, text)), "")
    score = 3 * len(core) + len(other) + (2 if title else 0)
    ok = hiring and (len(core) >= 1 or (bool(title) and len(other) >= 2)) and score >= cfg["min_score"]
    # Experience filter: the post's stated requirement must reach min_experience_years (10+ counts).
    exp_years, low_exp = max_experience_years(text), False
    min_exp = cfg.get("min_experience_years", 10)
    if ok and min_exp:
        if exp_years is None:
            low_exp = bool(cfg.get("drop_unstated_experience", False))
        else:
            low_exp = exp_years < min_exp
        if low_exp:
            ok = False
    loc_reason = location_verdict(text, cfg) if ok else ""
    if loc_reason:
        ok = False
    role = title
    if not role:
        m = ROLE_FALLBACK.search(text)
        role = m.group(0).strip() if m else (f"{core[0]} opening" if core else "opening")
    first = "" if ("/company/" in p.get("author_url", "") or not p.get("author_url") or p.get("source") == "job") else \
        (re.findall(r"[A-Za-z]{2,}", p.get("author", "")) or [""])[0].capitalize()
    skills = ", ".join((core + other)[:5]) or "integration architecture"
    ctx = {"first_name": first or "Team", "role": role, "pitch": cfg["pitch"], "skills": skills,
           "email": profile["email"], "name": profile["name"]}
    reply = cfg["reply_template"].format_map(type("D", (dict,), {"__missing__": lambda s, k: "{" + k + "}"})(ctx))
    return {"ok": ok, "loc_reason": loc_reason, "low_exp": low_exp, "exp_years": exp_years, "score": score, "role": role, "skills": core + other, "text": text, "reply": reply,
            "reply_to": reply_targets(p, text)}


# ---------------------------------------------------------------- seen store
def open_db(path):
    db = sqlite3.connect(str(path))
    db.execute("""CREATE TABLE IF NOT EXISTS seen(fp TEXT PRIMARY KEY, post_key TEXT, author TEXT, query TEXT,
                  matched INTEGER, score INTEGER, first_seen TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT,
                  scanned INTEGER, already_seen INTEGER, irrelevant INTEGER, matched INTEGER, report TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_seen_key ON seen(post_key)")
    return db


def is_seen(db, fp, post_key):
    return db.execute("SELECT 1 FROM seen WHERE fp=? OR (post_key=? AND post_key<>'') LIMIT 1",
                      (fp, post_key)).fetchone() is not None


# ---------------------------------------------------------------- LinkedIn search
def search_query(page, query, max_posts, max_scrolls, first, page_pause=(1.5, 3.5)):
    from playwright.sync_api import TimeoutError as PWTimeout
    page.goto(SEARCH_URL.format(kw=quote(query), dp=date_filter_for(WINDOW)), wait_until="domcontentloaded")
    pause(3, 5)
    if any(x in page.url for x in ("/login", "/checkpoint", "/authwall", "/uas/")):
        raise RuntimeError("Not logged in / checkpoint hit. Run: python job_hunt.py login")
    try:
        page.wait_for_selector('[data-view-name="feed-full-update"]', timeout=15000)
    except PWTimeout:
        if first:
            (DATA_DIR / "debug_page.html").write_text(page.content(), encoding="utf-8")
        return []
    found, stale = {}, 0
    for i in range(max_scrolls):
        page.evaluate(EXPAND_JS)
        time.sleep(0.6)
        before, older = len(found), False
        for p in page.evaluate(EXTRACT_JS):
            age = parse_age(p["rel_time"])
            if age is None:
                continue
            if age >= WINDOW:          # '1d' means 24-47h -> outside the window
                older = True
                continue
            p["age"] = p["rel_time"].split("•")[0].strip()
            p["posted_approx_utc"] = (datetime.now(timezone.utc) - age).strftime("%Y-%m-%d %H:%M")
            found.setdefault(p["post_key"], p)
        if len(found) >= max_posts:
            break
        stale = stale + 1 if len(found) == before else 0
        if (older and stale >= 1) or stale >= 3:
            break
        page.mouse.wheel(0, random.randint(2500, 4000))
        pause(*page_pause)
        btn = page.query_selector("button:has-text('Show more results')")
        if btn:
            btn.click()
            pause(*page_pause)
    return list(found.values())[:max_posts]


# ---------------------------------------------------------------- reports
def window_label():
    h = WINDOW.total_seconds() / 3600
    return f"{h:g} hours" if h < 48 else f"{h / 24:g} days"


def reply_to_text(items):
    return " | ".join(v for _, v in items)


def write_csv(rows, path):
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Original post", "Reply text", "Reply to (Email ID / Link)", "Author", "Author URL",
                    "Posted (approx UTC)", "Matched skills", "Score", "Query"])
        for r in rows:
            p, a = r["post"], r["a"]
            w.writerow([a["text"], a["reply"], reply_to_text(a["reply_to"]), p.get("author", ""),
                        p.get("author_url", ""), p.get("posted_approx_utc", ""), ", ".join(a["skills"]),
                        a["score"], p.get("query", "")])


def write_html(rows, path, stats, profile):
    e = html.escape
    body = []
    for n, r in enumerate(rows, 1):
        p, a = r["post"], r["a"]
        chips = "".join(f'<span class="chip">{e(s)}</span>' for s in a["skills"])
        targets = []
        for kind, v in a["reply_to"]:
            if kind == "Email":
                href = ("mailto:" + quote(v) + "?subject=" + quote(f"Application: {a['role']} - {profile['name']}")
                        + "&body=" + quote(a["reply"]))
                targets.append(f'<div><b>Email</b> <a href="{e(href)}">{e(v)}</a></div>')
            else:
                targets.append(f'<div><b>{e(kind)}</b> <a href="{e(v)}" target="_blank" rel="noopener">{e(v)}</a></div>')
        author = (f'<a href="{e(p.get("author_url", ""))}" target="_blank" rel="noopener">{e(p.get("author", ""))}</a>'
                  if p.get("author_url") else e(p.get("author", "")))
        body.append(f"""<tr>
<td class="c1"><div class="meta"><b>#{n}</b> {author} &middot; {e(p.get('age', ''))} ago &middot; score {a['score']}</div>
<div class="muted">{e(p.get('author_headline', ''))}</div><div>{chips}</div>
<div class="post">{e(a['text'])}</div></td>
<td class="c2"><div class="reply" id="r{n}">{e(a['reply'])}</div>
<button onclick="navigator.clipboard.writeText(document.getElementById('r{n}').innerText);this.textContent='Copied'">Copy</button></td>
<td class="c3">{''.join(targets)}</td></tr>""")
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>New job posts</title><style>
body{{font:14px/1.45 -apple-system,Segoe UI,sans-serif;margin:24px;color:#1f2328;background:#fafafa}}
h1{{font-size:20px;margin:0 0 4px}} .sub{{color:#57606a;margin-bottom:16px}}
table{{border-collapse:collapse;width:100%;background:#fff}} th,td{{border:1px solid #d0d7de;padding:10px;vertical-align:top;text-align:left}}
th{{background:#f6f8fa;position:sticky;top:0}} .c1{{width:42%}} .c2{{width:33%}} .c3{{width:25%;word-break:break-all}}
.post,.reply{{white-space:pre-wrap;max-height:260px;overflow:auto;margin-top:6px}} .reply{{max-height:none;margin:0 0 8px}}
.meta{{margin-bottom:2px}} .muted{{color:#57606a;font-size:12px}} .chip{{display:inline-block;background:#ddf4ff;color:#0550ae;
border-radius:10px;padding:1px 8px;margin:4px 4px 0 0;font-size:12px}} button{{cursor:pointer}}
</style></head><body><h1>New job posts &mdash; last {e(window_label())}</h1>
<div class="sub">{e(stats)} &middot; matched against {e(profile['resume'])}. Replies are drafts; nothing is sent automatically.</div>
<table><thead><tr><th>Original post</th><th>Reply text</th><th>Reply to (Email ID / Link)</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></body></html>"""
    path.write_text(doc, encoding="utf-8")



# Public mailbox providers: the domain says nothing about the hiring company, so these
# are only de-duplicated on the full address, never on the domain.
FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.in", "yahoo.co.in", "outlook.com", "hotmail.com",
             "live.com", "msn.com", "rediffmail.com", "icloud.com", "me.com", "aol.com", "proton.me",
             "protonmail.com", "zoho.com", "gmx.com", "mail.com", "yandex.com"}


def email_keys(row):
    """Dedupe keys for a post: company domain for corporate emails, full address for free-mail ones."""
    keys = set()
    for kind, v in row["a"]["reply_to"]:
        if kind == "Email" and "@" in v:
            addr = v.strip().lower()
            dom = addr.rsplit("@", 1)[1]
            keys.add(addr if dom in FREE_MAIL else "@" + dom)
    return keys


def dedupe_by_email_domain(rows):
    """Same corporate email domain (e.g. cloudjune.com) = same company/recruiter posting the same job.
    Rows must be sorted best-first; the highest scoring post per domain is kept. Posts with no
    email (link-only) are never dropped. Returns (kept, dropped_count)."""
    taken, kept, dropped = set(), [], 0
    for r in rows:
        keys = email_keys(r)
        if keys and keys & taken:
            dropped += 1
            continue
        taken |= keys
        kept.append(r)
    return kept, dropped

# ---------------------------------------------------------------- commands
def process(posts, query, db, profile, cfg, dry, tally, rows, seen_run):
    for p in posts:
        p["query"] = query
        tally["scanned"] += 1
        fp = fingerprint(p)
        if fp in seen_run or is_seen(db, fp, p.get("post_key", "")):
            tally["seen"] += 1
            continue
        seen_run.add(fp)
        a = analyse(p, profile, cfg)
        if a["ok"]:
            rows.append({"post": p, "a": a})
        elif a.get("low_exp"):
            tally["low_exp"] += 1
        elif a.get("loc_reason"):
            tally["loc_filtered"] = tally.get("loc_filtered", 0) + 1
        else:
            tally["irrelevant"] += 1
        if not dry:
            db.execute("INSERT OR IGNORE INTO seen VALUES(?,?,?,?,?,?,?)",
                       (fp, p.get("post_key", ""), p.get("author", ""), query, int(a["ok"]), a["score"],
                        datetime.now(timezone.utc).isoformat(timespec="seconds")))
    db.commit()


def cmd_run(args):
    cfg = load_config(args.config)
    profile = load_profile(cfg)
    db = open_db(args.db or DATA_DIR / "seen_posts.db")
    out_dir = _xp(args.out_dir or (cfg["paths"].get("output_dir") or DATA_DIR / "runs"))
    out_dir.mkdir(parents=True, exist_ok=True)
    tally = {"scanned": 0, "seen": 0, "irrelevant": 0, "low_exp": 0}
    rows, seen_run, started = [], set(), datetime.now().astimezone()
    print(f"Resume: {profile['resume']} | skills tracked: {len(profile['skills'])} | window: last {window_label()}")

    if args.from_json:
        posts = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        posts = [p for p in posts if (parse_age(p.get("rel_time")) or WINDOW) < WINDOW]
        process(posts, "(from-json)", db, profile, cfg, args.dry_run, tally, rows, seen_run)
    else:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                str(PROFILE_DIR), headless=args.headless, viewport={"width": 1280, "height": 900})
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                thr = cfg["throttle"]
                queries = cfg["queries"][: int(thr.get("max_queries_per_run", 25))]
                if len(queries) < len(cfg["queries"]):
                    print(f"Throttle: running first {len(queries)} of {len(cfg['queries'])} queries.")
                for i, q in enumerate(queries):
                    try:
                        posts = search_query(page, q, cfg["max_posts_per_query"], cfg["max_scrolls"], i == 0,
                                             thr["page_pause"])
                    except Exception as ex:   # login wall, or the browser window was closed mid-run
                        print(f"STOPPED on query {q!r}: {type(ex).__name__}: {str(ex)[:160]}", file=sys.stderr)
                        break
                    before = len(rows)
                    process(posts, q, db, profile, cfg, args.dry_run, tally, rows, seen_run)
                    print(f"[{i + 1}/{len(queries)}] {q}: {len(posts)} posts, {len(rows) - before} new matches")
                    if i + 1 < len(queries):
                        pause(*thr["query_pause"])
            finally:
                ctx.close()
        if tally["scanned"] == 0:
            print("0 posts across all queries. If unexpected, LinkedIn may have changed its page "
                  f"(see {DATA_DIR / 'debug_page.html'}).", file=sys.stderr)

    rows.sort(key=lambda r: -r["a"]["score"])
    rows, dup_domain = dedupe_by_email_domain(rows)
    stats = (f"{started:%d %b %Y %H:%M} | scanned {tally['scanned']} | already seen {tally['seen']} | "
             f"not relevant {tally['irrelevant']} | experience below {cfg.get('min_experience_years', 10)}y {tally['low_exp']} | location/contract filtered {tally.get('loc_filtered', 0)} | same email domain duplicates {dup_domain} | new matches {len(rows)}")
    report = ""
    if rows:
        base = out_dir / f"jobs_{started:%Y%m%d_%H%M%S}"
        write_csv(rows, base.with_suffix(".csv"))
        write_html(rows, base.with_suffix(".html"), stats, profile)
        report = str(base.with_suffix(".html"))
    if not args.dry_run:
        db.execute("INSERT INTO runs(started,scanned,already_seen,irrelevant,matched,report) VALUES(?,?,?,?,?,?)",
                   (started.isoformat(timespec="seconds"), tally["scanned"], tally["seen"],
                    tally["irrelevant"], len(rows), report))
        db.commit()
    print(stats)
    if report:
        print("Report:", report, "\nCSV:   ", report[:-5] + ".csv")
        if not args.no_open:
            webbrowser.open(Path(report).as_uri())
    else:
        print("No new matching posts this time.")


def cmd_login(args):
    load_config(args.config)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(PROFILE_DIR), headless=False,
                                                    viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.linkedin.com/login")
        input("Log in in the browser window (complete any 2FA), then press Enter here... ")
        ctx.close()
    print("Session saved to", PROFILE_DIR)


def cmd_history(args):
    load_config(args.config, quiet=True)
    db = open_db(args.db or DATA_DIR / "seen_posts.db")
    total = db.execute("SELECT COUNT(*), COALESCE(SUM(matched),0) FROM seen").fetchone()
    print(f"Tracked posts: {total[0]} (relevant: {total[1]})")
    for r in db.execute("SELECT started,scanned,already_seen,irrelevant,matched FROM runs ORDER BY id DESC LIMIT 10"):
        print(f"{r[0]} | scanned {r[1]} | seen {r[2]} | not relevant {r[3]} | matched {r[4]}")


def cmd_reset(args):
    if not args.yes:
        sys.exit("This forgets every post seen so far. Re-run with --yes to confirm.")
    load_config(args.config, quiet=True)
    db = open_db(args.db or DATA_DIR / "seen_posts.db")
    db.execute("DELETE FROM seen")
    db.execute("DELETE FROM runs")
    db.commit()
    print("Seen-posts history cleared.")


def cmd_init(args):
    dest = _xp(args.config) if args.config else CONFIG_PATH
    if dest.exists() and not args.yes:
        sys.exit(f"{dest} already exists. Edit it, or re-run with --yes to overwrite.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(EXAMPLE_CONFIG, dest)
    print(f"Created {dest}\nEdit: queries, resume, candidate, pitch, filters. Then run: validate")


def cmd_validate(args):
    cfg = load_config(args.config)
    prof = load_profile(cfg)
    print(f"OK | {len(cfg['queries'])} queries | window {window_label()} | min_score {cfg['min_score']} | "
          f"min_experience {cfg['min_experience_years']}y | resume {prof['resume']} | "
          f"skills from resume {len(prof['skills'])} | browser profile {PROFILE_DIR}")
    if not prof["email"]:
        print("Warning: no candidate email (set candidate.email or a resume with an email).")


def main():
    ap = argparse.ArgumentParser(description="On-demand LinkedIn job-post hunter (last 24h, de-duplicated).")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "login", "history", "reset", "init", "validate"])
    ap.add_argument("--config", help="Config file (default: $LINKEDIN_SCOUT_CONFIG or ~/.linkedin-scout/config.json)")
    ap.add_argument("--dry-run", action="store_true", help="Show matches but do not mark posts as seen")
    ap.add_argument("--no-open", action="store_true", help="Do not open the HTML report")
    ap.add_argument("--headless", action="store_true", help="No visible browser (more likely to be flagged)")
    ap.add_argument("--from-json", help="Analyse a saved results.json instead of browsing (testing)")
    ap.add_argument("--db", help="Override seen-posts DB path")
    ap.add_argument("--out-dir", help="Override report folder")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args()
    {"run": cmd_run, "login": cmd_login, "history": cmd_history, "reset": cmd_reset,
     "init": cmd_init, "validate": cmd_validate}[args.command](args)


if __name__ == "__main__":
    main()
