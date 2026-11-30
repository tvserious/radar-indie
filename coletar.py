#!/usr/bin/env python3
"""Coleta lançamentos indie (IGDB) e promoções de PC (CheapShark) e grava o dados.json."""
import json
import os
import re
import sys
import time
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


LIMITE_JOGOS = 150  # quantos dos jogos mais aguardados manter na lista (mude aqui se quiser mais ou menos)


def buscar_igdb(token, filtro, ordem, limite, dias_antes=3, dias_depois=400):
    agora = int(time.time())
    inicio, fim = agora - dias_antes * 86400, agora + dias_depois * 86400
    plats = ",".join(str(p) for p in PLATAFORMAS)
    consulta = (
        "fields name,slug,first_release_date,hypes,platforms,genres.name,cover.image_id,screenshots.image_id,"
        "release_dates.date,release_dates.human,"
        "involved_companies.developer,involved_companies.company.name; "
        f"where first_release_date > {inicio} & first_release_date < {fim} "
        f"& genres = (32) & cover != null & platforms = ({plats}){filtro}; "
        f"sort {ordem}; limit {limite};"
    )
    return pedir("https://api.igdb.com/v4/games", corpo=consulta.encode("utf-8"),
                 cabecalhos={"Client-ID": CLIENT_ID, "Authorization": "Bearer " + token,
                             "Accept": "application/json"})


def lancamentos():
    token = token_twitch()
    # Só os mais aguardados: jogos com "hypes" (seguidores antes do lançamento), do maior para o menor
    dados = buscar_igdb(token, " & hypes > 0", "hypes desc", LIMITE_JOGOS)
    if len(dados) < 20:
        print("Poucos jogos com hypes; usando a lista completa por data.")
        dados = buscar_igdb(token, "", "first_release_date asc", 500)
    # Todos os lançamentos da semana entram, mesmo os pouco conhecidos (sem corte de relevância)
    semana = buscar_igdb(token, "", "first_release_date asc", 300, dias_antes=1, dias_depois=8)
    vistos = {j.get("slug") for j in dados}
    dados = dados + [j for j in semana if j.get("slug") not in vistos]
    print(f"Mais aguardados: {len(dados) - len([j for j in semana if j.get('slug') not in vistos])} | Da semana (extras): {len([j for j in semana if j.get('slug') not in vistos])}")
    saida = []
    for j in dados:
        ts = j.get("first_release_date")
        if not ts:
            continue
        humano = next((r.get("human") for r in j.get("release_dates", [])
                       if r.get("date") == ts), None)
        data, prec = interpretar(humano, ts)
        plataformas = sorted({PLATAFORMAS[p] for p in j.get("platforms", []) if p in PLATAFORMAS})
        if not plataformas:
            continue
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
        saida.append(item)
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
            jogos = lancamentos()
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
