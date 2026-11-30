import datetime
import json
import os
import threading
import time
import urllib.parse
import uuid
import telebot
from telebot import types, apihelper

# --- НАСТРОЙКИ ---
BOT_TOKEN = "9273558570:AAGvRirPKhCJDcJdxNE_AyloxaFLA7Uv63g"
ADMIN_IDS = [1339351763, 1587266809]
MAIN_ADMIN_ID = ADMIN_IDS[0]

# Если используете локальный VPN (например, v2rayN/Hiddify), раскомментируйте строку ниже и укажите его порт:
# apihelper.proxy = {'https': 'http://127.0.0.1:10809'}

bot = telebot.TeleBot(BOT_TOKEN)

STOCK_FILE = "stock.json"
USERS_FILE = "users.json"
SALES_FILE = "sales.json"
SETTINGS_FILE = "settings.json"
SUBS_FILE = "server_subs.json"

RESERVE_MINUTES = 15
REF_WELCOME_BONUS = 80_000  # Приветственный бонус другу при первом заказе от 1кк

SERVERS = [
    "#01 RED", "#02 GREEN", "#03 BLUE", "#04 YELLOW", "#05 ORANGE",
    "#06 PURPLE", "#07 LIME", "#08 PINK", "#09 CHERRY", "#10 BLACK",
    "#11 INDIGO", "#12 WHITE", "#13 MAGENTA", "#14 CRIMSON", "#15 GOLD",
    "#16 AZURE", "#17 PLATINUM", "#18 AQUA", "#19 GRAY", "#20 ICE",
    "#21 CHILLI", "#22 CHOCO", "#23 MOSCOW", "#24 SPB", "#25 UFA",
    "#26 SOCHI", "#27 KAZAN", "#28 SAMARA", "#29 ROSTOV", "#30 ANAPA",
    "#31 EKB", "#32 KRASNODAR", "#33 ARZAMAS", "#34 NOVOSIB", "#35 GROZNY",
    "#36 SARATOV", "#37 OMSK", "#38 IRKUTSK", "#39 VOLGOGRAD", "#40 VORONEZH",
    "#41 BELGOROD", "#42 MAKHACHKALA", "#43 VLADIKAVKAZ", "#44 VLADIVOSTOK",
    "#45 KALININGRAD", "#46 CHELYABINSK", "#47 KRASNOYARSK", "#48 CHEBOKSARY",
    "#49 KHABAROVSK", "#50 PERM", "#51 TULA", "#52 RYAZAN", "#53 MURMANSK",
    "#54 PENZA", "#55 KURSK", "#56 ARKHANGELSK", "#57 ORENBURG", "#58 KIROV",
    "#59 KEMEROVO", "#60 TYUMEN", "#61 TOLYATTI", "#62 IVANOVO", "#63 STAVROPOL",
    "#64 SMOLENSK", "#65 PSKOV", "#66 BRYANSK", "#67 OREL", "#68 YAROSLAVL",
    "#69 BARNAUL", "#70 LIPETSK", "#71 ULYANOVSK", "#72 YAKUTSK", "#73 TAMBOV",
    "#74 BRATSK", "#75 ASTRAKHAN", "#76 CHITA", "#77 KOSTROMA", "#78 VLADIMIR",
    "#79 KALUGA", "#80 NOVGOROD", "#81 TAGANROG", "#82 VOLOGDA", "#83 TVER",
    "#84 TOMSK", "#85 IZHEVSK", "#86 SURGUT", "#87 PODOLSK", "#88 MAGADAN",
    "#89 CHEREPOVETS", "#90 NORILSK", "#91 ASTANA", "#92 TASHKENT"
]

user_orders = {}
active_reserves = {}
reply_map = {}
last_restock = {}
BOT_USERNAME = bot.get_me().username


def notify_admins(text, reply_markup=None):
    for aid in ADMIN_IDS:
        try:
            bot.send_message(aid, text, reply_markup=reply_markup, parse_mode="HTML")
        except Exception:
            pass


