import os
from dataclasses import dataclass


def _load_dotenv(path: str = ".env") -> None:
    """Простая загрузка .env без внешних зависимостей."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


@dataclass(frozen=True)
class Config:
    bot_token: str
    stockfish_path: str
    webhook_url: str
    port: int
    webapp_url: str
    public_url: str
    database_url: str


def load_config() -> Config:
    _load_dotenv()
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Не задан BOT_TOKEN. Скопируйте .env.example в .env и впишите токен.")
    webhook = (os.environ.get("WEBHOOK_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip()
    return Config(
        bot_token=token,
        stockfish_path=os.environ.get("STOCKFISH_PATH", "stockfish").strip(),
        webhook_url=webhook.rstrip("/"),
        port=int(os.environ.get("PORT", "8080")),
        webapp_url=os.environ.get("WEBAPP_URL", "").strip(),
        # публичный адрес сервера для онлайн-игры (на Render совпадает с адресом webhook)
        public_url=(os.environ.get("PUBLIC_URL", "").strip() or webhook).rstrip("/"),
        database_url=os.environ.get("DATABASE_URL", "").strip(),
    )
