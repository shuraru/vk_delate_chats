# VK Cleaner Bot

Telegram-bot dlya massovogo udaleniya starykh chatov VKontakte.

## Nastroyka .env

Otkroy fayl `.env` i zapołni dve stroki:

```
BOT_TOKEN=tok_bota_ot_BotFather
VK_APP_ID=ID_standalone_prilozheniya_VK
```

`VK_APP_ID` mozhno ostavit pustym i privyazat prilozheniye komandoy `/app <ID>` vntri bota.

Esli hosting ne podderzhivayet .env (ili perebivayet yego), te zhe znacheniya mozhno ukazat v peremennykh okruzheniya v paneli hostingu.

## Tok VK

1. Sozday Standalone-prilozheniye: vk.com/apps?act=manage -> Sozdat -> Standalone.
2. V bote: /app <ID prilozheniya> (esli ne ukazan v .env).
3. /get -> otkroy ssylku -> razreshi dostup -> skopiruy access_token iz adresnoy stroki.
4. Prishli token soobshcheniyem.

## Zapusk lokalno

```
pip install -r requirements.txt
python main.py
```

## Zapusk na BOT HOST

1. Zaley arkhiv, tip proyekta - Python, tochka vhoda - `main.py`.
2. V peremennykh okruzheniya (ili v .env v arkhive) ukazhi BOT_TOKEN i VK_APP_ID.
3. Zapusti i pishet botu /start.

## Vazhno

- /clean udalayet vsyu istoriyu chatov, vklyuchaya gruppovyye - snachala smotri spisok cherez /old.
- Token - klyuch ot lichnykh soobshcheniy; khranitsya v data.json s privyazkoy k Telegram-ID.
- Posle uborki luchshe /logout.
