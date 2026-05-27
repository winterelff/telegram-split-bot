import os
import aiosqlite

DATABASE_PATH = os.getenv("DATABASE_PATH", "./data/splitbot.db")

_CREATE_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS pools (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER UNIQUE NOT NULL,
    is_group   BOOLEAN NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS members (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    pool_id      INTEGER NOT NULL REFERENCES pools(id) ON DELETE CASCADE,
    user_id      INTEGER,
    display_name TEXT NOT NULL,
    UNIQUE(pool_id, display_name)
);

CREATE TABLE IF NOT EXISTS expenses (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    pool_id           INTEGER NOT NULL REFERENCES pools(id) ON DELETE CASCADE,
    paid_by_member_id INTEGER NOT NULL REFERENCES members(id),
    amount            REAL NOT NULL,
    description       TEXT,
    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS expense_splits (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_id INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    member_id  INTEGER NOT NULL REFERENCES members(id),
    share      REAL NOT NULL
);
"""


async def init_db() -> None:
    os.makedirs(os.path.dirname(DATABASE_PATH) or ".", exist_ok=True)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.executescript(_CREATE_SQL)
        await db.commit()


async def get_or_create_pool(chat_id: int, is_group: bool) -> int:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        cur = await db.execute("SELECT id FROM pools WHERE chat_id = ?", (chat_id,))
        row = await cur.fetchone()
        if row:
            return row[0]
        cur = await db.execute(
            "INSERT INTO pools (chat_id, is_group) VALUES (?, ?)", (chat_id, is_group)
        )
        await db.commit()
        return cur.lastrowid


async def register_member(pool_id: int, user_id: int | None, display_name: str) -> int:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        cur = await db.execute(
            "SELECT id FROM members WHERE pool_id = ? AND display_name = ?",
            (pool_id, display_name),
        )
        row = await cur.fetchone()
        if row:
            return row[0]
        cur = await db.execute(
            "INSERT INTO members (pool_id, user_id, display_name) VALUES (?, ?, ?)",
            (pool_id, user_id, display_name),
        )
        await db.commit()
        return cur.lastrowid


async def get_members(pool_id: int) -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, user_id, display_name FROM members WHERE pool_id = ? ORDER BY id",
            (pool_id,),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def get_member_by_name(pool_id: int, display_name: str) -> dict | None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, user_id, display_name FROM members WHERE pool_id = ? AND LOWER(display_name) = LOWER(?)",
            (pool_id, display_name),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_member_by_user_id(pool_id: int, user_id: int) -> dict | None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, user_id, display_name FROM members WHERE pool_id = ? AND user_id = ?",
            (pool_id, user_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def add_expense(
    pool_id: int,
    paid_by_member_id: int,
    amount: float,
    description: str,
    split_member_ids: list[int],
) -> int:
    share = round(amount / len(split_member_ids), 4)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        cur = await db.execute(
            "INSERT INTO expenses (pool_id, paid_by_member_id, amount, description) VALUES (?, ?, ?, ?)",
            (pool_id, paid_by_member_id, amount, description),
        )
        expense_id = cur.lastrowid
        await db.executemany(
            "INSERT INTO expense_splits (expense_id, member_id, share) VALUES (?, ?, ?)",
            [(expense_id, mid, share) for mid in split_member_ids],
        )
        await db.commit()
        return expense_id


async def get_balances(pool_id: int) -> dict[str, float]:
    """Returns {display_name: net_balance}. Positive = owed, negative = owes."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        members = await (
            await db.execute(
                "SELECT id, display_name FROM members WHERE pool_id = ?", (pool_id,)
            )
        ).fetchall()

        balances: dict[str, float] = {m["display_name"]: 0.0 for m in members}
        member_names: dict[int, str] = {m["id"]: m["display_name"] for m in members}

        # What each member paid
        paid_rows = await (
            await db.execute(
                """
                SELECT e.paid_by_member_id, SUM(e.amount) as total_paid
                FROM expenses e WHERE e.pool_id = ?
                GROUP BY e.paid_by_member_id
                """,
                (pool_id,),
            )
        ).fetchall()
        for row in paid_rows:
            name = member_names.get(row["paid_by_member_id"])
            if name:
                balances[name] += row["total_paid"]

        # What each member owes (their share of expenses)
        owed_rows = await (
            await db.execute(
                """
                SELECT es.member_id, SUM(es.share) as total_share
                FROM expense_splits es
                JOIN expenses e ON es.expense_id = e.id
                WHERE e.pool_id = ?
                GROUP BY es.member_id
                """,
                (pool_id,),
            )
        ).fetchall()
        for row in owed_rows:
            name = member_names.get(row["member_id"])
            if name:
                balances[name] -= row["total_share"]

        return {k: round(v, 2) for k, v in balances.items()}


async def get_history(pool_id: int) -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        rows = await (
            await db.execute(
                """
                SELECT e.id, e.amount, e.description, e.created_at, m.display_name as paid_by
                FROM expenses e
                JOIN members m ON e.paid_by_member_id = m.id
                WHERE e.pool_id = ?
                ORDER BY e.created_at DESC
                LIMIT 20
                """,
                (pool_id,),
            )
        ).fetchall()
        return [dict(r) for r in rows]


async def clear_pool(pool_id: int) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.execute(
            "DELETE FROM expense_splits WHERE expense_id IN (SELECT id FROM expenses WHERE pool_id = ?)",
            (pool_id,),
        )
        await db.execute("DELETE FROM expenses WHERE pool_id = ?", (pool_id,))
        await db.execute("DELETE FROM members WHERE pool_id = ?", (pool_id,))
        await db.commit()
