"""Все настройки в одном месте."""
import os

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
DB_PATH = os.getenv("DB_PATH", "data/mafia.sqlite3")
ADMIN_CODE = os.getenv("ADMIN_CODE", "ZZZZ")
NIGHT_GIF_URL = os.getenv(
    "NIGHT_GIF_URL",
    "https://media.giphy.com/media/3o7bu3XilJ5BOiSGic/giphy.gif",
)

MIN_PLAYERS = 5      # меньше — не начинаем
MAX_PLAYERS = 15     # больше — не пускаем в лобби

NIGHT_SECONDS = 90        # сколько длится ночь
DISCUSSION_SECONDS = 120  # обсуждение вслух перед голосованием
VOTE_SECONDS = 60         # голосование
CONFIRM_SECONDS = 180     # ожидание кнопок «Понял» после раздачи ролей
