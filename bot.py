import logging
import os
import re

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

import db
from splitter import optimize_settlements

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# ── helpers ──────────────────────────────────────────────────────────────────

def _is_group(update: Update) -> bool:
    return update.effective_chat.type in ("group", "supergroup")


def _sender_name(update: Update) -> str:
    u = update.effective_user
    return u.username or u.first_name or str(u.id)


async def _ensure_pool(update: Update) -> tuple[int, int]:
    """Return (pool_id, chat_id). Auto-registers pool."""
    chat_id = update.effective_chat.id
    pool_id = await db.get_or_create_pool(chat_id, _is_group(update))
    return pool_id, chat_id


async def _auto_register_sender(update: Update, pool_id: int) -> dict | None:
    """Register sender in the pool (groups only). Returns member dict."""
    if not _is_group(update):
        return None
    user = update.effective_user
    name = user.username or user.first_name or str(user.id)
    member_id = await db.register_member(pool_id, user.id, name)
    return {"id": member_id, "display_name": name}


async def _reply(update: Update, text: str) -> None:
    await update.message.reply_text(text, parse_mode="HTML")


def _fmt_amount(amount: float) -> str:
    return f"{amount:,.2f}"

# ── /start ───────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool_id, _ = await _ensure_pool(update)

    if _is_group(update):
        await _auto_register_sender(update, pool_id)
        name = _sender_name(update)
        await _reply(
            update,
            f"👋 <b>SplitBot is active!</b>\n\n"
            f"Registered <b>{name}</b>. Everyone else should also send /start to join.\n\n"
            f"<b>Commands:</b>\n"
            f"• <code>/add 45.50 pizza</code> — you paid, split with everyone\n"
            f"• <code>/add 30 drinks @alice @bob</code> — split with specific people\n"
            f"• <code>/balances</code> — see who owes what\n"
            f"• <code>/settle</code> — optimal payment instructions\n"
            f"• <code>/history</code> — expense log\n"
            f"• <code>/clear</code> — reset everything",
        )
    else:
        await _reply(
            update,
            f"👋 <b>SplitBot — private mode</b>\n\n"
            f"Add people to your pool, then track expenses.\n\n"
            f"<b>Commands:</b>\n"
            f"• <code>/addmember Alice</code> — add a person\n"
            f"• <code>/members</code> — list members\n"
            f"• <code>/add 50 dinner Alice</code> — Alice paid, split with all\n"
            f"• <code>/add 50 dinner Alice Bob Charlie</code> — Alice paid, split with Bob & Charlie\n"
            f"• <code>/balances</code> — see net balances\n"
            f"• <code>/settle</code> — optimal payment instructions\n"
            f"• <code>/history</code> — expense log\n"
            f"• <code>/clear</code> — reset everything",
        )

# ── /addmember (private only) ─────────────────────────────────────────────────

