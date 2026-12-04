"""Telegram bot: searches Pinterest images and lets you browse them with ⬅️ / ➡️ buttons."""
import asyncio
import logging
import os
import random
import time
from collections import defaultdict, deque

from dotenv import load_dotenv
from telegram import (
    BotCommand,
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    LabeledPrice,
    MenuButtonCommands,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    AIORateLimiter,
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    PreCheckoutQueryHandler,
    TypeHandler,
    filters,
)

import storage
from pinterest import search_pins

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

MAX_PINS = 100
MAX_IMAGE_TRIES = 6  # how many broken pictures in a row to skip before giving up
MAX_QUERY_LEN = 100  # longer search texts are cut
MAX_CUSTOM_TOPICS = 5  # custom topics per user in /random
MAX_SELECTED_TOPICS = 6  # preset + custom topics in one «▶️ Watch»

# Anti-spam: at most SEARCH_LIMIT searches per user within SEARCH_WINDOW seconds
SEARCH_LIMIT = int(os.getenv("SEARCH_LIMIT", "5"))
SEARCH_WINDOW = 60
_search_times: dict[int, deque] = defaultdict(deque)

# Donations in Telegram Stars (⭐)
DONATE_AMOUNTS = [10, 50, 100, 500]
DONATE_MAX = 10_000
SUPPORT_CONTACT = os.getenv("SUPPORT_CONTACT", "")  # e.g. @your_username — shown by /paysupport

# Anti-flood: ignore messages/button taps that come faster than this from the same user
MIN_MESSAGE_INTERVAL = 1.0
MIN_BUTTON_INTERVAL = 0.4
_last_seen: dict[tuple[int, str], float] = {}


# Topics for the "Random pictures" page: (button label, Pinterest query)
RANDOM_TOPICS = [
    ("🐱 Cats", "cute cats"),
    ("🐶 Dogs", "cute dogs"),
    ("🌸 Nature", "nature aesthetic"),
    ("🌌 Space", "space galaxy art"),
    ("🎌 Anime", "anime art"),
    ("🚗 Cars", "cars aesthetic"),
    ("🍕 Food", "food photography"),
    ("🏙 Cities", "city night aesthetic"),
    ("🖼 Wallpapers", "phone wallpaper aesthetic"),
    ("😂 Memes", "funny memes"),
    ("👗 Fashion", "outfit inspiration"),
    ("🎨 Art", "digital art illustration"),
]


def seconds_until_allowed(user_id: int) -> int:
    """0 if the user may search now, otherwise how many seconds to wait. Records the search."""
    now = time.monotonic()
    times = _search_times[user_id]
    while times and now - times[0] > SEARCH_WINDOW:
        times.popleft()
    if len(times) >= SEARCH_LIMIT:
        return int(SEARCH_WINDOW - (now - times[0])) + 1
    times.append(now)
    return 0


def _forget_idle_users(now: float) -> None:
    """Keep the anti-spam dictionaries small when there are many users."""
    for key in [k for k, t in _last_seen.items() if now - t > 60]:
        del _last_seen[key]
    for uid in [u for u, d in _search_times.items() if not d or now - d[-1] > SEARCH_WINDOW]:
        del _search_times[uid]


