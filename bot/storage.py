"""Рейтинг игроков: Postgres (если задан DATABASE_URL) или файл SQLite.

На бесплатном Render диск очищается при каждом перезапуске, поэтому для сервера
нужна внешняя база (например, бесплатный Postgres на neon.tech).
"""
import asyncio
import logging
import sqlite3
from dataclasses import dataclass

log = logging.getLogger(__name__)

START_RATING = 1200


@dataclass
class Stats:
    id: int
    name: str
    rating: int = START_RATING
    games: int = 0
    wins: int = 0
    losses: int = 0
    draws: int = 0

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "rating": self.rating, "games": self.games,
                "wins": self.wins, "losses": self.losses, "draws": self.draws}


def elo_change(rating: int, opponent: int, score: float, games: int) -> int:
    """Изменение рейтинга по Эло. Новичкам (меньше 20 партий) рейтинг меняется быстрее."""
    k = 40 if games < 20 else 24
    expected = 1 / (1 + 10 ** ((opponent - rating) / 400))
    return round(k * (score - expected))


SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    id BIGINT PRIMARY KEY,
    name TEXT NOT NULL,
    rating INTEGER NOT NULL DEFAULT 1200,
    games INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    draws INTEGER NOT NULL DEFAULT 0
)
"""
COLUMNS = "id, name, rating, games, wins, losses, draws"


class Storage:
    """Общий интерфейс. Все методы асинхронные."""

    async def start(self) -> None: ...
    async def get(self, user_id: int, name: str = "") -> Stats: ...
    async def save(self, *stats: Stats) -> None: ...
    async def top(self, limit: int = 30) -> list[Stats]: ...
    async def rank(self, user_id: int) -> int | None: ...

    async def record_game(self, white: Stats, black: Stats, result: str) -> dict:
        """Обновляет рейтинг после партии. result: '1-0', '0-1' или '1/2-1/2'."""
        score_white = {"1-0": 1.0, "0-1": 0.0}.get(result, 0.5)
        dw = elo_change(white.rating, black.rating, score_white, white.games)
        db = elo_change(black.rating, white.rating, 1 - score_white, black.games)
        for s, d, score in ((white, dw, score_white), (black, db, 1 - score_white)):
            s.rating = max(100, s.rating + d)
            s.games += 1
            if score == 1:
                s.wins += 1
            elif score == 0:
                s.losses += 1
            else:
                s.draws += 1
        await self.save(white, black)
        return {"white": dw, "black": db}


class SqliteStorage(Storage):
    def __init__(self, path: str = "ratings.db"):
        self.path = path
        self._lock = asyncio.Lock()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    async def _run(self, fn):
        async with self._lock:
            return await asyncio.to_thread(fn)

    async def start(self) -> None:
        def init():
            with self._conn() as c:
                c.execute(SCHEMA)
        await self._run(init)
        log.info("Рейтинг хранится в файле %s", self.path)

    async def get(self, user_id: int, name: str = "") -> Stats:
        def q():
            with self._conn() as c:
                row = c.execute(f"SELECT {COLUMNS} FROM players WHERE id = ?", (user_id,)).fetchone()
            return Stats(*row) if row else Stats(id=user_id, name=name or str(user_id))
        s = await self._run(q)
        if name:
            s.name = name
        return s

    async def save(self, *stats: Stats) -> None:
        def q():
            with self._conn() as c:
                for s in stats:
                    c.execute(
                        f"INSERT INTO players ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, rating=excluded.rating, "
                        "games=excluded.games, wins=excluded.wins, losses=excluded.losses, draws=excluded.draws",
                        (s.id, s.name, s.rating, s.games, s.wins, s.losses, s.draws),
                    )
        await self._run(q)

    async def top(self, limit: int = 30) -> list[Stats]:
        def q():
            with self._conn() as c:
                rows = c.execute(
                    f"SELECT {COLUMNS} FROM players WHERE games > 0 ORDER BY rating DESC, games DESC LIMIT ?", (limit,)
                ).fetchall()
            return [Stats(*r) for r in rows]
        return await self._run(q)

    async def rank(self, user_id: int) -> int | None:
        def q():
            with self._conn() as c:
                row = c.execute("SELECT rating, games FROM players WHERE id = ?", (user_id,)).fetchone()
                if not row or row[1] == 0:
                    return None
                return c.execute(
                    "SELECT COUNT(*) + 1 FROM players WHERE games > 0 AND (rating > ? OR (rating = ? AND games > ?))",
                    (row[0], row[0], row[1]),
                ).fetchone()[0]
        return await self._run(q)


class PostgresStorage(Storage):
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.pool = None

    async def start(self) -> None:
        import asyncpg
        self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=4)
        async with self.pool.acquire() as c:
            await c.execute(SCHEMA)
        log.info("Рейтинг хранится в Postgres")

    async def get(self, user_id: int, name: str = "") -> Stats:
        async with self.pool.acquire() as c:
            row = await c.fetchrow(f"SELECT {COLUMNS} FROM players WHERE id = $1", user_id)
        s = Stats(*row.values()) if row else Stats(id=user_id, name=name or str(user_id))
        if name:
            s.name = name
        return s

    async def save(self, *stats: Stats) -> None:
        async with self.pool.acquire() as c:
            async with c.transaction():
                for s in stats:
                    await c.execute(
                        f"INSERT INTO players ({COLUMNS}) VALUES ($1, $2, $3, $4, $5, $6, $7) "
                        "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, rating=EXCLUDED.rating, "
                        "games=EXCLUDED.games, wins=EXCLUDED.wins, losses=EXCLUDED.losses, draws=EXCLUDED.draws",
                        s.id, s.name, s.rating, s.games, s.wins, s.losses, s.draws,
                    )

    async def top(self, limit: int = 30) -> list[Stats]:
        async with self.pool.acquire() as c:
            rows = await c.fetch(
                f"SELECT {COLUMNS} FROM players WHERE games > 0 ORDER BY rating DESC, games DESC LIMIT $1", limit
            )
        return [Stats(*r.values()) for r in rows]

    async def rank(self, user_id: int) -> int | None:
        async with self.pool.acquire() as c:
            row = await c.fetchrow("SELECT rating, games FROM players WHERE id = $1", user_id)
            if not row or row["games"] == 0:
                return None
            return await c.fetchval(
                "SELECT COUNT(*) + 1 FROM players WHERE games > 0 AND (rating > $1 OR (rating = $1 AND games > $2))",
                row["rating"], row["games"],
            )


def make_storage(database_url: str) -> Storage:
    if database_url.startswith(("postgres://", "postgresql://")):
        return PostgresStorage(database_url)
    return SqliteStorage(database_url or "ratings.db")
