# tests/test_pipeline.py — pruebas del núcleo (sin red). Uso: python3 tests/test_pipeline.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aerointel as A                      # orquestador (valida que el wiring importe)
import ingesta as ING
import relevancia as REL
import analisis as AN
import ia as IA
import imagenes as IMG
import clima as CL
import salida as SAL

fails = 0
def ok(name, cond):
    global fails
    print(f"{'✓' if cond else '✗'} {name}")
    if not cond:
        fails += 1

# ── Matching de aerolíneas: sin falsos positivos de códigos de 2-3 letras ──
ok("airlines · nombre real detectado", "American Airlines" in REL.detect_airlines("American Airlines flight AA100 to Miami"))
ok("airlines · 'do/no/or/de' NO son falsos positivos", REL.detect_airlines("I do not know if there is no problem or what to do") == [])
ok("airlines · Air Canada", "Air Canada" in REL.detect_airlines("Air Canada launches new route to Punta Cana"))
ok("airlines · JetBlue", "JetBlue" in REL.detect_airlines("JetBlue Airbus A320 incident"))

# ── República Dominicana primero + relevancia ──
ok("dr · Punta Cana = DR", REL.is_dr("Punta Cana airport sees record traffic"))
ok("dr · Londres NO es DR", not REL.is_dr("London Heathrow expansion plan"))
ok("relevante · término de aviación", REL.is_relevant("Airline cancels flights"))
ok("relevante · clima local de EE.UU. NO entra", not REL.is_relevant("Showers and storms forecast across Montana today"))
ok("relevante · ciclón en el Caribe sí", REL.is_relevant("Hurricane approaches the Caribbean islands"))
ok("relevante · RD sí", REL.is_relevant("El aeropuerto de Punta Cana amplía operaciones"))
ok("relevante · 'jet' en 'objetivo' NO es aviación", not REL.is_relevant("El Gobierno tiene como objetivo elevar la inversión en fertilizantes"))
ok("relevante · 'faa' en 'rafaela' NO es aviación", not REL.is_relevant("La empresa Rafaela anunció nuevos empleos"))
# Regresión AIRD (bug real): 'puj' minúscula dentro de 'Pujols' NO es el aeropuerto
ok("relevante · 'Pujols' NO es PUJ", not REL.is_relevant(
    "La AIRD propone cambios al Código Penal, afirmó Mario Pujols, vicepresidente de la entidad"))
ok("relevante · 'vuelo a PUJ' en mayúsculas SÍ", REL.is_relevant("Aerolínea anuncia vuelo a PUJ desde Bogotá"))
# Regresión (bug demo): obra vial con "Aerodom" incidental NO es aviación
ok("relevante · paso a desnivel + Aerodom NO entra", not REL.is_relevant(
    "Gobierno inaugura paso a desnivel Plaza de la Bandera, obra financiada. Aerodom"))
ok("relevante · autopista sola NO entra", not REL.is_relevant("Reparan la autopista Duarte tras las lluvias"))
ok("relevante · obra vial CON vuelos SÍ entra", REL.is_relevant("Nueva carretera al aeropuerto agiliza vuelos"))
# 'vuelos' plural debe contar como señal de aviación (antes solo 'vuelo' singular)
ok("relevante · 'vuelos' plural SÍ", REL.is_relevant("Cancelan vuelos en el país por mal tiempo"))
# Contenido militar puro = ruido para aeropuerto civil (bug demo: F-15E Strike Eagles en top)
ok("relevante · F-15E militar NO entra", not REL.is_relevant("The US Air Force Is Scrapping 119 F-15E Strike Eagles"))
ok("relevante · F/A-18 tanker militar NO entra", not REL.is_relevant("Autonomous Tanker frees the F/A-18 Super Hornet"))
ok("relevante · militar CON ancla civil (Punta Cana) SÍ", REL.is_relevant("Air Force One diverted to Punta Cana airport"))
# Aniversarios/reseñas históricas = recap (no breaking)
ok("recap · aniversario detectado", bool(REL.RECAP_RE.search("25 years since the Concorde crash that changed aviation")))
ok("recap · 'anniversary' detectado", bool(REL.RECAP_RE.search("Airline marks anniversary of first flight")))
# Flexibilidad meteo: clima que afecta a RD entra (afecta ops de PUJ); ambiguos/EEUU no.
ok("relevante · vaguada en RD entra", REL.is_relevant("Vaguada provoca aguaceros en República Dominicana"))
ok("relevante · ONAMET alerta entra", REL.is_relevant("ONAMET emite alerta amarilla para varias provincias"))
ok("relevante · 'temporal' ambiguo NO cuela economía", not REL.is_relevant("Serie temporal de exportaciones de la República Dominicana"))
ok("relevante · clima EEUU sin RD NO entra", not REL.is_relevant("Heavy rain and storm forecast across Montana"))
# Fuentes nuevas: NHC (cuenca atlántica) y NWS San Juan (vecino de RD) entran; lo lejano no.
ok("relevante · NHC outlook atlántico entra", REL.is_relevant("Tropical Storm Emily forms in the central Atlantic, NHC monitoring"))
ok("relevante · tormenta en Pacífico NO entra", not REL.is_relevant("Tropical storm forms in the eastern Pacific near Mexico"))
ok("tier · alerta NWS San Juan = regional", REL.dr_tier("Flood Advisory issued by NWS San Juan PR") == "regional")
# Nombre de ciclón: 'Hurricane Melissa' sí; 'Hurricane Center' (institución) no.
ok("wx-evento · nombre real detectado", AN._extract_context("Hurricane Melissa approaches Jamaica")["wx_events"] == ["Hurricane Melissa"])
ok("wx-evento · 'Hurricane Center' NO es ciclón", AN._extract_context("National Hurricane Center Miami issues outlook")["wx_events"] == [])
ok("ruido · 'how to book' turismo", bool(REL.NOISE_RE.search("How To Book The Caribbean During Hurricane Season")))

# ── Limpieza de titulares crudos de Google News ──
ct = ING.clean_title("Private Jet Crashes At Dominican Republic Airport (JU9j10x0U0) - Mshale")
ok("titulo · quita sufijo de publicación", "Mshale" not in ct)
ok("titulo · quita blob de tracking", "JU9j10x0U0" not in ct)
ok("titulo · conserva el contenido", "Private Jet Crashes" in ct)

# ── Scoring: DR pesa más; ruido turístico se castiga ──
dr = AN.analyze_heuristic("Arajet announces new route from Punta Cana to Bogota", 1)
nodr = AN.analyze_heuristic("Carrier announces new route from Frankfurt to Tokyo", 1)
ok("score · DR > no-DR", dr["impact_score"] > nodr["impact_score"])
ok("score · DR activa affects_puj", dr["affects_puj"] is True)
ok("ruido · '10 best beaches' detectado", bool(REL.NOISE_RE.search("10 best beaches in Punta Cana for your vacation")))
ok("ruido · 'best destinations' turismo", bool(REL.NOISE_RE.search("Where The Storms Don't Follow: The Best Caribbean Destinations To Visit Year-Round")))
ok("ruido · noticia operacional NO es ruido", not REL.NOISE_RE.search("JetBlue cancels 15 flights at JFK due to weather"))

