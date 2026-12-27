# -*- coding: utf-8 -*-
"""
VK Cleaner - Telegram-bot dlya massovogo udaleniya starykh chatov VKontakte.

Commands:
  /start          - greeting and menu
  /app <ID>       - link VK Standalone app (for OAuth link)
  /get            - get OAuth link for VK token
  /token <token>  - save VK token (or just send token as a plain message)
  /logout         - delete saved token
  /old <days>     - list chats where the last message is older than N days
  /clean <days>   - same + confirmation; /clean <days> yes - delete them
"""
import asyncio
import json
import os
import time
import urllib.parse

import aiohttp
from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
VK_APP_ID_ENV = os.getenv("VK_APP_ID", "").strip()

VK_API = "https://api.vk.com/method/"
VK_V = "5.199"
DB_PATH = "data.json"
PAGE_SIZE = 200      # dialogov za odin zapros k VK
MAX_PAGES = 50       # do 10 000 dialogov za prokhod
VK_DELAY = 0.4       # limit ~3 zaprosa/sek dlya polzovatelskogo tokena
TG_CHUNK = 4000      # limity Telegram - zapas do 4096

router = Router()
db = {"tokens": {}, "app_id": VK_APP_ID_ENV}
http = None


def load_db() -> None:
    if os.path.exists(DB_PATH):
        try:
            with open(DB_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            db["tokens"].update({int(k): v for k, v in data.get("tokens", {}).items()})
            if not db["app_id"]:
                db["app_id"] = str(data.get("app_id", ""))
        except (ValueError, json.JSONDecodeError):
            pass


def save_db() -> None:
    with open(DB_PATH, "w", encoding="utf-8") as f:
        json.dump({"tokens": {str(k): v for k, v in db["tokens"].items()},
                   "app_id": db["app_id"]}, f, ensure_ascii=False)


async def vk(method: str, vk_token: str, **params) -> dict:
    params.update(access_token=vk_token, v=VK_V)
    async with http.get(VK_API + method, params=params) as r:
        data = await r.json()
    if "error" in data:
        err = data["error"]
        raise RuntimeError(f"VK {err['error_code']}: {err['error_msg']}")
    return data["response"]


def oauth_link(app_id: str) -> str:
    return ("https://oauth.vk.com/authorize?client_id=" + app_id +
            "&redirect_uri=https%3A%2F%2Foauth.vk.com%2Fblank.html&scope=messages"
            "&display=page&response_type=token&v=" + VK_V)


def peer_title(conv: dict) -> str:
    p = conv["conversation"]["peer"]
    if p["type"] == "user":
        for u in conv.get("profiles", []):
            if u["id"] == p["id"]:
                return f"{u['first_name']} {u['last_name']} (id{u['id']})"
        return f"id{p['id']}"
    if p["type"] == "chat":
        return f"Gruppovoy chat {p['local_id']}"
    if p["type"] == "group":
        for g in conv.get("groups", []):
            if g["id"] == p["id"]:
                return f"Soobshchestvo \u00ab{g['name']}\u00bb"
        return f"club{p['id']}"
    return str(p)


def cutoff(days: int) -> int:
    return int(time.time()) - days * 86400


async def collect_old(vk_token: str, days: int):
    """Vozvrashaet [(peer_id, peer_type, title, data poslednego soobshcheniya)]."""
    old = []
    for _ in range(MAX_PAGES):
        resp = await vk("messages.getConversations", vk_token,
                        offset=len(old), count=PAGE_SIZE, extended=1)
        items = resp.get("items", [])
        if not items:
            break
        for it in items:
            conv = it["conversation"]
            last = it.get("last_message")
            if not last or last["date"] < cutoff(days):
                old.append((conv["peer"]["id"], conv["peer"]["type"],
                            peer_title(it), last["date"] if last else 0))
        if len(items) < PAGE_SIZE:
            break
        await asyncio.sleep(VK_DELAY)
    return old


async def send_long(m: Message, text: str) -> None:
    for i in range(0, len(text), TG_CHUNK):
        await m.answer(text[i:i + TG_CHUNK])


def menu_kb():
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="/get"), KeyboardButton(text="/old 30")],
                                          [KeyboardButton(text="/clean 30"), KeyboardButton(text="/logout")]],
                               resize_keyboard=True)


@router.message(Command("start"))
@router.message(Command("help"))
async def cmd_start(m: Message):
    await m.answer(
        "Privet! Ya chistilshchik starykh chatov VKontakte.\n\n"
        "1. /app <ID> - privyazhi svoyo Standalone-prilozhenie VK (esli VK_APP_ID ne zadan v .env)\n"
        "2. /get - poluchi ssylku, otkroy yeye, razreshi dostup i skopiruy access_token iz adresnoy stroki\n"
        "3. Prishli token soobshcheniyem (ili /token <token>)\n"
        "4. /old 30 - posmotri, kakoye chaty starye\n"
        "5. /clean 30 - podtverzhdayem, /clean 30 yes - udalyayem",
        reply_markup=menu_kb(),
    )


@router.message(Command("app"))
async def cmd_app(m: Message, command: CommandObject):
    app_id = (command.args or "").strip()
    if not app_id.isdigit():
        await m.answer("Format: /app 1234567 - ID tvoyego Standalone-prilozheniya VK.")
        return
    db["app_id"] = app_id
    save_db()
    await m.answer(f"Prilozhenie {app_id} privyazano. Teper /get vydayet ssylku cherez neyo.")


