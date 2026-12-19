// Daily Brief Telegram bot: answers /brief and friends.
//
// Telegram sends every message for the bot here (a webhook). For a known command from an
// allowed chat, this replies "fetching…" at once and starts the GitHub workflow
// commands.yml, which fetches the news and posts the headlines in about a minute.
//
// Secrets (set with `npx wrangler secret put NAME`):
//   TELEGRAM_BOT_TOKEN  the bot's token
//   WEBHOOK_SECRET      any long random string; Telegram sends it back so we know a request is real
//   GITHUB_TOKEN        token allowed to start workflows in the repo
//   ALLOWED_CHATS       comma-separated chat ids that may use the bot
// Variables (wrangler.toml): GITHUB_REPO ("owner/name"), GITHUB_WORKFLOW ("commands.yml")
//
// After deploying, open  https://<worker-url>/setup?key=<WEBHOOK_SECRET>  once to connect the bot.

const COMMANDS = new Set(["/brief", "/top", "/impact", "/tech", "/business", "/economy", "/events", "/economist", "/help", "/start"]);
const HELP =
  "<b>Daily Brief commands</b>\n" +
  "/brief: top stories, what they mean, then every brief\n" +
  "/top: the most important stories only\n" +
  "/impact: market-moving events and what usually happens next\n" +
  "/tech: technology (AI, chips, robotics, IT)\n" +
  "/business: business, finance and startups\n" +
  "/economy: economy, world events and a short geopolitics section\n" +
  "/events: G20, G7, IMF, World Bank and other big summits\n" +
  "/economist: The Economist and Economic Times\n\n" +
  "Answers arrive in about a minute and cover the past 24 hours.";

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json().catch(() => ({ ok: false, description: `HTTP ${r.status}` }));
}

async function startWorkflow(env, chat, command) {
  const r = await fetch(
    `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${env.GITHUB_WORKFLOW}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "daily-brief-bot",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "main", inputs: { chat_id: chat, command } }),
    },
  );
  return r.status === 204 ? null : `GitHub said ${r.status}`;
}

function allowed(env) {
  return (env.ALLOWED_CHATS || "").split(",").map((s) => s.trim()).filter(Boolean);
}

async function setup(request, env) {
  const url = new URL(request.url);
  if (!env.WEBHOOK_SECRET || url.searchParams.get("key") !== env.WEBHOOK_SECRET) {
    return new Response("forbidden", { status: 403 });
  }
  const hook = await tg(env, "setWebhook", {
    url: `${url.origin}/telegram`,
    secret_token: env.WEBHOOK_SECRET,
    allowed_updates: ["message", "channel_post"],
    drop_pending_updates: true,
  });
  const cmds = await tg(env, "setMyCommands", {
    commands: [
      { command: "brief", description: "Top stories, then every brief" },
      { command: "top", description: "Only the most important stories" },
      { command: "impact", description: "Market-moving events and what usually happens next" },
      { command: "tech", description: "Technology news" },
      { command: "business", description: "Business, finance and startups" },
      { command: "economy", description: "Economy, world events, short geopolitics" },
      { command: "events", description: "G20, G7, IMF and other big summits" },
      { command: "economist", description: "The Economist and Economic Times" },
      { command: "help", description: "What the bot can do" },
    ],
  });
  const me = await tg(env, "getMe", {});
  return Response.json({
    webhook: hook.ok ? "connected" : hook.description,
    commands: cmds.ok ? "set" : cmds.description,
    bot: me.ok ? `@${me.result.username}` : me.description,
    allowed_chats: allowed(env).length,
  });
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/setup") return setup(request, env);
    if (url.pathname !== "/telegram" || request.method !== "POST") return new Response("Daily Brief bot");
    if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) {
      return new Response("forbidden", { status: 403 });
    }
    const update = await request.json().catch(() => ({}));
    const msg = update.message || update.channel_post;
    const text = (msg && msg.text ? msg.text : "").trim();
    if (!text.startsWith("/")) return new Response("ok");
    const command = text.split(/\s+/)[0].split("@")[0].toLowerCase();
    const chat = String(msg.chat.id);
    if (!COMMANDS.has(command)) return new Response("ok");
    if (!allowed(env).includes(chat)) {
      // Not one of your chats: say nothing useful, but tell the owner how to allow it.
      ctx.waitUntil(tg(env, "sendMessage", { chat_id: chat, text: `This bot is private. Chat id: ${chat}` }));
      return new Response("ok");
    }
    const reply = (t) => tg(env, "sendMessage", { chat_id: chat, text: t, parse_mode: "HTML" });
    if (command === "/help" || command === "/start") {
      ctx.waitUntil(reply(HELP));
      return new Response("ok");
    }
    ctx.waitUntil((async () => {
      const err = await startWorkflow(env, chat, command);
      await reply(err ? `Couldn't start the news run (${err}). Try again in a minute.`
                      : "Fetching the latest news, about a minute…");
    })());
    return new Response("ok");
  },
};
