"""Точка входа. Здесь только Telegram: команды, кнопки, тексты."""

import asyncio
import random
import string

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    BotCommand,
    InlineKeyboardButton as Button,
    InlineKeyboardMarkup as Keyboard,
    Message,
)

import config
from game import DISCUSSION, END, LOBBY, NIGHT, ROLES, VOTE, Game
from storage import Storage

if not config.BOT_TOKEN:
    raise SystemExit("Нет BOT_TOKEN: скопируй .env.example в .env и вставь токен.")

bot = Bot(config.BOT_TOKEN)
dp = Dispatcher()
games: dict[str, Game] = {}  # код игры -> игра
admin_users: set[int] = set()
storage = Storage(config.DB_PATH)


def save(game: Game):
    if game.phase == END:
        storage.delete(game.code)
    else:
        storage.save(game)


bot.save_game = save


async def restore_games():
    """Вернуть игры после перезапуска процесса. Фаза продолжается с новым таймером."""
    for game in storage.load(bot):
        games[game.code] = game
        if game.phase == ROLES:
            game.start_timer(game.durations["confirm"], game.start_night)
        elif game.phase == NIGHT:
            game.start_timer(game.durations["night"], game.finish_night)
        elif game.phase == DISCUSSION:
            game.start_timer(game.durations["discussion"], game.start_vote)
        elif game.phase == VOTE:
            game.start_timer(game.durations["vote"], game.finish_vote)


# ---------- вспомогательное ----------

def new_code() -> str:
    while True:
        code = "".join(random.choices(string.ascii_uppercase, k=4))
        if code not in games:
            return code


def find_game(user_id: int) -> Game | None:
    """Игра, в которой состоит игрок и которая ещё не закончилась."""
    for game in games.values():
        if user_id in game.players and game.phase != END:
            return game
    return None


def game_from_callback(data: str) -> Game | None:
    """callback_data выглядит так: действие:КОД[:цель]."""
    parts = data.split(":")
    return games.get(parts[1]) if len(parts) > 1 else None


async def join(message: Message, code: str):
    if code == config.ADMIN_CODE:
        admin_users.add(message.from_user.id)
        await message.answer("✅ Админ-доступ включён. Используй /admin")
        return
    game = games.get(code)
    if not game:
        await message.answer("Игра с таким кодом не найдена.")
        return

    error = game.add_player(message.from_user.id, message.from_user.first_name)
    if error:
        await message.answer(error)
        return

    await message.answer(f"✅ Ты в игре {code}. Ждём старта.")
    save(game)
    await game.refresh_lobby()


async def create_demo(user_id: int, name: str, bots_count: int):
    """Одиночная игра: человек и боты. Роли выдаются сразу."""
    for code in [c for c, g in games.items() if g.phase == END]:
        games.pop(code, None)          # подчищаем отыгранные столы

    code = new_code()
    game = Game(code, user_id, bot)
    game.make_demo(user_id, name, bots_count)
    games[code] = game
    await game.start_game(user_id)
    save(game)
    return game


# ---------- команды ----------

@dp.message(CommandStart(deep_link=True))
async def start_with_code(message: Message, command: CommandObject):
    code = (command.args or "").replace("join_", "").upper()
    await join(message, code)


@dp.message(CommandStart())
async def start(message: Message):
    game = find_game(message.from_user.id)
    if game:
        await message.answer(f"Ты в игре {game.code}.")
        return
    await message.answer(
        "Привет! Это «Мафия».\n\n"
        "/demo — играть одному с ботами\n"
        "/newgame — создать игру для друзей\n"
        "/join КОД — войти в игру\n"
        "/bots [число] — добавить ботов в лобби (хост)\n"
        "/myrole — моя роль\n"
        "/help — правила",
    )


@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer(
        "Как играть:\n"
        "1. Хост создаёт игру: /newgame. Остальные входят: /join КОД.\n"
        "2. Ночью все решают примеры. Мафия, доктор и шериф делают ход.\n"
        "3. Днём обсуждаете вслух и голосуете в боте.\n"
        "4. Голосование открытое: все видят, кто за кого проголосовал.\n"
        "5. После выбытия и в финале роли игроков раскрываются.\n"
        "6. Пропустил примеры или голосование — предупреждение. Два — выгон.\n\n"
        "/players — список живых и выбывших\n"
        "/bots [число] — добавить ботов в лобби (только хост)\n"
        "/leave — выйти из лобби\n"
        "/cancel — отменить игру (только хост)\n"
        "/checks — проверки шерифа",
    )


