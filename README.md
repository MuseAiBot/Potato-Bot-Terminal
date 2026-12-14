# Potato Bot Terminal

![Potato Bot Terminal](images/potato-bot-terminal.png)

A terminal console for a Potato Chat bot. Not a login as you.

It reads and posts only as the bot, in chats the bot has joined. No personal DMs, no chat history, no acting as your account. Built on the official Bot API at https://www.potato.im/api/bot

## Run the demo first

No token, no network, nothing sent:

```bash
python3 potato.py demo
```

![BotFather setup](images/botfather-setup.png)

## Setup, you do this part yourself

1. Open Potato, search **@BotFather**, send `/newbot`.
2. Send a nick, then a username. BotFather replies with a token.
3. Store it with the hidden prompt. It never echoes and is never printed:

```bash
python3 potato.py setup
python3 potato.py check
```

The token lives at `~/.config/potato-bot-terminal/config.json`, mode 600, outside this project. Never paste it in chat, commit it, or screenshot it. If it ever leaks, revoke it through BotFather and make a new one.

4. Add the bot to your group or channel. For channels, make it an admin with post permission.
5. Get ready-to-paste chat addresses:

```bash
python3 potato.py groups
```

![Chat addresses](images/chat-addresses.png)

## Use it

Mutating commands dry-run by default. Add `--yes` to actually execute.

```bash
python3 potato.py poll
python3 potato.py watch
python3 potato.py send --to channel:12345673 "test"
python3 potato.py send --to channel:12345673 "test" --yes
python3 potato.py photo --to channel:12345673 ./pic.jpg --caption "look" --yes
python3 potato.py console
```

The console starts in DRY mode every time. `/use channel:12345673`, type plain text to preview, `/live on` when you mean it.

More commands: `config`, `chat`, `members`, `admins`, `video`, `audio`, `document`, `forward`, `edit`, `edit-caption`, `delete`, `pin`, `unpin`, `kick`, `kick-soft`, `title`, `description`, `leave`, `webhook`, `alias`, `raw`. Run `python3 potato.py --help`.

## Tato Talk warning

The official docs are Potato-branded. Tato Talk carrying BotFather and this Bot API over is **unverified**, and same-backend is user-reported, not confirmed by the developer. First Tato test: search @BotFather inside the Tato Talk app. If BotFather answers there, this same terminal should be tested with `check` before anything else.

## Limits, plain

- Bot-scoped only. The bot sees messages sent to it and messages in chats it joined, subject to its group privacy setting.
- Updates expire after 24 hours if not polled. There is no history backfill.
- The docs mix two API hosts. Default here is `api.rct2008.com:8443`, with `--host sydney` as the fallback. Which host answers is only proven by a live `check` with your token.
- Fast or bulk messaging risks a system ban. Potato's own FAQ names it, and the appeal is the Feedback button. Sends here are paced by default.
- Secret chats are not reachable. There is no web client and no user-account API behind this.
- Photo limit 2MB, JPEG/PNG/BMP/WEBP. Document, video, and audio up to 50MB. Audio must be mp3. Captions max 200 chars.
- Python 3 standard library only. Nothing to install.

## Tests

```bash
python3 tests/test_potato.py
```

Mock transport only. Tests prove request construction, parsing, dedupe, dry-run, and token redaction. They do not prove the live server answers. That proof is your first `check`.

## License

MIT. See LICENSE.
