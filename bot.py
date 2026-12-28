# -*- coding: utf-8 -*-
# «Генератор номеров: Телефоны» — Telegram-бот + мини-приложение (Web App)
# Бот раздаёт HTML-игру по кнопке и дублирует команды в чате.
import asyncio, json, os, random, re
from datetime import date
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.environ.get("BOT_TOKEN", "ВСТАВЬ_СЮДА_ТОКЕН")
WEBAPP_URL = os.environ.get("WEBAPP_URL", "https://ВАШ_ДОМЕН/")  # HTTPS обязателен!
PORT = int(os.environ.get("PORT", "8080"))
DB_FILE = Path("game_db.json")

SPIN_COST = 250
DAILY_BONUS = 300
START_COINS = 1500

CODES = [f"{n:03d}" for n in range(900, 1000)]
GOLD_CODES = {"900", "909", "916", "925", "926", "937", "962", "911", "921", "985", "987", "999"}
CITY_CODES = ["495", "499", "812", "383", "343", "861", "843", "863", "381"]
GOLD_TRIPLE = {"777", "999", "888"}
OK_TRIPLE = {"111", "222", "333", "444", "555", "666", "000"}
RARITY = [(4000, "🟡 Легендарный"), (1500, "🟣 Эпический"),
          (600, "🔵 Редкий"), (250, "🟢 Необычный"), (0, "⚪ Обычный")]

# ---------- база ----------
def load_db():
    if DB_FILE.exists():
        return json.loads(DB_FILE.read_text(encoding="utf-8"))
    return {}

def save_db(db):
    DB_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=1), encoding="utf-8")

def get_user(db, uid):
    return db.setdefault(str(uid), {
        "coins": START_COINS, "collection": [], "last_daily": "", "rolls": 0})

# ---------- генерация и оценка ----------
def fmt(code, rest):
    return f"+7 ({code}) {rest[:3]}-{rest[3:5]}-{rest[5:]}"

def longest_seq(s, step):
    best = cur = 1
    for i in range(1, len(s)):
        if ord(s[i]) - ord(s[i - 1]) == step:
            cur += 1
            best = max(best, cur)
        else:
            cur = 1
    return best

def rarity_of(price):
    for t, name in RARITY:
        if price >= t:
            return name

def analyze(code, rest):
    tags, bonus = [], 0
    def add(p, t):
        nonlocal bonus
        bonus += p
        tags.append(t)

    max_run = cur = 1
    for i in range(1, len(rest)):
        if rest[i] == rest[i - 1]:
            cur += 1
            max_run = max(max_run, cur)
        else:
            cur = 1
    if len(set(code + rest)) == 1:
        add(6000, "Все цифры номера одинаковые")
    elif max_run == 7:
        add(4000, "Семь одинаковых")
    elif max_run == 6:
        add(1500, "Шесть одинаковых")
    elif max_run == 5:
        add(600, "Пять одинаковых")
    elif max_run == 4:
        add(250, "Четыре одинаковых")
    if max_run == 3:
        tail = rest[-3:]
        if tail[0] == tail[1] == tail[2]:
            if tail in GOLD_TRIPLE:
                add(250, f"Блатная тройка {tail}")
            elif tail in OK_TRIPLE:
                add(120, f"Круглая тройка {tail}")
            else:
                add(80, f"Тройка {tail}")

    if re.fullmatch(r"(\d)\1(\d)\2(\d)\3", rest):
        add(150, "Три пары")
    elif re.fullmatch(r"(\d)\1(\d)\2", rest[-4:]):
        add(60, "Две пары на конце")
    if rest[4] == rest[6]:
        add(40, "Зеркальный хвост")
    if rest == rest[::-1]:
        add(250, "Палиндром")
    if re.fullmatch(r"(\d)(\d)(\d)\1\2\3", rest[-6:]):
        add(180, "Повтор 3+3")

    up, down = longest_seq(rest, 1), longest_seq(rest, -1)
    pts = {3: 60, 4: 120, 5: 300, 6: 700, 7: 1200}
    if pts.get(up):
        add(pts[up], f"Возрастающая серия из {up} цифр")
    if pts.get(down):
        add(pts[down], f"Убывающая серия из {down} цифр")

    if rest.endswith("000"):
        add(150, "Круглый номер")
    elif rest.endswith("00"):
        add(40, "Полукруглый номер")
    if code in CITY_CODES:
        add(250, f"Городской код {code}")
    elif code in GOLD_CODES:
        add(150, f"Золотой код {code}")

    return 100 + bonus, tags

def roll_number():
    r = random.random()
    if r < 0.03:
        code = random.choice(CITY_CODES)
    elif r < 0.10:
        code = random.choice(list(GOLD_CODES))
    else:
        code = random.choice(CODES)
    rest = "".join(random.choices("0123456789", k=7))
    if random.random() < 0.12:
        d = random.choice("0123456789")
        rest = rest[:4] + d * 3
    return code, rest

def do_spin(user):
    if user["coins"] < SPIN_COST:
        return None
    user["coins"] -= SPIN_COST
    user["rolls"] += 1
    code, rest = roll_number()
    price, tags = analyze(code, rest)
    return {"num": code + rest, "fmt": fmt(code, rest), "code": code,
            "rest": rest, "price": price, "tags": tags, "rar": rarity_of(price)}

# ---------- мини-приложение ----------
INDEX = Path(__file__).parent / "index.html"

async def serve_index(request):
    if not INDEX.exists():
        return web.Response(text="index.html не найден рядом с bot.py", status=500)
    return web.FileResponse(INDEX)

async def start_webserver():
    app = web.Application()
    app.router.add_get("/", serve_index)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

