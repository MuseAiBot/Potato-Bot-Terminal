# Contributing

- Python 3 standard library only. No new dependencies.
- Never commit a bot token, config file, or state file.
- Mutating commands must stay dry-run by default.
- Add a mock-transport test for every new method or flag.
- Run `python3 tests/test_potato.py` before opening a pull request.
