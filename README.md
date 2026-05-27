# SplitBot — Telegram Payment Splitter

Track shared expenses in a Telegram group or private chat and calculate the optimal payments to settle up.

## Features

- Add expenses with one command — split equally among everyone or specific people
- Works in **group chats** (members auto-register) and **private chats** (manually name people)
- Calculates the **minimum number of transactions** to zero all balances
- Persists data across restarts via SQLite
- Always-on deployment on Railway

---

## Setup

### Step 1 — Create your Telegram bot

1. Open Telegram and search for **@BotFather**
2. Send `/newbot` and follow the prompts
3. Copy the **bot token** (looks like `123456:ABC-DEF1234...`)
4. Optional: send `/setprivacy` → select your bot → choose **Disable** so it can read group messages

### Step 2 — Run locally (for testing)

```bash
git clone https://github.com/winterelff/telegram-split-bot.git
cd telegram-split-bot

python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate

pip install -r requirements.txt

cp .env.example .env
# Edit .env and paste your BOT_TOKEN

python bot.py
```

The bot is now running. Open Telegram and test it.

### Step 3 — Deploy to Railway (always-on)

1. Push this repo to your GitHub (already done if you forked)
2. Go to [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub repo**
3. Select `telegram-split-bot`
4. Click **Add Variable** and add:
   - `BOT_TOKEN` = your token from BotFather
   - `DATABASE_PATH` = `/data/splitbot.db`
5. Add a persistent volume:
   - Go to your service → **Volumes** tab → **Add Volume**
   - Mount path: `/data`
6. Click **Deploy** — Railway will start the worker automatically

Your bot is now live 24/7.

---

## Commands

### In a Group Chat

Add the bot to your group, then everyone sends `/start` to register.

| Command | What it does |
|---|---|
| `/start` | Join the pool & see all commands |
| `/add 45.50 pizza` | You paid $45.50, split equally with **everyone** |
| `/add 30 drinks @alice @bob` | You paid $30, split with alice + bob (+ you) |
| `/balances` | Show each person's net balance |
| `/history` | Last 20 expenses |
| `/settle` | Optimal payment instructions |
| `/clear` | Wipe all data (requires `/clear confirm`) |

### In a Private Chat

| Command | What it does |
|---|---|
| `/start` | Set up a new pool |
| `/addmember Alice` | Add Alice to the pool |
| `/members` | List current members |
| `/add 50 dinner Alice` | Alice paid $50, split with **everyone** |
| `/add 50 dinner Alice Bob Charlie` | Alice paid $50, split among Alice, Bob, Charlie |
| `/balances` | Net balances |
| `/history` | Expense log |
| `/settle` | Optimal settlements |
| `/clear` | Reset pool (`/clear confirm` to execute) |

---

## How Settlement Works

**Example:** Alice, Bob, and Charlie go on a trip.

| Expense | Paid by | Amount | Split |
|---|---|---|---|
| Hotel | Alice | $300 | All 3 ($100 each) |
| Dinner | Bob | $90 | All 3 ($30 each) |
| Taxi | Charlie | $30 | All 3 ($10 each) |

**Net balances:**
- Alice: paid $300, owes $140 → **+$160** (owed)
- Bob: paid $90, owes $140 → **−$50** (owes)
- Charlie: paid $30, owes $140 → **−$110** (owes)

**Optimal settlement (2 payments instead of 3):**
- Charlie → Alice: $110
- Bob → Alice: $50

The algorithm uses a greedy max-heap approach to always pair the largest creditor with the largest debtor, minimising the number of transactions.

---

## Environment Variables

| Variable | Description | Default |
|---|---|---|
| `BOT_TOKEN` | Telegram bot token from BotFather | **required** |
| `DATABASE_PATH` | Path to SQLite database file | `./data/splitbot.db` |
