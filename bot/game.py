"""Состояние партий. Пока хранится в памяти (база данных появится на шаге 3)."""
from dataclasses import dataclass, field
from itertools import count

import chess

_ids = count(1)


@dataclass
class Game:
    user_id: int
    player_color: chess.Color
    level: str
    board: chess.Board = field(default_factory=chess.Board)
    id: int = field(default_factory=lambda: next(_ids))
    selected: chess.Square | None = None
    pending_promotion: tuple[chess.Square, chess.Square] | None = None
    message_id: int | None = None
    finished: bool = False
    theme: str = "green"
    result_text: str = ""

    @property
    def player_turn(self) -> bool:
        return self.board.turn == self.player_color and not self.finished

    def legal_targets(self, square: chess.Square) -> set[chess.Square]:
        return {m.to_square for m in self.board.legal_moves if m.from_square == square}

    def find_move(self, from_sq: chess.Square, to_sq: chess.Square) -> list[chess.Move]:
        return [m for m in self.board.legal_moves if m.from_square == from_sq and m.to_square == to_sq]

    def parse_text_move(self, text: str) -> chess.Move | None:
        """Принимает ход в виде e2e4, e7e8q или Nf3 / Кf3."""
        text = text.strip().replace("-", "").replace(" ", "")
        ru = str.maketrans({"К": "N", "Л": "R", "С": "B", "Ф": "Q"})
        candidates = [text, text.translate(ru), text.lower()]
        if text.startswith("Кр"):
            candidates.insert(0, "K" + text[2:])
        for cand in candidates:
            try:
                return self.board.parse_uci(cand.lower())
            except ValueError:
                pass
            try:
                return self.board.parse_san(cand)
            except ValueError:
                pass
        return None


class GameStore:
    def __init__(self) -> None:
        self._by_user: dict[int, Game] = {}
        self._themes: dict[int, str] = {}

    def theme(self, user_id: int) -> str:
        from .render import DEFAULT_THEME
        return self._themes.get(user_id, DEFAULT_THEME)

    def set_theme(self, user_id: int, theme: str) -> None:
        self._themes[user_id] = theme

    def get(self, user_id: int) -> Game | None:
        return self._by_user.get(user_id)

    def create(self, user_id: int, color: chess.Color, level: str) -> Game:
        game = Game(user_id=user_id, player_color=color, level=level)
        self._by_user[user_id] = game
        return game

    def remove(self, user_id: int) -> None:
        self._by_user.pop(user_id, None)


def outcome_text(board: chess.Board, player_color: chess.Color) -> str:
    outcome = board.outcome(claim_draw=True)
    if outcome is None:
        return ""
    if outcome.winner is None:
        reasons = {
            chess.Termination.STALEMATE: "пат",
            chess.Termination.INSUFFICIENT_MATERIAL: "недостаточно материала",
            chess.Termination.THREEFOLD_REPETITION: "троекратное повторение",
            chess.Termination.FIVEFOLD_REPETITION: "пятикратное повторение",
            chess.Termination.FIFTY_MOVES: "правило 50 ходов",
            chess.Termination.SEVENTYFIVE_MOVES: "правило 75 ходов",
        }
        return f"🤝 Ничья ({reasons.get(outcome.termination, 'ничья')})."
    if outcome.winner == player_color:
        return "🏆 Мат! Вы победили!"
    return "💀 Мат. Победил бот."