# ---------- клавиатуры ----------
def webapp_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎰 Играть в мини-приложении", web_app=WebAppInfo(url=WEBAPP_URL))
    kb.button(text="💬 Играть в чате", callback_data="spin")
    kb.button(text="🎁 Бонус", callback_data="daily")
    kb.adjust(1)
    return kb.as_markup()

# ---------- хендлеры чата ----------
dp = Dispatcher()

@dp.message(CommandStart())
async def start(m: Message):
    await m.answer(
        "📞 <b>Генератор номеров: Телефоны</b>\n"
        "Крути случайные номера, лови блатные тройки 777 и 999, золотые коды, "
        "зеркала и палиндромы — собирай коллекцию и продавай.\n\n"
        "Крутка стоит 250 монет, ежедневный бонус — 300.",
        reply_markup=webapp_menu())

@dp.callback_query(F.data == "spin")
async def spin_cb(q: CallbackQuery):
    await q.answer()
    db = load_db()
    user = get_user(db, q.message.chat.id)
    item = do_spin(user)
    if item is None:
        await q.bot.send_message(q.message.chat.id,
            "Не хватает монет! Возьми /daily или продай что-нибудь: /sell <номер>")
        return
    save_db(db)
    kb = InlineKeyboardBuilder()
    kb.button(text=f"🔁 Крутить ещё ({SPIN_COST})", callback_data="spin")
    kb.button(text="📜 Коллекция", callback_data="coll")
    kb.adjust(2)
    lines = [f"<b>{item['fmt']}</b>", f"{item['rar']} · цена {item['price']} монет"]
    if item["tags"]:
        lines.append("Красота: " + ", ".join(item["tags"]))
    lines.append(f"Баланс: {user['coins']} монет")
    await q.bot.send_message(q.message.chat.id, "\n".join(lines),
                             reply_markup=kb.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data == "coll")
async def coll_cb(q: CallbackQuery):
    await q.answer()
    db = load_db()
    user = get_user(db, q.message.chat.id)
    await q.message.answer(collection_text(user), parse_mode="HTML")

@dp.callback_query(F.data == "daily")
async def daily_cb(q: CallbackQuery):
    await q.answer()
    db = load_db()
    user = get_user(db, q.message.chat.id)
    today = date.today().isoformat()
    if user["last_daily"] == today:
        await q.bot.send_message(q.message.chat.id, "Бонус уже получен. Заходи завтра!")
        return
    user["coins"] += DAILY_BONUS
    user["last_daily"] = today
    save_db(db)
    await q.bot.send_message(q.message.chat.id,
        f"🎁 Ежедневный бонус: +{DAILY_BONUS} монет. Баланс: {user['coins']}")

@dp.message(Command("roll"))
async def roll_cmd(m: Message):
    db = load_db()
    user = get_user(db, m.from_user.id)
    item = do_spin(user)
    if item is None:
        await m.answer("Не хватает монет! Возьми /daily или продай что-нибудь: /sell <номер>")
        return
    save_db(db)
    lines = [f"<b>{item['fmt']}</b>", f"{item['rar']} · цена {item['price']} монет"]
    if item["tags"]:
        lines.append("Красота: " + ", ".join(item["tags"]))
    lines.append(f"Баланс: {user['coins']} монет")
    await m.answer("\n".join(lines), parse_mode="HTML")

def collection_text(user):
    items = sorted(user["collection"], key=lambda x: -x["price"])[:15]
    total = sum(i["price"] for i in user["collection"])
    if not items:
        return f"Коллекция пуста. Крути: /roll\nБаланс: {user['coins']} монет"
    lines = ["📜 <b>Топ коллекции:</b>"]
    for i in items:
        lines.append(f"• {i['fmt']} — {i['rar']}, {i['price']} монет")
    lines.append(f"\nВсего номеров: {len(user['collection'])}, стоимость: {total} монет")
    return "\n".join(lines)

@dp.message(Command("collection"))
async def coll_cmd(m: Message):
    db = load_db()
    user = get_user(db, m.from_user.id)
    await m.answer(collection_text(user), parse_mode="HTML")

@dp.message(Command("sell"))
async def sell_cmd(m: Message):
    arg = "".join(ch for ch in (m.text or "") if ch.isdigit())
    if not arg:
        await m.answer("Напиши номер: /sell 9167777777 (10 цифр без +7)")
        return
    db = load_db()
    user = get_user(db, m.from_user.id)
    for i, item in enumerate(user["collection"]):
        if item["num"] == arg:
            user["collection"].pop(i)
            user["coins"] += item["price"]
            save_db(db)
            await m.answer(f"Продал {item['fmt']} за {item['price']} монет. Баланс: {user['coins']}")
            return
    await m.answer("Такого номера нет в коллекции.")

@dp.message(Command("daily"))
async def daily_cmd(m: Message):
    db = load_db()
    user = get_user(db, m.from_user.id)
    today = date.today().isoformat()
    if user["last_daily"] == today:
        await m.answer("Бонус уже получен. Заходи завтра!")
        return
    user["coins"] += DAILY_BONUS
    user["last_daily"] = today
    save_db(db)
    await m.answer(f"🎁 Ежедневный бонус: +{DAILY_BONUS} монет. Баланс: {user['coins']}")

@dp.message(Command("profile"))
async def profile_cmd(m: Message):
    db = load_db()
    user = get_user(db, m.from_user.id)
    total = sum(i["price"] for i in user["collection"])
    await m.answer(f"👤 Профиль\nБаланс: {user['coins']} монет\nКруток: {user['rolls']}\n"
                   f"Коллекция: {len(user['collection'])} номеров на {total} монет")

async def main():
    await start_webserver()
    print(f"Мини-приложение: http://0.0.0.0:{PORT}/  (публично — только через HTTPS-домен)")
    bot = Bot(BOT_TOKEN)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
