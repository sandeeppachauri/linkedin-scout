# linkedin-scout

A Claude plugin that searches LinkedIn posts by **text + time window** and finds **hiring posts that match your resume**, with a **draft reply** for each match. Everything is driven by one config file; no personal data lives in the code.

> ⚠️ **Read before use.** This tool automates *your own* logged-in LinkedIn session. LinkedIn's User Agreement prohibits automated access, and your account can be restricted. Run it **on demand, at low volume**. It never sends messages, comments or emails, and never handles your password. You use it at your own risk.

---

## What it does

| Feature | Details |
|---|---|
| Post search | Search LinkedIn posts by keyword for the last N hours/days; export CSV + JSON |
| Job hunt | Runs a list of search queries, scores each post against skills found in your resume, drafts a reply |
| De-duplication | Remembers every post seen (SQLite); later runs show only new posts. Also collapses posts from the same corporate email domain |
| Filters | Minimum experience, contract vs full-time, allowed / blocked locations, remote |
| Reports | HTML table (Original post / Reply text / Reply to) + CSV per run |
| Safety | Validated throttle limits, page caps, visible browser by default, drafts only |

## How it works

```
config.json ──► validate ──► Playwright (your browser profile, logged in once)
                                   │
                    LinkedIn content search (per query, date-filtered)
                                   │
                    extract posts ──► window filter ──► skip already-seen (seen_posts.db)
                                   │
            score vs resume skills ─► hiring? experience? location/contract filters
                                   │
                    draft reply from template ──► dedupe by email domain
                                   │
                       runs/jobs_<timestamp>.html + .csv
```

- **Login**: you sign in once in a real Chromium window; the session is saved in a browser-profile folder and reused.
- **Scoring**: only skills that appear in *your* resume count. Core skills score 3, others 1, a matching job title +2. Posts below `min_score` are dropped.
- **Reply targets**: emails and external links in the post, plus the author's LinkedIn profile.

## Requirements

- macOS or Linux with Python 3.9+
- ~300 MB disk for Chromium (installed automatically on first run)
- A LinkedIn account

## Setup

### Option A – as a Claude plugin
1. Add this folder (or the packaged `linkedin-scout.plugin`) as a plugin in Claude.
2. In a chat, run `/linkedin-scout:scout-setup` and follow the steps.

> The scripts must run **on the machine with the browser** (your laptop). In Claude desktop, Claude runs them on your computer through a local shell tool such as Desktop Commander; in Claude Code on your laptop they run directly.

### Option B – manual (terminal)
```bash
git clone https://github.com/sandeeppachauri/linkedin-scout.git && cd linkedin-scout

# 1. Create your config (first run also creates a venv + installs Playwright/Chromium)
bash scripts/run.sh job_hunt init

# 2. Edit ~/.linkedin-scout/config.json  (queries, resume, candidate, pitch, filters)

# 3. Check it
bash scripts/run.sh job_hunt validate

# 4. Log in once (sign in + 2FA in the browser window, then press Enter)
bash scripts/run.sh job_hunt login
```

## Usage

| Task | Terminal | Claude slash command |
|---|---|---|
| Job hunt | `bash scripts/run.sh job_hunt run` | `/linkedin-scout:job-hunt` |
| Dry run (don't mark as seen) | `... job_hunt run --dry-run` | `/linkedin-scout:job-hunt --dry-run` |
| Post search | `bash scripts/run.sh post_search --query "OIC gen3" --days 3` | `/linkedin-scout:search-posts "OIC gen3" 3d` |
| Validate config | `... job_hunt validate` | – |
| Run history | `... job_hunt history` | – |
| Forget seen posts | `... job_hunt reset --yes` | – |
| Use another config | add `--config path/to/config.json` | – |

Keep the browser window open until a run finishes; closing it stops the run.

## Configuration

Default location: `~/.linkedin-scout/config.json`
Override order: `--config PATH` › `$LINKEDIN_SCOUT_CONFIG` › default. Template: [`config/config.example.json`](config/config.example.json).

| Key | Purpose | Default |
|---|---|---|
| `queries` | Search phrases (LinkedIn syntax: quotes, OR) | – (required) |
| `window_hours` | Look-back window, 1–720 | 24 |
| `min_score` | Minimum relevance score | 3 |
| `max_posts_per_query` / `max_scrolls` | Volume caps per query | 40 / 8 |
| `min_experience_years` | Drop posts asking for less (0 = off) | 0 |
| `drop_unstated_experience` | Drop posts that state no experience | false |
| `resume` | Path to your `.docx` resume | – |
| `candidate.name` / `.email` | Used in replies (read from resume if empty) | – |
| `pitch` | 1–2 sentences inserted in every reply | – |
| `reply_template` | Placeholders: `{first_name} {role} {pitch} {skills} {email} {name}` | built-in |
| `throttle.page_pause` | Seconds between scrolls `[min, max]` | [1.5, 3.5] |
| `throttle.query_pause` | Seconds between queries `[min, max]`, min ≥ 3 | [6, 12] |
| `throttle.max_queries_per_run` | Cap on queries per run | 25 |
| `paths.data_dir` | Where DB / debug files go | `~/.linkedin-scout` |
| `paths.browser_profile` | Saved login session folder | `<data_dir>/browser-profile` |
| `paths.output_dir` | Where reports go | `<data_dir>/runs` |
| `filters.*` | `exclude_contract`, `contract_terms`, `fulltime_terms`, `remote_terms`, `allowed_locations`, `blocked_locations`, `other_known_locations`, `require_allowed_location` | off |
| `skills` / `titles` | Optional override of the built-in skill and title lists: `[{"label","regex","core"}]` | built-in (Oracle/integration) |

## Project layout

```
linkedin-scout/
├── .claude-plugin/plugin.json      # plugin manifest
├── commands/                       # slash commands
│   ├── scout-setup.md
│   ├── job-hunt.md
│   └── search-posts.md
├── skills/linkedin-scout/SKILL.md  # how Claude should use the tool
├── scripts/
│   ├── run.sh                      # bootstraps venv, then runs a script
│   ├── job_hunt.py                 # job hunt CLI (init/validate/login/run/history/reset)
│   └── post_search.py              # plain post search CLI
├── config/config.example.json      # config template
├── requirements.txt
└── README.md
```

Per-user data (never committed): `~/.linkedin-scout/` → `config.json`, `.venv/`, `browser-profile/`, `seen_posts.db`, `runs/`, `searches/`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Config problems in ...` | Fix the listed keys, re-run `validate` |
| `Not logged in / checkpoint hit` | Run `job_hunt login` and complete any verification in the browser |
| `TargetClosedError` | The browser window was closed mid-run; re-run and leave it open |
| `0 posts across all queries` | LinkedIn may have changed its page; check `debug_page.html` in the data dir |
| Slash command can't find files | Scripts must run on the machine with your browser and config |

## Limitations

- Relies on LinkedIn's page structure; layout changes can break extraction.
- Post times are approximate (LinkedIn shows "3h", "1d").
- Reads `.docx` resumes only.
- The LinkedIn Jobs tab is not searched yet (posts only).

## Contributing

Never commit `config.json`, resumes, `seen_posts.db`, browser profiles or run reports — see `.gitignore`.
