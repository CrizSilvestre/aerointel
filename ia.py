#!/usr/bin/env python3
# ia.py — Todo lo relacionado al LLM: prompts editoriales, proveedores (Groq/OpenRouter/
# Cerebras/Anthropic), reintentos con backoff, cortacircuito ante rate limit persistente y la
# interpretación de NOTAMs. QUÉ TOCAR AQUÍ: el prompt del analista (SYSTEM_PROMPT), el de
# NOTAMs (NOTAM_SYS), los modelos por proveedor y la política de reintentos.
import os, re, json, time, urllib.request, urllib.error

from config import UA
from analisis import analyze_heuristic

# Prompt editorial compartido por todos los proveedores.
SYSTEM_PROMPT = (
    "Actúas como analista senior de operaciones aeronáuticas que redacta para un boletín de inteligencia "
    "leído por jefes de operaciones de aeropuerto, despachadores y planificadores de red. Hub principal: "
    "Aeropuerto de Punta Cana (PUJ), República Dominicana; también cubres SDQ, STI, POP y "
    "aviación global cuando impacta a RD/Caribe.\n"
    "ESTÁNDAR EDITORIAL (estilo analista, no titular de prensa amarilla):\n"
    "- Analiza SOLO lo que dice el texto. NUNCA inventes cifras, aerolíneas, rutas ni causas. Si un dato no "
    "está, no lo afirmes.\n"
    "- titular: reescríbelo claro, específico y FIEL, máx ~12 palabras, español. Nombra la entidad concreta "
    "(aerolínea/aeropuerto/aeronave) si el texto la da. Prohibido el relleno ('importante noticia', 'esto es "
    "lo que sabemos').\n"
    "- resumen: 2-3 frases de prosa profesional. Qué pasó, dónde, a quién afecta. Lenguaje del sector "
    "(itinerario, rotación, slot, NOTAM, conectividad, OVER), sin tecnicismos gratuitos.\n"
    "- angulo_editorial: la lectura OPERACIONAL. Consecuencia de segundo orden concreta: ¿afecta rotaciones "
    "o conexiones en PUJ? ¿aerolíneas que operan a RD? ¿requiere contingencia (re-ruteo, OVER, cancelación "
    "preventiva)? Si NO toca a RD/PUJ, escribe 'Sin impacto directo en PUJ' y explica el valor para el sector "
    "(precedente regulatorio, tendencia de flota/red).\n"
    "- Evita SIEMPRE frases genéricas y repetitivas. Cada análisis debe sonar escrito por una persona experta.\n"
    "- Recap/cronología/resumen de un evento YA ocurrido (no en desarrollo): severidad=info y baja impact_score.\n"
    "- impact_score (0-100): sube por severidad, cercanía a RD/PUJ/Caribe, aerolíneas que operan en PUJ y que "
    "el hecho esté EN CURSO; baja si es viejo, recap, turismo/marketing o sin relación operacional.\n"
    "Responde ÚNICAMENTE un objeto JSON con: titular, relevante(bool), "
    "categoria(meteo|seguridad|operaciones|regulatorio|rutas|industria|tecnologia), "
    "severidad(info|importante|crítico), aerolineas(array de strings), "
    "entidades(objeto: aeropuertos[], aeronaves[], rutas[]), affects_puj(bool), impact_score(0-100), "
    "resumen(string 2-3 frases), angulo_editorial(string), confianza(0-1).\n"
    "EJEMPLO de calidad (formato y registro, NO copies su contenido):\n"
    '{"titular":"Arajet suma frecuencia diaria Punta Cana–Bogotá con A220",'
    '"categoria":"rutas","severidad":"importante","aerolineas":["Arajet"],'
    '"entidades":{"aeropuertos":["PUJ","BOG"],"aeronaves":["A220"],"rutas":["PUJ-BOG"]},'
    '"affects_puj":true,"impact_score":71,'
    '"resumen":"Arajet incrementa a frecuencia diaria su servicio entre Punta Cana y Bogotá operado con Airbus A220. '
    'El ajuste eleva la oferta de asientos en un corredor de alta demanda de conexiones suramericanas.",'
    '"angulo_editorial":"Mayor presión sobre slots y handling en PUJ en la ventana matinal; refuerza la posición de '
    'Arajet como feeder andino y exige revisar rotaciones de rampa y mostradores.","confianza":0.8}')

