"""Ссылки на мини-приложение с параметрами сервера и приглашения."""
import time
from urllib.parse import urlencode

# меняется при каждом запуске бота, чтобы Telegram не показывал старую копию доски из кэша
VERSION = str(int(time.time()))


class Links:
    def __init__(self, webapp_url: str, public_url: str):
        self.webapp_url = webapp_url
        self.public_url = public_url
        self.bot_username = ""

    def app(self, **extra: str) -> str:
        """Адрес доски. api= говорит доске, где игровой сервер; bot= нужен для ссылок-приглашений."""
        if not self.webapp_url:
            return ""
        params = {}
        if self.public_url:
            params["api"] = self.public_url
        if self.bot_username:
            params["bot"] = self.bot_username
        params.update({k: v for k, v in extra.items() if v})
        params["v"] = VERSION
        sep = "&" if "?" in self.webapp_url else "?"
        return self.webapp_url + (sep + urlencode(params) if params else "")

    @property
    def online_enabled(self) -> bool:
        return bool(self.webapp_url and self.public_url)
