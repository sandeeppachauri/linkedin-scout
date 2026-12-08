---
description: Find new LinkedIn hiring posts matching your resume and draft replies
argument-hint: "[--dry-run] [--config PATH]"
---
Run: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" job_hunt run --no-open $ARGUMENTS`

Then summarise the printed stats line and open/summarise the HTML report it names: top matches with role, author, score and reply-to target.
Replies are drafts only. Never send a message, email or comment for the user.
If it says "Not logged in / checkpoint hit", tell the user to run /scout-setup step 5 (login) and stop.