@router.message(Command("get"))
async def cmd_get(m: Message):
    if not db["app_id"]:
        await m.answer("Snachala ukazhi ID prilozheniya: /app 1234567 "
                       "(sozday Standalone-prilozheniye na vk.com/apps?act=manage).")
        return
    link = oauth_link(db["app_id"])
    await m.answer(
        "1. Otkroy etu ssylku i razreshi dostup k soobshcheniyam:\n" + link +
        "\n\n2. Posle podtverzhdeniya VK pokazhet access_token v adresnoy stroke "
        "(browser mozhet pokazat pustuyu stranicu - eto normalno, smotri URL).\n"
        "3. Skopiruy znacheniye access_token i prishli yego mesto etim soobshcheniyem."
    )


@router.message(Command("token"))
async def cmd_token(m: Message, command: CommandObject):
    tok = (command.args or "").strip()
    if not tok:
        await m.answer("Format: /token vk1.a... (ili prosto prishli token soobshcheniyem).")
        return
    await _save_token(m, tok)


async def _save_token(m: Message, tok: str) -> None:
    try:
        me = await vk("users.get", tok)
        name = f"{me[0]['first_name']} {me[0]['last_name']}" if me else "akkount"
    except RuntimeError as e:
        await m.answer(f"Token ne rabotayet: {e}")
        return
    db["tokens"][m.from_user.id] = tok
    save_db()
    await m.answer(f"Token sohranyon ({name}). Dostupny /old <dney> i /clean <dney>.")


@router.message(Command("logout"))
async def cmd_logout(m: Message):
    if db["tokens"].pop(m.from_user.id, None) is not None:
        save_db()
        await m.answer("Token udalyon.")
    else:
        await m.answer("Token i ne sohranyon.")


@router.message(Command("old"))
async def cmd_old(m: Message, command: CommandObject):
    try:
        days = int((command.args or "").strip())
        assert days >= 0
    except (ValueError, AssertionError):
        await m.answer("Format: /old 30")
        return
    tok = db["tokens"].get(m.from_user.id)
    if not tok:
        await m.answer("Snachala prishli token: /get, potom soobshcheniye s tokenom.")
        return
    try:
        old = await collect_old(tok, days)
    except RuntimeError as e:
        await m.answer(f"Oshibka VK: {e}")
        return
    if not old:
        await m.answer(f"Chatov starshe {days} dney ne naydeno.")
        return
    lines = [f"Starshe {days} dney - {len(old)} chatov:"]
    for i, (_, _, t, _d) in enumerate(old):
        lines.append(f"\u2022 {t}")
        if sum(len(x) + 1 for x in lines) > TG_CHUNK * 2:
            more = len(old) - i - 1
            if more:
                lines.append(f"\u2026 i yescho {more}")
            break
    await send_long(m, "\n".join(lines))


@router.message(Command("clean"))
async def cmd_clean(m: Message, command: CommandObject):
    parts = (command.args or "").split()
    if not parts:
        await m.answer("Format: /clean 30 - pokazhu spisok, /clean 30 yes - udalyu.")
        return
    try:
        days = int(parts[0])
    except ValueError:
        await m.answer("Format: /clean 30")
        return
    tok = db["tokens"].get(m.from_user.id)
    if not tok:
        await m.answer("Snachala prishli token: /get, potom soobshcheniye s tokenom.")
        return
    try:
        old = await collect_old(tok, days)
    except RuntimeError as e:
        await m.answer(f"Oshibka VK: {e}")
        return
    if not old:
        await m.answer(f"Chatov starshe {days} dney ne naydeno.")
        return
    if not (len(parts) > 1 and parts[1].lower() == "yes"):
        lines = [f"Budet udaleno {len(old)} chatov starshe {days} dney (vsya istoriya v nih):"]
        for i, (_, _, t, _d) in enumerate(old):
            lines.append(f"\u2022 {t}")
            if sum(len(x) + 1 for x in lines) > TG_CHUNK * 2:
                more = len(old) - i - 1
                if more:
                    lines.append(f"\u2026 i yescho {more}")
                break
        lines.append(f"\nPodtverdi: /clean {days} yes")
        await send_long(m, "\n".join(lines))
        return
    ok = fail = 0
    for peer_id, _t, _title, _d in old:
        try:
            await vk("messages.deleteConversation", tok, peer_id=peer_id)
            ok += 1
        except RuntimeError:
            fail += 1
        await asyncio.sleep(VK_DELAY)
    await m.answer(f"Gotovo. Udalenno: {ok}, ne udalos: {fail}.")


TOKEN_LIKE = ("vk1.", "vk2.", "vkc.")


@router.message()
async def fallback(m: Message):
    text = (m.text or "").strip()
    tok = db["tokens"].get(m.from_user.id)
    if any(text.startswith(p) for p in TOKEN_LIKE) or (" " not in text and len(text) > 60 and "." in text):
        await _save_token(m, text)
        return
    if text.startswith("/old ") or text.startswith("/clean "):
        cmd, _, args = text.partition(" ")
        await (cmd_old if cmd == "/old" else cmd_clean)(m, CommandObject(command=cmd, args=args))
        return
    await m.answer("Komandy: /get, /token, /logout, /old <dney>, /clean <dney>")


async def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN ne zadan: propishi ego v .env ili v peremennykh okruzheniya")
    global http
    load_db()
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    import aiohttp as _aio
    http = _aio.ClientSession()
    try:
        await dp.start_polling(bot)
    finally:
        await http.close()


if __name__ == "__main__":
    asyncio.run(main())
