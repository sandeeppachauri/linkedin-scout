---
name: linkedin-scout
description: Search LinkedIn posts by keyword and time window, or find recent hiring posts matching the user's resume with draft replies. Use when the user asks to search LinkedIn posts, run a job hunt, or change linkedin-scout config.
---
# linkedin-scout

Config-driven LinkedIn post search using the user's own logged-in browser session (Playwright).

## Files
- Config: `~/.linkedin-scout/config.json` (or `--config PATH` / `$LINKEDIN_SCOUT_CONFIG`). Template: `${CLAUDE_PLUGIN_ROOT}/config/config.example.json`.
- Data (per user, never in the plugin): browser profile, `seen_posts.db`, `runs/` reports, `searches/`.
- Runner: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" <job_hunt|post_search> ...`

## Commands
| Task | Command |
|---|---|
| First-time setup | `/scout-setup` |
| Job hunt | `job_hunt run [--dry-run]` |
| Check config | `job_hunt validate` |
| Run history | `job_hunt history` |
| Post search | `post_search --query "..." --hours N` |

## Config keys
`queries`, `window_hours` (1-720), `min_score`, `max_posts_per_query`, `max_scrolls`, `min_experience_years`, `resume`, `candidate{name,email}`, `pitch`, `reply_template` ({first_name} {role} {pitch} {skills} {email} {name}), `throttle{page_pause,query_pause,max_queries_per_run}`, `paths{data_dir,browser_profile,output_dir}`, `filters{...}`, optional `skills`/`titles` overrides.
After editing config, always run `job_hunt validate`.

## Rules
- Drafts only: never send a DM, email or comment.
- Never handle the user's LinkedIn password; login is done by the user in the browser window.
- Do not lower throttle below the validated limits or raise volume to get "more results".
- On "checkpoint" / login wall: stop and ask the user to log in again.
