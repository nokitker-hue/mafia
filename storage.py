"""Небольшое SQLite-хранилище. База переживает перезапуск и Docker."""

import json
import sqlite3
from pathlib import Path

from game import Game, Player


class Storage:
    def __init__(self, filename: str):
        Path(filename).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(filename)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS games (code TEXT PRIMARY KEY, data TEXT NOT NULL)"
        )
        self.db.commit()

    def save(self, game: Game):
        data = {
            "code": game.code,
            "host_id": game.host_id,
            "phase": game.phase,
            "day": game.day,
            "don_id": game.don_id,
            "doctor_last": game.doctor_last,
            "night_kill": game.night_kill,
            "night_saved": game.night_saved,
            "secret_vote": False,
            "durations": game.durations,
            "players": [
                {
                    "user_id": p.user_id,
                    "name": p.name,
                    "role": p.role,
                    "alive": p.alive,
                    "confirmed": p.confirmed,
                    "warnings": p.warnings,
                    "is_bot": p.is_bot,
                    "solved": p.solved,
                    "acted": p.acted,
                    "mafia_vote": p.mafia_vote,
                    "vote": p.vote,
                    "checks": p.checks,
                    "tasks": p.tasks,
                }
                for p in game.players.values()
            ],
            "order": game.order,
            "status_message_ids": game.status_message_ids,
        }
        self.db.execute(
            "INSERT OR REPLACE INTO games(code, data) VALUES (?, ?)",
            (game.code, json.dumps(data, ensure_ascii=False)),
        )
        self.db.commit()

    def delete(self, code: str):
        self.db.execute("DELETE FROM games WHERE code = ?", (code,))
        self.db.commit()

    def load(self, bot) -> list[Game]:
        result = []
        rows = self.db.execute("SELECT data FROM games").fetchall()
        for (raw,) in rows:
            data = json.loads(raw)
            game = Game(data["code"], data["host_id"], bot)
            game.phase = data["phase"]
            game.day = data["day"]
            game.don_id = data["don_id"]
            game.doctor_last = data["doctor_last"]
            game.night_kill = data["night_kill"]
            game.night_saved = data["night_saved"]
            game.durations.update(data.get("durations", {}))
            game.order = data["order"]
            game.status_message_ids = {
                int(k): v for k, v in data.get("status_message_ids", {}).items()
            }
            for item in data["players"]:
                player = Player(
                    user_id=item["user_id"],
                    name=item["name"],
                    role=item["role"],
                    alive=item["alive"],
                    confirmed=item["confirmed"],
                    warnings=item["warnings"],
                    is_bot=item.get("is_bot", False),
                )
                player.solved = item.get("solved", False)
                player.acted = item.get("acted", False)
                player.mafia_vote = item.get("mafia_vote", 0)
                player.vote = item.get("vote", 0)
                player.checks = item.get("checks", [])
                player.tasks = [tuple(task) for task in item.get("tasks", [])]
                game.players[player.user_id] = player
            result.append(game)
        return result

    def close(self):
        self.db.close()
