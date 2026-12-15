"""Вся логика игры. Про Telegram знает только то, что умеет отправлять сообщения."""

import asyncio
import random
from dataclasses import dataclass, field

from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup as Keyboard

import config

# роли
MAFIA = "mafia"
DON = "don"
DOCTOR = "doctor"
SHERIFF = "sheriff"
CIVILIAN = "civilian"

ROLE_NAMES = {
    MAFIA: "Мафия",
    DON: "Дон мафии",
    DOCTOR: "Доктор",
    SHERIFF: "Шериф",
    CIVILIAN: "Мирный",
}

# фазы игры
LOBBY = "lobby"
ROLES = "roles"
NIGHT = "night"
DISCUSSION = "discussion"
VOTE = "vote"
END = "end"

PHASE_NAMES = {
    LOBBY: "лобби",
    ROLES: "раздача ролей",
    NIGHT: "ночь",
    DISCUSSION: "обсуждение",
    VOTE: "голосование",
    END: "игра окончена",
}

# имена ботов для одиночной игры
BOT_NAMES = [
    "Андрей", "Марина", "Тимур", "Олеся", "Вадик", "Соня",
    "Рома", "Кира", "Стас", "Лиза", "Макс", "Вера", "Дэн", "Ася",
]


@dataclass
class Player:
    user_id: int
    name: str
    role: str = ""
    alive: bool = True
    confirmed: bool = False
    warnings: int = 0
    is_bot: bool = False                        # бот в одиночной игре

    tasks: list = field(default_factory=list)   # [(пример, ответ), ...]
    solved: bool = False                        # решил ли примеры ночью
    acted: bool = False                         # сделал ли ночной ход (лечение/проверка/убийство)
    checks: list = field(default_factory=list)  # проверки шерифа
    mafia_vote: int = 0                         # за кого голосует мафия (0 — не голосовал)
    vote: int = 0                               # днём: 0 — не голосовал, -1 — пас


