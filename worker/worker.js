// worker/worker.js — Dos trabajos, un solo sitio donde vive el token de GitHub.
//
//   fetch     → botón "Actualizar" del dashboard. El navegador NUNCA ve el token: vive aquí
//               como secret (GITHUB_TOKEN). Límite de 30 min DEL LADO DEL SERVIDOR.
//   scheduled → las dos ediciones OBLIGATORIAS del día, 05:00 y 11:00 hora RD.
//
// Sin KV ni estado propio: GitHub es la fuente de verdad de cuándo corrió la última edición.

const REPO = "CrizSilvestre/aerointel";
const WORKFLOW = "update.yml";

// Enfriamiento del botón: cuánto espera un humano entre dos actualizaciones a mano.
const COOLDOWN_MIN = 30;

// Ventana de las obligatorias: cuánto puede tener la última edición para darla por buena
// cuando llega la hora garantizada. El cron de GitHub apunta a :50 y este Worker despierta a
// :57, así que una edición de hace 7 minutos es justo la que se esperaba. Si no hay ninguna
// tan reciente, es que GitHub descartó su disparo —hace ~2/3 bajo carga— y dispara este.
// NO es el cooldown del botón: son dos preguntas distintas y por eso son dos números.
const FRESCURA_MIN = 20;

const ALLOWED_ORIGINS = [
  "https://crizsilvestre.github.io",   // producción (GitHub Pages)
  "http://localhost:8200",             // desarrollo local (serve.mjs)
];

function corsHeaders(origin) {
  const allowed = ALLOWED_ORIGINS.includes(origin) ? origin : ALLOWED_ORIGINS[0];
  return {
    "Access-Control-Allow-Origin": allowed,
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Content-Type": "application/json; charset=utf-8",
  };
}

const json = (obj, status, headers) =>
  new Response(JSON.stringify(obj), { status, headers });

const cabecerasGH = env => ({
  "Authorization": `Bearer ${env.GITHUB_TOKEN}`,
  "Accept": "application/vnd.github+json",
  "User-Agent": "AeroIntel-Refresh-Worker",
});

/** Minutos desde que arrancó la última corrida del workflow (de cualquier tipo: cron o
 *  manual). `null` si no hay ninguna. Lanza si GitHub no responde. */
async function minutosDesdeLaUltima(env) {
  const res = await fetch(
    `https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/runs?per_page=1`,
    { headers: cabecerasGH(env) });
  if (!res.ok) throw new Error(`github runs ${res.status}`);
  const last = (await res.json()).workflow_runs?.[0]?.created_at;
  return last ? (Date.now() - Date.parse(last)) / 60000 : null;
}

async function dispararWorkflow(env) {
  const res = await fetch(
    `https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`,
    { method: "POST", headers: { ...cabecerasGH(env), "Content-Type": "application/json" },
      body: JSON.stringify({ ref: "main" }) });
  if (res.status !== 204) throw new Error(`dispatch ${res.status}`);
}

export default {
  async fetch(req, env) {
    const cors = corsHeaders(req.headers.get("Origin") || "");
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    if (req.method !== "POST") return json({ error: "solo POST" }, 405, cors);

    let mins;
    try {
      mins = await minutosDesdeLaUltima(env);
    } catch (e) {
      return json({ error: String(e.message || e) }, 502, cors);
    }
    if (mins !== null && mins < COOLDOWN_MIN) {
      return json({ ok: false, wait_min: Math.ceil(COOLDOWN_MIN - mins) }, 429, cors);
    }
    try {
      await dispararWorkflow(env);
    } catch (e) {
      return json({ error: String(e.message || e) }, 502, cors);
    }
    return json({ ok: true }, 200, cors);
  },

  // Las dos ediciones obligatorias del día. Los crons están en wrangler.toml, en UTC.
  //
  // Por qué aquí y no sólo en GitHub Actions: los crons de Actions son explícitamente "best
  // effort" y GitHub descarta disparos bajo carga. Para una edición que tiene que estar sí o
  // sí a las 05:00 y a las 11:00 no vale un disparo probable. Los Cron Triggers de Cloudflare
  // sí se ejecutan, y desde aquí se puede además COMPROBAR si hizo falta.
  //
  // No fuerza una corrida redundante: si el cron de GitHub ya publicó hace un momento, la
  // edición garantizada existe y este Worker se calla. Sólo dispara cuando nadie lo hizo.
  async scheduled(evento, env, ctx) {
    ctx.waitUntil((async () => {
      const cuando = new Date(evento.scheduledTime).toISOString();
      try {
        const mins = await minutosDesdeLaUltima(env);
        if (mins !== null && mins < FRESCURA_MIN) {
          console.log(`${cuando} · edición de hace ${mins.toFixed(0)} min — nada que hacer`);
          return;
        }
        await dispararWorkflow(env);
        console.log(`${cuando} · sin edición reciente (${mins === null ? "ninguna" : mins.toFixed(0) + " min"}) — disparada`);
      } catch (e) {
        // Que falle una obligatoria tiene que verse en `wrangler tail`, no morir en silencio.
        console.error(`${cuando} · la edición obligatoria NO salió: ${e.message || e}`);
        throw e;
      }
    })());
  },
};
