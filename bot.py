"""Telegram bot: searches Pinterest images and lets you browse them with ⬅️ / ➡️ buttons."""
import asyncio
import logging
import os
import random

from dotenv import load_dotenv
from telegram import BotCommand, ForceReply, MenuButtonCommands, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from pinterest import search_pins

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

MAX_PINS = 100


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


def selected_topics(user_data: dict) -> list[tuple[str, str]]:
    """Topics the user selected: preset + custom."""
    sel = user_data.get("rnd_sel", set())
    topics = [RANDOM_TOPICS[i] for i in sorted(sel)]
    topics += [(f"✏️ {t}", t) for t in user_data.get("rnd_custom", [])]
    return topics


def topics_text(user_data: dict) -> str:
    chosen = selected_topics(user_data)
    text = "🎲 Pick one or more topics, then tap «▶️ Watch»."
    if chosen:
        text += "\n\nSelected: " + ", ".join(label for label, _ in chosen)
    return text


def topics_keyboard(user_data: dict) -> InlineKeyboardMarkup:
    sel = user_data.get("rnd_sel", set())
    rows, row = [], []
    for i, (label, _) in enumerate(RANDOM_TOPICS):
        mark = "✅ " if i in sel else ""
        row.append(InlineKeyboardButton(mark + label, callback_data=f"rnd:t:{i}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    # Custom topics — tapping removes them from the list
    for i, t in enumerate(user_data.get("rnd_custom", [])):
        rows.append([InlineKeyboardButton(f"✅ ✏️ {t}  ✖️", callback_data=f"rnd:rmc:{i}")])
    rows.append([
        InlineKeyboardButton("✏️ Custom topic", callback_data="rnd:custom"),
        InlineKeyboardButton("🎲 Random", callback_data="rnd:any"),
        InlineKeyboardButton("🧹 Clear", callback_data="rnd:clear"),
    ])
    count = len(selected_topics(user_data))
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
    return "\n".join(lines)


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
    context: ContextTypes.DEFAULT_TYPE,
    topics: list[tuple[str, str]],
    is_random: bool = False,
) -> None:
    """topics is a list of (label, query). Pictures from all topics are merged into one gallery."""
    topics = [(label, query.strip()) for label, query in topics if query.strip()]
    if not topics:
        await context.bot.send_message(chat_id, "Type a search query, for example: cats")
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

    gallery = {"label": label, "pins": pins, "random": is_random}
    # Send the first picture Telegram manages to load
    for idx in range(len(pins)):
        try:
            msg = await context.bot.send_photo(
                chat_id,
                photo=pins[idx]["image"],
                caption=caption_for(gallery, idx),
                reply_markup=keyboard(idx, len(pins), is_random),
            )
            break
        except BadRequest as e:
            log.warning("Skip image %s: %s", pins[idx]["image"], e)
    else:
        await status.edit_text("Couldn't load any pictures 😔")
        return

    await status.delete()
    # Store the gallery by message id so buttons work independently for each search
    context.chat_data.setdefault("galleries", {})[msg.message_id] = gallery


async def search_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("await_random_topic", None)
    if not context.args:
        # Opens a reply field with a hint so the user can type the topic right away
        await update.message.reply_text(
            "🔎 Type a topic to search on Pinterest:",
            reply_markup=ForceReply(input_field_placeholder="For example: cats, anime art…"),
        )
        return
    q = " ".join(context.args)
    await do_search(update.effective_chat.id, context, [(q, q)])


async def send_topics_menu(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    await context.bot.send_message(
        chat_id, topics_text(context.user_data), reply_markup=topics_keyboard(context.user_data)
    )


async def random_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("await_random_topic", None)
    await send_topics_menu(update.effective_chat.id, context)


async def text_msg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.message.text.strip()
    chat_id = update.effective_chat.id
    # If "✏️ Custom topic" was tapped before — add this topic to the selection
    if context.user_data.pop("await_random_topic", False):
        custom = context.user_data.setdefault("rnd_custom", [])
        if text and text not in custom:
            custom.append(text[:40])
        await send_topics_menu(chat_id, context)
        return
    await do_search(chat_id, context, [(text, text)])


async def on_random_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    parts = q.data.split(":")
    action = parts[1]
    ud = context.user_data
    chat_id = q.message.chat.id
    sel: set = ud.setdefault("rnd_sel", set())
    custom: list = ud.setdefault("rnd_custom", [])

    async def refresh_menu() -> None:
        try:
            await q.edit_message_text(topics_text(ud), reply_markup=topics_keyboard(ud))
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                raise

    if action == "t":
        sel.symmetric_difference_update({int(parts[2])})
        await q.answer()
        await refresh_menu()
    elif action == "rmc":
        i = int(parts[2])
        if i < len(custom):
            custom.pop(i)
        await q.answer()
        await refresh_menu()
    elif action == "clear":
        sel.clear()
        custom.clear()
        await q.answer("Selection cleared")
        await refresh_menu()
    elif action == "any":
        sel.clear()
        sel.update(random.sample(range(len(RANDOM_TOPICS)), 3))
        await q.answer("Picked 3 random topics 🎲")
        await refresh_menu()
    elif action == "custom":
        await q.answer()
        ud["await_random_topic"] = True
        await context.bot.send_message(
            chat_id,
            "✏️ Type your own topic — it will be added to the selection:",
            reply_markup=ForceReply(input_field_placeholder="For example: bears, vintage, Japan…"),
        )
    elif action == "menu":
        await q.answer()
        await send_topics_menu(chat_id, context)
    elif action == "go":
        topics = selected_topics(ud)
        if not topics:
            await q.answer("Pick at least one topic first 🙂", show_alert=True)
            return
        await q.answer()
        await do_search(chat_id, context, topics, is_random=True)
    else:
        await q.answer("This button is outdated — open /random again", show_alert=True)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if q.data == "noop":
        await q.answer()
        return
    if q.data.startswith("rnd:"):
        await on_random_button(update, context)
        return

    gallery = context.chat_data.get("galleries", {}).get(q.message.message_id)
    if not gallery:
        await q.answer("This gallery has expired — start a new search 🙂", show_alert=True)
        return

    total = len(gallery["pins"])
    target = int(q.data.split(":")[1])
    step = 1 if target == (gallery.get("idx", 0) + 1) % total else -1
    await q.answer()

    # If a picture won't load, skip it in the same direction
    for _ in range(total):
        try:
            await q.edit_message_media(
                media=InputMediaPhoto(gallery["pins"][target]["image"], caption=caption_for(gallery, target)),
                reply_markup=keyboard(target, total, gallery.get("random", False)),
            )
            gallery["idx"] = target
            return
        except BadRequest as e:
            if "not modified" in str(e).lower():
                return
            log.warning("Skip image %s: %s", gallery["pins"][target]["image"], e)
            target = (target + step) % total


async def setup_menu(app: Application) -> None:
    """The "Menu" button left of the input field with the list of commands."""
    await app.bot.set_my_commands([
        BotCommand("start", "Start / how to use"),
        BotCommand("search", "Search pictures on Pinterest"),
        BotCommand("random", "Random pictures by topic"),
        BotCommand("help", "Help"),
    ])
    await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())


def main() -> None:
    # BOT_TOKEN from .env, or TELEGRAM_BOT_TOKEN as set in hosting panels like FadeHost
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("BOT_TOKEN not found. Create a .env file with the line BOT_TOKEN=your_token")

    app = Application.builder().token(token).post_init(setup_menu).build()
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("search", search_cmd))
    app.add_handler(CommandHandler("random", random_cmd))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_msg))
    log.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
