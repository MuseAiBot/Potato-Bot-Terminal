# Security

The bot token is the whole account for the bot. Treat it like a password.

- Stored outside this repo at `~/.config/potato-bot-terminal/config.json`, mode 600.
- Never accepted as a command-line argument, never printed, redacted from errors.
- Potato's API design puts the token in the URL path, so the API host can see it
  in request logs. That is unavoidable with this API.
- If a token leaks anywhere, revoke it through @BotFather immediately and issue
  a new one. Do not reuse a leaked token.
- Report security issues privately through GitHub private vulnerability reporting
  on this repository. Do not open a public issue containing a token.