# --- 1. Работа с JSON-файлами ---
def load_json(filename, default_val):
    if not os.path.exists(filename):
        save_json(filename, default_val)
        return default_val
    with open(filename, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(filename, data):
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


server_stock = load_json(STOCK_FILE, {s: 0 for s in SERVERS})
users_db = load_json(USERS_FILE, {})
sales_db = load_json(SALES_FILE, [])
server_subs = load_json(SUBS_FILE, {})
settings = load_json(SETTINGS_FILE, {
    "pay_url": "https://funpay.com",
    "reviews_url": "https://funpay.com",
    "privacy_url": "https://telegra.ph",
    "offer_url": "https://telegra.ph",
    "banned": [],
    "price": 90
})


def get_user(chat_id):
    uid = str(chat_id)
    if uid not in users_db or isinstance(users_db[uid], bool):
        old_notify = users_db[uid] if isinstance(users_db.get(uid), bool) else True
        users_db[uid] = {
            "notify": old_notify,
            "referrer": None,
            "bonus_virty": 0,
            "first_buy_done": False,
            "welcome_bonus_used": False,
            "refs_count": 0,
            "active_refs_count": 0,
            "terms_accepted": False,
            "terms_accepted_at": None
        }
        save_json(USERS_FILE, users_db)
    else:
        changed = False
        defaults = {
            "welcome_bonus_used": False,
            "active_refs_count": 0,
            "terms_accepted": False,
            "terms_accepted_at": None
        }
        for k, v in defaults.items():
            if k not in users_db[uid]:
                users_db[uid][k] = v
                changed = True
        if changed:
            save_json(USERS_FILE, users_db)
    return users_db[uid]


def has_accepted_terms(chat_id):
    if chat_id in ADMIN_IDS:
        return True
    return get_user(chat_id).get("terms_accepted", False)


def get_ref_rates(active_refs):
    """Возвращает (процент_с_первой_покупки, процент_с_последующих, название_уровня, сколько_до_следующего)."""
    if active_refs >= 15:
        return 10, 4, "👑 Максимум (15+ покупателей)", 0
    elif active_refs >= 5:
        return 7, 3, "🔥 Продвинутый (5–14 покупателей)", 15 - active_refs
    else:
        return 5, 2, "🌱 Базовый (1–4 покупателя)", 5 - active_refs


def is_banned(chat_id):
    return chat_id not in ADMIN_IDS and chat_id in settings.get("banned", [])


# --- 2. Главное меню ---
def main_menu(chat_id=None):
    u = get_user(chat_id)
    notify_text = "🔔 Уведомления: ВКЛ" if u.get("notify", True) else "🔕 Уведомления: ВЫКЛ"

    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(types.KeyboardButton("💵Купить вирты💵"))
    markup.add(types.KeyboardButton("ℹ️ Информация"), types.KeyboardButton("⭐ Отзывы"))
    markup.add(types.KeyboardButton("🤝 Пригласить друга"), types.KeyboardButton("📞 Связаться с админом"))
    markup.add(types.KeyboardButton("📄 Политика конфиденциальности"), types.KeyboardButton(notify_text))
    markup.add(types.KeyboardButton("🔄 Перезапустить"))
    if chat_id in ADMIN_IDS:
        markup.add(types.KeyboardButton("📊 Остатки (/stock)"), types.KeyboardButton("📈 Статистика (/stats)"))
    return markup


def send_terms_prompt(chat_id):
    privacy_url = "https://telegra.ph/POLITIKA-KONFIDENCIALNOSTI-PO-RABOTE-S-PERSONALNYMI-DANNYMI-POLZOVATELEJ-11-30-5"
    offer_url = "https://telegra.ph/1-Terminy-i-opredeleniya-11-30"

    text = (
        "Перед использованием бота ознакомьтесь с документами:\n\n"
        f'• <a href="{privacy_url}">Политика конфиденциальности</a>\n'
        f'• <a href="{offer_url}">Пользовательское соглашение (Оферта)</a>'
    )
    bot.send_message(chat_id, text, parse_mode="HTML", disable_web_page_preview=True)



    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("🔒 Политика конфиденциальности", url=privacy_url),
        types.InlineKeyboardButton("📜 Пользовательское соглашение (Оферта)", url=offer_url),
        types.InlineKeyboardButton("✅ Принимаю условия и продолжаю", callback_data="accept_terms")
    )
    bot.send_message(
        chat_id,
        "👋 <b>Добро пожаловать!</b>\n\n"
        "Перед началом работы с сервисом, пожалуйста, ознакомьтесь с нашей "
        "<b>Политикой конфиденциальности</b> и <b>Пользовательским соглашением (Публичной офертой)</b>.\n\n"
        "Нажимая кнопку <b>«✅ Принимаю условия и продолжаю»</b>, вы подтверждаете согласие с правилами сервиса и обработкой данных.",
        reply_markup=markup,
        parse_mode="HTML"
    )


# --- 3. Команда /start и перезапуск ---
@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text and (m.text.startswith("/start") or m.text == "🔄 Перезапустить"))
def send_welcome(message):
    user_orders.pop(message.chat.id, None)
    bot.clear_step_handler_by_chat_id(message.chat.id)

    is_new = str(message.chat.id) not in users_db
    u = get_user(message.chat.id)

    welcome_text = "Добро пожаловать! Выберите нужный раздел в меню:"

    if is_new and message.text.startswith("/start "):
        parts = message.text.split(maxsplit=1)
        if len(parts) == 2 and parts.isdigit():
            ref_id = int(parts)
            if ref_id != message.chat.id and str(ref_id) in users_db:
                u["referrer"] = ref_id
                ref_user = get_user(ref_id)
                ref_user["refs_count"] = ref_user.get("refs_count", 0) + 1
                save_json(USERS_FILE, users_db)

                fmt_welcome = f"{REF_WELCOME_BONUS:,}".replace(",", " ")
                welcome_text = (
                    f"🎉 <b>Вы перешли по приглашению друга!</b>\n"
                    f"Вам доступен приветственный подарок: <b>+{fmt_welcome} вирт бесплатно</b> к вашему первому заказу от 1кк!\n\n"
                    f"Выберите нужный раздел в меню:"
                )
                try:
                    bot.send_message(ref_id, "🎉 По вашей реферальной ссылке перешёл новый пользователь!")
                except Exception:
                    pass

    if message.chat.id not in ADMIN_IDS and message.text.startswith("/start"):
        for aid in ADMIN_IDS:
            try:
                fwd = bot.forward_message(aid, message.chat.id, message.message_id)
                reply_map[fwd.message_id] = message.chat.id
            except Exception:
                pass

    if not has_accepted_terms(message.chat.id):
        send_terms_prompt(message.chat.id)
        return

    bot.send_message(
        message.chat.id,
        welcome_text,
        reply_markup=main_menu(message.chat.id),
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data == "accept_terms")
def accept_terms_callback(call):
    if is_banned(call.from_user.id):
        return
    u = get_user(call.from_user.id)
    u["terms_accepted"] = True
    u["terms_accepted_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    save_json(USERS_FILE, users_db)

    bot.answer_callback_query(call.id, "✅ Условия приняты!")
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass

    welcome_text = "✅ Спасибо! Вы приняли условия сервиса.\nВыберите нужный раздел в меню:"
    if u.get("referrer") and not u.get("first_buy_done") and not u.get("welcome_bonus_used"):
        fmt_welcome = f"{REF_WELCOME_BONUS:,}".replace(",", " ")
        welcome_text = (
            f"✅ Спасибо! Вы приняли условия сервиса.\n\n"        f"🎉 Вам доступен приветственный подарок за переход по реф. ссылке: "
        f"<b>+{fmt_welcome} вирт бесплатно</b> к первому заказу от 1кк!\n\n"
        f"Выберите нужный раздел в меню:"
    )

    bot.send_message(
        call.message.chat.id,
        welcome_text,
        reply_markup=main_menu(call.message.chat.id),
        parse_mode="HTML"
    )


# --- 4. Реферальная программа, отзывы, документы и уведомления ---
@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "🤝 Пригласить друга")
def referral_menu(message):
    u = get_user(message.chat.id)
    slash = chr(47)
    ref_link = f"https:{slash}{slash}t.me{slash}{BOT_USERNAME.lstrip('@')}?start={message.chat.id}"
    bonus_fmt = f"{u.get('bonus_virty', 0):,}".replace(",", " ")
    welcome_fmt = f"{REF_WELCOME_BONUS:,}".replace(",", " ")

    active_refs = u.get("active_refs_count", 0)
    first_pct, next_pct, level_name, to_next = get_ref_rates(active_refs)

    next_level_info = (
        f"⬆️ До следующего уровня осталось пригласить покупателей: <b>{to_next}</b>"
        if to_next > 0 else "🏆 У вас максимальный реферальный уровень!"
    )

    share_text = urllib.parse.quote(
        f"Забирай +{welcome_fmt} вирт бесплатно к первому заказу по моей ссылке!"
    )
    share_url = f"https:{slash}{slash}t.me{slash}share{slash}url?url={urllib.parse.quote(ref_link)}&text={share_text}"

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📤 Поделиться с другом", url=share_url))

    bot.send_message(
        message.chat.id,
        f"🤝 <b>Реферальная программа</b>\n\n"
        f"Приглашайте друзей и зарабатывайте бонусные вирты с <b>каждой</b> их покупки:\n"
        f"• Ваш уровень: <b>{level_name}</b>\n"
        f"• С первой покупки друга: <b>{first_pct}%</b>\n"
        f"• Со всех последующих покупок: <b>{next_pct}%</b>\n"
        f"• Подарок вашему другу: <b>+{welcome_fmt} вирт</b> к первому заказу от 1кк\n\n"
        f"📊 <b>Уровни вознаграждений:</b>\n"
        f"• 1–4 покупателя: <b>5%</b> первая / <b>2%</b> далее\n"
        f"• 5–14 покупателей: <b>7%</b> первая / <b>3%</b> далее\n"
        f"• От 15 покупателей: <b>10%</b> первая / <b>4%</b> далее\n"
        f"{next_level_info}\n\n"
        f"🔗 <b>Ваша ссылка:</b>\n<code>{ref_link}</code>\n\n"
        f"👥 Перешли по ссылке: <b>{u.get('refs_count', 0)}</b> (купили: <b>{active_refs}</b>)\n"
        f"🎁 Накоплено бонусов: <b>{bonus_fmt} вирт</b> (добавятся к следующему заказу)",
        reply_markup=markup,
        parse_mode="HTML"
    )