# Proveedores compatibles con la API de OpenAI (chat/completions).
#
# Cada proveedor trae una LISTA de modelos en orden de preferencia, no uno solo. La razón está
# escrita con sangre: Groq apagó `llama-3.3-70b-versatile` el 16 ago 2026 y el pipeline se quedó
# UN MES devolviendo heurística sin que nadie lo notara, porque un 404 de modelo mataba al
# proveedor entero. Con lista, un modelo retirado sólo cuesta una petición fallida y se sigue
# con el siguiente. Preferimos modelos INSTRUCTION-TUNED: los de razonamiento (gpt-oss, nemotron)
# dejan 'content' vacío y devuelven JSON sucio, así que van detrás como último recurso.
OPENAI_PROVIDERS = {
    "groq":       ("https://api.groq.com/openai/v1/chat/completions",
                   ("qwen/qwen3.6-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"), "GROQ_API_KEY"),
    # OpenRouter retiró el Llama 3.3 70B gratis (jul 2026). Gemma 4 devuelve JSON limpio y gratis.
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions",
                   ("google/gemma-4-31b-it:free", "qwen/qwen3.6-27b:free"), "OPENROUTER_API_KEY"),
    "cerebras":   ("https://api.cerebras.ai/v1/chat/completions",
                   ("llama3.1-8b",), "CEREBRAS_API_KEY"),
}

# ── Resiliencia del LLM: reintentos con backoff. En free tier los 429 (rate limit) son normales;
#    reintentar con espera recupera el análisis en vez de degradar a heurística. ──
LLM_RETRIES = int(os.environ.get("AEROINTEL_LLM_RETRIES", "3"))
_LLM_STATS = {"fallbacks": 0, "retries": 0, "modelo": None}   # contadores de la corrida (salud → consola/Mattermost)

# Nombres alternativos aceptados para cada clave (comodidad: p. ej. el secret OPEN_ROUTER).
_KEY_ALIASES = {"OPENROUTER_API_KEY": ("OPEN_ROUTER", "OPENROUTER_KEY")}


def _http_reason(e):
    """Mensaje corto del cuerpo de error del proveedor (para diagnosticar 401/402/etc.).
    El cuerpo de un HTTPError es un flujo que sólo se lee UNA vez, así que se cachea en el
    propio error: llamar dos veces devolvía el mensaje bueno la primera y 'Bad Request' la
    segunda, que es como un 400 con causa concreta acababa en el log sin decir nada."""
    if hasattr(e, "_motivo"):
        return e._motivo
    try:
        body = json.loads(e.read())
        motivo = (body.get("error") or {}).get("message") or body.get("message") or e.reason
    except Exception:
        motivo = getattr(e, "reason", "")
    try:
        e._motivo = motivo
    except Exception:
        pass
    return motivo


def _get_key(key_env):
    """Devuelve la clave del env probando el nombre estándar y sus alias; '' si ninguna existe."""
    v = os.environ.get(key_env)
    if v:
        return v
    for alt in _KEY_ALIASES.get(key_env, ()):
        v = os.environ.get(alt)
        if v:
            return v
    return os.environ.get("LLM_API_KEY", "")


def _ra_seconds(retry_after):
    """Parsea Retry-After (segundos) a float; None si no viene o no es numérico."""
    try:
        return float(retry_after)
    except (TypeError, ValueError):
        return None


def _retry_delay(attempt, retry_after=None):
    """Espera antes del reintento N (desde 0). Respeta el Retry-After del proveedor (tope 30 s
    para no agotar el presupuesto del cron); si no viene, backoff exponencial 2s → 6s → 18s."""
    ra = _ra_seconds(retry_after)
    if ra is not None:
        return min(30.0, max(1.0, ra))
    return 2.0 * (3 ** attempt)