@dp.message(Command("bots"))
async def bots_cmd(message: Message, command: CommandObject):
    """Хост может добрать ботов до минимального состава или указать число."""
    game = find_game(message.from_user.id)
    if not game:
        await message.answer("Сначала создай игру: /newgame")
        return
    if message.from_user.id != game.host_id:
        await message.answer("Добавлять ботов может только хост.")
        return
    if game.phase != LOBBY:
        await message.answer("Ботов можно добавлять только в лобби.")
        return

    raw_count = (command.args or "").strip()
    if raw_count:
        if not raw_count.isdigit():
            await message.answer("Пример: /bots 2")
            return
        count = int(raw_count)
    else:
        count = max(0, config.MIN_PLAYERS - len(game.players))
        if count == 0:
            await message.answer("Игроков уже достаточно. Если нужны ещё боты, укажи число: /bots 1")
            return

    error = game.add_bots(count)
    if error:
        await message.answer(error)
        return
    save(game)
    await message.answer(f"✅ Добавил ботов: {count}.")
    await game.refresh_lobby()


@dp.message(Command("myrole"))
async def my_role(message: Message):
    game = find_game(message.from_user.id)
    if not game:
        await message.answer("Ты не в игре.")
    elif game.phase == LOBBY:
        await message.answer("Игра ещё не началась.")
    else:
        await message.answer(game.role_text(game.player(message.from_user.id)))


@dp.message(Command("players"))
async def players_cmd(message: Message):
    game = find_game(message.from_user.id)
    if not game:
        await message.answer("Ты не в игре.")
    else:
        await message.answer(game.players_text())


@dp.message(Command("admin"))
async def admin_cmd(message: Message):
    if message.from_user.id not in admin_users:
        await message.answer("Нет доступа. Введи специальный код командой /join КОД.")
        return
    if not games:
        await message.answer("📊 Активных игр нет.")
        return
    lines = ["📊 Админ-панель", ""]
    for game in games.values():
        lines.append(f"🎭 {game.code}: {game.phase}, день {game.day}, игроков {len(game.players)}")
        for p in game.players.values():
            role = p.role or "роль ещё не выдана"
            state = "жив" if p.alive else "выбыл"
            lines.append(f"• {p.name}: {role}, {state}, предупреждений {p.warnings}")
    await message.answer("\n".join(lines))


@dp.message(Command("leave"))
async def leave_cmd(message: Message):
    game = find_game(message.from_user.id)
    if not game:
        await message.answer("Ты не в игре.")
        return
    if game.phase != LOBBY:
        player = game.player(message.from_user.id)
        if not player or not player.alive:
            await message.answer("Ты уже не участвуешь в игре.")
            return
        await game.kill_player(player)
        save(game)
        await message.answer("Ты вышел из действующей игры.")
        return
    if message.from_user.id == game.host_id:
        await message.answer("Ты хост. Отменить игру: /cancel")
        return
    game.remove_player(message.from_user.id)
    await message.answer("Ты вышел из лобби.")
    await game.refresh_lobby()


@dp.message(Command("cancel"))
async def cancel_cmd(message: Message):
    game = find_game(message.from_user.id)
    if not game:
        await message.answer("Ты не в игре.")
        return
    if message.from_user.id != game.host_id:
        await message.answer("Отменить игру может только хост.")
        return
    await game.cancel()
    games.pop(game.code, None)
    await message.answer("Игра отменена.")


@dp.message(Command("checks"))
async def checks_cmd(message: Message):
    game = find_game(message.from_user.id)
    if not game:
        await message.answer("Ты не в игре.")
        return
    notes = game.check_log(message.from_user.id)
    await message.answer(notes)


@dp.message(Command("demo"))
async def demo(message: Message, command: CommandObject):
    if find_game(message.from_user.id):
        await message.answer("Сначала доиграй текущую игру.")
        return

    bots_count = 6
    if command.args and command.args.strip().isdigit():
        bots_count = max(4, min(14, int(command.args.strip())))

    await message.answer(
        f"🎮 Одиночная игра: ты и {bots_count} ботов.\n"
        f"Роли уже раздаются. Играем!",
    )
    await create_demo(message.from_user.id, message.from_user.first_name, bots_count)


@dp.callback_query(F.data.startswith("again:"))
async def play_again(cb: CallbackQuery):
    bots_count = int(cb.data.split(":")[1])
    if find_game(cb.from_user.id):
        await cb.answer("Ты уже в игре", show_alert=True)
        return
    await cb.answer("Новая игра!")
    await create_demo(cb.from_user.id, cb.from_user.first_name, bots_count)


@dp.message(Command("newgame"))
async def newgame(message: Message):
    if find_game(message.from_user.id):
        await message.answer("Ты уже в игре.")
        return

    # убираем мусор от завершённых игр
    for code in [c for c, g in games.items() if g.phase == END and message.from_user.id in g.players]:
        games.pop(code, None)

    code = new_code()
    game = Game(code, message.from_user.id, bot)
    games[code] = game
    game.add_player(message.from_user.id, message.from_user.first_name)

    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=join_{code}"
    await message.answer(
        f"🎭 Игра {code} создана.\n"
        f"Ссылка для друзей: {link}\n"
        f"Или пусть пришлют боту /join {code}\n"
        f"Нужно минимум {config.MIN_PLAYERS} игроков.",
        reply_markup=Keyboard(inline_keyboard=[
            [Button(text="🔗 Позвать друзей", url=link)],
        ]),
    )
    await game.refresh_lobby()