class Game:
    def __init__(self, code: str, host_id: int, bot):
        self.code = code
        self.host_id = host_id
        self.bot = bot

        self.players: dict[int, Player] = {}
        self.order: list[int] = []          # порядок вступления, для передачи «дона»
        self.phase = LOBBY
        self.day = 0

        self.don_id = 0
        self.doctor_last = 0                # кого доктор лечил прошлой ночью
        self.night_kill = 0                 # кого выбрала мафия
        self.night_saved = 0                # кого лечил доктор

        self.timer = None
        self.version = 0                    # защита от устаревших таймеров
        self.bot_speed = 1.0                # множитель пауз ботов (0 — мгновенно, для тестов)
        self.status_message_ids: dict[int, int] = {}

        # длительности фаз (в демо-игре их можно сократить)
        self.durations = {
            "confirm": config.CONFIRM_SECONDS,
            "night": config.NIGHT_SECONDS,
            "discussion": config.DISCUSSION_SECONDS,
            "vote": config.VOTE_SECONDS,
        }

    # ---------- игроки и отправка ----------

    @property
    def alive(self) -> list[Player]:
        return [p for p in self.players.values() if p.alive]

    @property
    def alive_mafia(self) -> list[Player]:
        return [p for p in self.alive if p.role in (MAFIA, DON)]

    @property
    def bots(self) -> list[Player]:
        return [p for p in self.players.values() if p.is_bot]

    def player(self, user_id: int) -> Player | None:
        return self.players.get(user_id)

    def all_players(self) -> list[Player]:
        return list(self.players.values())

    async def send(self, user_id: int, text: str, kb: Keyboard | None = None):
        p = self.players.get(user_id)
        if p and p.is_bot:
            return None                 # ботам в Telegram писать некуда
        try:
            return await self.bot.send_message(user_id, text, reply_markup=kb)
        except Exception as e:
            print(f"Не смог отправить {user_id}: {e}")
            return None

    async def send_status(self, user_id: int, text: str, kb: Keyboard | None = None):
        """Обновить последнее статусное сообщение игрока или создать его."""
        if user_id < 0:
            return
        message_id = self.status_message_ids.get(user_id)
        if message_id:
            try:
                await self.bot.edit_message_text(
                    chat_id=user_id,
                    message_id=message_id,
                    text=text,
                    reply_markup=kb,
                )
                return
            except Exception:
                pass
        message = await self.send(user_id, text, kb)
        if message:
            self.status_message_ids[user_id] = message.message_id

    async def send_night_image(self):
        for p in self.alive_humans:
            try:
                await self.bot.send_photo(
                    p.user_id,
                    config.NIGHT_IMAGE_URL,
                    caption="🌙 Спокойной ночи! Ночь начинается.",
                )
            except Exception as e:
                print(f"Не смог отправить картинку ночи игроку {p.user_id}: {e}")

    async def send_many(self, players: list[Player], text: str, kb: Keyboard | None = None):
        for p in players:
            await self.send(p.user_id, text, kb)

    def start_timer(self, seconds: int, func):
        """Через seconds секунд вызвать func, если фаза не успела смениться."""
        self.version += 1
        version = self.version
        if self.timer:
            self.timer.cancel()

        async def runner():
            try:
                await asyncio.sleep(seconds)
                if self.version != version:
                    return
                await func()
            except asyncio.CancelledError:
                pass
            except Exception as e:
                print(f"Ошибка таймера: {e}")

        self.timer = asyncio.create_task(runner())

    # ---------- лобби ----------

    def add_player(self, user_id: int, name: str) -> str | None:
        if self.phase != LOBBY:
            return "Игра уже началась."
        if user_id in self.players:
            return "Ты уже в лобби."
        if len(self.players) >= config.MAX_PLAYERS:
            return "Лобби заполнено."
        self.players[user_id] = Player(user_id, name)
        self.order.append(user_id)
        return None

    def add_bot(self, name: str) -> Player:
        """Бот занимает место игрока. Отрицательный id — чтобы не путать с людьми."""
        user_id = -(len(self.players) + 1)
        while user_id in self.players:
            user_id -= 1
        p = Player(user_id=user_id, name=name, is_bot=True, confirmed=True)
        self.players[user_id] = p
        self.order.append(user_id)
        return p

    def add_bots(self, count: int) -> str | None:
        """Добавить случайных ботов в обычное лобби."""
        if self.phase != LOBBY:
            return "Игра уже началась."
        if count < 1:
            return "Укажи положительное число ботов."
        if len(self.players) + count > config.MAX_PLAYERS:
            free = config.MAX_PLAYERS - len(self.players)
            return f"Можно добавить максимум {free} ботов."
        used_names = {p.name for p in self.players.values()}
        names = [name for name in BOT_NAMES if name not in used_names]
        if len(names) < count:
            return "Не хватило имён для такого количества ботов."
        for name in random.sample(names, count):
            self.add_bot(name)
        return None

    @property
    def has_bots(self) -> bool:
        return any(p.is_bot for p in self.players.values())

    @property
    def bots_count(self) -> int:
        return sum(1 for p in self.players.values() if p.is_bot)

    @property
    def alive_humans(self) -> list[Player]:
        return [p for p in self.alive if not p.is_bot]

    def remove_player(self, user_id: int):
        self.players.pop(user_id, None)
        if user_id in self.order:
            self.order.remove(user_id)

    async def cancel(self):
        """Отменить игру и уведомить всех живых людей."""
        self.phase = END
        self.version += 1
        if self.timer:
            self.timer.cancel()
        await self.send_many(self.alive_humans, "❌ Игра отменена хостом.")
        self._save_state()

    def check_log(self, user_id: int) -> str:
        player = self.player(user_id)
        if not player or player.role != SHERIFF:
            return "Эта команда доступна только шерифу."
        if not player.checks:
            return "🔍 Ты ещё никого не проверял."
        return "🔍 Твои проверки:\n" + "\n".join(
            f"• {name} — {result}" for name, result in player.checks
        )

    def players_text(self) -> str:
        lines = [f"🎭 Игра {self.code} · день {self.day}"]
        if self.phase == LOBBY:
            lines.append("Статус: лобби")
        else:
            lines.append(f"Статус: {PHASE_NAMES.get(self.phase, self.phase)}")

        alive = [p.name for p in self.alive]
        dead = [p.name for p in self.players.values() if not p.alive]
        lines.append(f"\nЖивы ({len(alive)}): {', '.join(alive) or '—'}")
        if dead:
            lines.append(f"Выбыли: {', '.join(dead)}")
        return "\n".join(lines)

    def lobby_text(self) -> str:
        names = ", ".join(p.name for p in self.players.values())
        return (
            f"🎭 Лобби {self.code}\n"
            f"Игроки ({len(self.players)}/{config.MAX_PLAYERS}): {names}\n"
            f"Минимум игроков: {config.MIN_PLAYERS}\n"
            f"Ботов: {self.bots_count}"
        )

    def lobby_kb(self) -> Keyboard:
        return Keyboard(inline_keyboard=[
            [Button(text="▶️ Начать игру", callback_data=f"start:{self.code}")],
            [Button(text="🚪 Выйти", callback_data=f"leave:{self.code}")],
        ])

    async def refresh_lobby(self):
        for p in self.players.values():
            await self.send(p.user_id, self.lobby_text(), self.lobby_kb())

    # ---------- раздача ролей ----------

    def role_text(self, p: Player) -> str:
        role = p.role
        if role in (MAFIA, DON):
            allies = [m.name for m in self.alive_mafia if m.user_id != p.user_id]
            text = f"🔪 Твоя роль: {ROLE_NAMES[role].upper()}\nСоюзники: {', '.join(allies) or 'нет'}"
            if p.user_id == self.don_id:
                text += "\nТы главный: твой голос решает, кого убить."
            return text
        if role == DOCTOR:
            return "🩺 Твоя роль: ДОКТОР\nНочью лечишь одного игрока. Себя можно, но не два раза подряд."
        if role == SHERIFF:
            return "🔍 Твоя роль: ШЕРИФ\nНочью проверяешь игрока: мафия или нет."
        return "🧑‍🌾 Твоя роль: МИРНЫЙ\nНочью решаешь примеры и ждёшь утра."

    async def start_game(self, user_id: int) -> str | None:
        if user_id != self.host_id:
            return "Начать может только хост."
        if self.phase != LOBBY:
            return "Игра уже началась."
        if len(self.players) < config.MIN_PLAYERS:
            return f"Нужно минимум {config.MIN_PLAYERS} игроков."

        count = len(self.players)
        mafia_count = max(1, (count - 1) // 3)
        roles = [DON] + [MAFIA] * (mafia_count - 1) + [DOCTOR, SHERIFF]
        roles += [CIVILIAN] * (count - len(roles))
        random.shuffle(roles)

        for p, role in zip(self.players.values(), roles):
            p.role = role
        self.don_id = next(p.user_id for p in self.players.values() if p.role == DON)

        self.phase = ROLES
        for p in self.players.values():
            await self.send(p.user_id, self.role_text(p), self.confirm_kb())
            if p.is_bot:
                p.confirmed = True

        await self.send(self.host_id, "Хост может не ждать подтверждений:", self.skip_roles_kb())
        self.start_timer(self.durations["confirm"], self.start_night)
        return None

    def confirm_kb(self) -> Keyboard:
        return Keyboard(inline_keyboard=[
            [Button(text="✅ Понял", callback_data=f"confirm:{self.code}")],
        ])

    def skip_roles_kb(self) -> Keyboard:
        return Keyboard(inline_keyboard=[
            [Button(text="⏭ Не ждать подтверждений", callback_data=f"skiproles:{self.code}")],
        ])

    async def skip_roles(self, user_id: int) -> str | None:
        if user_id != self.host_id:
            return "Пропустить подтверждения может только хост."
        if self.phase != ROLES:
            return "Сейчас нет этапа подтверждения ролей."
        await self.start_night()
        return None

    async def confirm(self, user_id: int):
        p = self.player(user_id)
        if not p or self.phase != ROLES or p.confirmed:
            return
        p.confirmed = True
        await self.send(user_id, "✅ Принято. Ждём остальных.")
        if all(x.confirmed for x in self.players.values()):
            await self.start_night()

    def make_demo(self, human_id: int, human_name: str, bots_count: int):
        """Одиночная игра: человек и боты. Роли выдаст start_game()."""
        self.durations = {
            "confirm": 120,     # ждём, пока человек нажмёт «Понял»
            "night": 40,
            "discussion": 0,    # обсуждать не с кем — сразу к голосованию
            "vote": 30,
        }
        self.add_player(human_id, human_name)
        for name in BOT_NAMES[:bots_count]:
            self.add_bot(name)

    # ---------- ночь ----------

    def make_tasks(self, count: int) -> list:
        tasks = []
        for _ in range(count):
            kind = random.choice("+-*÷")
            if kind == "+":
                a, b = random.randint(2, 19), random.randint(2, 19)
                tasks.append((f"{a} + {b}", a + b))
            elif kind == "-":
                a = random.randint(10, 25)
                b = random.randint(2, a - 1)
                tasks.append((f"{a} - {b}", a - b))
            elif kind == "*":
                a, b = random.randint(2, 9), random.randint(2, 9)
                tasks.append((f"{a} × {b}", a * b))
            else:
                b, ans = random.randint(2, 9), random.randint(2, 9)
                tasks.append((f"{b * ans} ÷ {b}", ans))
        return tasks

    def target_kb(self, action: str, skip: int = 0, skip_mafia: bool = False) -> Keyboard:
        """Список кнопок с живыми игроками (целью ночного хода)."""
        targets = [
            p for p in self.alive
            if p.user_id != skip and not (skip_mafia and p.role in (MAFIA, DON))
        ]
        if not targets:  # остальных живых нет — разрешаем цель, которую хотели пропустить
            targets = [p for p in self.alive][:1]

        rows = [
            [Button(text=p.name, callback_data=f"{action}:{self.code}:{p.user_id}")]
            for p in targets
        ]
        return Keyboard(inline_keyboard=rows)

    async def start_night(self):
        if self.phase in (END, NIGHT):
            return
        self.phase = NIGHT
        self.day += 1
        self.night_kill = 0
        self.night_saved = 0

        for p in self.alive:
            active = p.role in (MAFIA, DON, DOCTOR, SHERIFF)
            p.tasks = self.make_tasks(3)
            p.solved = False
            p.acted = False
            p.mafia_vote = 0
            p.vote = 0

        await self.send_night_image()

        for p in self.alive:
            lines = "\n".join(f"{i}. {t[0]}" for i, t in enumerate(p.tasks, 1))
            await self.send(
                p.user_id,
                f"🌙 Ночь {self.day}.\nРеши примеры и отправь ответы через пробел:\n"
                f"{lines}\n\nНапример: 12 27 9",
            )

        for p in self.alive_mafia:
            await self.send(p.user_id, "Кого убиваем?", self.target_kb("kill", skip_mafia=True))
        doctor = next((p for p in self.alive if p.role == DOCTOR), None)
        if doctor:
            await self.send(doctor.user_id, "Кого лечим?", self.target_kb("heal", skip=self.doctor_last))
        sheriff = next((p for p in self.alive if p.role == SHERIFF), None)
        if sheriff:
            await self.send(sheriff.user_id, "Кого проверяем?", self.target_kb("check"))

        self.start_timer(self.durations["night"], self.finish_night)

        if self.has_bots:
            from bots import play_night
            asyncio.create_task(play_night(self))

        self._save_state()

    async def handle_tasks(self, user_id: int, text: str) -> bool:
        """Возвращает True, если сообщение было ответом на примеры."""
        p = self.player(user_id)
        if not p or self.phase != NIGHT or not p.alive or p.solved:
            return False

        parts = text.replace(",", " ").split()
        if not parts or not all(x.lstrip("-").isdigit() for x in parts):
            return False

        if len(parts) != len(p.tasks):
            await self.send(user_id, f"Нужно {len(p.tasks)} чисел через пробел.")
            return True

        wrong = [i for i, part in enumerate(parts, 1) if int(part) != p.tasks[i - 1][1]]
        if wrong:
            nums = ", №".join(str(i) for i in wrong)
            await self.send(user_id, f"❌ Неверно: пример №{nums}. Попробуй ещё.")
            return True

        p.solved = True
        await self.send(user_id, "✅ Примеры решены. Ждём утра.")
        await self.maybe_end_night()
        return True

    def night_done(self) -> bool:
        """Ночь можно заканчивать: все живые люди сделали свои ходы."""
        if self.phase != NIGHT:
            return False

        for p in self.alive:
            if not p.solved:            # и боты, и человек должны решить примеры
                return False
            if p.role in (MAFIA, DON) and not p.mafia_vote:
                return False
            if p.role == DOCTOR and not p.acted:
                return False
            if p.role == SHERIFF and not p.acted:
                return False
        return True

    async def maybe_end_night(self):
        """Не ждём таймер, если все живые уже сделали свои ходы."""
        if self.night_done():
            await self.finish_night()

    async def mafia_chat(self, user_id: int, text: str):
        p = self.player(user_id)
        if not p or self.phase != NIGHT or not p.alive or p.role not in (MAFIA, DON):
            return
        for ally in self.alive_mafia:
            if ally.user_id != user_id:
                await self.send(ally.user_id, f"💬 {p.name}: {text}")

    async def kill_vote(self, user_id: int, target_id: int):
        p = self.player(user_id)
        if not p or self.phase != NIGHT or not p.alive or p.role not in (MAFIA, DON):
            return
        target = self.players.get(target_id)
        if not target or not target.alive or target.role in (MAFIA, DON):
            await self.send(user_id, "Этого игрока выбрать нельзя.")
            return
        p.mafia_vote = target_id

        votes = {}
        for m in self.alive_mafia:
            if m.mafia_vote:
                votes[m.mafia_vote] = votes.get(m.mafia_vote, 0) + 1
        tally = ", ".join(f"{self.players[k].name}: {v}" for k, v in votes.items())
        text = f"🔪 {p.name} → {self.players[target_id].name}\nГолоса: {tally}"

        if p.user_id == self.don_id:
            self.night_kill = target_id
            text += f"\n👑 Дон решил: {self.players[target_id].name}."
        await self.send_many(self.alive_mafia, text)
        p.acted = True
        await self.maybe_end_night()

    async def heal(self, user_id: int, target_id: int):
        p = self.player(user_id)
        if not p or p.role != DOCTOR or not p.alive or self.phase != NIGHT:
            return
        target = self.players.get(target_id)
        if not target or not target.alive or target_id == self.doctor_last:
            await self.send(user_id, "Этого игрока лечить нельзя.")
            return
        self.night_saved = target_id
        self.doctor_last = target_id
        p.acted = True
        await self.send(user_id, "🩺 Принято.")
        await self.maybe_end_night()

    async def check(self, user_id: int, target_id: int):
        p = self.player(user_id)
        if not p or p.role != SHERIFF or not p.alive or self.phase != NIGHT:
            return
        target = self.players.get(target_id)
        if not target or not target.alive or target_id == user_id:
            await self.send(user_id, "Этого игрока проверить нельзя.")
            return
        answer = "мафия" if target.role in (MAFIA, DON) else "не мафия"
        p.acted = True
        p.checks.append((target.name, answer))
        await self.send(user_id, f"🔍 {target.name} — {answer}.")
        await self.maybe_end_night()

    async def finish_night(self):
        if self.phase != NIGHT:
            return

        # кого выбрала мафия
        target = self.night_kill
        if not target:
            votes = [m.mafia_vote for m in self.alive_mafia if m.mafia_vote]
            if votes:
                counts = {v: votes.count(v) for v in votes}
                best = max(counts.values())
                target = random.choice([v for v, c in counts.items() if c == best])

        # смерть
        if target and target != self.night_saved and self.players[target].alive:
            victim = self.players[target]
            await self.send_many(
                self.all_players(),
                f"🌅 Утро {self.day}. Погиб: {victim.name}. Роль: {ROLE_NAMES[victim.role]}.",
            )
            await self.kill_player(victim)
            if self.phase == END:
                return
        else:
            await self.send_many(self.all_players(), f"🌅 Утро {self.day}. Никто не погиб.")

        # предупреждения тем, кто не решил примеры
        for p in list(self.alive):
            if not p.solved:
                await self.warn(p, "не решил примеры ночью")
                if self.phase == END:
                    return

        await self.start_discussion()

    # ---------- день ----------

    async def start_discussion(self):
        self.phase = DISCUSSION

        seconds = self.durations["discussion"]
        skip_kb = Keyboard(inline_keyboard=[
            [Button(text="⏭ Пропустить обсуждение", callback_data=f"skipdiscussion:{self.code}")],
        ])
        if self.has_bots:
            for p in self.alive_humans:
                await self.send_status(p.user_id, f"☀️ День {self.day}. Боты совещаются между собой.")
        else:
            for p in self.alive_humans:
                await self.send_status(p.user_id, f"☀️ День {self.day}. Обсуждайте вслух.\nЧерез {seconds} секунд начнётся голосование.")
        await self.send(self.host_id, "Хост может начать голосование раньше времени:", skip_kb)
        self.start_timer(seconds, self.start_vote)
        self._save_state()

    async def skip_discussion(self, user_id: int) -> str | None:
        """Хост может закончить обсуждение раньше таймера."""
        if user_id != self.host_id:
            return "Пропустить обсуждение может только хост."
        if self.phase != DISCUSSION:
            return "Сейчас нет этапа обсуждения."
        await self.start_vote()
        return None

    async def start_vote(self):
        if self.phase != DISCUSSION:
            return
        self.phase = VOTE
        for p in self.alive:
            p.vote = 0
            await self.send(p.user_id, "🗳 Голосуй:", self.vote_kb(p.user_id))

        seconds = self.durations["vote"]
        for p in self.alive_humans:
            await self.send_status(p.user_id, f"🗳 Голосование — {seconds} секунд.")
        self.start_timer(seconds, self.finish_vote)

        if self.has_bots:
            from bots import play_vote
            asyncio.create_task(play_vote(self))
        self._save_state()

    def _save_state(self):
        """Сохранить состояние, если бот подключил хранилище."""
        if hasattr(self.bot, "save_game"):
            self.bot.save_game(self)

    def vote_kb(self, user_id: int) -> Keyboard:
        rows = [
            [Button(text=p.name, callback_data=f"vote:{self.code}:{p.user_id}")]
            for p in self.alive if p.user_id != user_id
        ]
        rows.append([Button(text="😶 Пас", callback_data=f"vote:{self.code}:0")])
        return Keyboard(inline_keyboard=rows)

    async def cast_vote(self, user_id: int, target_id: int):
        p = self.player(user_id)
        if not p or self.phase != VOTE or not p.alive or p.vote:
            return
        if target_id and (target_id not in self.players or not self.players[target_id].alive):
            return
        p.vote = target_id if target_id else -1
        name = "пас" if p.vote == -1 else self.players[p.vote].name
        await self.send(user_id, f"🗳 Твой голос: {name}.")
        if all(x.vote for x in self.alive):
            await self.finish_vote()

    async def finish_vote(self):
        if self.phase != VOTE:
            return

        for p in list(self.alive):
            if not p.vote:
                await self.warn(p, "не голосовал днём")
                if self.phase == END:
                    return

        counts = {}
        for p in self.alive:
            if p.vote > 0:
                counts[p.vote] = counts.get(p.vote, 0) + 1

        lines = []
        for p in self.alive:
            if p.vote > 0:
                lines.append(f"{p.name} → {self.players[p.vote].name}")
            elif p.vote == -1:
                lines.append(f"{p.name} → пас")

        tally = ", ".join(f"{self.players[k].name}: {v}" for k, v in counts.items())
        text = f"📊 Итог голосования: {tally or 'голосов нет'}"
        if lines:
            text += "\n" + "\n".join(lines)

        kicked = None
        if counts:
            best = max(counts.values())
            leaders = [k for k, v in counts.items() if v == best]
            if len(leaders) == 1:
                kicked = self.players[leaders[0]]

        if kicked:
            text += f"\nИзгнан: {kicked.name}. Роль: {ROLE_NAMES[kicked.role]}."
        else:
            text += "\nНичья — никого не изгнали."

        await self.send_many(self.all_players(), text)

        if kicked:
            await self.kill_player(kicked)
            if self.phase == END:
                return

        await self.start_night()

    # ---------- смерть, предупреждения, победа ----------

    async def kill_player(self, p: Player):
        p.alive = False
        await self.send(
            p.user_id,
            f"💀 Ты выбыл. Твоя роль: {ROLE_NAMES[p.role]}. Дальше только наблюдаешь — молча.",
        )

        if p.user_id == self.don_id:
            # корона переходит следующему живому мафии по порядку вступления
            for user_id in self.order:
                heir = self.players[user_id]
                if heir.alive and heir.role in (MAFIA, DON):
                    self.don_id = heir.user_id
                    await self.send(heir.user_id, "👑 Ты теперь главный мафия. Твой голос решает.")
                    break

        await self.check_win()
        if self.phase == END:
            return

        # в одиночной игре человек выбыл: доигрываем быстро и показываем финал
        if self.has_bots and not self.alive_humans:
            self.durations = {"confirm": 1, "night": 2, "discussion": 1, "vote": 2}

    async def warn(self, p: Player, reason: str):
        p.warnings += 1
        if p.warnings >= 2:
            await self.send_many(
                self.all_players(),
                f"⚠️ {p.name} выгнан из игры (2 предупреждения). Роль: {ROLE_NAMES[p.role]}.",
            )
            await self.kill_player(p)
        else:
            await self.send(p.user_id, f"⚠️ Предупреждение: {reason}. Второе — выгон.")

    async def check_win(self):
        if self.phase == END:
            return
        mafia = len(self.alive_mafia)
        others = len(self.alive) - mafia
        if mafia == 0:
            await self.end_game("Победил город!")
        elif mafia >= others:
            await self.end_game("Победила мафия!")

    async def end_game(self, result: str):
        self.phase = END
        self.version += 1
        if self.timer:
            self.timer.cancel()

        lines = [f"🏁 {result}", f"Дней: {self.day}", "", "Все роли:"]
        for p in self.players.values():
            status = "жив" if p.alive else "выбыл"
            lines.append(f"{p.name} — {ROLE_NAMES[p.role]} ({status})")

        kb = None
        if self.has_bots:
            kb = Keyboard(inline_keyboard=[
                [Button(text="🔁 Играть снова", callback_data=f"again:{self.bots_count}")],
            ])
        await self.send_many(self.all_players(), "\n".join(lines), kb)
        self._save_state()
