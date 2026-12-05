# Gmail OTP Bot

A private Telegram bot that gives you unlimited throwaway email addresses
(`name+tag@gmail.com`) and forwards the one-time codes and verification links
that arrive there straight to your chat.

Everything is button driven: after `/start` a colourful keyboard sits under the
message box, and every message the bot sends carries its own action buttons.

## Features

| Button | What it does |
| --- | --- |
| 🟢 **➕ New Email** | Create an address with a random or a custom name |
| 🔵 **📋 My Emails** | List active addresses, tap one to copy it |
| 🔵 **📥 Inbox** | Last 10 mails, one-tap **copy OTP**, open any mail again |
| 🔴 **🗑 Delete Email** | Remove an address (asks for confirmation) |
| 🔐 **2FA Code** | Generate a time-based Authenticator code from a setup key |
| **ℹ️ Help** | How it works plus live counters |

Every forwarded mail shows the sender, subject and the extracted code, with
**Copy OTP** and **Open link** buttons. Button colours need a recent Telegram
client; older clients show the default style.

Reliability details:

- Codes such as `439-729` or `1234 5678` are recognised; colours in HTML styles
  and years are never mistaken for codes.
- If Telegram cannot be reached, the mail stays queued and is resent
  automatically (every minute and on restart) instead of being lost.
- Only `OWNER_ID` can use the bot; everyone else is ignored.
- Mail is read with `mark_seen=False`, so your Gmail read state is untouched.
  Only INBOX is watched (not Spam).

### Authenticator codes

Tap **🔐 2FA কোড**, choose **Authenticator key যোগ করুন**, and send the Base32
setup key from your authenticator app. The bot validates and encrypts the key in
SQLite using a separate, permission-restricted local key file. It then shows the
current six-digit TOTP code, which you can refresh or remove. Only the configured
`OWNER_ID` can access this feature. The bot deletes the setup-key message when
Telegram allows it; otherwise, delete it manually. Back up
`/data/gmail-otp-bot/bot.db.totp.key` alongside the database to restore saved keys.

## Setup

1. **Telegram**: create a bot with [@BotFather](https://t.me/BotFather) and copy
   the token. Get your numeric id from [@userinfobot](https://t.me/userinfobot),
   then send your bot a first message (`/start`) so it is allowed to write to you.
2. **Gmail**: turn on 2-Step Verification, create an
   [App Password](https://myaccount.google.com/apppasswords), and enable IMAP
   (Settings → Forwarding and POP/IMAP).
3. **Configure**: copy `.env.example` to `.env` and fill it in. `bot.py` loads
   it automatically; real environment variables win over the file. `.env` is
   gitignored, never commit it.
4. **Run**: `pip install -r requirements.txt && python bot.py`

| Variable | Required | Default |
| --- | --- | --- |
| `BOT_TOKEN` | yes | |
| `OWNER_ID` | yes | |
| `GMAIL_USER` | yes | |
| `GMAIL_APP_PASSWORD` | yes | |
| `POLL_SECONDS` | no | `10` |
| `DB_PATH` | no | `data/bot.db` |
| `IMAP_HOST` | no | `imap.gmail.com` |

### Docker

```
docker build -t gmail-otp-bot .
docker run -d --restart unless-stopped --env-file .env -v otpbot-data:/app/data gmail-otp-bot
```

Keep `/app/data` on a persistent volume so addresses and history survive
restarts. Run **one** instance per bot token, otherwise Telegram answers with
`409 Conflict`.

## Project layout

```
bot.py            entry point
otpbot/
  config.py       settings from the environment / .env
  db.py           SQLite storage and migrations
  extract.py      OTP and link extraction
  keyboards.py    reply and inline keyboards (colours, copy buttons)
  views.py        message texts
  handlers.py     button and callback handlers
  notify.py       sends a stored mail to Telegram
  mail.py         IMAP worker with delivery retries
  app.py          wiring and startup
tests/            offline end-to-end tests
```

## Tests

```
python -m unittest discover -s tests -v
```

Telegram and IMAP are replaced by fakes, so the suite runs offline without
credentials and never touches `data/`.