@dp.message(Command("join"))
async def join_cmd(message: Message, command: CommandObject):
    await join(message, (command.args or "").strip().upper())


# ---------- лобби ----------

@dp.callback_query(F.data.startswith("leave:"))
async def leave_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game or game.phase != LOBBY:
        await cb.answer("Игра уже началась", show_alert=True)
        return
    if cb.from_user.id == game.host_id:
        await cb.answer("Хост не может выйти. Отмени игру: /cancel", show_alert=True)
        return

    game.remove_player(cb.from_user.id)
    await cb.answer("Ты вышел")
    await cb.message.edit_text("Ты вышел из лобби.")
    await game.refresh_lobby()


@dp.callback_query(F.data.startswith("start:"))
async def start_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game:
        await cb.answer("Игра не найдена", show_alert=True)
        return

    error = await game.start_game(cb.from_user.id)
    if error:
        await cb.answer(error, show_alert=True)
        return
    save(game)
    await cb.answer("Игра началась!")


@dp.callback_query(F.data.startswith("skiproles:"))
async def skip_roles_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game:
        await cb.answer("Игра не найдена", show_alert=True)
        return
    error = await game.skip_roles(cb.from_user.id)
    if error:
        await cb.answer(error, show_alert=True)
        return
    save(game)
    await cb.answer("Подтверждения пропущены")


@dp.callback_query(F.data.startswith("skipdiscussion:"))
async def skip_discussion_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game:
        await cb.answer("Игра не найдена", show_alert=True)
        return
    error = await game.skip_discussion(cb.from_user.id)
    if error:
        await cb.answer(error, show_alert=True)
        return
    save(game)
    await cb.answer("Обсуждение пропущено")


@dp.callback_query(F.data.startswith("confirm:"))
async def confirm_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if game and game.phase == ROLES:
        await game.confirm(cb.from_user.id)
        save(game)
    await cb.answer("Принято")


# ---------- ночь ----------

@dp.callback_query(F.data.startswith("kill:"))
async def kill_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game or game.phase != NIGHT:
        await cb.answer("Сейчас нельзя", show_alert=True)
        return
    await game.kill_vote(cb.from_user.id, int(cb.data.split(":")[2]))
    save(game)
    await cb.answer("Голос учтён")


@dp.callback_query(F.data.startswith("heal:"))
async def heal_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game or game.phase != NIGHT:
        await cb.answer("Сейчас нельзя", show_alert=True)
        return
    await game.heal(cb.from_user.id, int(cb.data.split(":")[2]))
    save(game)
    await cb.answer("Готово")


@dp.callback_query(F.data.startswith("check:"))
async def check_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game or game.phase != NIGHT:
        await cb.answer("Сейчас нельзя", show_alert=True)
        return
    await game.check(cb.from_user.id, int(cb.data.split(":")[2]))
    save(game)
    await cb.answer("Проверено")


# ---------- день ----------

@dp.callback_query(F.data.startswith("vote:"))
async def vote_pressed(cb: CallbackQuery):
    game = game_from_callback(cb.data)
    if not game or game.phase != VOTE:
        await cb.answer("Голосование закрыто", show_alert=True)
        return
    await game.cast_vote(cb.from_user.id, int(cb.data.split(":")[2]))
    save(game)
    await cb.answer("Голос принят")


# ---------- текстовые сообщения ----------

@dp.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message):
    game = find_game(message.from_user.id)
    if not game:
        await message.answer("Сначала /newgame или /join КОД.")
        return
    if game.phase == NIGHT:
        if await game.handle_tasks(message.from_user.id, message.text):
            return
        player = game.player(message.from_user.id)
        if player and player.role in ("mafia", "don"):
            await game.mafia_chat(message.from_user.id, message.text)
        elif player and player.alive:
            await message.answer("Ночью отправь ответы на все три примера через пробел.")


# ---------- запуск ----------

async def setup_commands():
    """Команды, которые Telegram показывает в выплывающем меню бота."""
    await bot.set_my_commands([
        BotCommand(command="start", description="Открыть главное меню"),
        BotCommand(command="newgame", description="Создать игру"),
        BotCommand(command="join", description="Войти по коду"),
        BotCommand(command="players", description="Показать игроков"),
        BotCommand(command="bots", description="Добавить ботов (хост)"),
        BotCommand(command="myrole", description="Показать мою роль"),
        BotCommand(command="leave", description="Выйти из игры"),
        BotCommand(command="cancel", description="Отменить игру (хост)"),
        BotCommand(command="demo", description="Играть одному с ботами"),
        BotCommand(command="checks", description="Проверки шерифа"),
        BotCommand(command="help", description="Правила игры"),
        BotCommand(command="admin", description="Статистика администратора"),
    ])

async def main():
    print("Бот запущен. Остановка — Ctrl+C")
    await setup_commands()
    await restore_games()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