# ── Severidad / categoría ──
sa = AN.analyze_heuristic("Plane crashes during emergency landing at airport", 1)
ok("severidad · crash = crítico", sa["severidad"] == "crítico")
ok("categoria · accidente = seguridad", sa["categoria"] == "seguridad")
ru = AN.analyze_heuristic("Delta launches new nonstop service to Santo Domingo", 1)
ok("categoria · nueva ruta = rutas", ru["categoria"] == "rutas")
# Regresión: 'saf' NO debe matchear dentro de 'USAF'/'safety' (límite de palabra)
ok("categoria · 'saf' en 'USAF' NO es tecnología", AN.analyze_heuristic("USAF deploys B-2 bombers for exercise", 1)["categoria"] != "tecnologia")
ok("categoria · SAF real sí es tecnología", AN.analyze_heuristic("Airline expands sustainable aviation fuel SAF use", 1)["categoria"] == "tecnologia")
ok("categoria · near-miss = seguridad", AN.analyze_heuristic("Delta Air Lines flight avoids close call near Boston", 1)["categoria"] == "seguridad")
# Regresión: aerolíneas ambiguas no deben confundir nombres propios
ok("airlines · 'United States' NO es United", REL.detect_airlines("United States and Canada sign aviation deal") == [])
ok("airlines · 'Mississippi Delta' NO es Delta", REL.detect_airlines("Flooding hits the Mississippi Delta") == [])
ok("airlines · 'Delta Air Lines' SÍ", "Delta" in REL.detect_airlines("Delta Air Lines flight diverted"))

# ── Extracción de imagen (regex, sin red) ──
ok("img · og:image directo", bool(IMG._OG_RE.search('<meta property="og:image" content="https://x.com/a.jpg">')))
ok("img · og:image atributos invertidos", bool(IMG._OG_RE.search('<meta content="https://x.com/b.jpg" property="og:image">')))

# ── Scoring v2: niveles geográficos ──
ok("tier · núcleo RD = core", REL.dr_tier("Aerodom amplía el aeropuerto de Punta Cana") == "core")
ok("tier · Caribe = regional", REL.dr_tier("Jamaica reopens its main airport") == "regional")
ok("tier · global = None", REL.dr_tier("Lufthansa adds Frankfurt to Tokyo route") is None)
# Regresión: acrónimos RD cortos NO deben matchear como subcadena ni como palabra común
ok("tier · 'jac' en 'hijack' NO es core", REL.dr_tier("Erroneous hijack alert on a flight to Tel Aviv") is None)
ok("tier · 'puj' en 'puja' NO es core", REL.dr_tier("La puja por el mercado aéreo europeo se intensifica") is None)
ok("tier · 'pop' en 'pop-up storms' NO es core", REL.dr_tier("Pop-up storms may cause delays in Florida") is None)
ok("tier · código POP en mayúsculas SÍ es core", REL.dr_tier("Airline resumes flights to POP airport") == "core")
ok("tier · JAC como sigla SÍ es core", REL.dr_tier("La JAC aprueba nuevas frecuencias aéreas") == "core")
core = AN.analyze_heuristic("Arajet cancela vuelos en Punta Cana por mantenimiento", 1)
glob = AN.analyze_heuristic("Boeing reports quarterly earnings in Seattle", 1)
ok("score · núcleo RD operacional > industria global", core["impact_score"] > glob["impact_score"])
ok("score · entidades pobladas en RD", core["entidades"]["aerolineas"] == ["Arajet"])
ok("score · breakdown expone geografía", core["score_breakdown"]["geo"] >= 42)

# ── Ajustes de ranking deterministas (recencia/ruido/recap/piso RD) ──
def mkev(title, sev="importante", cat="operaciones", tier="core", impact=40, dt=None):
    return {"items": [{"title": title, "link": "https://e.com/" + title[:8], "source": "Test", "desc": ""}],
            "dt": dt, "_txt": title,
            "analysis": {"titular": title, "categoria": cat, "severidad": sev, "impact_score": impact,
                         "affects_puj": False, "dr_tier": tier, "angulo_editorial": "x", "resumen": "",
                         "aerolineas": [], "entidades": {}}}
noisy = AN.apply_ranking_adjustments(mkev("10 best beaches in Punta Cana", tier=None, impact=50))
ok("ajuste · ruido turístico se hunde", noisy["analysis"]["impact_score"] <= 20)
floor = AN.apply_ranking_adjustments(mkev("Arajet suspende ruta desde Punta Cana", impact=30))
ok("ajuste · piso RD eleva nota operacional", floor["analysis"]["impact_score"] >= 55)
ok("ajuste · piso RD marca affects_puj", floor["analysis"]["affects_puj"] is True)
recap = AN.apply_ranking_adjustments(mkev("Timeline: what we know about the crash", sev="crítico", cat="seguridad", tier=None, impact=70))
ok("ajuste · recap baja severidad", recap["analysis"]["severidad"] != "crítico")
# Reseña de libro/documental sobre eventos pasados: contenido editorial, no inteligencia operativa
book = AN.apply_ranking_adjustments(mkev("New book examines legal dispute that halted Bávaro International Airport", cat="industria", impact=74))
ok("ajuste · reseña de libro se hunde", book["analysis"]["impact_score"] <= 54)
# dr_tier faltante (ruta LLM: el modelo no lo devuelve) → se fija determinista desde el texto
llmev = mkev("Arajet suspende ruta desde Punta Cana", impact=60)
del llmev["analysis"]["dr_tier"]
ok("ajuste · dr_tier se fija si el LLM no lo trae", AN.apply_ranking_adjustments(llmev)["analysis"]["dr_tier"] == "core")
# Pronóstico rutinario del día: se hunde bajo el umbral; la alerta real de ONAMET no cae aquí.
rout = AN.apply_ranking_adjustments(mkev("Clima en República Dominicana: temperatura y probabilidad de lluvia para Santo Domingo este 2 de julio", impact=70))
ok("ajuste · pronóstico rutinario se hunde", rout["analysis"]["impact_score"] <= 24)
alert = AN.apply_ranking_adjustments(mkev("ONAMET emite alerta amarilla por vaguada en República Dominicana", cat="meteo", impact=50))
ok("ajuste · alerta ONAMET real NO se hunde", alert["analysis"]["impact_score"] >= 50)
aid = AN.apply_ranking_adjustments(mkev("República Dominicana entrega Bono de Emergencia a más de 1,700 familias", cat="meteo", sev="crítico", impact=74))
ok("ajuste · asistencia social se hunde", aid["analysis"]["impact_score"] <= 24)

# ── Hub PUJ ≠ República Dominicana: puj_direct exige mención del aeropuerto ──
d1 = AN.apply_ranking_adjustments(mkev("Arajet añade frecuencias desde Punta Cana a Lima", impact=50))
ok("puj-directo · 'Punta Cana' = directo", d1["analysis"]["puj_direct"] is True)
d2 = AN.apply_ranking_adjustments(mkev("IDAC fija nuevas tarifas aeroportuarias en el país", impact=50))
ok("puj-directo · noticia RD sin PUJ NO es directa", d2["analysis"]["puj_direct"] is False)
d3 = AN.apply_ranking_adjustments(mkev("JetBlue cancels dozens of flights at JFK", tier=None, impact=50))
ok("puj-directo · aerolínea sin mención PUJ NO es directa", d3["analysis"]["puj_direct"] is False)
d4 = AN.apply_ranking_adjustments(mkev("New ILS procedure published for MDPC", tier=None, impact=50))
ok("puj-directo · MDPC = directo", d4["analysis"]["puj_direct"] is True)

