"""Онлайн-игра: автоподбор соперника и приглашения друзей.

Мини-приложение подключается по WebSocket к /ws и передаёт initData от Telegram,
по которому сервер проверяет, кто игрок. Все ходы проверяет сервер (python-chess).
"""
import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qsl

import chess
from aiohttp import WSMsgType, web

from .storage import START_RATING, Storage

log = logging.getLogger(__name__)

AUTH_MAX_AGE = 24 * 3600     # initData старше суток не принимаем
ABANDON_SECONDS = 120        # столько ждём отключившегося игрока, потом засчитываем поражение
INVITE_TTL = 24 * 3600       # приглашение живёт сутки


# ---------- Проверка пользователя Telegram ----------

def verify_init_data(init_data: str, bot_token: str) -> dict | None:
    """Проверяет подпись initData по правилам Telegram и возвращает пользователя."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        return None
    if time.time() - int(pairs.get("auth_date", "0")) > AUTH_MAX_AGE:
        return None
    try:
        user = json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError:
        return None
    if "id" not in user:
        return None
    return user


# ---------- Модель ----------

@dataclass
class Player:
    id: int
    name: str
    sockets: set = field(default_factory=set)
    rating: int = START_RATING
    games: int = 0

    @property
    def online(self) -> bool:
        return bool(self.sockets)

    async def send(self, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False)
        for ws in list(self.sockets):
            try:
                await ws.send_str(data)
            except Exception:
                self.sockets.discard(ws)


@dataclass
class OnlineGame:
    id: str
    white: Player
    black: Player
    board: chess.Board = field(default_factory=chess.Board)
    sans: list = field(default_factory=list)
    finished: bool = False
    result: str = ""
    reason: str = ""
    draw_offer_from: int | None = None
    abandon_task: asyncio.Task | None = None

    def color_of(self, player_id: int) -> chess.Color:
        return chess.WHITE if player_id == self.white.id else chess.BLACK

    def opponent(self, player_id: int) -> Player:
        return self.black if player_id == self.white.id else self.white

    def snapshot(self, for_id: int) -> dict:
        return {
            "id": self.id,
            "color": "white" if self.color_of(for_id) == chess.WHITE else "black",
            "white": {"id": self.white.id, "name": self.white.name, "rating": self.white.rating},
            "black": {"id": self.black.id, "name": self.black.name, "rating": self.black.rating},
            "fen": self.board.fen(),
            "moves": [m.uci() for m in self.board.move_stack],
            "sans": self.sans,
            "finished": self.finished,
            "result": self.result,
            "reason": self.reason,
            "opponentOnline": self.opponent(for_id).online,
        }


@dataclass
class Invite:
    code: str
    host: Player
    created: float = field(default_factory=time.time)


class Lobby:
    def __init__(self, bot_token: str, notify=None, storage: Storage | None = None):
        self.bot_token = bot_token
        self.storage = storage
        self.notify = notify  # async (user_id, text, code|None) -> None: сообщение через бота
        self.players: dict[int, Player] = {}
        self.games: dict[str, OnlineGame] = {}
        self.active: dict[int, str] = {}       # игрок -> id текущей партии
        self.queue: list[int] = []             # ожидают автоподбора
        self.invites: dict[str, Invite] = {}
        self.lock = asyncio.Lock()

    # ----- вспомогательное -----
    def player(self, user: dict) -> Player:
        name = (user.get("first_name") or "") + (" " + user["last_name"] if user.get("last_name") else "")
        name = name.strip() or user.get("username") or f"Игрок {user['id']}"
        p = self.players.get(user["id"])
        if p is None:
            p = self.players[user["id"]] = Player(id=user["id"], name=name[:32])
        else:
            p.name = name[:32]
        return p

    def current_game(self, player_id: int) -> OnlineGame | None:
        gid = self.active.get(player_id)
        game = self.games.get(gid) if gid else None
        return game if game and not game.finished else None

    async def start_game(self, a: Player, b: Player) -> OnlineGame:
        white, black = (a, b) if secrets.randbelow(2) else (b, a)
        game = OnlineGame(id=secrets.token_urlsafe(6), white=white, black=black)
        self.games[game.id] = game
        self.active[white.id] = game.id
        self.active[black.id] = game.id
        for p in (white, black):
            await p.send({"type": "start", "game": game.snapshot(p.id)})
        log.info("Онлайн-партия %s: %s против %s", game.id, white.name, black.name)
        return game

    async def finish(self, game: OnlineGame, result: str, reason: str) -> None:
        if game.finished:
            return
        game.finished = True
        game.result = result      # "1-0", "0-1", "1/2-1/2"
        game.reason = reason
        if game.abandon_task and game.abandon_task is not asyncio.current_task():
            game.abandon_task.cancel()
        changes = {"white": None, "black": None}
        # партию без единого хода не засчитываем в рейтинг
        if self.storage and len(game.board.move_stack) >= 2:
            try:
                ws_, bs_ = await self.storage.get(game.white.id, game.white.name), await self.storage.get(game.black.id, game.black.name)
                changes = await self.storage.record_game(ws_, bs_, result)
                game.white.rating, game.white.games = ws_.rating, ws_.games
                game.black.rating, game.black.games = bs_.rating, bs_.games
            except Exception:
                log.exception("Не удалось сохранить рейтинг")
        for p in (game.white, game.black):
            if self.active.get(p.id) == game.id:
                self.active.pop(p.id, None)
            mine = changes["white"] if p.id == game.white.id else changes["black"]
            await p.send({"type": "end", "result": result, "reason": reason, "game": game.snapshot(p.id),
                          "ratingChange": mine, "rating": p.rating})

    # ----- действия игрока -----
    async def handle(self, p: Player, msg: dict, ws) -> None:
        kind = msg.get("type")
        async with self.lock:
            if kind == "hello":
                await self.on_hello(p, ws)
            elif kind == "find":
                await self.on_find(p)
            elif kind == "cancel":
                if p.id in self.queue:
                    self.queue.remove(p.id)
                for code, inv in list(self.invites.items()):
                    if inv.host.id == p.id:
                        del self.invites[code]
                await p.send({"type": "idle"})
            elif kind == "top":
                await self.on_top(p)
            elif kind == "invite":
                await self.on_invite(p)
            elif kind == "join":
                await self.on_join(p, str(msg.get("code", "")))
            elif kind == "move":
                await self.on_move(p, str(msg.get("uci", "")))
            elif kind == "resign":
                game = self.current_game(p.id)
                if game:
                    result = "0-1" if game.color_of(p.id) == chess.WHITE else "1-0"
                    await self.finish(game, result, "resign")
            elif kind == "draw_offer":
                game = self.current_game(p.id)
                if game:
                    game.draw_offer_from = p.id
                    await game.opponent(p.id).send({"type": "draw_offer"})
            elif kind == "draw_answer":
                game = self.current_game(p.id)
                if game and game.draw_offer_from and game.draw_offer_from != p.id:
                    if msg.get("accept"):
                        await self.finish(game, "1/2-1/2", "agreement")
                    else:
                        game.draw_offer_from = None
                        await game.opponent(p.id).send({"type": "draw_declined"})

    async def on_hello(self, p: Player, ws) -> None:
        game = self.current_game(p.id)
        if game:
            if game.abandon_task:
                game.abandon_task.cancel()
                game.abandon_task = None
            await ws.send_str(json.dumps({"type": "start", "game": game.snapshot(p.id), "resumed": True}, ensure_ascii=False))
            await game.opponent(p.id).send({"type": "opponent_online", "online": True})
        else:
            await ws.send_str(json.dumps(
                {"type": "idle", "me": {"id": p.id, "name": p.name, "rating": p.rating, "games": p.games}}, ensure_ascii=False
            ))

    async def on_top(self, p: Player) -> None:
        if not self.storage:
            await p.send({"type": "top", "players": [], "me": None})
            return
        top = await self.storage.top(30)
        me = await self.storage.get(p.id, p.name)
        rank = await self.storage.rank(p.id)
        await p.send({"type": "top", "players": [s.public() for s in top], "me": {**me.public(), "rank": rank}})

    async def on_find(self, p: Player) -> None:
        if self.current_game(p.id):
            return
        # убираем из очереди тех, кто ушёл, и берём соперника с самым близким рейтингом
        self.queue = [
            pid for pid in self.queue
            if pid != p.id and self.players.get(pid) and self.players[pid].online and not self.current_game(pid)
        ]
        if self.queue:
            other_id = min(self.queue, key=lambda pid: abs(self.players[pid].rating - p.rating))
            self.queue.remove(other_id)
            await self.start_game(self.players[other_id], p)
            return
        self.queue.append(p.id)
        await p.send({"type": "searching"})

    async def on_invite(self, p: Player) -> None:
        if self.current_game(p.id):
            return
        # одно активное приглашение на игрока
        for code, inv in list(self.invites.items()):
            if inv.host.id == p.id:
                del self.invites[code]
        code = secrets.token_urlsafe(5).replace("-", "x").replace("_", "y")
        self.invites[code] = Invite(code=code, host=p)
        await p.send({"type": "invite_created", "code": code})

    async def on_join(self, p: Player, code: str) -> None:
        inv = self.invites.get(code)
        if not inv or time.time() - inv.created > INVITE_TTL:
            await p.send({"type": "error", "message": "Приглашение не найдено или устарело."})
            return
        if inv.host.id == p.id:
            await p.send({"type": "invite_created", "code": code})
            return
        if self.current_game(inv.host.id):
            await p.send({"type": "error", "message": "Ваш друг уже играет другую партию."})
            return
        del self.invites[code]
        if p.id in self.queue:
            self.queue.remove(p.id)
        if inv.host.id in self.queue:
            self.queue.remove(inv.host.id)
        await self.start_game(inv.host, p)
        if not inv.host.online and self.notify:
            await self.notify(inv.host.id, f"♟ {p.name} принял(а) ваше приглашение! Партия началась.")

    async def on_move(self, p: Player, uci: str) -> None:
        game = self.current_game(p.id)
        if not game:
            await p.send({"type": "error", "message": "Партия не найдена."})
            return
        if game.board.turn != game.color_of(p.id):
            await p.send({"type": "sync", "game": game.snapshot(p.id)})
            return
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            move = None
        if move is None or move not in game.board.legal_moves:
            await p.send({"type": "sync", "game": game.snapshot(p.id)})
            return
        san = game.board.san(move)
        game.board.push(move)
        game.sans.append(san)
        game.draw_offer_from = None
        payload = {"type": "move", "uci": uci, "san": san, "fen": game.board.fen()}
        await game.white.send(payload)
        await game.black.send(payload)
        opponent = game.opponent(p.id)
        if not opponent.online and self.notify and len(game.sans) <= 200:
            await self.notify(opponent.id, f"♟ {p.name} сделал(а) ход {san}. Ваш ход!")

        outcome = game.board.outcome(claim_draw=True)
        if outcome:
            if outcome.winner is None:
                await self.finish(game, "1/2-1/2", outcome.termination.name.lower())
            else:
                await self.finish(game, "1-0" if outcome.winner == chess.WHITE else "0-1", "checkmate")

    async def on_disconnect(self, p: Player) -> None:
        async with self.lock:
            if p.online:
                return
            if p.id in self.queue:
                self.queue.remove(p.id)
            game = self.current_game(p.id)
            if not game:
                return
            await game.opponent(p.id).send({"type": "opponent_online", "online": False, "timeout": ABANDON_SECONDS})
            game.abandon_task = asyncio.create_task(self._abandon_later(game, p.id))

    async def _abandon_later(self, game: OnlineGame, player_id: int) -> None:
        try:
            await asyncio.sleep(ABANDON_SECONDS)
        except asyncio.CancelledError:
            return
        async with self.lock:
            player = game.white if game.white.id == player_id else game.black
            if not game.finished and not player.online:
                result = "0-1" if game.color_of(player_id) == chess.WHITE else "1-0"
                await self.finish(game, result, "abandoned")


# ---------- HTTP / WebSocket ----------

def setup_online(app: web.Application, lobby: Lobby) -> None:
    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=25)
        await ws.prepare(request)
        player: Player | None = None
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if player is None:
                    if data.get("type") != "auth":
                        continue
                    user = verify_init_data(str(data.get("initData", "")), lobby.bot_token)
                    if not user:
                        await ws.send_str(json.dumps({"type": "auth_failed"}))
                        await ws.close()
                        break
                    player = lobby.player(user)
                    if lobby.storage:
                        try:
                            st = await lobby.storage.get(player.id, player.name)
                            player.rating, player.games = st.rating, st.games
                        except Exception:
                            log.exception("Не удалось прочитать рейтинг")
                    player.sockets.add(ws)
                    await lobby.handle(player, {"type": "hello"}, ws)
                    continue
                await lobby.handle(player, data, ws)
        finally:
            if player:
                player.sockets.discard(ws)
                await lobby.on_disconnect(player)
        return ws

    async def stats(_: web.Request) -> web.Response:
        return web.json_response({
            "players_online": sum(1 for p in lobby.players.values() if p.online),
            "searching": len(lobby.queue),
            "games": sum(1 for g in lobby.games.values() if not g.finished),
        }, headers={"Access-Control-Allow-Origin": "*"})

    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/api/stats", stats)
