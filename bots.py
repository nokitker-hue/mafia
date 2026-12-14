"""Боты: простые случайные действия вместо живых игроков.

Работают в /demo и в обычной игре, если хост добавил ботов в лобби.
"""

import asyncio
import random

from game import DON, DOCTOR, MAFIA, NIGHT, SHERIFF, VOTE

PAUSE = (0.05, 0.2)         # пауза бота в секундах — чтобы не отвечали хором
TALK_CHANCE = 0.5           # иногда бот-мафия пишет союзникам
PASS_CHANCE = 0.10          # иногда бот пасует

MAFIA_TALK = ["давай его", "я за соседа", "он подозрительный", "его и уберём"]


async def pause():
    await asyncio.sleep(random.uniform(*PAUSE))


async def play_night(game):
    """Ночь: боты решают примеры и делают случайные ходы."""
    for p in list(game.alive):
        if not p.is_bot:
            continue
        await pause()
        if game.phase != NIGHT:
            return
        await game.handle_tasks(p.user_id, " ".join(str(v) for _, v in p.tasks))

    victims = [p for p in game.alive if p.role not in (MAFIA, DON)]
    for mafia in list(game.alive_mafia):
        if not mafia.is_bot or not victims:
            continue
        await pause()
        if game.phase != NIGHT:
            return
        if random.random() < TALK_CHANCE:
            await game.mafia_chat(mafia.user_id, random.choice(MAFIA_TALK))
        await game.kill_vote(mafia.user_id, random.choice(victims).user_id)

    doctor = next((p for p in game.alive if p.role == DOCTOR and p.is_bot), None)
    if doctor:
        await pause()
        allowed = [p for p in game.alive if p.user_id != game.doctor_last]
        if allowed and game.phase == NIGHT:
            await game.heal(doctor.user_id, random.choice(allowed).user_id)

    sheriff = next((p for p in game.alive if p.role == SHERIFF and p.is_bot), None)
    if sheriff:
        await pause()
        allowed = [p for p in game.alive if p.user_id != sheriff.user_id]
        if allowed and game.phase == NIGHT:
            await game.check(sheriff.user_id, random.choice(allowed).user_id)


async def play_vote(game):
    """Голосование: случайный живой или пас."""
    for p in list(game.alive):
        if not p.is_bot or p.vote:
            continue
        await pause()
        if game.phase != VOTE:
            return
        others = [x.user_id for x in game.alive if x.user_id != p.user_id]
        if not others or random.random() < PASS_CHANCE:
            await game.cast_vote(p.user_id, 0)
        else:
            await game.cast_vote(p.user_id, random.choice(others))