async def cmd_addmember(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _is_group(update):
        await _reply(update, "In groups, members are auto-registered when they use /start.")
        return

    name = " ".join(context.args).strip() if context.args else ""
    if not name:
        await _reply(update, "Usage: <code>/addmember Alice</code>")
        return

    pool_id, _ = await _ensure_pool(update)
    await db.register_member(pool_id, None, name)
    members = await db.get_members(pool_id)
    names = ", ".join(m["display_name"] for m in members)
    await _reply(update, f"Added <b>{name}</b>.\nPool: {names}")

# ── /members ──────────────────────────────────────────────────────────────────

async def cmd_members(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool_id, _ = await _ensure_pool(update)
    members = await db.get_members(pool_id)
    if not members:
        await _reply(update, "No members yet. Use /addmember (private) or /start (group).")
        return
    lines = [f"• {m['display_name']}" for m in members]
    await _reply(update, "<b>Members:</b>\n" + "\n".join(lines))

# ── /add ──────────────────────────────────────────────────────────────────────

async def cmd_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool_id, _ = await _ensure_pool(update)

    if not context.args or len(context.args) < 2:
        if _is_group(update):
            await _reply(update, "Usage: <code>/add 45.50 pizza</code> or <code>/add 30 drinks @alice @bob</code>")
        else:
            await _reply(update, "Usage: <code>/add 50 dinner Alice</code> or <code>/add 50 dinner Alice Bob Charlie</code>")
        return

    # Parse amount
    try:
        amount = float(context.args[0])
        if amount <= 0:
            raise ValueError
    except ValueError:
        await _reply(update, "Amount must be a positive number.")
        return

    if _is_group(update):
        await _handle_add_group(update, context, pool_id, amount)
    else:
        await _handle_add_private(update, context, pool_id, amount)


async def _handle_add_group(
    update: Update, context: ContextTypes.DEFAULT_TYPE, pool_id: int, amount: float
) -> None:
    await _auto_register_sender(update, pool_id)
    sender = update.effective_user

    payer_member = await db.get_member_by_user_id(pool_id, sender.id)
    if not payer_member:
        await _reply(update, "You're not registered. Send /start first.")
        return

    # Description is everything after the amount that isn't a @mention
    args = context.args[1:]
    mention_ids: set[int] = set()

    # Collect @mentioned user_ids from message entities
    if update.message.entities:
        for entity in update.message.entities:
            if entity.type == "mention":
                # @username mention — find in members
                username = update.message.text[entity.offset + 1: entity.offset + entity.length]
                all_members = await db.get_members(pool_id)
                for m in all_members:
                    if m["display_name"].lower() == username.lower():
                        mention_ids.add(m["id"])
                        break
            elif entity.type == "text_mention" and entity.user:
                m = await db.get_member_by_user_id(pool_id, entity.user.id)
                if m:
                    mention_ids.add(m["id"])

    # Description: args without @words
    desc_parts = [a for a in args if not a.startswith("@")]
    description = " ".join(desc_parts) or "expense"

    all_members = await db.get_members(pool_id)
    if not all_members:
        await _reply(update, "No members in this pool yet.")
        return

    if mention_ids:
        # Always include payer in the split
        mention_ids.add(payer_member["id"])
        split_ids = list(mention_ids)
        split_names = [m["display_name"] for m in all_members if m["id"] in mention_ids]
    else:
        split_ids = [m["id"] for m in all_members]
        split_names = [m["display_name"] for m in all_members]

    await db.add_expense(pool_id, payer_member["id"], amount, description, split_ids)
    per_person = amount / len(split_ids)
    await _reply(
        update,
        f"Recorded: <b>{payer_member['display_name']}</b> paid <b>${_fmt_amount(amount)}</b> for <b>{description}</b>\n"
        f"Split {len(split_ids)} ways (${_fmt_amount(per_person)} each): {', '.join(split_names)}",
    )


async def _handle_add_private(
    update: Update, context: ContextTypes.DEFAULT_TYPE, pool_id: int, amount: float
) -> None:
    args = context.args[1:]  # everything after the amount

    all_members = await db.get_members(pool_id)
    if not all_members:
        await _reply(update, "Add members first with /addmember.")
        return

    member_names_lower = {m["display_name"].lower(): m for m in all_members}

    # Walk args: first non-member-name token starts the description,
    # but payer is the first arg that matches a member name.
    payer_member = None
    split_members: list[dict] = []
    desc_parts: list[str] = []

    i = 0
    while i < len(args):
        token = args[i]
        match = member_names_lower.get(token.lower())
        if match and payer_member is None:
            payer_member = match
        elif match and payer_member is not None:
            split_members.append(match)
        else:
            desc_parts.append(token)
        i += 1

    if payer_member is None:
        # First arg after amount might be description with no explicit payer
        # Treat as "you" — but private mode has no "you". Ask them to name the payer.
        await _reply(
            update,
            "Specify who paid:\n<code>/add 50 dinner Alice</code> — Alice paid, split with all\n"
            "<code>/add 50 dinner Alice Bob Charlie</code> — Alice paid, split among Alice, Bob, Charlie",
        )
        return

    description = " ".join(desc_parts) or "expense"

    if split_members:
        # Explicit split list — always include payer
        split_set = {payer_member["id"]: payer_member}
        for m in split_members:
            split_set[m["id"]] = m
        split_ids = list(split_set.keys())
        split_names = [split_set[i]["display_name"] for i in split_ids]
    else:
        # Split with everyone
        split_ids = [m["id"] for m in all_members]
        split_names = [m["display_name"] for m in all_members]

    await db.add_expense(pool_id, payer_member["id"], amount, description, split_ids)
    per_person = amount / len(split_ids)
    await _reply(
        update,
        f"Recorded: <b>{payer_member['display_name']}</b> paid <b>${_fmt_amount(amount)}</b> for <b>{description}</b>\n"
        f"Split {len(split_ids)} ways (${_fmt_amount(per_person)} each): {', '.join(split_names)}",
    )

# ── /balances ─────────────────────────────────────────────────────────────────

async def cmd_balances(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool_id, _ = await _ensure_pool(update)
    if _is_group(update):
        await _auto_register_sender(update, pool_id)

    balances = await db.get_balances(pool_id)
    if not balances:
        await _reply(update, "No members or expenses yet.")
        return

    lines = []
    for name, bal in sorted(balances.items(), key=lambda x: -x[1]):
        if bal > 0.01:
            lines.append(f"• <b>{name}</b>: gets back <b>${_fmt_amount(bal)}</b> ✅")
        elif bal < -0.01:
            lines.append(f"• <b>{name}</b>: owes <b>${_fmt_amount(-bal)}</b> ❗")
        else:
            lines.append(f"• <b>{name}</b>: all settled ✓")

    await _reply(update, "<b>Current Balances</b>\n\n" + "\n".join(lines))

# ── /settle ───────────────────────────────────────────────────────────────────

async def cmd_settle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool_id, _ = await _ensure_pool(update)
    if _is_group(update):
        await _auto_register_sender(update, pool_id)

    balances = await db.get_balances(pool_id)
    if not balances:
        await _reply(update, "No expenses recorded yet.")
        return

    if all(abs(v) <= 0.01 for v in balances.values()):
        await _reply(update, "Everyone is settled up! Nothing to pay. 🎉")
        return

    transactions = optimize_settlements(balances)
    if not transactions:
        await _reply(update, "Everyone is settled up! 🎉")
        return

    lines = [f"• <b>{payer}</b> → <b>{receiver}</b>: <b>${_fmt_amount(amount)}</b>" for payer, receiver, amount in transactions]
    await _reply(
        update,
        f"<b>Settle Up — {len(transactions)} payment(s)</b>\n\n"
        + "\n".join(lines)
        + "\n\nOnce everyone has paid, use /clear to reset.",
    )

# ── /history ──────────────────────────────────────────────────────────────────

async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool_id, _ = await _ensure_pool(update)
    if _is_group(update):
        await _auto_register_sender(update, pool_id)

    rows = await db.get_history(pool_id)
    if not rows:
        await _reply(update, "No expenses recorded yet.")
        return

    lines = []
    for r in rows:
        date = r["created_at"][:10]
        lines.append(f"• [{date}] <b>{r['paid_by']}</b> paid <b>${_fmt_amount(r['amount'])}</b> — {r['description'] or 'expense'}")

    await _reply(update, f"<b>Expense History</b> (last {len(rows)})\n\n" + "\n".join(lines))

# ── /clear ────────────────────────────────────────────────────────────────────

async def cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool_id, _ = await _ensure_pool(update)

    if context.args and context.args[0].lower() == "confirm":
        await db.clear_pool(pool_id)
        await _reply(update, "Pool cleared. Everyone starts from zero. 🔄\nUse /start to set up again.")
    else:
        await _reply(
            update,
            "⚠️ This will delete <b>all expenses and members</b> for this pool.\n\n"
            "To confirm, send: <code>/clear confirm</code>",
        )

# ── main ──────────────────────────────────────────────────────────────────────

async def post_init(app: Application) -> None:
    await db.init_db()
    logger.info("Database initialised at %s", db.DATABASE_PATH)


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is not set.")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("addmember", cmd_addmember))
    app.add_handler(CommandHandler("members", cmd_members))
    app.add_handler(CommandHandler("add", cmd_add))
    app.add_handler(CommandHandler("balances", cmd_balances))
    app.add_handler(CommandHandler("settle", cmd_settle))
    app.add_handler(CommandHandler("history", cmd_history))
    app.add_handler(CommandHandler("clear", cmd_clear))

    logger.info("Bot starting…")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