# ── Boost de imagen: la nota con foto sube un poco y el ranking se reordena ──
imgA, imgB = mkev("Nota sin foto", tier=None, impact=50), mkev("Nota con foto", tier=None, impact=48)
imgB["image_url"] = "https://x.com/foto.jpg"
boosted = [imgA, imgB]
IMG.apply_image_boost(boosted, boost=4)
ok("img-boost · con foto supera a sin foto", boosted[0] is imgB and imgB["analysis"]["impact_score"] == 52)
ok("img-boost · sin foto no cambia", imgA["analysis"]["impact_score"] == 50)
cap = mkev("Nota tope", impact=99); cap["image_url"] = "https://x.com/c.jpg"
capped = [cap]; IMG.apply_image_boost(capped, boost=4)
ok("img-boost · tope en 100", cap["analysis"]["impact_score"] == 100)

# ── entity_chips: entidades concretas para la ficha/badges ──
chips = AN.entity_chips({"aerolineas": ["JetBlue"], "entidades": {"aeropuertos": ["PUJ"], "rutas": ["PUJ-JFK"], "aeronaves": []}})
ok("chips · incluye aerolínea", "JETBLUE" in chips)
ok("chips · máximo 3", len(chips) <= 3)

# ── SQLite + API estática (sin red, BD temporal) ──
import tempfile, json as _json
tmp = tempfile.mkdtemp()
import store, apiexport
conn = store.connect(os.path.join(tmp, "t.db"))
evs = [mkev("Arajet abre ruta Punta Cana-Lima", impact=72), mkev("Delay en SDQ", impact=58)]
store.upsert_events(conn, evs, ING.canonical)
store.record_run(conn, 10, 2, 2, 1, True)
an = store.analytics(conn)
ok("db · persiste artículos", an["articles_total"] == 2)
ok("db · registra corrida", len(an["recent_runs"]) == 1)
store.upsert_events(conn, evs, ING.canonical)  # misma nota otra vez → dedup por URL, no duplica
ok("db · dedup entre corridas por URL", store.analytics(conn)["articles_total"] == 2)
apiexport.write_api(evs, tmp, [{"name": "Test", "type": "rss"}], an, ING.human_age)
ok("api · escribe latest.json", os.path.exists(os.path.join(tmp, "api/news/latest.json")))
latest = _json.load(open(os.path.join(tmp, "api/news/latest.json")))
ok("api · latest tiene items", latest["count"] == 2 and bool(latest["items"][0]["titular"]))
ok("api · analytics.json existe", os.path.exists(os.path.join(tmp, "api/analytics.json")))
conn.close()

# ── Calidad del "porqué" (mismatches vistos en producción, 4 jul 2026) ──
# 1. 'lightning strike' NO es huelga: el evento correcto es el desvío
lx = AN.analyze_heuristic("Delta flight headed to Atlanta diverted due to potential lightning strike", 1)
ok("porqué · lightning strike ≠ huelga", "huelga" not in lx["angulo_editorial"].lower())
ok("porqué · lightning strike = desvío", "desvío" in lx["angulo_editorial"].lower() or "desvi" in lx["angulo_editorial"].lower())
hs = AN.analyze_heuristic("Air Canada workers strike grounds flights at Toronto Pearson", 1)
ok("porqué · huelga real SÍ se detecta", "huelga" in hs["angulo_editorial"].lower())
mil = AN.analyze_heuristic("The Autonomous Tanker That Will Free The F/A-18 Super Hornet Strike Fighter Fleet", 1)
ok("porqué · 'Strike Fighter' militar NO es huelga", "huelga" not in mil["angulo_editorial"].lower())
mil2 = AN.analyze_heuristic("MQ-25 Stingray could double the carrier air wing's strike range by freeing Super Hornets", 1)
ok("porqué · 'strike range' militar NO es huelga", "huelga" not in mil2["angulo_editorial"].lower())
# 2. Historia de recuperación ≠ alerta activa; severidad baja de crítico
rb = AN.analyze_heuristic("Jamaica's Aviation Sector Rebounds After Hurricane Melissa as Government Projects Growth", 1)
ok("porqué · rebote = recuperación, no alerta", "recuperaci" in rb["angulo_editorial"].lower() and "alerta por" not in rb["angulo_editorial"].lower())
rbev = AN.apply_ranking_adjustments(mkev("Jamaica's Aviation Sector Rebounds After Hurricane Melissa", sev="crítico", cat="meteo", tier=None, impact=60))
ok("porqué · recuperación no es crítico", rbev["analysis"]["severidad"] == "info")
act = AN.apply_ranking_adjustments(mkev("Hurricane warning as storm approaches Jamaica after hurricane season start", sev="crítico", cat="meteo", tier=None, impact=60))
ok("porqué · amenaza vigente conserva severidad", act["analysis"]["severidad"] == "crítico")
# 3. 'entrega' sin contexto de aeronave NO es delivery de avión
rec = AN.analyze_heuristic("El Aeropuerto de Punta Cana entrega reconocimientos a aerolíneas y empresas", 1)
ok("porqué · entrega de reconocimientos ≠ aeronave", "entrega de aeronave" not in rec["angulo_editorial"].lower())
dlv = AN.analyze_heuristic("Arajet receives delivery of new Boeing 737 MAX aircraft", 1)
ok("porqué · delivery real de aeronave SÍ", "entrega de aeronave" in dlv["angulo_editorial"].lower())
# 4. 'direct flight' clasifica como rutas
df = AN.analyze_heuristic("China plans direct flight to connect the Dominican Republic and boost tourism", 1)
ok("categoria · 'direct flight' = rutas", df["categoria"] == "rutas")
# 5. La oficina emisora (NWS Miami) no es zona afectada
nhc = AN._extract_context("Tropical Weather Outlook NWS National Hurricane Center Miami FL issued for the Caribbean")
ok("porqué · 'NWS ... Miami' no es zona afectada", "Miami" not in nhc["places"] and any("Caribbean" in p for p in nhc["places"]))
# 6. Aerolínea con operación en PUJ = vínculo indirecto (no 'presencia directa')
ind = AN.analyze_heuristic("JetBlue Airbus A320 makes emergency landing in Boston", 1)
ok("porqué · aerolínea sin mención PUJ = vínculo indirecto", "también en puj" in ind["angulo_editorial"].lower())
dirp = AN.analyze_heuristic("Emergency landing at Punta Cana airport involves charter flight", 1)
ok("porqué · mención directa PUJ = impacto directo", "directamente a puj" in dirp["angulo_editorial"].lower())
# 7. Cifra de visitantes = indicador de demanda, no 'desarrollo de la industria' genérico
tur = AN.analyze_heuristic("Turismo: RD recibió 6.6 millones de visitantes en el primer semestre, informa Air France", 1)
ok("porqué · cifra de visitantes = demanda", "demanda" in tur["angulo_editorial"].lower())