async def throttle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every handler: drops updates a user sends too fast (button mashing, command spam)."""
    user = update.effective_user
    if user is None:
        return
    if update.pre_checkout_query or (update.message and update.message.successful_payment):
        return  # never block payments
    kind = "button" if update.callback_query else "message"
    now = time.monotonic()
    if len(_last_seen) > 10_000:
        _forget_idle_users(now)
    last = _last_seen.get((user.id, kind))
    _last_seen[(user.id, kind)] = now
    if last is not None and now - last < (MIN_BUTTON_INTERVAL if kind == "button" else MIN_MESSAGE_INTERVAL):
        if update.callback_query:
            try:
                await update.callback_query.answer()  # stop the loading spinner, do nothing else
            except Exception:
                pass
        raise ApplicationHandlerStop


def selected_topics(state: dict) -> list[tuple[str, str]]:
    """Topics the user selected: preset + custom."""
    topics = [RANDOM_TOPICS[i] for i in sorted(state["sel"]) if 0 <= i < len(RANDOM_TOPICS)]
    topics += [(f"✏️ {t}", t) for t in state["custom"]]
    return topics


def topics_text(state: dict) -> str:
    chosen = selected_topics(state)
    text = "🎲 Pick one or more topics, then tap «▶️ Watch»."
    if chosen:
        text += "\n\nSelected: " + ", ".join(label for label, _ in chosen)
    return text


def topics_keyboard(state: dict) -> InlineKeyboardMarkup:
    rows, row = [], []
    for i, (label, _) in enumerate(RANDOM_TOPICS):
        mark = "✅ " if i in state["sel"] else ""
        row.append(InlineKeyboardButton(mark + label, callback_data=f"rnd:t:{i}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    # Custom topics — tapping removes them from the list
    for i, t in enumerate(state["custom"]):
        rows.append([InlineKeyboardButton(f"✅ ✏️ {t}  ✖️", callback_data=f"rnd:rmc:{i}")])
    rows.append([
        InlineKeyboardButton("✏️ Custom topic", callback_data="rnd:custom"),
        InlineKeyboardButton("🎲 Random", callback_data="rnd:any"),
        InlineKeyboardButton("🧹 Clear", callback_data="rnd:clear"),
    ])
    count = len(selected_topics(state))
    rows.append([InlineKeyboardButton(f"▶️ Watch ({count})", callback_data="rnd:go")])
    return InlineKeyboardMarkup(rows)


def caption_for(gallery: dict, idx: int) -> str:
    pin = gallery["pins"][idx]
    icon = "🎲" if gallery.get("random") else "🔎"
    lines = [f"{icon} {pin.get('topic') or gallery['label']}  •  {idx + 1}/{len(gallery['pins'])}"]
    if pin["title"]:
        lines.append(pin["title"][:200])
    if pin["link"]:
        lines.append(pin["link"])
    return "\n".join(lines)[:1024]


def keyboard(idx: int, total: int, is_random: bool = False) -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton("⬅️ Back", callback_data=f"nav:{(idx - 1) % total}"),
        InlineKeyboardButton(f"{idx + 1}/{total}", callback_data="noop"),
        InlineKeyboardButton("Next ➡️", callback_data=f"nav:{(idx + 1) % total}"),
    ]]
    if is_random:
        rows.append([InlineKeyboardButton("🎲 Change topics", callback_data="rnd:menu")])
    return InlineKeyboardMarkup(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Hi! Type what to search for on Pinterest (for example: <b>cats</b>), "
        "or use the /search command.\n"
        "🎲 /random — random pictures: pick one or more topics.\n"
        "Under each picture you'll find ⬅️ Back and Next ➡️ buttons.",
        parse_mode="HTML",
    )


async def fetch_topic(label: str, query: str, limit: int) -> list[dict]:
    try:
        pins = await search_pins(query, limit)
    except Exception:
        log.exception("Pinterest search failed: %s", query)
        return []
    for p in pins:
        p["topic"] = label
    return pins


async def do_search(
    chat_id: int,
    user_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    topics: list[tuple[str, str]],
    is_random: bool = False,
) -> None:
    """topics is a list of (label, query). Pictures from all topics are merged into one gallery."""
    topics = [(label[:MAX_QUERY_LEN], query.strip()[:MAX_QUERY_LEN]) for label, query in topics if query.strip()]
    topics = topics[:MAX_SELECTED_TOPICS]
    if not topics:
        await context.bot.send_message(chat_id, "Type a search query, for example: cats")
        return

    wait = seconds_until_allowed(user_id)
    if wait:
        await context.bot.send_message(chat_id, f"⏳ Too many searches. Try again in {wait} s.")
        return

    label = ", ".join(l for l, _ in topics)
    status = await context.bot.send_message(chat_id, f"Searching Pinterest for «{label[:200]}»… 🔎")
    per_topic = max(20, MAX_PINS // len(topics))
    results = await asyncio.gather(*(fetch_topic(l, q, per_topic) for l, q in topics))

    seen, pins = set(), []
    for p in (p for group in results for p in group):
        if p["image"] not in seen:
            seen.add(p["image"])
            pins.append(p)

    if not pins:
        await status.edit_text("Nothing found 😔 Try a different query.")
        return

    if is_random:
        random.shuffle(pins)
    if len(topics) == 1:
        for p in pins:
            p["topic"] = None  # single topic — shown as the gallery title

    gallery = {"label": label, "pins": pins, "random": is_random, "idx": 0}
    msg = None
    # Send the first picture Telegram manages to load
    for idx in range(min(len(pins), MAX_IMAGE_TRIES)):
        try:
            msg = await context.bot.send_photo(
                chat_id,
                photo=pins[idx]["image"],
                caption=caption_for(gallery, idx),
                reply_markup=keyboard(idx, len(pins), is_random),
            )
            gallery["idx"] = idx
            break
        except BadRequest as e:
            log.warning("Skip image %s: %s", pins[idx]["image"], e)

    if msg is None:
        await status.edit_text("Couldn't load any pictures 😔")
        return

    await status.delete()
    # Store the gallery by message id so buttons work independently for each search (and survive restarts)
    storage.save_gallery(chat_id, msg.message_id, gallery)


async def search_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    state = storage.load_user(user_id)
    if state["await_random"]:
        state["await_random"] = False
        storage.save_user(user_id, state)
    if not context.args:
        # Opens a reply field with a hint so the user can type the topic right away
        await update.message.reply_text(
            "🔎 Type a topic to search on Pinterest:",
            reply_markup=ForceReply(input_field_placeholder="For example: cats, anime art…"),
        )
        return
    q = " ".join(context.args)
    await do_search(update.effective_chat.id, user_id, context, [(q, q)])


async def send_topics_menu(chat_id: int, context: ContextTypes.DEFAULT_TYPE, state: dict) -> None:
    await context.bot.send_message(chat_id, topics_text(state), reply_markup=topics_keyboard(state))


async def random_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    state = storage.load_user(user_id)
    if state["await_random"]:
        state["await_random"] = False
        storage.save_user(user_id, state)
    await send_topics_menu(update.effective_chat.id, context, state)


async def text_msg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.message.text.strip()
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    state = storage.load_user(user_id)
    # If "✏️ Custom topic" was tapped before — add this topic to the selection
    if state["await_random"]:
        state["await_random"] = False
        topic = text[:40]
        full = len(state["custom"]) >= MAX_CUSTOM_TOPICS or len(selected_topics(state)) >= MAX_SELECTED_TOPICS
        if topic and topic not in state["custom"] and not full:
            state["custom"].append(topic)
        storage.save_user(user_id, state)
        await send_topics_menu(chat_id, context, state)
        return
    await do_search(chat_id, user_id, context, [(text, text)])


async def on_random_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    parts = q.data.split(":")
    action = parts[1]
    chat_id = q.message.chat.id
    user_id = q.from_user.id
    state = storage.load_user(user_id)

    async def refresh_menu() -> None:
        try:
            await q.edit_message_text(topics_text(state), reply_markup=topics_keyboard(state))
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                raise

    if action == "t":
        i = int(parts[2])
        if i in state["sel"]:
            state["sel"] = [x for x in state["sel"] if x != i]
        elif len(selected_topics(state)) >= MAX_SELECTED_TOPICS:
            await q.answer(f"You can pick up to {MAX_SELECTED_TOPICS} topics 🙂", show_alert=True)
            return
        elif 0 <= i < len(RANDOM_TOPICS):
            state["sel"] = state["sel"] + [i]
        storage.save_user(user_id, state)
        await q.answer()
        await refresh_menu()
    elif action == "rmc":
        i = int(parts[2])
        if i < len(state["custom"]):
            state["custom"].pop(i)
        storage.save_user(user_id, state)
        await q.answer()
        await refresh_menu()
    elif action == "clear":
        state["sel"], state["custom"] = [], []
        storage.save_user(user_id, state)
        await q.answer("Selection cleared")
        await refresh_menu()
    elif action == "any":
        n = max(0, min(3, MAX_SELECTED_TOPICS - len(state["custom"])))
        state["sel"] = random.sample(range(len(RANDOM_TOPICS)), n)
        storage.save_user(user_id, state)
        await q.answer(f"Picked {n} random topic{'s' if n != 1 else ''} 🎲")
        await refresh_menu()
    elif action == "custom":
        if len(state["custom"]) >= MAX_CUSTOM_TOPICS or len(selected_topics(state)) >= MAX_SELECTED_TOPICS:
            await q.answer(
                f"Limit reached: up to {MAX_CUSTOM_TOPICS} custom topics and {MAX_SELECTED_TOPICS} topics in total. "
                "Remove one first.",
                show_alert=True,
            )
            return
        state["await_random"] = True
        storage.save_user(user_id, state)
        await q.answer()
        await context.bot.send_message(
            chat_id,
            "✏️ Type your own topic — it will be added to the selection:",
            reply_markup=ForceReply(input_field_placeholder="For example: bears, vintage, Japan…"),
        )
    elif action == "menu":
        await q.answer()
        await send_topics_menu(chat_id, context, state)
    elif action == "go":
        topics = selected_topics(state)
        if not topics:
            await q.answer("Pick at least one topic first 🙂", show_alert=True)
            return
        await q.answer()
        await do_search(chat_id, user_id, context, topics, is_random=True)
    else:
        await q.answer("This button is outdated — open /random again", show_alert=True)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if q.data == "noop" or q.message is None:
        await q.answer()
        return
    if q.data.startswith("rnd:"):
        await on_random_button(update, context)
        return
    if q.data.startswith("don:"):
        await q.answer()
        await send_donation_invoice(q.message.chat.id, int(q.data.split(":")[1]), context)
        return

    chat_id, message_id = q.message.chat.id, q.message.message_id
    gallery = storage.load_gallery(chat_id, message_id)
    if not gallery:
        await q.answer("This gallery has expired — start a new search 🙂", show_alert=True)
        return

    total = len(gallery["pins"])
    target = int(q.data.split(":")[1]) % total
    step = 1 if target == (gallery["idx"] + 1) % total else -1
    await q.answer()

    # If a picture won't load, skip it in the same direction
    for _ in range(min(total, MAX_IMAGE_TRIES)):
        try:
            await q.edit_message_media(
                media=InputMediaPhoto(gallery["pins"][target]["image"], caption=caption_for(gallery, target)),
                reply_markup=keyboard(target, total, gallery["random"]),
            )
            storage.set_gallery_index(chat_id, message_id, target)
            return
        except BadRequest as e:
            if "not modified" in str(e).lower():
                return
            log.warning("Skip image %s: %s", gallery["pins"][target]["image"], e)
            target = (target + step) % total


async def donate_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/donate — pick an amount of Stars, or /donate 250 for any amount."""
    if context.args:
        try:
            stars = int(context.args[0])
        except ValueError:
            stars = 0
        if not 1 <= stars <= DONATE_MAX:
            await update.message.reply_text(f"Enter a number of stars from 1 to {DONATE_MAX}, for example: /donate 250")
            return
        await send_donation_invoice(update.effective_chat.id, stars, context)
        return
    buttons = [InlineKeyboardButton(f"⭐ {n}", callback_data=f"don:{n}") for n in DONATE_AMOUNTS]
    await update.message.reply_text(
        "💛 Like the bot? You can support it with Telegram Stars.\n"
        "Pick an amount below, or send /donate 250 for any other amount.",
        reply_markup=InlineKeyboardMarkup([buttons]),
    )