@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "⭐ Отзывы")
def reviews_button(message):
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("⭐ Перейти к отзывам", url=settings.get("reviews_url", "https://funpay.com")))
    bot.send_message(
        message.chat.id,
        "⭐ Ознакомиться с отзывами реальных покупателей и историей сделок можно по кнопке ниже:",
        reply_markup=markup
    )


@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "📄 Политика конфиденциальности")
def documents_button(message):
    privacy_url = settings.get("privacy_url", "https://telegra.ph/POLITIKA-KONFIDENCIALNOSTI-PO-RABOTE-S-PERSONALNYMI-DANNYMI-POLZOVATELEJ-11-29")
    offer_url = settings.get("offer_url", "https://telegra.ph/1-Terminy-i-opredeleniya-11-29")

    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("🔒 Политика конфиденциальности", url=privacy_url),
        types.InlineKeyboardButton("📜 Пользовательское соглашение (Публичная оферта)", url=offer_url)
    )
    bot.send_message(
        message.chat.id,
        "📄 <b>Правовая документация сервиса:</b>\n\n"
        f"• <a href='{privacy_url}'>Политика конфиденциальности по работе с персональными данными</a>\n"
        f"• <a href='{offer_url}'>Пользовательское соглашение (Публичная оферта)</a>\n\n"
        "Ознакомиться с полным текстом можно по кнопкам ниже:",
        reply_markup=markup,
        parse_mode="HTML",
        disable_web_page_preview=True
    )


@bot.message_handler(
    func=lambda m: not is_banned(m.chat.id) and m.text and m.text.startswith(("🔔 Уведомления:", "🔕 Уведомления:"))
)
def toggle_notifications(message):
    u = get_user(message.chat.id)
    u["notify"] = not u.get("notify", True)
    save_json(USERS_FILE, users_db)
    status = "включены 🔔" if u["notify"] else "отключены 🔕"
    bot.send_message(
        message.chat.id,
        f"Общие уведомления о пополнении склада {status}.",
        reply_markup=main_menu(message.chat.id)
    )


# --- 5. Админ-команды ---
@bot.message_handler(func=lambda m: m.chat.id in ADMIN_IDS and m.text in ["/stock", "📊 Остатки (/stock)"])
def show_stock_admin(message):
    lines = []
    total_virty = 0
    for s in SERVERS:
        amt = server_stock.get(s, 0)
        if amt > 0:
            total_virty += amt
            fmt = f"{amt:,}".replace(",", " ")
            lines.append(f"• <b>{s}</b>: {fmt} вирт ({round(amt / 1_000_000, 1)}кк)")

    if not lines:
        bot.send_message(message.chat.id, "📭 На всех серверах сейчас по нулям.")
        return

    total_fmt = f"{total_virty:,}".replace(",", " ")
    bot.send_message(
        message.chat.id,
        f"📊 <b>Актуальные остатки на складе:</b>\n\n"
        + "\n".join(lines)
        + f"\n\n💰 <b>Всего в наличии:</b> {total_fmt} вирт ({round(total_virty / 1_000_000, 1)}кк)",
        parse_mode="HTML"
    )


@bot.message_handler(func=lambda m: m.chat.id in ADMIN_IDS and m.text in ["/stats", "📈 Статистика (/stats)"])
def show_stats_admin(message):
    today_str = datetime.date.today().isoformat()
    total_rub = sum(item.get("price", 0) for item in sales_db)
    total_virty = sum(item.get("amount", 0) for item in sales_db)

    today_sales = [item for item in sales_db if item.get("date") == today_str]
    today_rub = sum(item.get("price", 0) for item in today_sales)
    today_virty = sum(item.get("amount", 0) for item in today_sales)

    bot.send_message(
        message.chat.id,
        f"📈 <b>Статистика продаж:</b>\n\n"
        f"📅 <b>За сегодня ({today_str}):</b>\n"
        f"• Сделок: <b>{len(today_sales)}</b>\n"
        f"• Продано: <b>{round(today_virty / 1_000_000, 1)}кк вирт</b>\n"
        f"• Выручка: <b>{round(today_rub, 2)} ₽</b>\n\n"
        f"🏆 <b>За всё время:</b>\n"
        f"• Сделок: <b>{len(sales_db)}</b>\n"
        f"• Продано: <b>{round(total_virty / 1_000_000, 1)}кк вирт</b>\n"
        f"• Выручка: <b>{round(total_rub, 2)} ₽</b>\n"
        f"• Всего пользователей в боте: <b>{len(users_db)}</b>",
        parse_mode="HTML"
    )


