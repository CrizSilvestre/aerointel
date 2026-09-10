#!/usr/bin/env python3
# notams.py — NOTAMs activos de la estación (PUJ = MDPC) vía SkyLink API (RapidAPI).
# La clave SOLO se lee de entorno (RAPIDAPI_KEY) y vive server-side (pipeline / GitHub Actions):
# NUNCA se incrusta en el HTML ni se commitea. Si no hay clave o el API falla, devuelve [] y la
# sección NOTAM simplemente no aparece (degradación elegante, no rompe el dashboard).
import os, re, json, ssl, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone

ICAO_DEFAULT = os.environ.get("AEROINTEL_NOTAM_ICAO", "MDPC")   # MDPC = Aeropuerto de Punta Cana
RAPID_HOST = "skylink-api.p.rapidapi.com"
# FUENTE PRIMARIA: FAA NOTAM Search (gratis, sin clave, distribución oficial). Auditoría del
# 6 jul 2026: SkyLink servía 16 NOTAMs para MDPC cuando la FAA distribuía 8 — retenía avisos
# ya incorporados al AIP/cancelados (hasta 177 días viejos) y omitía uno nuevo. SkyLink queda
# como RESPALDO si la FAA no responde (requiere RAPIDAPI_KEY).
FAA_SEARCH_URL = "https://notams.aim.faa.gov/notamSearch/search"
_BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
# Fuente mostrada en cada tarjeta NOTAM (como en las noticias: nombre + enlace verificable).
# La autoridad oficial de los NOTAM de RD es el AIS del IDAC; el enlace apunta al buscador de
# la FAA porque ahí el lector puede VER los NOTAMs de MDPC al instante (buscar "MDPC").
SOURCE_NAME = os.environ.get("AEROINTEL_NOTAM_SOURCE", "AIS/IDAC · vía FAA NOTAM Search")
SOURCE_NAME_SKYLINK = "AIS/IDAC · vía SkyLink (respaldo)"
SOURCE_URL = os.environ.get("AEROINTEL_NOTAM_SOURCE_URL", "https://notams.aim.faa.gov/notamSearch/")


