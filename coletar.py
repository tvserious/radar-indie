#!/usr/bin/env python3
"""Coleta lançamentos indie (IGDB) e promoções de PC (CheapShark) e grava o dados.json."""
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

CLIENT_ID = os.environ.get("TWITCH_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
ARQUIVO = "dados.json"
UA = {"User-Agent": "radar-indie/1.0"}

# IDs de plataforma da IGDB -> nome mostrado no site
PLATAFORMAS = {6: "PC", 130: "Switch", 508: "Switch", 167: "PS5", 48: "PS4", 169: "Xbox", 49: "Xbox"}

GENEROS = {
    "Role-playing (RPG)": "RPG", "Adventure": "Aventura", "Platform": "Plataforma",
    "Puzzle": "Puzzle", "Strategy": "Estratégia", "Turn-based strategy (TBS)": "Estratégia",
    "Real Time Strategy (RTS)": "Estratégia", "Tactical": "Tática", "Simulator": "Simulação",
    "Shooter": "Tiro", "Fighting": "Luta", "Racing": "Corrida",
    "Hack and slash/Beat 'em up": "Ação", "Arcade": "Arcade", "Visual Novel": "Visual Novel",
    "Card & Board Game": "Cartas e tabuleiro", "Point-and-click": "Point-and-click",
    "Sport": "Esporte", "Music": "Música", "Quiz/Trivia": "Quiz", "Pinball": "Pinball",
}
MESES = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def pedir(url, corpo=None, cabecalhos=None):
    h = dict(UA)
    h.update(cabecalhos or {})
    req = urllib.request.Request(url, data=corpo, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detalhe = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {e.code} em {url.split('?')[0]}: {detalhe}")


def token_twitch():
    url = "https://id.twitch.tv/oauth2/token?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
        "grant_type": "client_credentials"})
    return pedir(url, corpo=b"")["access_token"]


