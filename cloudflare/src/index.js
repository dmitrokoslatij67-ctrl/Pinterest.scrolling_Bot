/**
 * Pinterest scrolling Telegram bot — Cloudflare Workers version.
 *
 * Telegram sends every update to POST /webhook (webhook mode, no polling).
 * Galleries and per-user topic selections are stored in Cloudflare D1.
 *
 * Secrets (set with `npx wrangler secret put ...`):
 *   BOT_TOKEN       — token from @BotFather
 *   WEBHOOK_SECRET  — random string; Telegram sends it back in a header so
 *                     nobody else can post fake updates to the Worker
 */

const MAX_PINS = 60; // kept moderate: the free plan has a small CPU budget per request
const MAX_IMAGE_TRIES = 6; // how many broken pictures to skip in a row
const GALLERY_TTL_DAYS = 7;

// Topics for the "Random pictures" page: [button label, Pinterest query]
const RANDOM_TOPICS = [
  ["🐱 Cats", "cute cats"],
  ["🐶 Dogs", "cute dogs"],
  ["🌸 Nature", "nature aesthetic"],
  ["🌌 Space", "space galaxy art"],
  ["🎌 Anime", "anime art"],
  ["🚗 Cars", "cars aesthetic"],
  ["🍕 Food", "food photography"],
  ["🏙 Cities", "city night aesthetic"],
  ["🖼 Wallpapers", "phone wallpaper aesthetic"],
  ["😂 Memes", "funny memes"],
  ["👗 Fashion", "outfit inspiration"],
  ["🎨 Art", "digital art illustration"],
];

const COMMANDS = [
  { command: "start", description: "Start / how to use" },
  { command: "search", description: "Search pictures on Pinterest" },
  { command: "random", description: "Random pictures by topic" },
  { command: "help", description: "Help" },
];

// ---------------------------------------------------------------- entry point

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (request.method === "POST" && url.pathname === "/webhook") {
      if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const update = await request.json();
      // Answer Telegram right away, keep working in the background
      ctx.waitUntil(
        handleUpdate(update, env).catch((e) => console.error("update failed:", e && e.stack ? e.stack : e)),
      );
      return new Response("ok");
    }

    // One-time setup: registers the webhook, the command menu and the menu button.
    // Call: curl -X POST https://<worker>/setup -H "Authorization: Bearer <WEBHOOK_SECRET>"
    if (request.method === "POST" && url.pathname === "/setup") {
      if (request.headers.get("Authorization") !== `Bearer ${env.WEBHOOK_SECRET}`) {
        return new Response("forbidden", { status: 403 });
      }
      const result = {
        setWebhook: await tg(env, "setWebhook", {
          url: `${url.origin}/webhook`,
          secret_token: env.WEBHOOK_SECRET,
          allowed_updates: ["message", "callback_query"],
          drop_pending_updates: true,
        }),
        setMyCommands: await tg(env, "setMyCommands", { commands: COMMANDS }),
        setChatMenuButton: await tg(env, "setChatMenuButton", { menu_button: { type: "commands" } }),
      };
      return Response.json(result);
    }

    return new Response("Pinterest scrolling bot is running.");
  },
};

async function handleUpdate(update, env) {
  if (update.message && typeof update.message.text === "string") {
    await handleMessage(update.message, env);
  } else if (update.callback_query) {
    await handleCallback(update.callback_query, env);
  }
}

// ---------------------------------------------------------------- Telegram API

class TelegramError extends Error {
  constructor(description, code) {
    super(description);
    this.code = code;
  }
}