# ── Editorial tecnología/regulatorio: sin subcadenas fantasma (bug del 16 jul) ──
# 'saf' dentro de 'desafío' inventaba lectura de combustibles sostenibles
tec = AN.analyze_heuristic("El desafío tecnológico del aeropuerto avanza según lo previsto", 1)
ok("porqué · 'desafío' NO es SAF", "SAF" not in tec["angulo_editorial"])
saf = AN.analyze_heuristic("Airline expands SAF sustainable aviation fuel program", 1)
ok("porqué · SAF real SÍ es SAF", "SAF" in saf["angulo_editorial"])
# Sistemas TI aeroportuarios (facturación/check-in): evento operativo inmediato, no tendencia
ti = AN.analyze_heuristic("Aeropuerto de Punta Cana reanuda la facturación en la terminal A tras avería tecnológica", 1)
ok("porqué · facturación/TI = lectura operativa", "sistemas TI" in ti["angulo_editorial"] and "mediano plazo" not in ti["angulo_editorial"])
# 'faa' dentro de 'Rafaela' inventaba "Acción regulatoria de FAA"
reg = AN.analyze_heuristic("Nueva regulación aérea beneficia a la empresa Rafaela en su expansión de aviación", 1)
ok("porqué · 'Rafaela' NO es FAA", "FAA" not in reg["angulo_editorial"])

# ── Resiliencia LLM: backoff + reintentos (sin red: urlopen simulado) ──
ok("backoff · exponencial 2/6/18", (IA._retry_delay(0), IA._retry_delay(1), IA._retry_delay(2)) == (2.0, 6.0, 18.0))
ok("backoff · respeta Retry-After", IA._retry_delay(0, "7") == 7.0)
ok("backoff · Retry-After con tope 30s", IA._retry_delay(0, "300") == 30.0)
ok("backoff · Retry-After inválido → exponencial", IA._retry_delay(1, "soon") == 6.0)

import urllib.error, io as _io
_calls = {"n": 0}
def _fake_urlopen_429(req, timeout=None, **kw):
    _calls["n"] += 1
    if _calls["n"] < 3:   # dos 429 y a la tercera responde
        raise urllib.error.HTTPError("http://fake", 429, "Too Many Requests", {"Retry-After": "0"}, _io.BytesIO(b""))
    class R:
        def read(self):
            return b'{"choices":[{"message":{"content":"ok"}}]}'
    return R()
_real_urlopen, _real_sleep = IA.urllib.request.urlopen, IA.time.sleep
IA.urllib.request.urlopen, IA.time.sleep = _fake_urlopen_429, lambda s: None
try:
    r = IA._llm_post("http://fake", {}, {})
    ok("retry · recupera tras dos 429", r["choices"][0]["message"]["content"] == "ok" and _calls["n"] == 3)
    _calls["n"] = 0
    def _fake_urlopen_401(req, timeout=None, **kw):
        _calls["n"] += 1
        raise urllib.error.HTTPError("http://fake", 401, "Unauthorized", {}, _io.BytesIO(b""))
    IA.urllib.request.urlopen = _fake_urlopen_401
    try:
        IA._llm_post("http://fake", {}, {})
        ok("retry · 401 NO se reintenta", False)
    except urllib.error.HTTPError:
        ok("retry · 401 NO se reintenta (falla directo)", _calls["n"] == 1)
finally:
    IA.urllib.request.urlopen, IA.time.sleep = _real_urlopen, _real_sleep

# ── Fail-fast: 429 con Retry-After largo (cuota agotada) NO se reintenta ──
_calls["n"] = 0
def _fake_urlopen_429_long(req, timeout=None, **kw):
    _calls["n"] += 1
    raise urllib.error.HTTPError("http://fake", 429, "Too Many Requests", {"Retry-After": "600"}, _io.BytesIO(b""))
IA.urllib.request.urlopen, IA.time.sleep = _fake_urlopen_429_long, lambda s: None
try:
    try:
        IA._llm_post("http://fake", {}, {})
        ok("retry · Retry-After largo falla directo", False)
    except urllib.error.HTTPError:
        ok("retry · Retry-After largo falla directo (1 llamada)", _calls["n"] == 1)
finally:
    IA.urllib.request.urlopen, IA.time.sleep = _real_urlopen, _real_sleep

# ── Cortacircuito: fallos LLM consecutivos → resto de la corrida en heurística ──
def _mkev_llm(i):
    return {"items": [{"title": f"Evento {i}", "link": f"https://e.com/{i}", "source": "T", "desc": ""}],
            "dt": None, "_txt": f"Evento {i}", "analysis": {}}
_an_calls = {"n": 0}
_real_analyze = IA.analyze
def _fake_analyze_fail(text, n_sources):
    _an_calls["n"] += 1
    IA._LLM_STATS["fallbacks"] += 1          # simula: agotó reintentos y cayó a heurística
    return AN.analyze_heuristic(text, n_sources)
IA.analyze = _fake_analyze_fail
try:
    evs5 = [_mkev_llm(i) for i in range(5)]
    done = IA.apply_llm(evs5, top=5, pause=0)
    ok("breaker · corta tras 3 fallos seguidos", _an_calls["n"] == 3 and done == 0)
    _an_calls["n"] = 0
    def _fake_analyze_ok(text, n_sources):
        _an_calls["n"] += 1
        return AN.analyze_heuristic(text, n_sources)
    IA.analyze = _fake_analyze_ok
    done = IA.apply_llm([_mkev_llm(i) for i in range(4)], top=4, pause=0)
    ok("breaker · sin fallos analiza todos", _an_calls["n"] == 4 and done == 4)

    # ── Prioridad de carrusel: solo mejora las historias con "porqué" heurístico ──
    _an_calls["n"] = 0
    def _fake_analyze_llm(text, n_sources):
        _an_calls["n"] += 1
        r = AN.analyze_heuristic(text, n_sources); r["_llm"] = True   # simula IA exitosa
        return r
    IA.analyze = _fake_analyze_llm
    _c1 = _mkev_llm(1); _c1["analysis"] = {"_llm": True, "impact_score": 60}   # ya tiene IA
    _c2 = _mkev_llm(2); _c2["analysis"] = AN.analyze_heuristic("Arajet vuelo Punta Cana", 1)  # heurístico
    up = IA.upgrade_carousel_llm([_c1, _c2], pause=0, adjust=lambda ev: None)
    ok("carrusel · mejora solo la heurística", up == 1 and _an_calls["n"] == 1)
    ok("carrusel · la que ya tenía IA se conserva", _c1["analysis"]["_llm"] is True)
    ok("carrusel · la mejorada queda marcada IA", _c2["analysis"].get("_llm") is True)
finally:
    IA.analyze = _real_analyze

# ── El castigo por edad ordena, no borra (regresión del 14 sep 2026) ─────────
# Con 5 días de antigüedad, el informe de investigación del NTSB sobre un accidente mortal
# quedaba FUERA del periódico (-22 lo dejaba en 26) mientras publicaba promoción turística.
# Para crítico/importante el castigo se acota en -12: siguen hundiéndose, no desaparecen.
#
# Las dos comprobaciones de abajo fijan el tope por AMBOS lados comparando 60 h contra 121 h,
# que es donde el castigo salta de -12 a -22:
#   · grave  → deben puntuar IGUAL      (el tope actúa: -22 se acota a -12)
#   · menor  → deben diferir en 10      (castigo completo: el tope NO se regala)
# Juntas matan las tres mutaciones: tope apagado, tope para todos, y tope mal calculado.
import datetime as _dt
def _ev_de(txt, horas, n=1):
    dt = _dt.datetime.utcnow() - _dt.timedelta(hours=horas)   # age_hours compara en UTC naive
    ev = {"items": [{"title": txt, "desc": "", "source": "t"}], "dt": dt, "_txt": txt}
    ev["analysis"] = AN.analyze_heuristic(txt, n, dt)
    AN.apply_ranking_adjustments(ev)
    return ev["analysis"]