async def send_donation_invoice(chat_id: int, stars: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    await context.bot.send_invoice(
        chat_id,
        title="Support the bot",
        description=f"Donation of {stars} ⭐ to support Pinterest Scrolling Bot. Thank you!",
        payload=f"donate:{stars}",
        currency="XTR",  # Telegram Stars; no payment provider needed
        prices=[LabeledPrice("Donation", stars)],
    )


async def precheckout(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram asks right before charging: confirm only our own donation invoices."""
    q = update.pre_checkout_query
    if q.currency == "XTR" and q.invoice_payload.startswith("donate:"):
        await q.answer(ok=True)
    else:
        await q.answer(ok=False, error_message="This payment is no longer valid. Please use /donate again.")


async def payment_done(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pay = update.message.successful_payment
    user = update.effective_user
    storage.save_donation(pay.telegram_payment_charge_id, user.id, user.username, pay.total_amount)
    log.info("Donation: %s ⭐ from user %s", pay.total_amount, user.id)
    await update.message.reply_text(f"💛 Thank you for {pay.total_amount} ⭐! Your support keeps the bot running.")


async def paysupport_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram requires bots that accept Stars to answer /paysupport."""
    text = "💬 Payment support: donations are voluntary and give no paid features."
    if SUPPORT_CONTACT:
        text += f"\nIf something went wrong with a payment, write to {SUPPORT_CONTACT} with the date and amount."
    else:
        text += "\nIf something went wrong with a payment, contact the bot owner with the date and amount."
    await update.message.reply_text(text)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Error while handling an update", exc_info=context.error)


async def setup_menu(app: Application) -> None:
    """The "Menu" button left of the input field with the list of commands."""
    await app.bot.set_my_commands([
        BotCommand("start", "Start / how to use"),
        BotCommand("search", "Search pictures on Pinterest"),
        BotCommand("random", "Random pictures by topic"),
        BotCommand("donate", "Support the bot with Stars ⭐"),
        BotCommand("help", "Help"),
    ])
    await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())


def main() -> None:
    # BOT_TOKEN from .env, or TELEGRAM_BOT_TOKEN as set in hosting panels like FadeHost
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("BOT_TOKEN not found. Create a .env file with the line BOT_TOKEN=your_token")

    app = (
        Application.builder()
        .token(token)
        .concurrent_updates(True)  # handle many users at once instead of one by one
        .rate_limiter(AIORateLimiter(max_retries=3))  # respect Telegram limits, wait and retry on "Too Many Requests"
        .post_init(setup_menu)
        .build()
    )
    app.add_handler(TypeHandler(Update, throttle), group=-1)  # anti-flood check before everything else
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("search", search_cmd))
    app.add_handler(CommandHandler("random", random_cmd))
    app.add_handler(CommandHandler("donate", donate_cmd))
    app.add_handler(CommandHandler("paysupport", paysupport_cmd))
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, payment_done))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_msg))
    app.add_error_handler(on_error)
    log.info("Bot started (data: %s)", storage.DB_PATH)
    app.run_polling()


if __name__ == "__main__":
    main()
