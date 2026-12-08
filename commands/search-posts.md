---
description: Search LinkedIn posts by text for a time window, export CSV/JSON
argument-hint: "<query> <duration e.g. 24h | 3d>"
---
Parse $ARGUMENTS into a query and a duration (hours or days). If either is missing, ask.
Run: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" post_search --query "<query>" --hours <h> --days <d> --max-posts 50 --out ~/.linkedin-scout/searches/<slug>`
Report the number of posts saved and the output paths, then summarise the top posts.