@bot.message_handler(func=lambda m: m.chat.id in ADMIN_IDS and m.text and m.text.startswith('/'))
def admin_slash_commands(message):
    text = message.text.strip()
    if text.startswith(('/start', '/stock', '/stats')):
        return

    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/seturl":
        if not arg.startswith("http"):
            bot.send_message(message.chat.id, "⚠️ Формат: <code>/seturl https://funpay.com...</code>", parse_mode="HTML")
            return
        settings["pay_url"] = arg
        save_json(SETTINGS_FILE, settings)
        bot.send_message(message.chat.id, f"✅ Ссылка на оплату обновлена:\n{arg}")
        return

    if cmd == "/setreviews":
        if not arg.startswith("http"):
            bot.send_message(message.chat.id, "⚠️ Формат: <code>/setreviews https://...</code>", parse_mode="HTML")
            return
        settings["reviews_url"] = arg
        save_json(SETTINGS_FILE, settings)
        bot.send_message(message.chat.id, f"✅ Ссылка на отзывы обновлена:\n{arg}")
        return

    if cmd == "/setprivacy":
        if not arg.startswith("http"):
            bot.send_message(message.chat.id, "⚠️ Формат: <code>/setprivacy https://telegra.ph...</code>", parse_mode="HTML")
            return
        settings["privacy_url"] = arg
        save_json(SETTINGS_FILE, settings)
        bot.send_message(message.chat.id, f"✅ Ссылка на Политику конфиденциальности обновлена:\n{arg}")
        return

    if cmd == "/setoffer":
        if not arg.startswith("http"):
            bot.send_message(message.chat.id, "⚠️ Формат: <code>/setoffer https://telegra.ph...</code>", parse_mode="HTML")
            return
        settings["offer_url"] = arg
        save_json(SETTINGS_FILE, settings)
        bot.send_message(message.chat.id, f"✅ Ссылка на Пользовательское соглашение обновлена:\n{arg}")
        return

    if cmd == "/ban":
        if not arg.isdigit():
            bot.send_message(message.chat.id, "⚠️ Формат: <code>/ban 123456789</code>", parse_mode="HTML")
            return
        ban_id = int(arg)
        if ban_id not in settings["banned"]:
            settings["banned"].append(ban_id)
            save_json(SETTINGS_FILE, settings)
        bot.send_message(message.chat.id, f"🚫 Пользователь <code>{ban_id}</code> добавлен в чёрный список.", parse_mode="HTML")
        return

    if cmd == "/unban":
        if not arg.isdigit():
            bot.send_message(message.chat.id, "⚠️ Формат: <code>/unban 123456789</code>", parse_mode="HTML")
            return
        ban_id = int(arg)
        if ban_id in settings["banned"]:
            settings["banned"].remove(ban_id)
            save_json(SETTINGS_FILE, settings)
            bot.send_message(message.chat.id, f"✅ Пользователь <code>{ban_id}</code> разблокирован.", parse_mode="HTML")
            return

        if cmd == "/price":
            try:
                new_price = float(arg.replace(",", "."))
                if new_price <= 0:
                    raise ValueError
            except ValueError:
                bot.send_message(message.chat.id, "⚠️ Формат: <code>/price 85</code> или <code>/price 89.5</code>",
                                 parse_mode="HTML")
                return
            settings["price"] = int(new_price) if new_price.is_integer() else new_price
            save_json(SETTINGS_FILE, settings)
            bot.send_message(message.chat.id, f"✅ Новый курс установлен: <b>{settings['price']} ₽ за 1кк</b>",
                             parse_mode="HTML")
            return

    server_short_name = cmd.lstrip('/').upper()
    if not arg.isdigit():
        bot.send_message(message.chat.id, "⚠️ Формат пополнения: <code>/red 15000000</code>", parse_mode="HTML")
        return

    amount = int(arg)
    matched_server = next((s for s in SERVERS if s.split()[1] == server_short_name), None)
    if not matched_server:
        bot.send_message(message.chat.id, f"❌ Сервер <b>{server_short_name}</b> не найден.", parse_mode="HTML")
        return

    old_amount = server_stock.get(matched_server, 0)
    server_stock[matched_server] = amount
    save_json(STOCK_FILE, server_stock)
    formatted_amount = f"{amount:,}".replace(",", " ")

    subs_notified = 0
    if amount >= 1_000_000 and matched_server in server_subs and server_subs[matched_server]:
        subs_list = server_subs.pop(matched_server, [])
        save_json(SUBS_FILE, server_subs)
        for sub_id in subs_list:
            if not is_banned(sub_id):
                try:
                    bot.send_message(
                        sub_id,
                        f"🔔 <b>Пополнение по вашей подписке!</b>\n\n"
                        f"На сервере <b>{matched_server}</b> появились вирты: <b>{formatted_amount} вирт</b> ({round(amount / 1_000_000, 1)}кк)!\n"
                        f"Успейте оформить заказ через меню <b>«💵Купить вирты💵»</b>.",
                        parse_mode="HTML"
                    )
                    subs_notified += 1
                except Exception:
                    pass

    markup = None
    if amount > old_amount and amount >= 1_000_000:
        last_restock["server"] = matched_server
        last_restock["amount"] = amount
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("📢 Разослать всем о пополнении", callback_data="broadcast_restock"))

    extra_info = f"\n🎯 Оповещено подписчиков этого сервера: <b>{subs_notified}</b>" if subs_notified else ""
    bot.send_message(
        message.chat.id,
        f"✅ Баланс <b>{matched_server}</b> обновлён: <b>{formatted_amount} вирт</b>{extra_info}",
        reply_markup=markup,
        parse_mode="HTML"
    )


