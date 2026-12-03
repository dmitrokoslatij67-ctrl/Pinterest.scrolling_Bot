# Cloudflare Workers version

Same bot (search, ⬅️ / ➡️, command menu, multi-topic /random), rewritten in JavaScript
for Cloudflare Workers' free plan: webhook mode, state stored in Cloudflare D1.

## Deploy
```
cd cloudflare
npm install
npx wrangler login                      # opens the browser, sign in to Cloudflare
npx wrangler d1 create pinterest-bot    # copy database_id into wrangler.toml
npm run db:migrate                      # creates tables in D1
npx wrangler secret put BOT_TOKEN       # paste the token from @BotFather
npx wrangler secret put WEBHOOK_SECRET  # paste any long random string
npm run deploy                          # prints https://pinterest-scrolling-bot.<you>.workers.dev
curl -X POST https://pinterest-scrolling-bot.<you>.workers.dev/setup -H "Authorization: Bearer <WEBHOOK_SECRET>"
```
`/setup` registers the webhook, the command menu and the menu button. After that the bot
works 24/7 — no computer needed. Don't run the Python `bot.py` at the same time: setting a
webhook disables polling.

Logs: `npx wrangler tail`.