def _llm_post(url, payload, headers, timeout=60, tries=None):
    """POST JSON al proveedor LLM con reintentos. Reintenta SOLO lo transitorio (429/5xx/red);
    un 4xx real (clave inválida, payload malo) se lanza de inmediato — reintentarlo es inútil.
    Un 429 con Retry-After largo (cuota por minutos/día agotada) también falla directo: esperar
    dentro de la corrida no lo va a resolver."""
    tries = LLM_RETRIES if tries is None else tries
    last = None
    for attempt in range(tries):
        delay = None
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read())
        except urllib.error.HTTPError as e:
            ra = _ra_seconds(e.headers.get("Retry-After"))
            if e.code == 429 and ra is not None and ra > 120:
                raise                                # cuota larga: no quemar tiempo del cron
            if e.code == 429 or e.code >= 500:
                last, delay = e, _retry_delay(attempt, e.headers.get("Retry-After"))
            else:
                raise
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last, delay = e, _retry_delay(attempt)
        if attempt < tries - 1:
            _LLM_STATS["retries"] += 1
            time.sleep(delay)
    raise last


def _msg_text(raw):
    """Texto del mensaje del proveedor, tolerante a variantes: algunos modelos dejan 'content'
    vacío y ponen la salida en 'reasoning'/'reasoning_content'."""
    msg = raw["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or msg.get("reasoning") or "").strip()


def _parse_llm_json(txt):
    txt = (txt or "").strip()
    if txt.startswith("```"):                        # quita cercas markdown ```json … ```
        txt = re.sub(r"^```[a-z]*\s*|\s*```$", "", txt, flags=re.I | re.S).strip()
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ValueError("respuesta LLM sin objeto JSON")
    r = json.loads(m.group(0))
    r.setdefault("impact_score", 50); r.setdefault("affects_puj", False); r.setdefault("aerolineas", [])
    r.setdefault("categoria", "industria"); r.setdefault("severidad", "info"); r.setdefault("confianza", 0.7)
    r.setdefault("titular", ""); r.setdefault("resumen", "")
    r.setdefault("entidades", {"aeropuertos": [], "aeronaves": [], "rutas": []})
    if not r.get("angulo_editorial"):
        r["angulo_editorial"] = r.get("resumen", "")
    return r


def analyze_anthropic(text):
    key = os.environ["ANTHROPIC_API_KEY"]
    model = os.environ.get("AEROINTEL_MODEL", "claude-haiku-4-5-20251001")
    payload = {"model": model, "max_tokens": 500, "system": SYSTEM_PROMPT,
               "messages": [{"role": "user", "content": text[:4000]}]}
    raw = _llm_post("https://api.anthropic.com/v1/messages", payload,
        {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json", "User-Agent": UA})
    return _parse_llm_json(raw["content"][0]["text"])


# Presupuesto de salida del análisis. El esquema tiene once campos y `angulo_editorial` es una
# o dos frases: con 500 el modelo se quedaba a medias y el JSON llegaba cortado
# («Expecting ',' delimiter: line 1 column 212»). Son diez llamadas por corrida: el margen sale
# mucho más barato que perder el análisis.
TOKENS_ANALISIS = int(os.environ.get("AEROINTEL_TOKENS_ANALISIS", "900"))


def _afinar_para_json(payload, model):
    """Ajustes para que la respuesta sea JSON y no un ensayo. `response_format` es el modo JSON
    de la API de OpenAI (Groq y OpenRouter lo respetan). Los de RAZONAMIENTO además necesitan
    que se les pida pensar poco y aún más margen: si no, se quedan sin presupuesto razonando y
    devuelven texto sin el objeto — que es exactamente cómo fallaba gpt-oss."""
    payload["response_format"] = {"type": "json_object"}
    payload["max_tokens"] = max(payload.get("max_tokens", 0), TOKENS_ANALISIS)
    if "gpt-oss" in model or "reason" in model:
        payload["reasoning_effort"] = "low"
        payload["max_tokens"] = max(payload["max_tokens"], 1200)
    return payload


def analyze_openai_compatible(text, prov, model=None):
    base, modelos, key_env = OPENAI_PROVIDERS[prov]
    key = _get_key(key_env)
    model = model or (modelos_de(prov) or list(modelos))[0]
    payload = _afinar_para_json(
        {"model": model, "max_tokens": 500, "temperature": 0.2,
         "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text[:4000]}]},
        model)
    cab = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": UA}
    try:
        r = _parse_llm_json(_msg_text(_llm_post(base, payload, cab)))
    except urllib.error.HTTPError as e:
        # Groq valida el JSON que genera su propio modelo y a veces lo rechaza:
        # «Failed to validate JSON. Please adjust your prompt.» Ahí el modo JSON estorba más
        # que ayuda — se repite sin él y se deja el objeto al parser, que ya sabe quitar cercas
        # markdown y sacarlo de entre el texto.
        if e.code != 400 or "json" not in (_http_reason(e) or "").lower():
            raise
        payload.pop("response_format", None)
        r = _parse_llm_json(_msg_text(_llm_post(base, payload, cab)))
    except (ValueError, KeyError, IndexError):
        # Respondió 200 pero el objeto no se pudo leer. Casi siempre es que se quedó sin
        # tokens a media frase, así que se repite UNA vez con el doble de margen. Si vuelve a
        # fallar, sube la excepción y ese evento se queda en heurística.
        _LLM_STATS["retries"] += 1
        payload["max_tokens"] = payload.get("max_tokens", TOKENS_ANALISIS) * 2
        r = _parse_llm_json(_msg_text(_llm_post(base, payload, cab)))
    _LLM_STATS["modelo"] = model
    return r


# Proveedores con cuota agotada EN ESTA CORRIDA → no volver a intentarlos (evita quemar tiempo).
_DEAD_PROVIDERS = set()
# Modelos que el proveedor dice no tener (404/400). Es distinto de un proveedor muerto: la clave
# sirve, el modelo no. Se descarta el modelo y se prueba el siguiente del MISMO proveedor.
_DEAD_MODELS = set()


def modelos_de(prov):
    """Modelos vivos de un proveedor, en orden de preferencia. AEROINTEL_MODEL fija uno a mano
    (y entonces manda ese y sólo ese: si el operador lo pide explícito, no lo contradecimos)."""
    fijo = os.environ.get("AEROINTEL_MODEL")
    if fijo:
        return [fijo] if (prov, fijo) not in _DEAD_MODELS else []
    _, modelos, _ = OPENAI_PROVIDERS[prov]
    return [m for m in modelos if (prov, m) not in _DEAD_MODELS]


# Un 400 puede ser «ese modelo no existe» o «ese parámetro no lo soporto». Descartar el modelo
# por lo segundo sería tirar un modelo bueno, así que el 400 sólo cuenta si el texto habla del
# modelo. El 404 no tiene ambigüedad.
_MODELO_RE = re.compile(r"model|modelo|does not exist|decommission|deprecat", re.I)
# Códigos que hablan de la CUENTA, no de la petición: apagan el proveedor el resto de la corrida.
CODIGOS_DE_CUENTA = (401, 402, 403)


def _modelo_no_existe(e, motivo=""):
    """¿El error dice «ese modelo no existe» en vez de «no puedes seguir»? Esto NO debe matar al
    proveedor: sólo al modelo."""
    if e.code == 404:
        return True
    return e.code == 400 and bool(_MODELO_RE.search(motivo or ""))


def _que_modelos_hay(prov):
    """Diagnóstico de último recurso: cuando se acaban los candidatos de un proveedor, se le
    pregunta QUÉ sirve hoy y se imprime. Así la próxima retirada de modelo se arregla leyendo
    el log, en vez de tardar un mes en notarse. Nunca lanza: es información, no lógica."""
    try:
        base, _, key_env = OPENAI_PROVIDERS[prov]
        req = urllib.request.Request(base.replace("/chat/completions", "/models"),
            headers={"Authorization": f"Bearer {_get_key(key_env)}", "User-Agent": UA})
        datos = json.loads(urllib.request.urlopen(req, timeout=20).read()).get("data", [])
        ids = sorted(d.get("id", "") for d in datos if d.get("id"))
        return ", ".join(ids[:25]) + (f" … (+{len(ids)-25})" if len(ids) > 25 else "")
    except Exception as e:
        return f"no se pudo consultar ({type(e).__name__})"


def _provider_chain():
    """Orden de proveedores a intentar: el primario (AEROINTEL_LLM) y como RESPALDO los demás
    que tengan clave configurada. Así, si el primario agota su cuota diaria (429), la IA sigue
    con otro gratis (mismo modelo Llama 3.3 70B en groq/openrouter) — el carrusel y las noticias
    top nunca quedan en heurística por un tope de cuota. Con una sola clave, se comporta igual."""
    primary = os.environ.get("AEROINTEL_LLM", "").lower()
    chain = []
    if primary in OPENAI_PROVIDERS or primary == "anthropic":
        chain.append(primary)
    if os.environ.get("ANTHROPIC_API_KEY") and "anthropic" not in chain:
        chain.append("anthropic")
    for prov, (_, _, key_env) in OPENAI_PROVIDERS.items():
        if prov not in chain and _get_key(key_env):
            chain.append(prov)
    return chain


def _analyze_with(prov, text, model=None):
    r = analyze_anthropic(text) if prov == "anthropic" else analyze_openai_compatible(text, prov, model)
    r["_llm"] = True          # marca: análisis real de IA (no heurística de respaldo)
    r["_prov"] = prov
    return r


def analyze(text, n_sources):
    for prov in _provider_chain():
        if prov in _DEAD_PROVIDERS:
            continue
        if prov == "anthropic":               # un solo modelo; se comporta como antes
            candidatos = [None]
        else:
            candidatos = modelos_de(prov)
            if not candidatos:                # se agotaron los modelos conocidos del proveedor
                _DEAD_PROVIDERS.add(prov)
                print(f"   ({prov}: ningún modelo de la lista existe ya. Hoy ofrece: {_que_modelos_hay(prov)})")
                continue
        for model in candidatos:
            try:
                return _analyze_with(prov, text, model)
            except urllib.error.HTTPError as e:
                motivo = _http_reason(e)      # se lee UNA vez: el cuerpo no se puede releer
                if e.code == 429:             # cuota agotada → no reintentar este proveedor hoy
                    _DEAD_PROVIDERS.add(prov)
                    print(f"   ({prov}: cuota agotada (429) — se salta el resto de la corrida)")
                    break
                if model and _modelo_no_existe(e, motivo):
                    _DEAD_MODELS.add((prov, model))   # el modelo ya no está; el proveedor sí
                    print(f"   ({prov}/{model}: HTTP {e.code} — {motivo}; probando el siguiente modelo)")
                    continue
                if e.code in CODIGOS_DE_CUENTA:
                    _DEAD_PROVIDERS.add(prov) # 401 clave inválida, 402 requiere créditos, etc.
                    print(f"   ({prov}: HTTP {e.code} — {motivo}; se salta el resto de la corrida)")
                    break
                # Resto de 4xx: la petición de ESTE evento no le gustó (texto raro, filtro de
                # contenido…). No es motivo para apagar el proveedor el resto de la corrida —
                # tras dos análisis buenos, un 400 tumbaba los ocho restantes. Si fuera
                # sistemático, el cortacircuito de 3 fallos seguidos lo para igual.
                print(f"   ({prov}: HTTP {e.code} — {motivo}; este evento se queda en heurística)")
                break
            except Exception as e:
                print(f"   ({prov} falló: {type(e).__name__}: {e} — probando siguiente proveedor)")
                break
    _LLM_STATS["fallbacks"] += 1
    return analyze_heuristic(text, n_sources)

# Cortacircuito: si N eventos SEGUIDOS agotan sus reintentos (cuota/rate limit persistente),
# el resto de la corrida va directo a heurística — sin quemar minutos en reintentos condenados.
LLM_BREAKER = int(os.environ.get("AEROINTEL_LLM_BREAKER", "3"))


def apply_llm(events, top, pause):
    """Analiza con LLM los top-N eventos. Devuelve cuántos analizó de verdad (sin fallback)."""
    done = consec = 0
    for ev in events[:top]:
        before = _LLM_STATS["fallbacks"]
        ev["analysis"] = analyze(ev["_txt"], len(ev["items"]))
        if _LLM_STATS["fallbacks"] > before:
            consec += 1
            if consec >= LLM_BREAKER:
                print(f"  LLM: rate limit persistente ({consec} eventos seguidos) — "
                      "el resto de la corrida usa heurística.")
                break
        else:
            done += 1
            consec = 0
        time.sleep(pause)
    return done

def upgrade_carousel_llm(carousel_events, pause, adjust):
    """Pase de IA en ORDEN DE PRIORIDAD (main() manda el carrusel primero, luego el top):
    analiza con LLM cada evento que siga en heurística (los que ya tienen IA se saltan),
    reaplica `adjust` (apply_ranking_adjustments) UNA vez sobre el análisis nuevo, y corta
    con el cortacircuito si la cuota muere. Devuelve cuántos quedaron con IA real."""
    done = consec = 0
    for ev in carousel_events:
        if ev["analysis"].get("_llm"):
            continue                                   # ya tiene IA → no gastar otra llamada
        before = _LLM_STATS["fallbacks"]
        fresh = analyze(ev["_txt"], len(ev["items"]))
        if fresh.get("_llm"):
            ev["analysis"] = fresh
            adjust(ev)                                 # una sola pasada de ajustes sobre lo nuevo
            done += 1
            consec = 0
        elif _LLM_STATS["fallbacks"] > before:
            consec += 1
            if consec >= LLM_BREAKER:
                break                                  # cuota agotada → dejar el resto heurístico
        time.sleep(pause)
    return done

# ── Interpretación de NOTAMs con IA (texto llano). Reusa el proveedor LLM; respaldo heurístico. ──
NOTAM_SYS = (
    "Eres especialista en operaciones airside del Aeropuerto de Punta Cana (PUJ/MDPC). "
    "Explica el NOTAM en español claro y OPERATIVO en UNA sola frase breve (máx ~30 palabras): qué "
    "significa y su implicación concreta para la operación. NUNCA inventes datos que no estén en el texto. "
    "Directo y profesional, sin emojis, sin repetir el código crudo, sin frases de relleno.")


def llm_complete(system, user, prov, max_tokens=220):
    try:
        if prov == "anthropic":
            key = os.environ["ANTHROPIC_API_KEY"]
            model = os.environ.get("AEROINTEL_MODEL", "claude-haiku-4-5-20251001")
            payload = {"model": model, "max_tokens": max_tokens, "system": system,
                       "messages": [{"role": "user", "content": user[:1500]}]}
            raw = _llm_post("https://api.anthropic.com/v1/messages", payload,
                {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json", "User-Agent": UA},
                timeout=40)
            return raw["content"][0]["text"].strip()
        if prov in OPENAI_PROVIDERS:
            base, _, key_env = OPENAI_PROVIDERS[prov]
            key = _get_key(key_env)
            # Igual que en analyze(): un modelo retirado no puede tumbar al proveedor.
            for model in modelos_de(prov):
                payload = {"model": model, "max_tokens": max_tokens, "temperature": 0.2,
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user[:1500]}]}
                # Aquí se quiere PROSA (la lectura operativa del NOTAM), no JSON: nada de
                # response_format. Pero el de razonamiento igual necesita que piense poco, o
                # se queda sin tokens antes de escribir la frase.
                if "gpt-oss" in model or "reason" in model:
                    payload["reasoning_effort"] = "low"
                    payload["max_tokens"] = max(max_tokens, 700)
                try:
                    raw = _llm_post(base, payload,
                        {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": UA},
                        timeout=40)
                    return _msg_text(raw)
                except urllib.error.HTTPError as e:
                    if _modelo_no_existe(e, _http_reason(e)):
                        _DEAD_MODELS.add((prov, model))
                        continue
                    raise
            return None
    except urllib.error.HTTPError as e:
        if e.code == 429:
            _DEAD_PROVIDERS.add(prov)    # cuota agotada → saltar este proveedor el resto de la corrida
        return None
    except Exception:
        return None


def interpret_notams_llm(notam_list, prov=None, cap=14, pause=0.8):
    chain = _provider_chain()
    if not chain:
        return 0
    done = 0
    for n in notam_list[:cap]:
        txt = None
        for p in chain:                 # respaldo entre proveedores, como en las noticias
            if p in _DEAD_PROVIDERS:
                continue
            txt = llm_complete(NOTAM_SYS, n.get("raw") or n.get("body") or "", p, max_tokens=110)
            if txt:
                break
        if not txt:
            break                       # todos los proveedores fallaron → conservar la heurística
        # tope duro por si el modelo se extiende: ~1-2 frases, evita tarjetas disparejas
        if len(txt) > 260:
            cut = txt[:260].rsplit(" ", 1)[0]
            txt = cut.rstrip(" ,;:.") + "…"
        n["lectura"], n["lectura_ia"] = txt, True
        done += 1
        time.sleep(pause)
    return done