_NTSB = "NTSB Issues Investigative Update on B-767 Runway Excursion Accident crash fatal"
_g60, _g121, _gfresco = _ev_de(_NTSB, 60), _ev_de(_NTSB, 121), _ev_de(_NTSB, 1)
ok("edad · un suceso grave de 5 días sigue publicando", _g121["impact_score"] >= 30)
ok("edad · el tope vale exactamente -12 para lo grave (60 h == 121 h)",
   _g121["impact_score"] == _g60["impact_score"])
ok("edad · pero sigue rankeando por debajo del mismo suceso fresco",
   _g121["impact_score"] < _gfresco["impact_score"])
ok("edad · es la severidad grave la que da el trato", _g121["severidad"] in ("crítico", "importante"))

_MENOR = "Copa Airlines expands Panama hub with additional Caribbean frequencies"
_m60, _m121 = _ev_de(_MENOR, 60, 3), _ev_de(_MENOR, 121, 3)
ok("edad · una nota menor NO recibe el tope (conserva los 10 puntos de castigo)",
   _m60["severidad"] == "info" and _m60["impact_score"] - _m121["impact_score"] == 10)

# El tope se decide con la severidad FINAL: un 'recap' degradado no se cuela usando la
# severidad que tenía antes de degradarse.
_recap = _ev_de("A look back at the crash that killed five: a timeline of the disaster", 121)
ok("edad · el tope usa la severidad ya degradada, no la inicial",
   _recap["impact_score"] < _g121["impact_score"])

# ── Cadena de proveedores LLM: respaldo automático si el primario agota cuota ──
_env_bak = {k: os.environ.get(k) for k in ("AEROINTEL_LLM", "GROQ_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY")}
for k in _env_bak:
    os.environ.pop(k, None)
os.environ["AEROINTEL_LLM"] = "groq"; os.environ["GROQ_API_KEY"] = "x"
ok("cadena · una sola clave = solo ese proveedor", IA._provider_chain() == ["groq"])
os.environ["OPENROUTER_API_KEY"] = "y"
ok("cadena · groq + openrouter en orden", IA._provider_chain() == ["groq", "openrouter"])
# Fallback: si groq 429, se usa openrouter para ese evento
import urllib.error as _ue, io as _io2
IA._DEAD_PROVIDERS.clear()
_real_aw = IA._analyze_with
def _fake_aw(prov, text, model=None):
    if prov == "groq":
        raise _ue.HTTPError("u", 429, "Too Many", {}, _io2.BytesIO(b""))
    r = AN.analyze_heuristic(text, 1); r["_llm"] = True; r["_prov"] = prov; return r
IA._analyze_with = _fake_aw
try:
    r = IA.analyze("Arajet vuelo Punta Cana", 1)
    ok("cadena · groq 429 → cae a openrouter", r.get("_prov") == "openrouter" and r.get("_llm") is True)
    ok("cadena · groq marcado muerto tras 429", "groq" in IA._DEAD_PROVIDERS)
finally:
    IA._analyze_with = _real_aw; IA._DEAD_PROVIDERS.clear(); IA._DEAD_MODELS.clear()

# ── Modelo retirado (404) ≠ proveedor muerto ─────────────────────────────────
# El fallo que costó un mes de heurística: Groq apagó llama-3.3-70b-versatile el 16 ago 2026,
# devolvió 404, y el código mataba a groq ENTERO en vez de probar el siguiente modelo.
IA._DEAD_PROVIDERS.clear(); IA._DEAD_MODELS.clear()
_vistos = []
def _fake_404_primero(prov, text, model=None):
    _vistos.append((prov, model))
    if model == IA.OPENAI_PROVIDERS["groq"][1][0]:      # sólo el PRIMER modelo está retirado
        raise _ue.HTTPError("u", 404, "model not found", {}, _io2.BytesIO(b""))
    r = AN.analyze_heuristic(text, 1); r["_llm"] = True; r["_prov"] = prov; r["_model"] = model; return r
IA._analyze_with = _fake_404_primero
try:
    r = IA.analyze("Arajet vuelo Punta Cana", 1)
    ok("modelo · un 404 NO mata al proveedor", r.get("_prov") == "groq" and r.get("_llm") is True)
    ok("modelo · se pasa al siguiente modelo del mismo proveedor",
       r.get("_model") == IA.OPENAI_PROVIDERS["groq"][1][1])
    ok("modelo · el retirado queda marcado, no se reintenta",
       ("groq", IA.OPENAI_PROVIDERS["groq"][1][0]) in IA._DEAD_MODELS)
    _n = len(_vistos)
    IA.analyze("Otra nota cualquiera", 1)
    ok("modelo · el segundo evento ya no prueba el modelo muerto", len(_vistos) - _n == 1)
finally:
    IA._analyze_with = _real_aw; IA._DEAD_PROVIDERS.clear(); IA._DEAD_MODELS.clear()

# Un 400 es ambiguo: puede ser «ese modelo no existe» o «ese parámetro no lo soporto».
# Descartar el modelo por lo segundo sería tirar un modelo bueno cada vez que se añade
# un parámetro nuevo (response_format, reasoning_effort…).
class _E:                                  # HTTPError mínimo: sólo hace falta .code
    def __init__(self, code): self.code = code
ok("modelo · 404 = modelo retirado, sin discusión", IA._modelo_no_existe(_E(404), "whatever"))
ok("modelo · 400 que habla del modelo = retirado",
   IA._modelo_no_existe(_E(400), "The model `x` does not exist"))
ok("modelo · 400 por parámetro NO descarta el modelo",
   not IA._modelo_no_existe(_E(400), "'response_format' is not supported"))
ok("modelo · 429 nunca es cosa del modelo", not IA._modelo_no_existe(_E(429), "rate limit"))

# El cuerpo de un HTTPError se lee una sola vez. Llamarlo dos veces devolvía el mensaje bueno
# y luego "Bad Request", que es como un 400 con causa concreta llegaba al log mudo.
_cuerpo = _io2.BytesIO(b'{"error":{"message":"el motivo de verdad"}}')
_err = _ue.HTTPError("u", 400, "Bad Request", {}, _cuerpo)
ok("error · el motivo se lee del cuerpo", IA._http_reason(_err) == "el motivo de verdad")
ok("error · y sigue disponible en la segunda llamada", IA._http_reason(_err) == "el motivo de verdad")

# Un 400 de contenido NO apaga al proveedor: tras dos análisis buenos tumbaba los ocho restantes.
IA._DEAD_PROVIDERS.clear(); IA._DEAD_MODELS.clear()
_real_aw2 = IA._analyze_with
_n_llam = {"n": 0}
def _fake_400(prov, text, model=None):
    _n_llam["n"] += 1
    if "envenenado" in text:
        raise _ue.HTTPError("u", 400, "Bad Request", {}, _io2.BytesIO(b'{"error":{"message":"contenido raro"}}'))
    r = AN.analyze_heuristic(text, 1); r["_llm"] = True; r["_prov"] = prov; return r