# --- 6. Информация и связь с админом ---
@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "ℹ️ Информация")
def info_button(message):
    bot.send_message(
        message.chat.id,
        "Данный бот служит <b>быстрым сервисом</b> для покупки вирт без посредников. "
        "Нажмите кнопку <b>«💵Купить вирты💵»</b>, чтобы приобрести необходимое количество валюты.",
        parse_mode="HTML"
    )


@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "📞 Связаться с админом")
def contact_button(message):
    bot.send_message(message.chat.id, "Напишите ваш вопрос в этот чат — он сразу перешлётся администратору.")


# --- 7. Выбор сервера ---
def send_servers_list(chat_id, show_all=False):
    sub_markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    sub_markup.add(types.KeyboardButton("⬅️ Назад"))

    server_buttons = []
    for server in SERVERS:
        amount = server_stock.get(server, 0)
        if not show_all and amount < 1_000_000:
            continue
        kk = round(amount / 1_000_000, 1)
        btn_text = f"{server} ({kk}кк)" if amount > 0 else f"{server} (0)"
        server_buttons.append(types.KeyboardButton(btn_text))

    if not show_all and not server_buttons:
        sub_markup.add(types.KeyboardButton("📋 Показать все серверы"))
        bot.send_message(
            chat_id,
            "😔 Сейчас нет серверов с остатком от 1кк. Нажмите кнопку ниже, чтобы выбрать нужный сервер и подписаться на уведомление о завозе:",
            reply_markup=sub_markup
        )
        return

    sub_markup.add(*server_buttons)
    if not show_all:
        sub_markup.add(types.KeyboardButton("📋 Показать все серверы"))
        title = "🟢 Серверы в наличии (в скобках остаток в млн):"
    else:
        sub_markup.add(types.KeyboardButton("🟢 Только в наличии"))
        title = "📋 Все серверы (нажмите на пустой сервер, чтобы подписаться на завоз):"

    bot.send_message(chat_id, title, reply_markup=sub_markup)


@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text in ["💵Купить вирты💵", "🟢 Только в наличии"])
def buy_button(message):
    if not has_accepted_terms(message.chat.id):
        send_terms_prompt(message.chat.id)
        return
    send_servers_list(message.chat.id, show_all=False)


@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "📋 Показать все серверы")
def show_all_servers_button(message):
    send_servers_list(message.chat.id, show_all=True)# --- 8. Выбор количества или подписка на завоз ---
@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text and any(m.text.startswith(s) for s in SERVERS))
def server_selected(message):
    selected_server = next(s for s in SERVERS if message.text.startswith(s))
    available = server_stock.get(selected_server, 0)
    formatted_available = f"{available:,}".replace(",", " ")

    if available < 1_000_000:
        sub_markup = types.InlineKeyboardMarkup()
        sub_markup.add(types.InlineKeyboardButton("🔔 Уведомить о завозе", callback_data=f"sub_srv:{selected_server}"))
        bot.send_message(
            message.chat.id,
            f"😔 На сервере <b>{selected_server}</b> сейчас недостаточно вирт (меньше 1кк).\n"
            f"Нажмите кнопку ниже — бот напишет вам первому, как только этот сервер пополнится:",
            reply_markup=sub_markup,
            parse_mode="HTML"
        )
        return

    qty_markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=3)
    quick_btns = []
    for kk in (1, 2, 5, 10):
        if available >= kk * 1_000_000:
            quick_btns.append(types.KeyboardButton(f"{kk}кк"))
    quick_btns.append(types.KeyboardButton("Весь остаток"))
    qty_markup.add(*quick_btns)
    qty_markup.add(types.KeyboardButton("⬅️ Назад"))

    msg = bot.send_message(
        message.chat.id,
        f"Вы выбрали сервер <b>{selected_server}</b>.\n"
        f"💰 В наличии: <b>{formatted_available} вирт</b>\n"
        f"📉 Минимальный заказ: <b>1 000 000 вирт (1кк)</b>\n"
        f"💵 Курс: <b>{settings.get('price', 90)} ₽ за 1кк</b>\n\n"
        f"✍️ <b>Выберите кнопку или введите количество вирт</b> (например, <code>2.5</code> или <code>2500000</code>):",
        reply_markup=qty_markup,
        parse_mode="HTML"
    )
    bot.register_next_step_handler(msg, process_amount_step, selected_server)


def process_amount_step(message, selected_server):
    if is_banned(message.chat.id):
        return
    if not message.text or message.text in ["⬅️ Назад", "/start", "🔄 Перезапустить"]:
        bot.send_message(message.chat.id, "Главное меню:", reply_markup=main_menu(message.chat.id))
        return

    available = server_stock.get(selected_server, 0)
    raw_text = message.text.strip().lower()

    if raw_text == "весь остаток":
        virty = available
    else:
        cleaned = raw_text.replace("кк", "").replace(" ", "").replace(",", ".")
        try:
            raw_val = float(cleaned)
            virty = int(raw_val * 1_000_000) if raw_val < 1000 else int(raw_val)
        except (ValueError, TypeError):
            msg = bot.send_message(
                message.chat.id,
                "⚠️ Пожалуйста, нажмите кнопку или введите число (например, <code>1</code>, <code>2.5</code> или <code>1500000</code>):",
                parse_mode="HTML"
            )
            bot.register_next_step_handler(msg, process_amount_step, selected_server)
            return

    if virty < 1_000_000:
        msg = bot.send_message(
            message.chat.id,
            "❌ Минимальное количество — <b>1 000 000 вирт (1кк)</b>. Введите сумму больше:",
            parse_mode="HTML"
        )
        bot.register_next_step_handler(msg, process_amount_step, selected_server)
        return

    if virty > available:
        formatted_available = f"{available:,}".replace(",", " ")
        msg = bot.send_message(
            message.chat.id,
            f"❌ На сервере <b>{selected_server}</b> доступно только <b>{formatted_available} вирт</b>. Введите меньшее количество:",
            parse_mode="HTML"
        )
        bot.register_next_step_handler(msg, process_amount_step, selected_server)
        return

    back_markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    back_markup.add(types.KeyboardButton("⬅️ Назад"))

    msg = bot.send_message(
        message.chat.id,
        "👤 <b>Введите ваш игровой RP-никнейм</b> строго в формате <code>Имя_Фамилия</code> (например, <code>Ivan_Ivanov</code>):",
        reply_markup=back_markup,
        parse_mode="HTML"
    )
    bot.register_next_step_handler(msg, process_nickname_step, selected_server, virty)


