---
description: One-time setup for linkedin-scout - install, create config, log in to LinkedIn
---
Set up linkedin-scout for this user. Run each step in the user's terminal and check it before moving on.

1. Tell the user, before anything else: this tool automates their own LinkedIn session. LinkedIn's terms prohibit automated access and the account can be restricted. Keep volumes low; run only on demand. Continue only if they agree.
2. Create the config: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" job_hunt init` (first run also installs Python deps and Chromium).
3. Ask for: search phrases, time window in hours, resume path (.docx), name, email, a short pitch, location/contract preferences. Write them into `~/.linkedin-scout/config.json`. Do not invent values.
4. Validate: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" job_hunt validate`. Fix any listed problem.
5. Log in: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" job_hunt login`. The user signs in in the browser window and presses Enter. Never ask for or type their password.