IA._analyze_with = _fake_400
try:
    IA.analyze("texto envenenado", 1)
    ok("error · un 400 de contenido NO apaga el proveedor", "groq" not in IA._DEAD_PROVIDERS)
    r = IA.analyze("Arajet vuelo normal", 1)
    ok("error · el evento siguiente se analiza igual", r.get("_llm") is True and r.get("_prov") == "groq")
finally:
    IA._analyze_with = _real_aw2; IA._DEAD_PROVIDERS.clear(); IA._DEAD_MODELS.clear()

# Un 401 sí es de cuenta: ese apaga el proveedor.
IA._DEAD_PROVIDERS.clear()
def _fake_401(prov, text, model=None):
    raise _ue.HTTPError("u", 401, "Unauthorized", {}, _io2.BytesIO(b'{"error":{"message":"clave mala"}}'))
IA._analyze_with = _fake_401
try:
    IA.analyze("lo que sea", 1)
    ok("error · un 401 sí apaga el proveedor", "groq" in IA._DEAD_PROVIDERS)
finally:
    IA._analyze_with = _real_aw2; IA._DEAD_PROVIDERS.clear(); IA._DEAD_MODELS.clear()

# El modo JSON se pide siempre; el de razonamiento además pide pensar poco y más margen.
_p = IA._afinar_para_json({"max_tokens": 500}, "qwen/qwen3.6-27b")
ok("json · se pide response_format json_object", _p["response_format"] == {"type": "json_object"})
ok("json · un modelo normal no recibe el trato de razonamiento", "reasoning_effort" not in _p)
ok("json · pero sí el margen para que el objeto quepa entero",
   _p["max_tokens"] == IA.TOKENS_ANALISIS and IA.TOKENS_ANALISIS >= 900)
_r = IA._afinar_para_json({"max_tokens": 500}, "openai/gpt-oss-120b")
ok("json · el de razonamiento pide esfuerzo bajo", _r["reasoning_effort"] == "low")
ok("json · y más tokens para que llegue a escribir el objeto", _r["max_tokens"] >= 1200)

# Groq valida el JSON de su propio modelo y a veces lo rechaza: «Failed to validate JSON».
# Ahí el modo JSON estorba — se repite SIN él y se deja el objeto al parser tolerante.
_llam = []
def _fake_post(url, payload, headers, timeout=60, tries=None):
    _llam.append(dict(payload))
    if "response_format" in payload:
        raise _ue.HTTPError("u", 400, "Bad Request", {},
                            _io2.BytesIO(b'{"error":{"message":"Failed to validate JSON. Please adjust your prompt."}}'))
    return {"choices": [{"message": {"content": '{"impact_score": 61, "categoria": "seguridad"}'}}]}
_real_post = IA._llm_post
IA._llm_post = _fake_post
os.environ["GROQ_API_KEY"] = "x"
try:
    r = IA.analyze_openai_compatible("texto", "groq", "openai/gpt-oss-120b")
    ok("json · si el proveedor rechaza su JSON, se repite sin modo JSON", r["impact_score"] == 61)
    ok("json · el primer intento SÍ lo pedía", "response_format" in _llam[0])
    ok("json · el segundo intento ya no", "response_format" not in _llam[1])
    ok("json · y conserva el margen de tokens del que razona", _llam[1]["max_tokens"] >= 1200)
    ok("json · queda anotado qué modelo respondió", IA._LLM_STATS["modelo"] == "openai/gpt-oss-120b")
    # 200 con el objeto cortado (se quedó sin tokens): se repite UNA vez con el doble de margen.
    _tk = []
    def _fake_cortado(url, payload, headers, timeout=60, tries=None):
        _tk.append(payload["max_tokens"])
        if len(_tk) == 1:
            return {"choices": [{"message": {"content": '{"impact_score": 61, "categoria": "segu'}}]}
        return {"choices": [{"message": {"content": '{"impact_score": 61, "categoria": "seguridad"}'}}]}
    IA._llm_post = _fake_cortado
    r = IA.analyze_openai_compatible("texto", "groq", "qwen/qwen3.6-27b")
    ok("json · un objeto cortado se reintenta con más margen", r["impact_score"] == 61)
    ok("json · y el margen del reintento es el doble", _tk[1] == _tk[0] * 2)

    # Un 400 que NO habla de JSON no se reintenta: repetirlo sin response_format fallaría
    # igual y cuesta otra petición del presupuesto.
    _otros = []
    def _fake_400_contenido(url, payload, headers, timeout=60, tries=None):
        _otros.append(1)
        raise _ue.HTTPError("u", 400, "Bad Request", {},
                            _io2.BytesIO(b'{"error":{"message":"content policy violation"}}'))
    IA._llm_post = _fake_400_contenido
    try:
        IA.analyze_openai_compatible("texto", "groq", "openai/gpt-oss-120b")
        ok("json · un 400 ajeno al JSON no se reintenta", False)
    except _ue.HTTPError:
        ok("json · un 400 ajeno al JSON no se reintenta", len(_otros) == 1)
finally:
    IA._llm_post = _real_post; IA._LLM_STATS["modelo"] = None

# AEROINTEL_MODEL fijado a mano manda sobre la lista (el operador tiene la última palabra)
os.environ["AEROINTEL_MODEL"] = "modelo-a-mano"
ok("modelo · AEROINTEL_MODEL gana a la lista", IA.modelos_de("groq") == ["modelo-a-mano"])
os.environ.pop("AEROINTEL_MODEL")
ok("modelo · sin override se usa la lista del proveedor",
   IA.modelos_de("groq") == list(IA.OPENAI_PROVIDERS["groq"][1]))
for k, v in _env_bak.items():
    if v is None: os.environ.pop(k, None)
    else: os.environ[k] = v

# ── METAR server-side → /api/weather.json (fetch simulado, sin red) ──
_real_fetch = CL.fetch
CL.fetch = lambda url, timeout=15: b'[{"temp": 28.0, "wdir": 90, "wspd": 12, "rawOb": "MDPC 021800Z 09012KT"}]'
wx = CL.fetch_weather()
ok("weather · estructura correcta", wx["station"] == "MDPC" and wx["metar"]["temp"] == 28.0 and bool(wx["fetched_at"]))
def _fetch_boom(url, timeout=15):
    raise OSError("red caída")
CL.fetch = _fetch_boom
ok("weather · fallo devuelve None (dashboard usa Open-Meteo)", CL.fetch_weather() is None)
CL.fetch = _real_fetch

# ── Monitor de salud: payload para Mattermost ──
hp = SAL.health_payload([{"name": "Fuente X", "ok": False, "items": 0, "error": "HTTPError: 503"}],
                      21, notam_err="HTTP 429 rate limit", llm_fallbacks=2)
htxt = hp["attachments"][0]["text"]
ok("salud · nombra la fuente caída", "Fuente X" in htxt and "503" in htxt)
ok("salud · incluye NOTAM y LLM", "NOTAM" in htxt and "heurística" in htxt)
ok("salud · conteo de fuentes", "1/21" in htxt)

