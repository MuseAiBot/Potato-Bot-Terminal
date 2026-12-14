# Usage

First run, in order:

```bash
python3 potato.py demo
python3 potato.py setup
python3 potato.py check
python3 potato.py groups
python3 potato.py poll
python3 potato.py send --to channel:YOUR_ID "test"
python3 potato.py send --to channel:YOUR_ID "test" --yes
python3 potato.py console
```

Rules that keep you safe:

- No `--yes`, nothing sends. Dry-run is the default for every mutating command.
- The console starts in DRY mode. `/live on` is per session only.
- Token is never a command-line argument. Setup prompt or `POTATO_BOT_TOKEN` env only.
- Poll at least once a day. Updates older than 24 hours are gone.
- If `check` fails on the default host, try `python3 potato.py check --host sydney`.