async function tg(env, method, body) {
  const base = env.TELEGRAM_API || "https://api.telegram.org";
  const resp = await fetch(`${base}/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await resp.json();
  if (!data.ok) throw new TelegramError(data.description || "Telegram error", data.error_code);
  return data.result;
}

const isNotModified = (e) => e instanceof TelegramError && /not modified/i.test(e.message);
// A 400 from sendPhoto/editMessageMedia almost always means Telegram couldn't load the image URL
const isBadImage = (e) => e instanceof TelegramError && e.code === 400 && !isNotModified(e);

// ---------------------------------------------------------------- Pinterest

const PINTEREST_SEARCH_URL = "https://www.pinterest.com/resource/BaseSearchResource/get/";
const PINTEREST_HEADERS = {
  "User-Agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
  Accept: "application/json, text/javascript, */*; q=0.01",
  "X-Requested-With": "XMLHttpRequest",
  "X-Pinterest-PWS-Handler": "www/search/[scope].js",
};

function bestImage(pin) {
  const images = pin.images || {};
  for (const key of ["736x", "orig", "474x", "236x"]) {
    if (images[key] && images[key].url) return images[key].url;
  }
  return null;
}

async function searchPins(query, limit) {
  const results = [];
  let bookmark = null;
  const maxPages = Math.ceil(limit / 15) + 1;
  for (let page = 0; page < maxPages && results.length < limit; page++) {
    const options = { query, scope: "pins", rs: "typed" };
    if (bookmark) options.bookmarks = [bookmark];
    const params = new URLSearchParams({
      source_url: `/search/pins/?q=${query}`,
      data: JSON.stringify({ options, context: {} }),
    });
    const resp = await fetch(`${PINTEREST_SEARCH_URL}?${params}`, { headers: PINTEREST_HEADERS });
    if (!resp.ok) {
      console.warn(`Pinterest returned ${resp.status} for "${query}"`);
      break;
    }
    const data = await resp.json();
    const rr = data.resource_response || {};
    const items = (rr.data && rr.data.results) || [];
    for (const pin of items) {
      const image = bestImage(pin);
      if (image) results.push({ image, title: String(pin.grid_title || pin.title || "").trim().slice(0, 200) });
    }
    bookmark = rr.bookmark;
    if (!items.length || !bookmark || bookmark === "-end-") break;
  }
  return results.slice(0, limit);
}

async function fetchTopic(label, query, limit) {
  try {
    const pins = await searchPins(query, limit);
    return pins.map((p) => ({ ...p, topic: label }));
  } catch (e) {
    console.error(`Pinterest search failed for "${query}":`, e);
    return [];
  }
}

function shuffle(arr) {
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

// ---------------------------------------------------------------- storage (D1)

async function getUserState(env, userId) {
  const row = await env.DB.prepare("SELECT sel, custom, await_random FROM user_state WHERE user_id = ?")
    .bind(userId)
    .first();
  return {
    sel: row ? JSON.parse(row.sel) : [],
    custom: row ? JSON.parse(row.custom) : [],
    awaitRandom: row ? !!row.await_random : false,
  };
}

async function saveUserState(env, userId, state) {
  await env.DB.prepare(
    `INSERT INTO user_state (user_id, sel, custom, await_random) VALUES (?, ?, ?, ?)
     ON CONFLICT(user_id) DO UPDATE SET sel = excluded.sel, custom = excluded.custom, await_random = excluded.await_random`,
  )
    .bind(userId, JSON.stringify(state.sel), JSON.stringify(state.custom), state.awaitRandom ? 1 : 0)
    .run();
}

async function saveGallery(env, chatId, messageId, gallery) {
  const now = Date.now();
  await env.DB.batch([
    env.DB.prepare(
      "INSERT OR REPLACE INTO galleries (chat_id, message_id, label, is_random, pins, idx, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
    ).bind(chatId, messageId, gallery.label, gallery.random ? 1 : 0, JSON.stringify(gallery.pins), gallery.idx, now),
    // Forget old galleries so the database stays small
    env.DB.prepare("DELETE FROM galleries WHERE created_at < ?").bind(now - GALLERY_TTL_DAYS * 86400000),
  ]);
}

async function loadGallery(env, chatId, messageId) {
  const row = await env.DB.prepare(
    "SELECT label, is_random, pins, idx FROM galleries WHERE chat_id = ? AND message_id = ?",
  )
    .bind(chatId, messageId)
    .first();
  if (!row) return null;
  return { label: row.label, random: !!row.is_random, pins: JSON.parse(row.pins), idx: row.idx };
}

async function saveGalleryIndex(env, chatId, messageId, idx) {
  await env.DB.prepare("UPDATE galleries SET idx = ? WHERE chat_id = ? AND message_id = ?")
    .bind(idx, chatId, messageId)
    .run();
}

// ---------------------------------------------------------------- UI helpers

function selectedTopics(state) {
  const topics = [...state.sel].sort((a, b) => a - b).filter((i) => RANDOM_TOPICS[i]).map((i) => RANDOM_TOPICS[i]);
  for (const t of state.custom) topics.push([`✏️ ${t}`, t]);
  return topics;
}

function topicsText(state) {
  const chosen = selectedTopics(state);
  let text = "🎲 Pick one or more topics, then tap «▶️ Watch».";
  if (chosen.length) text += "\n\nSelected: " + chosen.map(([label]) => label).join(", ");
  return text;
}

const button = (text, data) => ({ text, callback_data: data });

function topicsKeyboard(state) {
  const rows = [];
  let row = [];
  RANDOM_TOPICS.forEach(([label], i) => {
    row.push(button((state.sel.includes(i) ? "✅ " : "") + label, `rnd:t:${i}`));
    if (row.length === 3) {
      rows.push(row);
      row = [];
    }
  });
  if (row.length) rows.push(row);
  // Custom topics — tapping removes them from the list
  state.custom.forEach((t, i) => rows.push([button(`✅ ✏️ ${t}  ✖️`, `rnd:rmc:${i}`)]));
  rows.push([button("✏️ Custom topic", "rnd:custom"), button("🎲 Random", "rnd:any"), button("🧹 Clear", "rnd:clear")]);
  rows.push([button(`▶️ Watch (${selectedTopics(state).length})`, "rnd:go")]);
  return { inline_keyboard: rows };
}

function captionFor(gallery, idx) {
  const pin = gallery.pins[idx];
  const icon = gallery.random ? "🎲" : "🔎";
  const lines = [`${icon} ${pin.topic || gallery.label}  •  ${idx + 1}/${gallery.pins.length}`];
  if (pin.title) lines.push(pin.title);
  return lines.join("\n").slice(0, 1024);
}

function navKeyboard(idx, total, isRandom) {
  const mod = (n) => ((n % total) + total) % total;
  const rows = [
    [button("⬅️ Back", `nav:${mod(idx - 1)}`), button(`${idx + 1}/${total}`, "noop"), button("Next ➡️", `nav:${mod(idx + 1)}`)],
  ];
  if (isRandom) rows.push([button("🎲 Change topics", "rnd:menu")]);
  return { inline_keyboard: rows };
}

const HELP_TEXT =
  "Hi! Type what to search for on Pinterest (for example: <b>cats</b>), or use the /search command.\n" +
  "🎲 /random — random pictures: pick one or more topics.\n" +
  "Under each picture you'll find ⬅️ Back and Next ➡️ buttons.";

// ---------------------------------------------------------------- search

async function doSearch(env, chatId, topics, isRandom = false) {
  topics = topics.map(([label, q]) => [label, q.trim()]).filter(([, q]) => q);
  if (!topics.length) {
    await tg(env, "sendMessage", { chat_id: chatId, text: "Type a search query, for example: cats" });
    return;
  }
  const label = topics.map(([l]) => l).join(", ");
  const status = await tg(env, "sendMessage", {
    chat_id: chatId,
    text: `Searching Pinterest for «${label.slice(0, 200)}»… 🔎`,
  });

  const perTopic = Math.max(15, Math.floor(MAX_PINS / topics.length));
  const groups = await Promise.all(topics.map(([l, q]) => fetchTopic(l, q, perTopic)));

  const seen = new Set();
  let pins = [];
  for (const p of groups.flat()) {
    if (!seen.has(p.image)) {
      seen.add(p.image);
      pins.push(p);
    }
  }

  if (!pins.length) {
    await tg(env, "editMessageText", {
      chat_id: chatId,
      message_id: status.message_id,
      text: "Nothing found 😔 Try a different query.",
    });
    return;
  }

  if (isRandom) shuffle(pins);
  if (topics.length === 1) pins = pins.map((p) => ({ ...p, topic: null })); // single topic — shown as the gallery title

  const gallery = { label, pins, random: isRandom, idx: 0 };
  let sent = null;
  // Send the first picture Telegram manages to load
  for (let idx = 0; idx < Math.min(pins.length, MAX_IMAGE_TRIES); idx++) {
    try {
      sent = await tg(env, "sendPhoto", {
        chat_id: chatId,
        photo: pins[idx].image,
        caption: captionFor(gallery, idx),
        reply_markup: navKeyboard(idx, pins.length, isRandom),
      });
      gallery.idx = idx;
      break;
    } catch (e) {
      if (!isBadImage(e)) throw e;
      console.warn("Skip image", pins[idx].image, e.message);
    }
  }

  if (!sent) {
    await tg(env, "editMessageText", {
      chat_id: chatId,
      message_id: status.message_id,
      text: "Couldn't load any pictures 😔",
    });
    return;
  }

  await tg(env, "deleteMessage", { chat_id: chatId, message_id: status.message_id }).catch(() => {});
  // Store the gallery by message id so buttons work independently for each search
  await saveGallery(env, chatId, sent.message_id, gallery);
}

// ---------------------------------------------------------------- handlers

async function sendTopicsMenu(env, chatId, state) {
  await tg(env, "sendMessage", { chat_id: chatId, text: topicsText(state), reply_markup: topicsKeyboard(state) });
}

async function handleMessage(msg, env) {
  const chatId = msg.chat.id;
  const userId = msg.from ? msg.from.id : chatId;
  const text = msg.text.trim();

  if (text.startsWith("/")) {
    const [rawCmd, ...rest] = text.split(/\s+/);
    const cmd = rawCmd.slice(1).split("@")[0].toLowerCase();
    const args = rest.join(" ");

    if (cmd === "start" || cmd === "help") {
      await tg(env, "sendMessage", { chat_id: chatId, text: HELP_TEXT, parse_mode: "HTML" });
      return;
    }
    if (cmd === "search" || cmd === "random") {
      const state = await getUserState(env, userId);
      if (state.awaitRandom) {
        state.awaitRandom = false;
        await saveUserState(env, userId, state);
      }
      if (cmd === "random") {
        await sendTopicsMenu(env, chatId, state);
      } else if (!args) {
        // Opens a reply field with a hint so the user can type the topic right away
        await tg(env, "sendMessage", {
          chat_id: chatId,
          text: "🔎 Type a topic to search on Pinterest:",
          reply_markup: { force_reply: true, input_field_placeholder: "For example: cats, anime art…" },
        });
      } else {
        await doSearch(env, chatId, [[args, args]]);
      }
    }
    return; // unknown commands are ignored
  }

  const state = await getUserState(env, userId);
  // If "✏️ Custom topic" was tapped before — add this topic to the selection
  if (state.awaitRandom) {
    state.awaitRandom = false;
    const topic = text.slice(0, 40);
    if (topic && !state.custom.includes(topic)) state.custom.push(topic);
    await saveUserState(env, userId, state);
    await sendTopicsMenu(env, chatId, state);
    return;
  }
  await doSearch(env, chatId, [[text, text]]);
}

async function handleCallback(q, env) {
  const data = q.data || "";
  const answer = (text, showAlert = false) =>
    tg(env, "answerCallbackQuery", { callback_query_id: q.id, text, show_alert: showAlert }).catch(() => {});

  if (!q.message || data === "noop") return answer();
  if (data.startsWith("rnd:")) return handleRandomButton(q, env, answer);
  if (data.startsWith("nav:")) return handleNav(q, env, answer);
  return answer();
}

async function handleRandomButton(q, env, answer) {
  const [, action, arg] = q.data.split(":");
  const chatId = q.message.chat.id;
  const userId = q.from.id;
  const state = await getUserState(env, userId);

  const refreshMenu = async () => {
    try {
      await tg(env, "editMessageText", {
        chat_id: chatId,
        message_id: q.message.message_id,
        text: topicsText(state),
        reply_markup: topicsKeyboard(state),
      });
    } catch (e) {
      if (!isNotModified(e)) throw e;
    }
  };

  switch (action) {
    case "t": {
      const i = Number(arg);
      state.sel = state.sel.includes(i) ? state.sel.filter((x) => x !== i) : [...state.sel, i];
      await saveUserState(env, userId, state);
      await answer();
      return refreshMenu();
    }
    case "rmc": {
      state.custom.splice(Number(arg), 1);
      await saveUserState(env, userId, state);
      await answer();
      return refreshMenu();
    }
    case "clear":
      state.sel = [];
      state.custom = [];
      await saveUserState(env, userId, state);
      await answer("Selection cleared");
      return refreshMenu();
    case "any":
      state.sel = shuffle([...RANDOM_TOPICS.keys()]).slice(0, 3);
      await saveUserState(env, userId, state);
      await answer("Picked 3 random topics 🎲");
      return refreshMenu();
    case "custom":
      state.awaitRandom = true;
      await saveUserState(env, userId, state);
      await answer();
      return tg(env, "sendMessage", {
        chat_id: chatId,
        text: "✏️ Type your own topic — it will be added to the selection:",
        reply_markup: { force_reply: true, input_field_placeholder: "For example: bears, vintage, Japan…" },
      });
    case "menu":
      await answer();
      return sendTopicsMenu(env, chatId, state);
    case "go": {
      const topics = selectedTopics(state);
      if (!topics.length) return answer("Pick at least one topic first 🙂", true);
      await answer();
      return doSearch(env, chatId, topics, true);
    }
    default:
      return answer("This button is outdated — open /random again", true);
  }
}

async function handleNav(q, env, answer) {
  const chatId = q.message.chat.id;
  const messageId = q.message.message_id;
  const gallery = await loadGallery(env, chatId, messageId);
  if (!gallery) return answer("This gallery has expired — start a new search 🙂", true);

  const total = gallery.pins.length;
  let target = Number(q.data.split(":")[1]) % total;
  const step = target === (gallery.idx + 1) % total ? 1 : -1;
  await answer();

  // If a picture won't load, skip it in the same direction
  for (let i = 0; i < Math.min(total, MAX_IMAGE_TRIES); i++) {
    try {
      await tg(env, "editMessageMedia", {
        chat_id: chatId,
        message_id: messageId,
        media: { type: "photo", media: gallery.pins[target].image, caption: captionFor(gallery, target) },
        reply_markup: navKeyboard(target, total, gallery.random),
      });
      await saveGalleryIndex(env, chatId, messageId, target);
      return;
    } catch (e) {
      if (isNotModified(e)) return;
      if (!isBadImage(e)) throw e;
      console.warn("Skip image", gallery.pins[target].image, e.message);
      target = (((target + step) % total) + total) % total;
    }
  }
}
