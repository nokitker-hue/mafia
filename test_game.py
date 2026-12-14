"""Прогон полной игры без Telegram. Запуск: python test_game.py"""
import asyncio
import random
import sys

sys.path.insert(0, ".")

from game import (CIVILIAN, DISCUSSION, DON, DOCTOR, END, MAFIA, NIGHT, ROLES,
                  SHERIFF, VOTE, Game)

random.seed(7)


class FakeBot:
    """Вместо Telegram просто складывает сообщения в список."""

    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append((chat_id, text))

    def last_to(self, user_id):
        for chat_id, text in reversed(self.sent):
            if chat_id == user_id:
                return text
        return ""


def tasks_of(game, player):
    return " ".join(str(answer) for _, answer in player.tasks)


async def night_actions(game):
    """Все решают примеры, мафия убивает, доктор лечит, шериф проверяет."""
    for p in game.alive:
        ok = await game.handle_tasks(p.user_id, tasks_of(game, p))
        assert ok and p.solved, f"{p.name} не решил"

    victims = [p for p in game.alive if p.role not in (MAFIA, DON)]
    for m in game.alive_mafia:
        await game.kill_vote(m.user_id, victims[0].user_id)

    doctor = next((p for p in game.alive if p.role == DOCTOR), None)
    if doctor:
        target = next((p for p in game.alive if p.user_id != doctor.user_id), doctor)
        await game.heal(doctor.user_id, target.user_id)

    sheriff = next((p for p in game.alive if p.role == SHERIFF), None)
    if sheriff:
        await game.check(sheriff.user_id, victims[0].user_id)


async def run_game(players_count=7):
    bot = FakeBot()
    game = Game("TEST", 1, bot)
    game.start_timer = lambda *args, **kwargs: None  # без реальных задержек

    for i in range(1, players_count + 1):
        assert game.add_player(i, f"P{i}") is None
    assert game.add_player(1, "P1") == "Ты уже в лобби."

    assert await game.start_game(2) == "Начать может только хост."
    assert await game.start_game(1) is None
    assert game.phase == ROLES

    for uid in list(game.players):
        await game.confirm(uid)
    assert game.phase == NIGHT

    for _ in range(300):
        if game.phase == END:
            break
        if game.phase == NIGHT:
            await night_actions(game)
            await game.finish_night()
        elif game.phase == DISCUSSION:
            await game.start_vote()
        elif game.phase == VOTE:
            for p in game.alive:
                targets = [x.user_id for x in game.alive if x.user_id != p.user_id]
                await game.cast_vote(p.user_id, random.choice(targets) if random.random() > 0.1 else 0)
            await game.finish_vote()

    assert game.phase == END, game.phase
    report = bot.last_to(1)
    assert "Все роли" in report, report
    print(f"[ok] {players_count} игроков, дней: {game.day}")
    print(report)
    print()


async def run_missed_tasks():
    """Кто не решил примеры ночью — получает предупреждение."""
    bot = FakeBot()
    game = Game("WARN", 1, bot)
    game.start_timer = lambda *a, **k: None
    for i in range(1, 6):
        game.add_player(i, f"P{i}")
    await game.start_game(1)
    for uid in list(game.players):
        await game.confirm(uid)

    # никто не решает примеры
    await game.finish_night()
    for p in game.players.values():
        assert p.warnings == 1 or not p.alive, (p.name, p.warnings)
    print("[ok] предупреждения за нерешённые примеры")


async def run_doctor_saves():
    """Доктор спас — никто не погиб."""
    bot = FakeBot()
    game = Game("DOC", 1, bot)
    game.start_timer = lambda *a, **k: None
    for i in range(1, 7):
        game.add_player(i, f"P{i}")
    await game.start_game(1)
    for uid in list(game.players):
        await game.confirm(uid)

    victim = next(p for p in game.alive if p.role not in (MAFIA, DON))
    for m in game.alive_mafia:
        await game.kill_vote(m.user_id, victim.user_id)
    doctor = next(p for p in game.alive if p.role == DOCTOR)
    game.doctor_last = 0
    await game.heal(doctor.user_id, victim.user_id)
    await game.finish_night()

    assert victim.alive, "доктор должен был спасти"
    print("[ok] доктор спас игрока")


async def run_don_transfer():
    """Дон выбыл — главным становится следующий мафия."""
    bot = FakeBot()
    game = Game("DON", 1, bot)
    game.start_timer = lambda *a, **k: None
    for i in range(1, 8):  # 7 игроков => 2 мафии
        game.add_player(i, f"P{i}")
    await game.start_game(1)

    don = game.players[game.don_id]
    await game.kill_player(don)
    assert game.don_id != don.user_id
    assert game.player(game.don_id).role in (MAFIA, DON)
    print("[ok] передача роли дона")


async def run_afk_kick():
    """Два предупреждения — выгон."""
    bot = FakeBot()
    game = Game("AFK", 1, bot)
    game.start_timer = lambda *a, **k: None
    for i in range(1, 6):
        game.add_player(i, f"P{i}")
    await game.start_game(1)

    p = next(iter(game.players.values()))
    await game.warn(p, "тест")
    assert p.alive and p.warnings == 1
    await game.warn(p, "тест")
    assert not p.alive
    print("[ok] выгон за 2 предупреждения")


async def main():
    await run_missed_tasks()
    await run_doctor_saves()
    await run_don_transfer()
    await run_afk_kick()
    for n in (5, 7, 10, 15):
        await run_game(n)
    print("Все проверки пройдены.")


asyncio.run(main())