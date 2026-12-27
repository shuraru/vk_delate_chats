# -*- coding: utf-8 -*-
"""
TG-бот «Чистильщик чатов ВК».

Команды:
  /start, /help  — справка
  /get           — ссылка на получение VK-токена
  /app <ID>      — привязать Standalone-приложение ВК
  /token <токен> — сохранить токен (можно и просто прислать токен или ссылку)
  /logout        — удалить токен
  /old <дней>    — показать чаты старше N дней
  /clean <дней>  — удалить чаты старше N дней (с подтверждением)
  /stop          — отменить запущенное удаление
"""
import asyncio
import json
import os
import re
import time
from datetime import datetime

import aiohttp
from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.filters.command import CommandObject
from aiogram.types import Message
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
VK_APP_ID = os.getenv("VK_APP_ID", "").strip()

VK_API = "https://api.vk.com/method/"
VK_V = "5.199"
VK_DELAY = 0.4          # пауза между запросами к ВК (лимит ~3 запроса/сек)
PAGE_SIZE = 200         # диалогов за один запрос
MAX_PAGES = 50          # максимум 10 000 диалогов за проход

DATA_DIR = os.getenv("DATA_DIR", os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(DATA_DIR, "data.json")

TOKEN_RE = re.compile(r"vk1\.[A-Za-z0-9_.\-]+")
URL_TOKEN_RE = re.compile(r"access_token=([A-Za-z0-9_.\-]+)")

router = Router()
tokens: dict[int, str] = {}
app_ids: dict[int, str] = {}
pending: dict[int, tuple[int, float]] = {}   # chat_id -> (days, время запроса)
http: aiohttp.ClientSession | None = None


# ---------- хранилище ----------

def load_db() -> None:
    if os.path.exists(DB_PATH):
        try:
            with open(DB_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            tokens.update({int(k): v for k, v in data.get("tokens", {}).items()})
            app_ids.update({int(k): v for k, v in data.get("app_ids", {}).items()})
        except (json.JSONDecodeError, OSError):
            pass


def save_db() -> None:
    try:
        with open(DB_PATH, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "tokens": {str(k): v for k, v in tokens.items()},
                    "app_ids": {str(k): v for k, v in app_ids.items()},
                },
                f,
            )
    except OSError as e:
        print(f"Не удалось сохранить {DB_PATH}: {e}")


# ---------- VK API ----------

async def vk(method: str, vk_token: str, **params) -> dict:
    """Запрос к VK API с повторами при лимитах (ошибки 6, 9, 2222)."""
    params.update(access_token=vk_token, v=VK_V)
    last_err = "нет ответа от ВК"
    for attempt in range(4):
        try:
            async with http.get(VK_API + method, params=params) as r:
                data = await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            last_err = "нет связи с сервером ВК"
            await asyncio.sleep(2)
            continue
        if "error" in data:
            err = data["error"]
            code = err.get("error_code")
            if code in (6, 9, 2222) and attempt < 3:   # 6 — слишком много запросов, 2222 — квота
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(f"ВК ошибка {code}: {err.get('error_msg', 'неизвестно')}")
        return data.get("response", {})
    raise RuntimeError(last_err)


def peer_title(conv_item: dict) -> str:
    conv = conv_item.get("conversation", {})
    p = conv.get("peer", {})
    if p.get("type") == "user":
        for u in conv_item.get("profiles", []):
            if u.get("id") == p.get("id"):
                return f"{u.get('first_name', '')} {u.get('last_name', '')} (id{u['id']})".strip()
        return f"id{p.get('id')}"
    if p.get("type") == "chat":
        title = conv.get("chat_settings", {}).get("title") or f"Групповой чат {p.get('local_id')}"
        return f"Чат «{title}»"
    if p.get("type") == "group":
        for g in conv_item.get("groups", []):
            if g.get("id") == p.get("id"):
                return f"Сообщество «{g.get('name', '')}»"
        return f"club{p.get('id')}"
    return str(p.get("id", "?"))


def fmt_date(ts: int) -> str:
    if not ts:
        return "неизвестно"
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y")


def cutoff(days: int) -> int:
    return int(time.time()) - days * 86400


async def collect_old(vk_token: str, days: int) -> list[tuple[int, str, int]]:
    """[(peer_id, название, дата последнего сообщения)] — чаты старше N дней."""
    old: list[tuple[int, str, int]] = []
    for _ in range(MAX_PAGES):
        resp = await vk(
            "messages.getConversations", vk_token,
            offset=len(old), count=PAGE_SIZE, extended=1,
        )
        items = resp.get("items", [])
        if not items:
            break
        for it in items:
            conv = it.get("conversation", {})
            last = it.get("last_message") or {}
            if not last or last.get("date", 0) < cutoff(days):
                old.append((conv.get("peer", {}).get("id", 0),
                            peer_title(it),
                            last.get("date", 0)))
        if len(items) < PAGE_SIZE:
            break
        await asyncio.sleep(VK_DELAY)
    return old


# ---------- утилиты для ответов ----------

def chunk(text: str, size: int = 4000) -> list[str]:
    parts = []
    while text:
        parts.append(text[:size])
        text = text[size:]
    return parts


async def answer_long(m: Message, text: str) -> None:
    for part in chunk(text):
        await m.answer(part)


def get_token(user_id: int) -> str | None:
    return tokens.get(user_id)


def get_app_id(user_id: int) -> str:
    return app_ids.get(user_id) or VK_APP_ID


# ---------- команды (порядок регистрации важен: команды раньше ловушки-токена) ----------

@router.message(Command("start"))
async def cmd_start(m: Message):
    await m.answer(
        "🧹 Чистильщик чатов ВК\n\n"
        "1. Получи токен: /get — открой ссылку, разреши доступ, "
        "скопируй access_token из адресной строки и пришли его сюда сообщением "
        "(можно всю ссылку целиком — я сам вытащу токен).\n"
        "2. /old 30 — посмотреть чаты старше 30 дней.\n"
        "3. /clean 30 — удалить их (с подтверждением).\n\n"
        "⚠️ Удаление необратимо: снесётся вся переписка в чатах."
    )


@router.message(Command("help"))
async def cmd_help(m: Message):
    await m.answer(
        "Команды:\n"
        "/get — ссылка на получение VK-токена\n"
        "/app <ID> — привязать Standalone-приложение ВК\n"
        "/token <токен> — сохранить токен\n"
        "/logout — удалить токен\n"
        "/old <дней> — показать старые чаты\n"
        "/clean <дней> — удалить старые чаты\n"
        "/stop — отменить ожидание подтверждения"
    )


@router.message(Command("get"))
async def cmd_get(m: Message):
    app = get_app_id(m.from_user.id)
    if not app:
        await m.answer(
            "Приложение ВК не привязано. Пришли его ID: /app 1234567\n"
            "Если своего приложения нет — получи токен на vkhost.github.io "
            "(приложение Kate Mobile, права Messages + Offline) и пришли токен сюда."
        )
        return
    url = (
        f"https://oauth.vk.com/authorize?client_id={app}&display=page"
        f"&scope=messages,offline&response_type=token&v={VK_V}"
    )
    await m.answer(
        f"Открой ссылку, нажми «Разрешить»:\n{url}\n\n"
        "Из адресной строки скопируй значение access_token (или всю ссылку) "
        "и пришли мне сообщением."
    )


@router.message(Command("app"))
async def cmd_app(m: Message, command: CommandObject):
    raw = (command.args or "").strip()
    if not raw.isdigit():
        await m.answer("Формат: /app 1234567 (ID Standalone-приложения ВК)")
        return
    app_ids[m.from_user.id] = raw
    save_db()
    await m.answer(f"Приложение {raw} привязано. Теперь /get выдаст ссылку для токена.")


@router.message(Command("token"))
async def cmd_token(m: Message, command: CommandObject):
    await handle_token_text(m, (command.args or "").strip())


@router.message(Command("logout"))
async def cmd_logout(m: Message):
    if tokens.pop(m.from_user.id, None) is not None:
        save_db()
        await m.answer("Токен удалён.")
    else:
        await m.answer("Токен и не сохранён.")


@router.message(Command("stop"))
async def cmd_stop(m: Message):
    if pending.pop(m.from_user.id, None) is not None:
        await m.answer("Удаление отменено.")
    else:
        await m.answer("Нечего отменять.")


@router.message(Command("old"))
async def cmd_old(m: Message, command=None):
    raw = getattr(command, "args", "") or ""
    try:
        days = int(raw.strip())
        assert days >= 0
    except (ValueError, AssertionError):
        await m.answer("Формат: /old 30")
        return
    tok = get_token(m.from_user.id)
    if not tok:
        await m.answer("Сначала пришли VK-токен (или получи его через /get).")
        return
    msg = await m.answer("Смотрю диалоги…")
    try:
        old = await collect_old(tok, days)
    except RuntimeError as e:
        await msg.edit_text(f"Ошибка: {e}")
        return
    if not old:
        await msg.edit_text(f"Чатов старше {days} дн. не найдено 🎉")
        return
    lines = [f"• {t} — последнее сообщение {fmt_date(d)}" for _, t, d in old]
    text = f"Старше {days} дн. — {len(old)} чатов:\n" + "\n".join(lines)
    await answer_long(m, text)
    await m.answer(f"Удалить их? Команда: /clean {days} — потом подтверди.")


@router.message(Command("clean"))
async def cmd_clean(m: Message, command=None):
    raw = getattr(command, "args", "") or ""
    parts = raw.split()
    if not parts:
        await m.answer("Формат: /clean 30 — покажу список, /clean 30 yes — удалю.")
        return
    try:
        days = int(parts[0])
    except ValueError:
        await m.answer("Формат: /clean 30")
        return
    tok = get_token(m.from_user.id)
    if not tok:
        await m.answer("Сначала пришли VK-токен (или получи его через /get).")
        return
    msg = await m.answer("Смотрю диалоги…")
    try:
        old = await collect_old(tok, days)
    except RuntimeError as e:
        await msg.edit_text(f"Ошибка: {e}")
        return
    if not old:
        await msg.edit_text(f"Чатов старше {days} дн. не найдено 🎉")
        return
    if not (len(parts) > 1 and parts[1].lower() == "yes"):
        pending[m.from_user.id] = (days, time.time())
        sample = "\n".join(f"• {t}" for _, t, _ in old[:15])
        more = f"\n…и ещё {len(old) - 15}" if len(old) > 15 else ""
        await answer_long(
            m,
            f"Будет удалено {len(old)} чатов старше {days} дн. "
            f"(вся переписка в них):\n{sample}{more}\n\n"
            f"Подтверди в течение 5 минут: /clean {days} yes "
            f"(или отмени: /stop)",
        )
        return
    entry = pending.get(m.from_user.id)
    if entry is None:
        pending.pop(m.from_user.id, None)
    elif entry[0] != days or time.time() - entry[1] > 300:
        pending.pop(m.from_user.id, None)
        await m.answer("Подтверждение устарело. Сначала отправь /clean "
                       f"{days}, затем в течение 5 минут — /clean {days} yes.")
        return
    ok = fail = 0
    for peer_id, _, _ in old:
        try:
            await vk("messages.deleteConversation", tok, peer_id=peer_id)
            ok += 1
        except RuntimeError:
            fail += 1
        await asyncio.sleep(VK_DELAY)
    await m.answer(f"Готово. Удалено: {ok}, не удалось: {fail}.")


# ---------- ловушка токена (регистрируется ПОСЛЕДНЕЙ) ----------

async def handle_token_text(m: Message, text: str) -> None:
    token = ""
    if text:
        mt = URL_TOKEN_RE.search(text)
        token = mt.group(1) if mt else (TOKEN_RE.search(text).group(0) if TOKEN_RE.search(text) else "")
    if not token:
        await m.answer(
            "Не понял. Пришли VK-токен (начинается с vk1.a.) или ссылку с "
            "access_token. Справка: /help"
        )
        return
    try:
        me = await vk("users.get", token)
    except RuntimeError as e:
        await m.answer(f"Токен не работает: {e}")
        return
    name = ""
    if me and isinstance(me, list) and me[0]:
        name = f" {me[0].get('first_name', '')} {me[0].get('last_name', '')}".strip()
    tokens[m.from_user.id] = token
    save_db()
    await m.answer(f"✅ Токен сохранён{name}. Теперь доступны /old <дней> и /clean <дней>.")


@router.message()
async def fallback(m: Message):
    text = m.text or ""
    if TOKEN_RE.search(text) or URL_TOKEN_RE.search(text):
        await handle_token_text(m, text)
        return
    await m.answer("Справка: /help")


# ---------- запуск ----------

async def main():
    global http
    if not BOT_TOKEN:
        print("ОШИБКА: не задан BOT_TOKEN. Впишите его в .env или в переменные окружения.")
        return
    load_db()
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    timeout = aiohttp.ClientTimeout(total=30)
    http = aiohttp.ClientSession(timeout=timeout)
    print("Бот запущен")
    try:
        await dp.start_polling(bot)
    finally:
        await http.close()


if __name__ == "__main__":
    asyncio.run(main())