def interpretar(humano, ts):
    """Transforma o texto de data da IGDB em (data, precisão): d=dia, m=mês, t=só ano."""
    h = (humano or "").strip()
    if h.upper() == "TBD":
        return str(datetime.fromtimestamp(ts, timezone.utc).year), "t"
    m = re.fullmatch(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", h)
    if m and m[1] in MESES:
        return f"{m[3]}-{MESES[m[1]]:02d}-{int(m[2]):02d}", "d"
    m = re.fullmatch(r"([A-Z][a-z]{2}) (\d{4})", h)
    if m and m[1] in MESES:
        return f"{m[2]}-{MESES[m[1]]:02d}", "m"
    m = re.search(r"(\d{4})", h)
    if m:
        return m[1], "t"
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d"), "d"


CAMPOS = ("name,slug,first_release_date,hypes,summary,platforms,genres.name,cover.image_id,"
          "screenshots.image_id,release_dates.date,release_dates.human,"
          "involved_companies.developer,involved_companies.company.name")
LIMITE_JOGOS = 150  # quantos dos jogos mais aguardados manter na lista (mude aqui se quiser mais ou menos)
ARQ_DESTAQUES = "destaques.txt"


def normalizar(texto):
    t = unicodedata.normalize("NFKD", texto or "")
    return re.sub(r"[^a-z0-9]+", "", t.encode("ascii", "ignore").decode().lower())


def ler_destaques():
    """Lê o destaques.txt: (lista de (nome, resumo manual) em ordem, conjunto de nomes escondidos)."""
    destacar, esconder = [], set()
    if not os.path.exists(ARQ_DESTAQUES):
        return destacar, esconder
    with open(ARQ_DESTAQUES, encoding="utf-8") as f:
        for linha in f:
            linha = linha.strip()
            if not linha or linha.startswith("#"):
                continue
            if linha.startswith("-"):
                esconder.add(normalizar(linha.lstrip("-").split("|")[0]))
                continue
            nome, _, resumo = linha.partition("|")
            if nome.strip():
                destacar.append((nome.strip(), resumo.strip()))
    return destacar, esconder


def pedir_igdb(token, consulta):
    return pedir("https://api.igdb.com/v4/games", corpo=consulta.encode("utf-8"),
                 cabecalhos={"Client-ID": CLIENT_ID, "Authorization": "Bearer " + token,
                             "Accept": "application/json"})


def buscar_igdb(token, filtro, ordem, limite, dias_antes=3, dias_depois=400):
    agora = int(time.time())
    inicio, fim = agora - dias_antes * 86400, agora + dias_depois * 86400
    plats = ",".join(str(p) for p in PLATAFORMAS)
    return pedir_igdb(token, (
        f"fields {CAMPOS}; "
        f"where first_release_date > {inicio} & first_release_date < {fim} "
        f"& genres = (32) & cover != null & platforms = ({plats}){filtro}; "
        f"sort {ordem}; limit {limite};"))


def achar_por_nome(token, nome):
    """Procura um jogo pelo nome (para destaques manuais que não vieram na coleta)."""
    limpo = nome.replace('"', "")
    desde = int(time.time()) - 30 * 86400
    for onde in (f'name ~ "{limpo}"', f'name ~ *"{limpo}"*'):
        achados = pedir_igdb(token, f"fields {CAMPOS}; where {onde} & first_release_date > {desde}; "
                                    "sort hypes desc; limit 5;")
        achados = [j for j in achados if j.get("first_release_date")]
        if achados:
            return achados[0]
    return None


def converter(j, exigir_plataforma=True):
    ts = j.get("first_release_date")
    if not ts:
        return None
    humano = next((r.get("human") for r in j.get("release_dates", []) if r.get("date") == ts), None)
    data, prec = interpretar(humano, ts)
    plataformas = sorted({PLATAFORMAS[p] for p in j.get("platforms", []) if p in PLATAFORMAS})
    if not plataformas and exigir_plataforma:
        return None
    generos = [g["name"] for g in j.get("genres", []) if g.get("name") and g["name"] != "Indie"]
    genero = GENEROS.get(generos[0], generos[0]) if generos else "Indie"
    estudio = next((c["company"]["name"] for c in j.get("involved_companies", [])
                    if c.get("developer") and c.get("company")), "")
    item = {"n": j["name"], "s": estudio, "d": data, "pr": prec, "p": plataformas,
            "g": genero, "h": j.get("hypes", 0),
            "l": "https://www.igdb.com/games/" + j.get("slug", "")}
    if j.get("cover") and j["cover"].get("image_id"):
        item["c"] = ("https://images.igdb.com/igdb/image/upload/t_cover_big/"
                     + j["cover"]["image_id"] + ".jpg")
    capturas = j.get("screenshots") or []
    if capturas and capturas[0].get("image_id"):
        item["b"] = ("https://images.igdb.com/igdb/image/upload/t_screenshot_huge/"
                     + capturas[0]["image_id"] + ".jpg")
    if j.get("summary"):
        item["_s"] = j["summary"]
    return item


def resumir(texto, limite=300):
    t = " ".join(texto.split())
    if len(t) <= limite:
        return t
    corte = t[:limite]
    p = max(corte.rfind(". "), corte.rfind("! "), corte.rfind("? "))
    return corte[:p + 1] if p > 80 else corte.rsplit(" ", 1)[0] + "…"


def traduzir(texto):
    """Traduz EN->PT com a API gratuita MyMemory. Se falhar, devolve vazio (o site não mostra resumo)."""
    try:
        d = pedir("https://api.mymemory.translated.net/get?" +
                  urllib.parse.urlencode({"q": texto, "langpair": "en|pt-br"}))
        t = html.unescape((d.get("responseData") or {}).get("translatedText", "") or "")
        if str(d.get("responseStatus")) == "200" and t and "MYMEMORY WARNING" not in t.upper():
            return t
    except Exception as e:
        print("Tradução indisponível:", e)
    return ""


def lancamentos(antigos=None):
    token = token_twitch()
    destacar, esconder = ler_destaques()
    # Só os mais aguardados: jogos com "hypes" (seguidores antes do lançamento), do maior para o menor
    dados = buscar_igdb(token, " & hypes > 0", "hypes desc", LIMITE_JOGOS)
    if len(dados) < 20:
        print("Poucos jogos com hypes; usando a lista completa por data.")
        dados = buscar_igdb(token, "", "first_release_date asc", 500)
    # Todos os lançamentos da semana entram, mesmo os pouco conhecidos (sem corte de relevância)
    semana = buscar_igdb(token, "", "first_release_date asc", 300, dias_antes=1, dias_depois=8)
    vistos = {j.get("slug") for j in dados}
    extras = [j for j in semana if j.get("slug") not in vistos]
    dados = dados + extras
    print(f"Mais aguardados: {len(dados) - len(extras)} | Da semana (extras): {len(extras)}")
    saida = [i for i in (converter(j) for j in dados) if i]

    # Destaques manuais (destaques.txt): vão para o topo e podem trazer jogos que a coleta não pegou
    por_nome = {normalizar(i["n"]): i for i in saida}
    for pos, (nome, resumo) in enumerate(destacar, 1):
        item = por_nome.get(normalizar(nome))
        if not item:
            try:
                j = achar_por_nome(token, nome)
            except Exception as e:
                print(f"Não consegui procurar '{nome}': {e}")
                j = None
            item = converter(j, exigir_plataforma=False) if j else None
            if not item:
                print("Destaque não encontrado na IGDB:", nome)
                continue
            saida.append(item)
            por_nome[normalizar(item["n"])] = item
        item["m"] = pos
        if resumo:
            item["r"] = resumo
    saida = [i for i in saida if normalizar(i["n"]) not in esconder]

    # Resumos: só para os jogos da semana que podem aparecer no destaque (manual > tradução guardada > tradução nova)
    guardados = {i.get("l"): i.get("r") for i in (antigos or []) if i.get("ra") and i.get("r")}
    hoje = datetime.now(timezone(timedelta(hours=-3))).date()
    ini, fim = str(hoje - timedelta(days=1)), str(hoje + timedelta(days=8))
    candidatos = [i for i in saida if i["pr"] == "d" and ini <= i["d"] <= fim]
    candidatos.sort(key=lambda i: (i.get("m", 999), -(i.get("h") or 0)))
    tradutor_ok = True
    for i in candidatos[:9]:
        if i.get("r"):
            continue
        if i["l"] in guardados:
            i["r"], i["ra"] = guardados[i["l"]], 1
        elif i.get("_s") and tradutor_ok:
            t = traduzir(resumir(i["_s"]))
            if t:
                i["r"], i["ra"] = t, 1
            else:
                tradutor_ok = False  # se o tradutor falhou, não insiste nos demais
    for i in saida:
        i.pop("_s", None)
    return saida


def promocoes():
    lojas = {l["storeID"]: l["storeName"] for l in pedir("https://www.cheapshark.com/api/1.0/stores")}
    consulta = urllib.parse.urlencode(
        {"onSale": 1, "upperPrice": 30, "steamRating": 80, "sortBy": "Deal Rating", "pageSize": 60},
        quote_via=urllib.parse.quote)
    ofertas = pedir("https://www.cheapshark.com/api/1.0/deals?" + consulta)
    saida = []
    for d in ofertas:
        desconto = round(float(d["savings"]))
        if desconto < 25:
            continue
        saida.append({"n": d["title"], "st": lojas.get(d["storeID"], "Loja"), "o": desconto,
                      "a": float(d["salePrice"]), "b": float(d["normalPrice"]), "p": ["PC"], "g": "",
                      "l": "https://www.cheapshark.com/redirect?dealID=" + d["dealID"]})
    return saida


def main():
    antigo = {}
    if os.path.exists(ARQUIVO):
        try:
            with open(ARQUIVO, encoding="utf-8") as f:
                antigo = json.load(f)
        except Exception:
            antigo = {}
    jogos = promos = None
    erros = []
    if CLIENT_ID and CLIENT_SECRET:
        try:
            jogos = lancamentos(antigo.get("jogos", []))
        except Exception as e:
            erros.append(f"IGDB: {e} (diagnóstico: ID com {len(CLIENT_ID)} caracteres, Secret com {len(CLIENT_SECRET)} caracteres)")
    else:
        erros.append("Faltam as chaves da Twitch (TWITCH_CLIENT_ID e TWITCH_CLIENT_SECRET).")
    try:
        promos = promocoes()
    except Exception as e:
        erros.append(f"CheapShark: {e}")

    novo = {
        "atualizado": datetime.now(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M"),
        "jogos": jogos or antigo.get("jogos", []),
        "promos": promos or antigo.get("promos", []),
    }
    with open(ARQUIVO, "w", encoding="utf-8") as f:
        json.dump(novo, f, ensure_ascii=False, indent=1)
    print(f"Jogos: {len(novo['jogos'])} | Promoções: {len(novo['promos'])}")
    for e in erros:
        print("ERRO:", e)
    if erros:
        sys.exit(1)


if __name__ == "__main__":
    main()