# ── NOTAMs: clasificación de sujeto/importancia/estado (sin red) ──
import notams as NT
from datetime import datetime as _ndt, timedelta as _ntd, timezone as _ntz
_ntoday = _ndt.now(_ntz.utc)
# Fechas relativas (ayer → +30 días) para que el NOTAM esté vigente sin caducar con fecha fija.
nd = NT.normalize({"notam_id": "A1/26", "type": "N", "location": "MDPC",
                   "effective": (_ntoday - _ntd(days=1)).isoformat(),
                   "expiration": (_ntoday + _ntd(days=30)).isoformat(),
                   "body": "RWY 08/26 CLSD", "raw": "RWY 08/26 CLSD", "source": "AIS"})
ok("notam · RWY CLSD = Pista", nd["subject"] == "Pista")
ok("notam · RWY CLSD = alta importancia", nd["importance"] == "alta")
ok("notam · vigente (fechas)", nd["status"] == "vigente")
ok("notam · ILS GP U/S = navegación/alta", NT.classify("ILS RWY 08 GP U/S") == ("Ayuda a navegación", "alta"))
ok("notam · crane iluminado = Obstáculo (no Iluminación)", NT.classify("OBST CRANE 145FT MARKED AND LGT")[0] == "Obstáculo")
ok("notam · TWY WIP = Calle de rodaje/media", NT.classify("TWY C WIP") == ("Calle de rodaje", "media"))
ok("notam · expirado se detecta", NT.normalize({"expiration": "2020-01-01T00:00:00Z", "raw": "x"})["status"] == "expirado")
ok("notam · lectura operativa no vacía", len(nd["lectura"]) > 20)
ok("notam · lectura de RWY CLSD menciona pista", "pista" in NT.interpret_heuristic({"subject": "Pista", "body": "RWY 08/26 CLSD"}).lower())
ok("notam · lectura ILS U/S menciona servicio", "servicio" in NT.interpret_heuristic({"subject": "Ayuda a navegación", "body": "ILS RWY 08 GP U/S"}).lower())
# "LTD TO TAX" no es un aviso genérico: la pista queda sólo para rodaje. Se muestra al lado del
# cierre del que es pareja (A474 y A475 de MDPC), así que no puede leerse igual que él ni caer
# en el cajón de "revisar su efecto".
_ltd = NT.interpret_heuristic({"subject": "Pista", "body": "RWY 09/27 LTD TO TAX"})
ok("notam · LTD TO TAX se lee como limitada a rodaje", "rodaje" in _ltd and "09/27" in _ltd)
ok("notam · LTD TO TAX no se confunde con un cierre", "cerrada" not in _ltd)
# Fuente con enlace en cada NOTAM (como las noticias); el scope ya no se disfraza de fuente.
ok("notam · fuente explícita se respeta", nd["source"] == "AIS")
# Etiqueta CIERRE: los NOTAM con CLSD/CLOSED se marcan (pista, rodaje, plataforma…)
ok("notam · CLSD marca cierre", nd["cierre"] is True)
ok("notam · sin CLSD no marca cierre", NT.normalize({"raw": "ILS RWY 08 GP U/S"})["cierre"] is False)
ok("notam · stands CLSD marca cierre", NT.normalize({"raw": "ACFT STANDS N6 N7 CLSD"})["cierre"] is True)
ok("notam · fuente por defecto = AIS/IDAC", NT.normalize({"raw": "TWY C WIP", "scope": "A"})["source"] == NT.SOURCE_NAME)
ok("notam · source_url presente", NT.normalize({"raw": "TWY C WIP"})["source_url"].startswith("https://"))
ok("notam · scope separado de la fuente", NT.normalize({"raw": "TWY C WIP", "scope": "A"})["scope"] == "Aeródromo")
# Reemplazados/cancelados: si el lote trae el sustituto (NOTAMR), el viejo se elimina
_batch = [
    NT.normalize({"notam_id": "A100/26", "raw": "TWY C CLSD", "expiration": "2027-01-01T00:00:00Z"}),
    NT.normalize({"notam_id": "A205/26", "type": "R", "expiration": "2027-01-01T00:00:00Z",
                  "raw": "!MDPC A205/26 NOTAMR A100/26 TWY C CLSD WIP"}),
]
_kept = NT.drop_replaced(_batch)
ok("notam · reemplazado se elimina del lote", [n["id"] for n in _kept] == ["A205/26"])
ok("notam · lote sin referencias queda intacto", len(NT.drop_replaced([_batch[0]])) == 1)
# FAA NOTAM Search (fuente primaria): conversión de su formato al crudo de normalize().
# Fechas RELATIVAS (ayer → mañana) para que el NOTAM siempre esté vigente y el test no
# caduque con una fecha fija (bug del 15 jul 2026: un endDate hardcodeado venció a media corrida).
from datetime import datetime as _dt, timedelta as _td, timezone as _tz
_now = _dt.now(_tz.utc)
_faa_start = (_now - _td(days=1)).strftime("%m/%d/%Y %H%M")
_faa_end = (_now + _td(days=1)).strftime("%m/%d/%Y %H%M")
_faa_item = {"notamNumber": "A0250/26", "facilityDesignator": "MDPC",
             "startDate": _faa_start, "endDate": _faa_end,
             "icaoMessage": "A0250/26 NOTAMN\nQ) MDCS/QMPLC/IV/BO/A/000/999\nA) MDPC B) 2604221000",
             "traditionalMessageFrom4thWord": "ACFT STANDS B34 B35 CLSD",
             "cancelledOrExpired": False}
_fr = NT._faa_to_raw(_faa_item)
ok("notam-faa · id y cuerpo", _fr["notam_id"] == "A0250/26" and "B34" in _fr["body"])
ok("notam-faa · fecha convertida a ISO", _fr["effective"].startswith((_now - _td(days=1)).strftime("%Y-%m-%dT%H:%M")[:13]))
ok("notam-faa · tipo N extraído del mensaje ICAO", _fr["type"] == "N")
ok("notam-faa · PERM pasa tal cual", NT._faa_dt("PERM") == "PERM" and NT._faa_dt("") is None)
_fn = NT.normalize(_fr)
ok("notam-faa · normaliza y clasifica", _fn["subject"] == "Plataforma" and _fn["status"] == "vigente")
_frr = NT._faa_to_raw({"notamNumber": "A9/26", "icaoMessage": "A9/26 NOTAMR A8/26\nE) TWY B CLSD"})
ok("notam-faa · tipo R detectado", _frr["type"] == "R")

# ── La CHECKLIST manda: el NOTAM de lista es lo que separa una lista viva de un archivero ──
# El caso real que lo motivó (MDPC, 9 sep 2026): 17 avisos en pantalla, cinco de ellos de
# enero y marzo que la checklist ya no listaba y que decían en su propio texto "REF AIP MDPC
# AD 2-3". Se reproduce aquí en pequeño, con la trampa incluida: un aviso MÁS NUEVO que la
# checklist no puede estar en ella y NO se debe podar.
ok("notam · id se normaliza entre formatos",
   NT._id_num_year("A0475/26") == NT._id_num_year("A475/2026") == (475, 26)
   and NT._id_num_year("A8/26") == (8, 26) and NT._id_num_year("basura") is None)

_CL = "CHECKLIST YEAR=2026 0100 0200 0300 LATEST AIP AMENDMENTS AIRAC AIP AMDT 7-26 WEF 03 SEP 2026"
ok("checklist · se lee y corta en el texto libre",
   NT.parse_checklist([{"body": _CL, "raw": ""}]) == (26, {100, 200, 300}, 300))