# --- 9. Проверка RP-ника и формирование счёта ---
def is_valid_rp_nick(nick):
    if " " in nick or nick.count("_") != 1:
        return False
    a, b = nick.split("_")
    return len(a) >= 2 and len(b) >= 2 and a.isalpha() and b.isalpha()


def process_nickname_step(message, selected_server, virty):
    if is_banned(message.chat.id):
        return
    if not message.text or message.text in ["⬅️ Назад", "/start", "🔄 Перезапустить"]:
        bot.send_message(message.chat.id, "Главное меню:", reply_markup=main_menu(message.chat.id))
        return

    nickname = message.text.strip()
    if not is_valid_rp_nick(nickname):
        msg = bot.send_message(
            message.chat.id,
            "⚠️ Неверный формат ника! Ник должен быть на английском и содержать нижнее подчёркивание, например: <code>Ivan_Ivanov</code>.\nПопробуйте ещё раз:",
            parse_mode="HTML"
        )
        bot.register_next_step_handler(msg, process_nickname_step, selected_server, virty)
        return

    u = get_user(message.chat.id)
    saved_bonus = u.get("bonus_virty", 0)

    has_welcome_bonus = (
        u.get("referrer") is not None
        and not u.get("first_buy_done", False)
        and not u.get("welcome_bonus_used", False)
        and virty >= 1_000_000
    )
    welcome_bonus = REF_WELCOME_BONUS if has_welcome_bonus else 0
    total_bonus = saved_bonus + welcome_bonus

    total_rub = round((virty / 1_000_000) * settings.get("price", 90), 2)
    formatted_virty = f"{virty:,}".replace(",", " ")

    bonus_lines = ""
    if saved_bonus > 0:
        fmt_saved = f"{saved_bonus:,}".replace(",", " ")
        bonus_lines += f"• Накопленный реф. бонус: <b>+{fmt_saved} вирт бесплатно</b>\n"
    if welcome_bonus > 0:
        fmt_welcome = f"{welcome_bonus:,}".replace(",", " ")
        bonus_lines += f"• Подарок за переход по реф. ссылке: <b>+{fmt_welcome} вирт бесплатно</b>\n"

    user_orders[message.chat.id] = {
        "server": selected_server,
        "amount": virty,
        "saved_bonus": saved_bonus,
        "welcome_bonus": welcome_bonus,
        "bonus_amount": total_bonus,
        "price": total_rub,
        "nickname": nickname
    }

    pay_markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    pay_markup.add(types.KeyboardButton("💳 Оплатить"))
    pay_markup.add(types.KeyboardButton("⬅️ Назад"))

    bot.send_message(
        message.chat.id,
        f"📋 <b>Ваш заказ сформирован:</b>\n"
        f"• Сервер: <b>{selected_server}</b>\n"
        f"• Игровой ник: <code>{nickname}</code>\n"
        f"• Количество: <b>{formatted_virty} вирт</b>\n"
        f"{bonus_lines}"
        f"• К оплате: <b>{total_rub} ₽</b>\n\n"
        f"Нажмите <b>«💳 Оплатить»</b> (вирты забронируются за вами на {RESERVE_MINUTES} минут):",
        reply_markup=pay_markup,
        parse_mode="HTML"
    )
# --- 10. Бронь на 15 минут, таймер автовозврата ---
def restore_user_bonuses(reserve):
    chat_id = reserve["chat_id"]
    saved_bonus = reserve.get("saved_bonus", 0)
    welcome_bonus = reserve.get("welcome_bonus", 0)
    if saved_bonus > 0 or welcome_bonus > 0:
        u = get_user(chat_id)
        if saved_bonus > 0:
            u["bonus_virty"] = u.get("bonus_virty", 0) + saved_bonus
        if welcome_bonus > 0:
            u["welcome_bonus_used"] = False
        save_json(USERS_FILE, users_db)


def expire_reserve_task(order_id):
    time.sleep(RESERVE_MINUTES * 60)
    reserve = active_reserves.pop(order_id, None)
    if reserve and not reserve["paid_sent"]:
        server = reserve["server"]
        amount = reserve["amount"]
        server_stock[server] = server_stock.get(server, 0) + amount
        save_json(STOCK_FILE, server_stock)

        restore_user_bonuses(reserve)

        fmt_virty = f"{amount:,}".replace(",", " ")
        try:
            bot.send_message(
                reserve["chat_id"],
                f"⏳ Время брони ({RESERVE_MINUTES} мин.) истекло, чек не был отправлен. "
                f"Заказ на <b>{fmt_virty} вирт</b> ({server}) отменён, использованные бонусы возвращены на ваш баланс.",
                parse_mode="HTML"
            )
        except Exception:
            pass
        notify_admins(f"♻️ Бронь <code>#{order_id}</code> истекла. <b>{fmt_virty} вирт</b> возвращены на <b>{server}</b>.")


