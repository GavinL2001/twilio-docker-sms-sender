# twilio-docker-sms-sender

Send SMS messages to groups of people via Twilio, from a web interface running in Docker. No JavaScript.

## Features
- Password-protected, with the password stored as a salted hash
- Multiple groups, filled by typing numbers or importing a CSV
- Reusable message templates
- Review screen before sending, and a status for each number

## Requirements
- Docker with Docker Compose
- A Twilio account with an SMS-capable number or a Messaging Service

## Configure
```bash
git clone https://github.com/GavinL2001/twilio-docker-sms-sender.git
cd twilio-docker-sms-sender
cp .env.example .env
```
Edit `.env`. The Account SID and auth token are on the Twilio Console home page.

| Variable | Required | Description |
|---|---|---|
| `TWILIO_ACCOUNT_SID` | Yes | Account SID (starts with `AC`) |
| `TWILIO_AUTH_TOKEN` | Yes | Auth token |
| `TWILIO_FROM_NUMBER` | One of these two | Sending number, such as `+15551234567` |
| `TWILIO_MESSAGING_SERVICE_SID` | One of these two | Messaging Service SID (starts with `MG`). Used if both are set |
| `DEFAULT_COUNTRY_CODE` | No | Added to numbers without `+`. Default `1` |
| `COOKIE_SECURE` | No | Set to `1` only when you use HTTPS. Default `0` |

Keep `.env` private. It is listed in `.gitignore`.

## Start
```bash
docker compose up -d --build
```
Open `http://localhost:8080`, or `http://SERVER-ADDRESS:8080` from another device. To use a different port, change `8080:8000` in `docker-compose.yml`.

On the first visit, enter your Twilio auth token and choose a password of at least 10 characters. Then log in.

## Use
1. **Add a group:** give it a name, then type numbers (one per line) or choose a CSV. A column headed `phone`, `mobile`, `cell` or `number` is used if present. Otherwise every cell is checked.
2. **Write a message:** open the group and type it, or pick a template and select **Load**.
3. **Save a template:** enter a name and select **Save as template**. Reusing a name updates it. Templates are shared by all groups.
4. **Send:** select **Review and send**, check the counts, then confirm.

Each person gets an individual text. "Accepted" means Twilio took the message, not that it was delivered; check the Twilio logs for delivery.

## Phone number format
With the default `DEFAULT_COUNTRY_CODE=1` (US and Canada), all of these are saved as `+17135550142`:

`713-555-0142`, `(713) 555-0142`, `713.555.0142`, `7135550142`, `1 713 555 0142`, `+17135550142`

- **Other countries:** start with `+` and the country code, such as `+44 20 7946 0958`. Leave out the domestic `(0)`.
- **Typing numbers:** put one per line, or separate them with commas or semicolons.
- **Skipped entries:** anything with letters or extensions (`x123`), or with the wrong number of digits. The app reports how many were skipped.
- **Duplicates:** a number is added to a group only once, even if typed in different ways.
- **Validity:** only the format is checked, not whether the number exists or can receive texts.

### CSV files
Save the file as CSV (not `.xlsx`), under 1 MB. A column headed `phone`, `mobile`, `cell` or `number` is used if present (the first match). Otherwise every cell is checked, so remove other columns containing long numbers, such as IDs.

```csv
name,phone
Alex,713-555-0142
Sam,+44 20 7946 0958
```

If you change `DEFAULT_COUNTRY_CODE`, numbers without `+` have leading zeros removed and that code added. Numbers already saved are not changed.

## Manage
| Task | Command |
|---|---|
| View logs | `docker compose logs -f` |
| Stop | `docker compose down` |
| Update | `git pull && docker compose up -d --build` |
| Apply `.env` changes | `docker compose up -d` |
| Back up data | `docker compose cp web:/data ./backup` (stop sending first) |

Data lives in the `data` volume. `docker compose down -v` **deletes it**.

To reset the password, run this and then visit the site again:
```bash
docker compose exec web python -c "import sqlite3;sqlite3.connect('/data/app.db',isolation_level=None).execute('delete from admin')"
```

## Before real use
- Outside a trusted network, put the app behind an HTTPS reverse proxy or a VPN.
- US local numbers need A2P 10DLC registration; toll-free numbers need verification.
- Only text people who have agreed to receive messages.
- Twilio trial accounts can only send to verified numbers.
- If the container restarts during a send, unfinished numbers are marked interrupted and are not resent automatically.