ok("checklist · sin NOTAM de lista devuelve None",
   NT.parse_checklist([{"body": "RWY 08/26 CLSD", "raw": ""}]) is None)
ok("checklist · una lista que no se entiende no autoriza a podar",
   NT.parse_checklist([{"body": "CHECKLIST YEAR=2026 PART 1 OF 2", "raw": ""}]) is None)
# El umbral tiene que MORDER: dos números sueltos son casi siempre un parseo a medias, y podar
# con ellos borraría la serie entera. Con uno o dos no se poda; con tres sí.
ok("checklist · con dos números no se da por buena",
   NT.parse_checklist([{"body": "CHECKLIST YEAR=2026 0100 0200", "raw": ""}]) is None)
ok("checklist · con tres ya se da por buena",
   NT.parse_checklist([{"body": "CHECKLIST YEAR=2026 0100 0200 0300", "raw": ""}]) is not None)
ok("checklist · se reconoce por Q-code aunque el cuerpo venga vacío",
   NT.es_checklist({"raw": "A0525/26 NOTAMN Q) MDCS/QKKKK/K/K/K/000/999", "body": ""}))

_lote = [
    {"id": "A100/2026", "body": "TWY A CLSD", "raw": "", "status": "vigente",
     "importance": "media", "effective": None, "location": "MDPC"},
    {"id": "A50/2026",  "body": "ACFT STANDS 7A WITHDRAWN REF AIP MDPC AD 2-17", "raw": "",
     "status": "vigente", "importance": "media", "effective": None, "location": "MDPC"},
    {"id": "A400/2026", "body": "RWY 09/27 CLSD", "raw": "", "status": "vigente",
     "importance": "alta", "effective": None, "location": "MDPC"},
    {"id": "A525/2026", "body": _CL, "raw": "", "status": "vigente",
     "importance": "media", "effective": None, "location": "MDCS"},
]
_vivos = [n["id"] for n in NT.drop_by_checklist(_lote)]
ok("checklist · lo que la lista no menciona se cae", "A50/2026" not in _vivos)
ok("checklist · lo que la lista menciona se queda", "A100/2026" in _vivos)
ok("checklist · un aviso MÁS NUEVO que la lista NO se poda", "A400/2026" in _vivos)
ok("checklist · la checklist no se muestra: se usa y se calla", "A525/2026" not in _vivos)
ok("checklist · sin lista en el lote no se poda nada",
   len(NT.drop_by_checklist(_lote[:3])) == 3)

# Reemplazados: el formato del id difiere entre fuentes ("A0462/26" en el texto crudo,
# "A462/2026" en el listado de SkyLink). Comparando cadenas no se descartaba NUNCA nada.
_mix = [
    {"id": "A462/2026", "raw": "A0462/26 NOTAMN E) ACFT STANDS B36 CLSD", "body": ""},
    {"id": "A487/2026", "raw": "A0487/26 NOTAMR A0462/26 E) ACFT STANDS B36 B37 CLSD", "body": ""},
]
ok("notam · el reemplazado se cae aunque el id venga con otro formato",
   [n["id"] for n in NT.drop_replaced(_mix)] == ["A487/2026"])

# Ámbito: MDCS es el FIR de Santo Domingo, no «otro aeropuerto» ni la estación.
ok("ámbito · MDPC es la estación", NT._ambito({"location": "MDPC"}, "MDPC") == "estacion")
ok("ámbito · MDCS es FIR", NT._ambito({"location": "MDCS"}, "MDPC") == "fir")
ok("ámbito · sin location manda el scope", NT._ambito({"scope": "FIR"}, "MDPC") == "fir")
ok("ámbito · el postproceso pone la estación primero",
   [n["ambito"] for n in NT._postprocess([
       {"id": "A9/2026", "location": "MDCS", "status": "vigente", "importance": "alta",
        "effective": None, "raw": "", "body": ""},
       {"id": "A8/2026", "location": "MDPC", "status": "vigente", "importance": "media",
        "effective": None, "raw": "", "body": ""}], "MDPC")] == ["estacion", "fir"])

# ── NAS (FAA): parseo del XML de nasstatus.faa.gov (demo, sin red) ──
import nas as NS
upd, nev = NS.parse_nas(NS._demo_xml())
ok("nas · update time parseado", "2026" in upd)
ok("nas · 3 eventos del demo", len(nev) == 3)
ok("nas · red PUJ primero", nev[0]["airport"] == "JFK" and nev[0]["puj_route"] is True)
ok("nas · GS antes que GDP dentro de PUJ", nev[0]["kind"] == "GS" and nev[1]["airport"] == "MIA" and nev[1]["kind"] == "GDP")
ok("nas · fuera de red PUJ al final", nev[2]["airport"] == "SAN" and nev[2]["puj_route"] is False)
ok("nas · causa traducida", nev[0]["reason_es"] == "tormentas eléctricas")
ok("nas · detalle GDP con demora media", "demora media" in nev[1]["detail"])
ok("nas · fuente oficial con enlace", nev[0]["source_url"].startswith("https://nasstatus.faa.gov"))
os.environ["AEROINTEL_NAS_DEMO"] = "1"
nd_data, nd_err = NS.fetch_nas()
ok("nas · demo mode sin error", nd_err is None and len(nd_data["events"]) == 3)
del os.environ["AEROINTEL_NAS_DEMO"]
# Cierre solo aviación general: etiquetado como GA, sin causa cruda de NOTAM, y al final del grupo
_ga_xml = (b"<AIRPORT_STATUS_INFORMATION><Update_Time>x</Update_Time><Delay_type>"
           b"<Name>Airport Closures</Name><Airport_Closure_List>"
           b"<Airport><ARPT>EWR</ARPT><Reason>!EWR 06/034 EWR AD AP CLSD TO TRANSIENT GA ACFT EXC 24HR PPR</Reason></Airport>"
           b"<Airport><ARPT>MIA</ARPT><Reason>weather</Reason><Reopen>10:00 pm EDT</Reopen></Airport>"
           b"</Airport_Closure_List></Delay_type></AIRPORT_STATUS_INFORMATION>")
_, gev = NS.parse_nas(_ga_xml)
ok("nas · cierre GA etiquetado", gev[1]["ga_only"] is True and "aviación general" in gev[1]["label"])
ok("nas · NOTAM crudo no ensucia la causa", "!EWR" not in gev[1]["reason_es"])
ok("nas · cierre real primero, GA después", gev[0]["airport"] == "MIA" and gev[0]["ga_only"] is False)
# Lista de aeropuertos PUJ: editable desde nas_puj_airports.json; sin LGA/DCA (regla de perímetro)
ok("nas · lista cargada del JSON editable", "JFK" in NS.PUJ_US_AIRPORTS and "HOU" in NS.PUJ_US_AIRPORTS)
ok("nas · LGA/DCA fuera (perímetro, sin PUJ)", "LGA" not in NS.PUJ_US_AIRPORTS and "DCA" not in NS.PUJ_US_AIRPORTS)
ok("nas · respaldo embebido coherente", NS._DEFAULT_PUJ_US <= NS.PUJ_US_AIRPORTS or bool(NS.PUJ_US_AIRPORTS))

print(f"\n{'ALL PASS' if not fails else str(fails) + ' FAILED'}")
sys.exit(1 if fails else 0)