@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "💳 Оплатить")
def pay_button(message):
    order = user_orders.pop(message.chat.id, None)
    if not order:
        bot.send_message(
            message.chat.id,
            "⚠️ Активный заказ не найден. Выберите сервер заново:",
            reply_markup=main_menu(message.chat.id)
        )
        return

    server = order["server"]
    amount = order["amount"]
    saved_bonus = order.get("saved_bonus", 0)
    welcome_bonus = order.get("welcome_bonus", 0)
    bonus_amount = order.get("bonus_amount", 0)
    current_stock = server_stock.get(server, 0)

    if current_stock < amount:
        bot.send_message(
            message.chat.id,
            f"😔 На сервере <b>{server}</b> уже недостаточно вирт для этого заказа.",
            reply_markup=main_menu(message.chat.id),
            parse_mode="HTML"
        )
        return

    if saved_bonus > 0 or welcome_bonus > 0:
        u = get_user(message.chat.id)
        if saved_bonus > 0:
            u["bonus_virty"] = max(0, u.get("bonus_virty", 0) - saved_bonus)
        if welcome_bonus > 0:
            u["welcome_bonus_used"] = True
        save_json(USERS_FILE, users_db)

    server_stock[server] = current_stock - amount
    save_json(STOCK_FILE, server_stock)

    order_id = uuid.uuid4().hex.upper()[:6]
    active_reserves[order_id] = {
        "chat_id": message.chat.id,
        "server": server,
        "amount": amount,
        "saved_bonus": saved_bonus,
        "welcome_bonus": welcome_bonus,
        "bonus_amount": bonus_amount,
        "price": order["price"],
        "nickname": order["nickname"],
        "paid_sent": False
    }
    threading.Thread(target=expire_reserve_task, args=(order_id,), daemon=True).start()

    formatted_virty = f"{amount:,}".replace(",", " ")
    formatted_new_stock = f"{server_stock[server]:,}".replace(",", " ")
    bonus_note = f"\n🎁 Бонус к выдаче: <b>+{bonus_amount:,} вирт</b>".replace(",", " ") if bonus_amount else ""

    admin_markup = types.InlineKeyboardMarkup(row_width=1)
    admin_markup.add(
        types.InlineKeyboardButton("✅ Выдано (завершить заказ)", callback_data=f"done_ord:{order_id}"),
        types.InlineKeyboardButton("❌ Отменить заказ и вернуть вирты", callback_data=f"cancel_ord:{order_id}")
    )

    notify_admins(
        f"⏳ <b>Новая бронь #{order_id} (на {RESERVE_MINUTES} мин)!</b>\n"
        f"Покупатель: @{message.from_user.username or message.chat.id} (ID: <code>{message.chat.id}</code>)\n"
        f"Игровой ник: <code>{order['nickname']}</code>\n"
        f"Сервер: <b>{server}</b>\n"
        f"Количество: <b>{formatted_virty} вирт</b>{bonus_note}\n"
        f"Сумма: <b>{order['price']} ₽</b>\n"
        f"📉 Остаток с учётом брони: <b>{formatted_new_stock} вирт</b>",
        reply_markup=admin_markup
    )

    bot.send_message(
        message.chat.id,
        f"⏳ <b>Вирты забронированы на {RESERVE_MINUTES} минут!</b>\n\n"
        f"Сервер: <b>{server}</b>\n"
        f"Игровой ник: <code>{order['nickname']}</code>\n"
        f"Количество: <b>{formatted_virty} вирт</b>{bonus_note}\n"
        f"Сумма к оплате: <b>{order['price']} ₽</b>\n\n"
        f"Ссылка для оплаты: {settings.get('pay_url', 'https://funpay.com')}\n"
        f"📸 <b>Отправьте скриншот чека в этот чат в течение {RESERVE_MINUTES} минут</b>, иначе бронь сгорит автоматически.",
        reply_markup=main_menu(message.chat.id),
        parse_mode="HTML"
    )# --- 11. Inline-кнопки ---
@bot.callback_query_handler(func=lambda call: call.data.startswith("sub_srv:"))
def user_subscribe_server(call):
    if is_banned(call.from_user.id):
        return
    _, server = call.data.split(":", 1)
    subs = server_subs.setdefault(server, [])
    if call.from_user.id not in subs:
        subs.append(call.from_user.id)
        save_json(SUBS_FILE, server_subs)
    bot.answer_callback_query(call.id, f"✅ Вы подписались на завоз сервера {server}!", show_alert=True)


