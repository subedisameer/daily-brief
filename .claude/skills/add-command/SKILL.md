---
name: add-command
description: Add, rename or remove a Daily Brief Telegram bot command (such as /tech) in every place that lists it.
---

# Change a Telegram command

A command is listed in several places. Update all of them:

1. `worker/worker.js`: the `COMMANDS` set, the `HELP` text, and the `setMyCommands` list in `setup()`.
2. `telegram_commands.py`: the `HELP` text (same as the worker's), the "Commands:" line in the docstring at the top, and one of:
   - `EDITION_FOR` if it shows a whole brief (value: an edition `id` from `sources.json`)
   - `SECTION_FOR` if it shows one section (value: how that section's title starts in `sources.json`)
   - `KNOWN` and `replies_for()` if it needs its own reply
3. `README.md`: the table under "Telegram bot".

Then run `python -m pytest tests/test_commands.py`. It fails if any of these lists disagree.

Finish by telling the user that the change goes live only after merging to `main`, running `npx wrangler deploy`
in `worker/`, and opening the worker's `/setup` link once to refresh the bot's menu. Don't deploy unless asked,
and never ask for or print the bot token or webhook secret.
