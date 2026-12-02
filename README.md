# Gmail OTP Bot

Telegram bot that creates temporary Gmail plus-address emails (`name+tag@gmail.com`) and forwards OTPs/verification links to you.

## Setup
1. Google Account: enable 2-Step Verification, create an App Password.
2. Gmail Settings > Forwarding and POP/IMAP: enable IMAP.
3. Copy `.env.example` to `.env` and fill in your values; `bot.py` loads that file automatically, and real host environment variables take precedence over it. `.env` is gitignored, so never commit it.
4. Run: `pip install -r requirements.txt && python bot.py` (or build the Dockerfile).

Keep `data/` on a persistent disk so aliases survive restarts.

## Tests
`python -m unittest discover -s tests -v`

Telegram and IMAP are stubbed, so the suite runs offline without credentials and does not touch `data/`.

## Commands
- `/new [tag]` create email (random tag if omitted)
- `/list` active emails
- `/inbox` last 10 mails
- `/delete <number|tag|address>` remove

Only `OWNER_ID` can use the bot. Spam-folder mails are not read (INBOX only).