@bot.callback_query_handler(func=lambda call: call.data.startswith("done_ord:"))
def admin_done_order(call):
    if call.from_user.id not in ADMIN_IDS:
        return

    _, order_id = call.data.split(":", 1)
    reserve = active_reserves.pop(order_id, None)
    if not reserve:
        bot.answer_callback_query(call.id, "⚠️ Заказ уже завершён или отменён.")
        return

    client_id = reserve["chat_id"]
    server = reserve["server"]
    amount = reserve["amount"]
    bonus_amount = reserve.get("bonus_amount", 0)
    price = reserve["price"]
    total_issued = amount + bonus_amount
    fmt_virty = f"{amount:,}".replace(",", " ")
    fmt_total = f"{total_issued:,}".replace(",", " ")

    sales_db.append({
        "order_id": order_id,
        "date": datetime.date.today().isoformat(),
        "client_id": client_id,
        "nickname": reserve["nickname"],
        "server": server,
        "amount": amount,
        "bonus_amount": bonus_amount,
        "price": price
    })
    save_json(SALES_FILE, sales_db)

    u = get_user(client_id)
    is_first_purchase = not u.get("first_buy_done", False)
    if is_first_purchase:
        u["first_buy_done"] = True
        save_json(USERS_FILE, users_db)

    ref_note = ""
    ref_id = u.get("referrer")
    if ref_id and str(ref_id) in users_db and amount >= 1_000_000:
        ref_user = get_user(ref_id)
        if is_first_purchase:
            ref_user["active_refs_count"] = ref_user.get("active_refs_count", 0) + 1

        first_pct, next_pct, level_name, _ = get_ref_rates(ref_user.get("active_refs_count", 0))
        applied_pct = first_pct if is_first_purchase else next_pct

        bonus_virty = int(amount * (applied_pct / 100))
        ref_user["bonus_virty"] = ref_user.get("bonus_virty", 0) + bonus_virty
        save_json(USERS_FILE, users_db)

        fmt_bonus = f"{bonus_virty:,}".replace(",", " ")
        purchase_label = "первую покупку" if is_first_purchase else "повторную покупку"
        ref_note = f"\n🎁 Пригласившему (<code>{ref_id}</code>) начислено <b>+{fmt_bonus} вирт</b> ({applied_pct}% за {purchase_label})."
        try:
            bot.send_message(
                ref_id,
                f"🎉 Ваш друг совершил {purchase_label}!\n"
                f"По вашему уровню (<b>{level_name}</b>) вам начислено <b>{applied_pct}%</b>: <b>+{fmt_bonus} бонусных вирт</b> к следующему заказу.",
                parse_mode="HTML"
            )
        except Exception:
            pass

    issued_line = (
        f"• Выдано: <b>{fmt_virty} вирт</b> (+{bonus_amount:,} бонус = <b>{fmt_total} вирт</b>)".replace(",", " ")
        if bonus_amount > 0 else f"• Выдано: <b>{fmt_virty} вирт</b>"
    )

    bot.edit_message_text(
        f"✅ <b>Заказ #{order_id} ВЫДАН и записан в статистику!</b>\n"
        f"• Сервер: <b>{server}</b> | Ник: <code>{reserve['nickname']}</code>\n"
        f"{issued_line} | Сумма: <b>{price} ₽</b>{ref_note}",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        parse_mode="HTML"
    )

    rev_markup = types.InlineKeyboardMarkup()
    rev_markup.add(types.InlineKeyboardButton("⭐ Оставить отзыв", url=settings.get("reviews_url", "https://funpay.com")))
    try:
        bot.send_message(
            client_id,
            f"✅ <b>Ваш заказ #{order_id} выполнен!</b>\n\n"
            f"<b>{fmt_total} вирт</b> переведены на аккаунт <code>{reserve['nickname']}</code> ({server}).\n"
            f"Пожалуйста, не забудьте подтвердить заказ на площадке и оставить отзыв по кнопке ниже — это очень помогает нам!",
            reply_markup=rev_markup,
            parse_mode="HTML"
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda call: call.data.startswith("cancel_ord:"))
def admin_cancel_order(call):
    if call.from_user.id not in ADMIN_IDS:
        return

    _, order_id = call.data.split(":", 1)
    reserve = active_reserves.pop(order_id, None)
    if not reserve:
        bot.answer_callback_query(call.id, "⚠️ Заказ уже отменён или завершён.")
        return

    server = reserve["server"]
    amount = reserve["amount"]
    server_stock[server] = server_stock.get(server, 0) + amount
    save_json(STOCK_FILE, server_stock)

    restore_user_bonuses(reserve)

    fmt_virty = f"{amount:,}".replace(",", " ")
    bot.edit_message_text(
        f"❌ <b>Заказ #{order_id} отменён администратором.</b>\n"
        f"♻️ <b>{fmt_virty} вирт</b> возвращены на баланс сервера <b>{server}</b>.",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        parse_mode="HTML"
    )
    try:
        bot.send_message(
            reserve["chat_id"],
            f"❌ Ваш заказ <code>#{order_id}</code> ({server}, {fmt_virty} вирт) был отменён администратором. Использованные бонусы возвращены.",
            parse_mode="HTML"
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda call: call.data == "broadcast_restock")
def admin_broadcast_restock(call):
    if call.from_user.id not in ADMIN_IDS:
        return

    server = last_restock.get("server")
    amount = last_restock.get("amount", 0)
    if not server:
        bot.answer_callback_query(call.id, "Нет данных о пополнении.")
        return

    kk = round(amount / 1_000_000, 1)
    fmt_amount = f"{amount:,}".replace(",", " ")
    text = (
        f"🔥 <b>Пополнение склада!</b>\n\n"
        f"🖥 Сервер: <b>{server}</b>\n"
        f"💰 Доступно: <b>{fmt_amount} вирт ({kk}кк)</b>\n"
        f"💵 Курс: <b>{settings.get('price', 90)} ₽ за 1кк</b>\n\n"
        f"Успейте купить через меню <b>«💵Купить вирты💵»</b>!"
    )

    sent_count = 0
    for uid_str in list(users_db.keys()):
        uid = int(uid_str)
        u = get_user(uid)
        if u.get("notify", True) and uid not in ADMIN_IDS and not is_banned(uid):
            try:
                bot.send_message(uid, text, parse_mode="HTML")
                sent_count += 1
            except Exception:
                pass

    bot.edit_message_text(
        f"✅ Рассылка о пополнении <b>{server}</b> завершена!\n📩 Доставлено пользователям: <b>{sent_count}</b>",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        parse_mode="HTML"
    )


@bot.message_handler(func=lambda m: not is_banned(m.chat.id) and m.text == "⬅️ Назад")
def back_button(message):
    user_orders.pop(message.chat.id, None)
    bot.clear_step_handler_by_chat_id(message.chat.id)
    bot.send_message(message.chat.id, "Главное меню:", reply_markup=main_menu(message.chat.id))
# --- 12. Ответ админа через Reply и пересылка сообщений ---
@bot.message_handler(
    func=lambda m: m.chat.id in ADMIN_IDS and m.reply_to_message is not None,
    content_types=['text', 'photo', 'video', 'document', 'voice', 'audio', 'sticker']
)
def admin_reply_to_client(message):
    replied_id = message.reply_to_message.message_id
    target_chat_id = reply_map.get(replied_id)

    if not target_chat_id and message.reply_to_message.forward_from:
        target_chat_id = message.reply_to_message.forward_from.id

    if not target_chat_id:
        bot.send_message(message.chat.id, "⚠️ Не удалось определить получателя (возможно, бот перезапускался).")
        return

    try:
        bot.copy_message(chat_id=target_chat_id, from_chat_id=message.chat.id, message_id=message.message_id)
        bot.send_message(message.chat.id, "✅ Ответ отправлен покупателю.")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Не удалось отправить сообщение: {e}")


@bot.message_handler(content_types=['text', 'photo', 'video', 'document', 'voice', 'audio', 'sticker'])
def forward_to_admin(message):
    if message.chat.id in ADMIN_IDS or is_banned(message.chat.id):
        return

    if message.content_type in ['photo', 'document']:
        for oid, res in active_reserves.items():
            if res["chat_id"] == message.chat.id and not res["paid_sent"]:
                res["paid_sent"] = True
                notify_admins(f"🧾 Покупатель прислал чек по брони <code>#{oid}</code>! Таймер автоотмены остановлен.")
                break

    for aid in ADMIN_IDS:
        try:
            fwd = bot.forward_message(aid, message.chat.id, message.message_id)
            reply_map[fwd.message_id] = message.chat.id
        except Exception:
            pass


# --- 13. Запуск бота ---
if __name__ == "__main__":
    bot.remove_webhook()
    print("Бот запущен...")
    bot.infinity_polling(skip_pending=True)