def _parse_dt(s):
    """Acepta ISO 8601 y el formato NOTAM (YYYYMMDDHHMM, con sufijo EST y tokens PERM/WIE)."""
    if not s:
        return None
    t = str(s).strip().upper()
    if t in ("PERM", "PERMANENT", "UFN", "WIE", "WEF"):
        return None
    if "-" in t or "T" in t:                       # ISO 8601
        try:
            return datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(timezone.utc)
        except Exception:
            pass
    digits = re.sub(r"\D", "", t)                  # formato NOTAM
    if len(digits) == 10:
        digits = "20" + digits                     # YYMMDDHHMM → YYYYMMDDHHMM
    if len(digits) == 12:
        try:
            return datetime.strptime(digits, "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
        except Exception:
            return None
    return None


_SCOPE_ES = {"AERODROME": "Aeródromo", "EN-ROUTE": "En ruta", "ENROUTE": "En ruta",
             "NAV WARNING": "Aviso a la navegación", "AERODROME/EN-ROUTE": "Aeródromo/En ruta",
             "FIR": "FIR", "W": "Aviso", "A": "Aeródromo", "E": "En ruta", "AE": "Aeródromo/En ruta"}

def _scope_es(s):
    return _SCOPE_ES.get(str(s or "").strip().upper(), str(s or "").title())


# Clasificación del SUJETO operativo del NOTAM (sobre texto en mayúsculas). El ORDEN importa:
# los equipos específicos (nav/luces/obstáculo) priman sobre la superficie (RWY/TWY) cuando ambos
# aparecen, porque el NOTAM trata del equipo (p. ej. "ILS RWY 08 GP U/S" = ayuda a navegación).
_SUBJECTS = [
    ("Obstáculo",            r"\bOBST\b|OBSTACLE|\bCRANE\b|\bTOWER\b"),
    ("Ayuda a navegación",   r"\bILS\b|\bVOR\b|\bDME\b|\bLOC\b|\bGP\b|\bNDB\b|\bRNAV\b|\bGNSS\b|\bGPS\b|\bGLS\b|\bGBAS\b|\bSBAS\b|\bMLS\b|\bTACAN\b"),
    ("Iluminación",          r"\bLGT\b|LIGHTING|\bPAPI\b|\bALS\b|\bAPAPI\b|\bRTIL\b|\bRCLL\b|\bHIRL\b"),
    ("Combustible",          r"\bFUEL\b|JET\s*A1?|AVGAS"),
    ("Fauna",                r"\bBIRD\b|WILDLIFE|FAUNA"),
    ("Actividad UAS/drones", r"\bUAS\b|\bRPAS\b|UNMANNED|\bDRONE\b|\bUA\b WILL"),
    ("Pista",                r"\bRWY\b|\bRUNWAY\b"),
    ("Calle de rodaje",      r"\bTWY\b|TAXIWAY"),
    ("Plataforma",           r"\bAPRON\b|\bRAMP\b|\bSTAND|PARKING|ACFT STAND"),
    ("Espacio aéreo",        r"AIRSPACE|\bCTR\b|\bTMA\b|\bFIR\b|PROHIBITED|RESTRICTED|\bDANGER\b|LATERAL LIMITS"),
    ("Servicios",            r"\bSER\b|\bSVC\b|\bATIS\b|\bAFIS\b|\bTWR\b|\bAPP\b|\bCUSTOMS\b|\bATC\b"),
]
# Alta importancia: cierres de pista/aeródromo o ayudas críticas fuera de servicio.
_HIGH_RE = re.compile(
    r"(RWY|AD|AERODROME|ARPT|AIRPORT).{0,40}(CLSD|CLOSED)|"
    r"(ILS|GP|LOC|PAPI|GBAS|VOR|DME|GLS|MLS).{0,20}(U/S|UNSERVICEABLE|OUT OF SERVICE|UNAVBL)|"
    r"\bAD\s+CLSD\b|\bCLOSED TO ALL\b|PROHIBITED", re.I)


def classify(text):
    t = (text or "").upper()
    subject = next((name for name, pat in _SUBJECTS if re.search(pat, t)), "General")
    importance = "alta" if _HIGH_RE.search(t) else "media"
    return subject, importance


_TYPE_ES = {"N": "Nuevo", "R": "Reemplazo", "C": "Cancelación"}


# ── Lectura operativa (heurística): traduce el NOTAM críptico a español llano + implicación. ──
_RWY_RE = re.compile(r"\bRWY\s*([0-9]{2}[LRC]?(?:\s*/\s*[0-9]{2}[LRC]?)?)", re.I)
_TWY_RE = re.compile(r"\bTWY\s*([A-Z][0-9]{0,2})", re.I)
_STAND_RE = re.compile(r"\bSTANDS?\s+([A-Z]?\d+[A-Z]?(?:[\s,]+(?:AND\s+)?[A-Z]?\d+[A-Z]?){0,6})", re.I)

def interpret_heuristic(n):
    t = (n.get("body") or n.get("raw") or "").upper()
    subj = n.get("subject", "General")
    closed = bool(re.search(r"\bCLSD\b|CLOSED|WITHDRAWN", t))
    wip = bool(re.search(r"\bWIP\b|WORK IN PROGRESS", t))
    new = bool(re.search(r"\bNEW\b|\bINSTALLED\b|\bINSTL\b|RELOCATED", t))
    rwy, twy, st = _RWY_RE.search(t), _TWY_RE.search(t), _STAND_RE.search(t)
    R = (rwy.group(1).replace(" ", "") if rwy else "")
    if subj == "Pista":
        p = f"Pista {R}" if rwy else "Pista"
        if closed:
            return f"{p} cerrada. No disponible para despegues/aterrizajes en el período indicado; prever demoras o uso de pista alterna."
        # "LTD TO TAX" = la pista queda SÓLO para rodaje. Es de las restricciones más fuertes
        # que hay y caía en el cajón genérico ("Aviso sobre pista 09/27"), justo al lado del
        # cierre del que es pareja. Un NOTAM así tiene que leerse sin abrir el texto crudo.
        if re.search(r"\bLTD\s+TO\s+TAX\b|LIMITED TO TAXI", t):
            return f"{p} limitada a rodaje: no se puede despegar ni aterrizar en ella, sólo usarla como calle de rodaje. Toda la operación de vuelo pasa a la otra pista."
        if wip:
            return f"{p} con trabajos en curso. Posibles restricciones; confirmar disponibilidad antes de operar."
        return f"Aviso sobre {p.lower()}. Revisar su efecto en las operaciones de pista."
    if subj == "Calle de rodaje":
        c = f"calle de rodaje {twy.group(1)}" if twy else "una calle de rodaje"
        if closed:
            return f"Cierre de {c}. Ajustar el rodaje en tierra; posibles mayores tiempos de taxi."
        if wip:
            return f"Trabajos en {c}. Rodaje restringido; coordinar ruta alterna."
        if new:
            return f"Nueva configuración en {c}. Actualizar cartografía y planificación de rodaje."
        return f"Aviso sobre {c}. Revisar su efecto en el rodaje."
    if subj == "Plataforma":
        ids = st.group(1).strip().replace(" AND ", ", ") if st else ""
        base = (f"Posiciones de estacionamiento {ids}" if ids else "Posiciones de estacionamiento")
        if closed:
            return f"{base} fuera de uso. Afecta la asignación de puestos y el remolque; coordinar con plataforma."
        if new:
            return f"{base}: nueva configuración o instalación. Actualizar la asignación de puestos."
        return f"Aviso de plataforma sobre {base.lower()}. Revisar la asignación de puestos."
    if subj == "Ayuda a navegación":
        sysn = "el ILS" if re.search(r"\bILS\b|\bGP\b|\bLOC\b", t) else ("el GBAS" if "GBAS" in t else "una ayuda a la navegación")
        where = f" de la pista {R}" if rwy else ""
        sysn = sysn[0].upper() + sysn[1:]     # primera letra mayúscula sin tocar el acrónimo (GBAS/ILS)
        return f"{sysn}{where} fuera de servicio. Aproximaciones de precisión o el uso de ese sistema no disponibles; prever procedimientos alternos."
    if subj == "Iluminación":
        return "Sistema de iluminación afectado. Reduce las ayudas visuales; relevante en baja visibilidad u operación nocturna."
    if subj == "Obstáculo":
        return "Obstáculo (p. ej. grúa) reportado en las cercanías. Relevante para procedimientos de aproximación/salida y márgenes; verificar señalización e iluminación."
    if subj == "Actividad UAS/drones":
        return "Actividad de drones/UAS en el área. Riesgo para aproximación y salida; mantener vigilancia y coordinación."
    if subj == "Fauna":
        return "Actividad de fauna (aves) en la vecindad del aeródromo. Riesgo de impacto; precaución en aproximación y despegue."
    return "Aviso operativo de la estación. Revisar el texto del NOTAM para determinar su efecto en la operación."


def normalize(n, now=None):
    now = now or datetime.now(timezone.utc)
    eff, exp = _parse_dt(n.get("effective")), _parse_dt(n.get("expiration"))
    permanent = str(n.get("expiration") or "").strip().upper() in ("PERM", "PERMANENT", "UFN")
    if exp and exp < now:
        status = "expirado"
    elif eff and eff > now:
        status = "programado"
    else:
        status = "vigente"
    body = (n.get("body") or "").strip()
    raw = (n.get("raw") or "").strip()
    subject, importance = classify(body + " " + raw)
    # CIERRE explícito: pista/rodaje/plataforma/aeródromo cerrado (CLSD/CLOSED). Etiqueta
    # visible en el dashboard — es lo primero que un operador quiere distinguir de un vistazo.
    cierre = bool(re.search(r"\bCLSD\b|\bCLOSED\b|\bAP CLSD\b", (body + " " + raw).upper()))
    return {
        "id": n.get("notam_id") or n.get("notam_id_domestic") or "—",
        "tipo": _TYPE_ES.get((n.get("type") or "").upper(), n.get("type") or ""),
        "location": n.get("location") or "",
        "subject": subject,
        "importance": importance,
        "cierre": cierre,
        "status": status,
        "effective": eff.isoformat() if eff else None,
        "expiration": exp.isoformat() if exp else None,
        "permanent": permanent,
        "body": body or raw,
        "raw": raw,
        # Lectura operativa (heurística por defecto; el LLM la mejora en el pipeline si hay proveedor).
        "lectura": interpret_heuristic({"body": body, "raw": raw, "subject": subject}),
        "lectura_ia": False,
        "scope": _scope_es(n.get("scope")),        # alcance del aviso (Aeródromo / En ruta / …)
        # Fuente con enlace, como en las noticias. La autoridad oficial es AIS/IDAC.
        "source": n.get("source") or SOURCE_NAME,
        "source_url": SOURCE_URL,
    }


def _demo_raw():
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    def iso(d):
        return d.isoformat() if d else None
    return [
        {"notam_id": "A1450/26", "type": "N", "location": "MDPC", "effective": iso(now - timedelta(days=2)),
         "expiration": iso(now + timedelta(days=20)), "source": "AIS RD",
         "body": "RWY 08/26 CLSD DAILY 0600-1000 DUE TO MAINTENANCE WORK IN PROGRESS",
         "raw": "!MDPC A1450/26 MDPC RWY 08/26 CLSD"},
        {"notam_id": "A1452/26", "type": "N", "location": "MDPC", "effective": iso(now - timedelta(days=1)),
         "expiration": iso(now + timedelta(days=60)), "source": "AIS RD",
         "body": "ILS RWY 08 GP U/S", "raw": "!MDPC A1452/26 ILS RWY 08 GP U/S"},
        {"notam_id": "A1455/26", "type": "N", "location": "MDPC", "effective": iso(now - timedelta(hours=5)),
         "expiration": iso(now + timedelta(days=5)), "source": "AIS RD",
         "body": "TWY C WIP, REDUCED WINGSPAN MAX 36M", "raw": "!MDPC A1455/26 TWY C WIP"},
        {"notam_id": "A1460/26", "type": "R", "location": "MDPC", "effective": iso(now + timedelta(days=1)),
         "expiration": iso(now + timedelta(days=3)), "source": "AIS RD",
         "body": "PAPI RWY 26 U/S", "raw": "!MDPC A1460/26 PAPI RWY 26 U/S"},
        {"notam_id": "A1462/26", "type": "N", "location": "MDPC", "effective": iso(now - timedelta(days=10)),
         "expiration": None, "source": "AIS RD",
         "body": "OBST CRANE ERECTED 350M SW THR RWY 08, 145FT AMSL, MARKED AND LGT", "raw": "!MDPC A1462/26 OBST CRANE"},
        {"notam_id": "A1465/26", "type": "N", "location": "MDPC", "effective": iso(now - timedelta(hours=12)),
         "expiration": iso(now + timedelta(days=2)), "source": "AIS RD",
         "body": "BIRD ACTIVITY VICINITY AD, EXC CAUTION ON APCH AND DEP", "raw": "!MDPC A1465/26 BIRD ACTIVITY"},
    ]


# El identificador de un NOTAM se escribe de varias formas según quién lo sirva: la FAA manda
# "A0475/26", SkyLink "A475/2026" y el texto crudo a veces "0475". Comparar cadenas es lo que
# hacía que el descarte de reemplazados no descartara NUNCA nada contra SkyLink. Se compara el
# PAR (número, año) y se acabó el problema.
_ID_RE = re.compile(r"([A-Z]?)0*(\d{1,4})\s*/\s*(\d{2,4})")

def _id_num_year(s):
    """'A0475/26' · 'A475/2026' · 'A8/26' → (475, 26) · (475, 26) · (8, 26). None si no encaja."""
    m = _ID_RE.search(str(s or "").upper())
    return (int(m.group(2)), int(m.group(3)) % 100) if m else None


# Un NOTAM de reemplazo (NOTAMR) o cancelación (NOTAMC) referencia al que sustituye. Si el
# proveedor sigue listando el viejo junto a su sustituto, aquí se elimina el viejo.
_REPL_RE = re.compile(r"NOTAM[RC]\s+([A-Z]?\d{1,4}/\d{2,4})")

def drop_replaced(items):
    dead = set()
    for n in items:
        for m in _REPL_RE.finditer((n.get("raw") or "") + " " + (n.get("body") or "")):
            k = _id_num_year(m.group(1))
            if k:
                dead.add(k)
    return [n for n in items if _id_num_year(n.get("id")) not in dead]


# ── La CHECKLIST manda ─────────────────────────────────────────────────────────────────────
# Cada serie publica periódicamente un NOTAM de lista (Q-code QKKKK, cuerpo
# "CHECKLIST YEAR=AAAA nnnn nnnn …"). Es la ÚNICA declaración de la autoridad sobre qué avisos
# siguen vivos: lo que no está en ella se canceló o ya se incorporó al AIP. Sin leerla, una
# lista de NOTAMs no es una lista, es un archivo que sólo crece.
#
# Auditoría del 9 sep 2026 (MDPC, vía SkyLink): 17 avisos en pantalla. La checklist A0525/26
# no mencionaba A8, A10, A11, A208 ni A209 —de enero y marzo—, y tres de ellos llevaban escrito
# en su propio texto "REF AIP MDPC AD 2-3" / "AD 2-17", es decir, ya publicados en el AIP.
# Seis meses de avisos muertos ocupando la portada de operaciones.
_CHECKLIST_RE = re.compile(r"CHECKLIST\s+YEAR\s*=\s*(\d{4})(.*)", re.I | re.S)
_NUM4_RE = re.compile(r"\d{4}")

def es_checklist(n):
    """La checklist es administrativa: sirve para podar, nunca para mostrar. Un operador que
    abre NOTAM quiere saber qué pista está cerrada, no leer un inventario de números."""
    t = (n.get("raw") or "") + " " + (n.get("body") or "")
    return bool(re.search(r"\bCHECKLIST\s+YEAR\s*=", t, re.I) or re.search(r"\bQKKKK\b", t))


def parse_checklist(items):
    """(año2, {números}, tope) del NOTAM de lista del lote, o None si no trae uno.

    Sólo se leen los números CONSECUTIVOS tras "YEAR=AAAA" y se corta en el primer token que no
    sea de cuatro dígitos: la cola del NOTAM trae texto libre ("LATEST AIP AMENDMENTS AIRAC AIP
    AMDT 7-26 WEF 03 SEP 2026…") y esos dígitos no son avisos. Con menos de tres números no se
    da por buena: podar con una lista que no se entendió es peor que no podar."""
    for n in items:
        m = _CHECKLIST_RE.search((n.get("body") or "") + " " + (n.get("raw") or ""))
        if not m:
            continue
        nums = set()
        for tok in m.group(2).split():
            if not _NUM4_RE.fullmatch(tok):
                break
            nums.add(int(tok))
        if len(nums) >= 3:
            return int(m.group(1)) % 100, nums, max(nums)
    return None


def drop_by_checklist(items):
    """Quita lo que la checklist declara muerto —y la checklist misma—.

    Se poda SÓLO por debajo del número más alto de la lista. Un NOTAM emitido después de
    publicarse la checklist no puede figurar en ella (A533/26, del 9 sep, contra una lista
    cerrada en 0524) y darlo por muerto sería tirar justo el aviso más reciente."""
    fuera = [n for n in items if not es_checklist(n)]
    cl = parse_checklist(items)
    if not cl:
        return fuera
    year, nums, tope = cl
    vivos = []
    for n in fuera:
        k = _id_num_year(n.get("id"))
        if k and k[1] == year and k[0] <= tope and k[0] not in nums:
            continue
        vivos.append(n)
    return vivos


def _ambito(n, icao):
    """"estacion" o "fir". Un NOTAM de MDCS no es de otro aeropuerto: es del FIR de Santo
    Domingo, el espacio aéreo dominicano entero. Afecta a PUJ, pero contarlo bajo el rótulo
    "activos en la estación" es lo que hace que la cuenta no cuadre con la de la autoridad y
    que un aviso de drones a 200 km parezca de la casa."""
    loc = (n.get("location") or "").strip().upper()
    if loc and icao and loc != str(icao).strip().upper():
        return "fir"
    return "fir" if str(n.get("scope") or "").lower().startswith("fir") else "estacion"


def _postprocess(out, icao=ICAO_DEFAULT):
    """Post-proceso común a todas las fuentes: sin expirados, sin reemplazados, sin lo que la
    checklist da por muerto, con el ámbito marcado y en orden operativo."""
    out = drop_by_checklist(drop_replaced([n for n in out if n["status"] != "expirado"]))
    for n in out:
        n["ambito"] = _ambito(n, icao)
    rank, sstat = {"alta": 0, "media": 1}, {"vigente": 0, "programado": 1}
    # El ámbito ordena primero: los de la estación arriba, el FIR después. Dentro de cada
    # bloque manda la importancia, luego el estado y luego la fecha.
    out.sort(key=lambda n: (0 if n["ambito"] == "estacion" else 1,
                            rank.get(n["importance"], 2), sstat.get(n["status"], 2),
                            n["effective"] or ""))
    return out


# ── FAA NOTAM Search (fuente primaria) ──
def _faa_dt(s):
    """'MM/DD/YYYY HHMM' (UTC) → ISO; 'PERM'/vacío pasan tal cual (normalize los maneja)."""
    t = (s or "").strip()
    if not t or t.upper() in ("PERM", "PERMANENT", "UFN"):
        return t or None
    try:
        return datetime.strptime(t, "%m/%d/%Y %H%M").replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return t                       # formato inesperado → que _parse_dt intente


_FAA_TYPE_RE = re.compile(r"NOTAM([NRC])\b")

def _faa_to_raw(item):
    """Convierte un ítem del API de la FAA al formato crudo que consume normalize()."""
    icao_msg = (item.get("icaoMessage") or "").strip()
    m = _FAA_TYPE_RE.search(icao_msg)
    return {
        "notam_id": (item.get("notamNumber") or "").strip(),
        "type": m.group(1) if m else "",
        "location": item.get("facilityDesignator") or "",
        "effective": _faa_dt(item.get("startDate")),
        "expiration": _faa_dt(item.get("endDate")),
        "body": (item.get("traditionalMessageFrom4thWord") or item.get("plainLanguageMessage") or "").strip(),
        "raw": icao_msg,
    }


def fetch_notams_faa(icao=ICAO_DEFAULT, timeout=20):
    """NOTAMs vigentes desde el buscador oficial de la FAA (sin clave). Lanza si falla."""
    data = urllib.parse.urlencode({"searchType": "0", "designatorsForLocation": icao}).encode()
    req = urllib.request.Request(FAA_SEARCH_URL, data=data, headers={
        "User-Agent": _BROWSER_UA,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json"})
    try:
        raw = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    except (ssl.SSLError, urllib.error.URLError):
        ctx = ssl._create_unverified_context()
        raw = json.loads(urllib.request.urlopen(req, timeout=timeout, context=ctx).read())
    items = [i for i in (raw.get("notamList") or []) if not i.get("cancelledOrExpired")]
    return _postprocess([normalize(_faa_to_raw(i)) for i in items], icao)


def fetch_notams_skylink(icao=ICAO_DEFAULT, key=None, timeout=25):
    """Respaldo: SkyLink API (RapidAPI). Devuelve (lista, error|None)."""
    key = key or os.environ.get("RAPIDAPI_KEY") or os.environ.get("SKYLINK_API_KEY")
    if not key:
        return [], "sin clave (RAPIDAPI_KEY)"
    url = f"https://{RAPID_HOST}/notams/{icao}"
    req = urllib.request.Request(url, headers={
        "x-rapidapi-key": key, "x-rapidapi-host": RAPID_HOST, "User-Agent": "AeroIntel/1.0"})
    try:
        ctx = ssl._create_unverified_context()
        raw = json.loads(urllib.request.urlopen(req, timeout=timeout, context=ctx).read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("message", "")
        except Exception:
            msg = ""
        return [], f"HTTP {e.code} {msg}".strip()
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"
    out = _postprocess([normalize(n) for n in (raw.get("notams") or [])], icao)
    for n in out:                                   # etiquetar el origen real de estos datos
        if n["source"] == SOURCE_NAME:
            n["source"] = SOURCE_NAME_SKYLINK
    return out, None


def fetch_notams(icao=ICAO_DEFAULT, key=None, timeout=25):
    """Devuelve (lista_normalizada, error|None). Orden de fuentes: demo → FAA (oficial, sin
    clave) → SkyLink (respaldo con clave). Si todo falla, ([], error) y la sección se omite."""
    if os.environ.get("AEROINTEL_NOTAM_DEMO", "").lower() in ("1", "true", "yes"):
        return _postprocess([normalize(n) for n in _demo_raw()], icao), None
    try:
        return fetch_notams_faa(icao, timeout=timeout), None
    except Exception as e:
        faa_err = f"FAA: {type(e).__name__}: {e}"
    out, sky_err = fetch_notams_skylink(icao, key=key, timeout=timeout)
    if sky_err:
        return [], f"{faa_err} · SkyLink: {sky_err}"
    print(f"  NOTAM: FAA no respondió ({faa_err}) — usando respaldo SkyLink")
    return out, None
