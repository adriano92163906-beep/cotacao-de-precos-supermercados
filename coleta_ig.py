#!/usr/bin/env python3
r"""
COTAÇÃO PROGRAMA IG — robô de coleta de preços do site do IG (Irmãos Gonçalves), SEPARADO do robô de precificação.
Não depende de estoque, vigia, painel ou WhatsApp: lê o catálogo do departamento e grava a cotação em saida\.

  python coleta_ig.py                          mostra os departamentos com catálogo
  python coleta_ig.py bebidas                  coleta TODOS os produtos do catálogo de Bebidas
  python coleta_ig.py bebidas --limite 300     coleta só os 300 primeiros
  python coleta_ig.py bebidas --lista meus.csv coleta só as URLs do arquivo (coluna URL)
  python coleta_ig.py --loja                   só abre o Edge e escolhe a loja

Regras (iguais ao robô do IG, etapa 14.5):
  - Microsoft Edge com perfil próprio (pasta perfil_edge), loja Porto Velho - Av. Sete de Setembro;
  - não aceita banner de cookies;
  - 20 s entre produtos, lotes de 20, 5 min de pausa entre lotes;
  - HTTP 403/429 ou erro de rede: PARA na hora (não tenta contornar bloqueio);
  - HTTP 500 isolado: marca REVISAR_HTTP_500 e segue; 3 seguidos: para;
  - parou no meio? rode o mesmo comando no mesmo dia: continua de onde parou.
Saída: saida\cotacao_<departamento>_<AAAAMMDD>.csv (mesmo formato que o robô de precificação lê).
"""
import contextlib
import csv
import json
import re
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "extrator"))
CATALOGOS = BASE / "catalogos"
SAIDA = BASE / "saida"
PERFIL = BASE / "perfil_edge"
LOG = SAIDA / "log_coleta.txt"
RELATORIO = BASE / "relatorio"

SITE = "https://www.irmaosgoncalves.com.br"
CIDADE, CIDADE_NOME = 37, "Porto Velho"
EMPRESA, LOJA_TXT = 20, "SETE DE SETEMBRO"
INTERVALO, LOTE, COOLDOWN = 20, 20, 300
CAMPOS = ["Departamento", "URL", "Descricao cadastro", "Descricao atual", "Referencia historica", "Referencia atual",
          "Preco cadastro", "Preco atual embalagem", "Preco antigo site", "Preco por kg", "Data consulta", "Situacao",
          "Observacao", "EAN"]
REVISAR = {"REVISAR_IDENTIDADE", "REVISAR_PRECO", "SEM_DADOS", "REVISAR_HTTP_500"}


def log(msg):
    linha = f"[{datetime.now():%d/%m %H:%M:%S}] {msg}"
    print(linha, flush=True)
    SAIDA.mkdir(exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def registrar_http_403(depto, etapa, url, pendentes):
    agora = datetime.now().astimezone()
    partes = urlsplit(url)
    endereco = f"{partes.scheme}://{partes.hostname or ''}{partes.path}"
    arquivo = RELATORIO / "http_403.log"
    try:
        RELATORIO.mkdir(exist_ok=True)
        with arquivo.open("a", encoding="utf-8") as f:
            f.write(f"[{agora.isoformat(timespec='seconds')}] HTTP 403 | "
                    f"Departamento: {depto} | Etapa: {etapa} | "
                    f"Pendentes: {pendentes} | URL: {endereco}\n")
    except OSError as ex:
        log(f"{depto}: falha ao gravar o relatorio HTTP 403 ({ex})")
    else:
        log(f"{depto}: relatorio HTTP 403 gravado em {arquivo}")


def ler_csv(p):
    with open(p, newline="", encoding="utf-8-sig") as f:
        cabecalho = f.readline()
        f.seek(0)
        colunas = next(csv.reader([cabecalho], delimiter=";"))
        delimitador = "," if "URL" not in colunas and "URL" in next(csv.reader([cabecalho])) else ";"
        return list(csv.DictReader(f, delimiter=delimitador))


def salvar_csv(p, linhas):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, delimiter=";", fieldnames=CAMPOS, extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)
    tmp.replace(p)


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    return re.sub("[^a-z0-9]+", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def price(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return ""
    return f"{v:.2f}".replace(".", ",")


def price_per_kg(html):
    from bs4 import BeautifulSoup
    h1 = BeautifulSoup(html, "html.parser").find("h1")
    el = h1.parent if h1 else None
    for _ in range(3):
        if not el or el.name in ("body", "html"):
            return ""
        nums = re.findall(r"R\$\s*([\d.]+,\d{2})\s*/\s*kg\b", el.get_text(" ", strip=True), re.I)
        if len(set(nums)) == 1:
            return nums[0]
        el = el.parent
    return ""


# ---------------------------------------------------------------- Edge + loja
def cookie_app(ctx):
    for c in ctx.cookies(SITE):
        if c["name"] == "app":
            try:
                return json.loads(unquote(c["value"]))
            except ValueError:
                return {}
    return {}


def loja_certa(ctx):
    a = cookie_app(ctx)
    return a.get("cidade") == CIDADE and a.get("empresa") == EMPRESA


def garantir_loja(ctx, pg):
    if loja_certa(ctx):
        return True
    log("Loja do site não é Porto Velho - Av. Sete de Setembro: escolhendo ...")
    modal = pg.get_by_text("Entrega ou retirada").first
    if not (modal.count() and modal.is_visible()):
        pg.get_by_text(re.compile(r"Retirar em", re.I)).first.click(timeout=15000)
        pg.wait_for_timeout(1500)
    pg.get_by_text("Retirar na loja", exact=True).first.click(timeout=10000)
    pg.locator(f"select:has(option:text-is('{CIDADE_NOME}'))").first.select_option(label=CIDADE_NOME, timeout=15000)
    pg.wait_for_timeout(2000)
    pg.get_by_text(re.compile(LOJA_TXT, re.I)).first.click(timeout=15000)
    pg.wait_for_timeout(4000)
    ok = loja_certa(ctx)
    log("Loja: Porto Velho - Av. Sete de Setembro" if ok else f"NÃO consegui escolher a loja ({cookie_app(ctx)})")
    return ok


@contextlib.contextmanager
def edge():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(PERFIL), channel="msedge", headless=False,
                                                    viewport={"width": 1440, "height": 900})
        try:
            yield ctx, (ctx.pages[0] if ctx.pages else ctx.new_page())
        finally:
            with contextlib.suppress(Exception):
                ctx.close()


# ---------------------------------------------------------------- lista
def departamentos():
    return sorted(p.parent.name for p in CATALOGOS.glob("*/catalogo.csv"))


def montar_lista(depto, limite=None, lista=None):
    cat = ler_csv(CATALOGOS / depto / "catalogo.csv")
    if lista:
        quero = [(r.get("URL") or "").strip() for r in ler_csv(lista)]
        por_url = {(r.get("URL") or "").strip(): r for r in cat}
        cat = [por_url.get(u) or {"URL": u, "Nome visivel": ""} for u in quero if u]
    linhas = []
    for r in cat:
        url, nome = (r.get("URL") or "").strip(), (r.get("Nome visivel") or "").strip()
        if not url:
            continue
        linhas.append({"Departamento": depto, "URL": url, "Descricao cadastro": nome,
                       "Referencia historica": (r.get("Referencia IG (se disponivel)") or "").strip(),
                       "Preco cadastro": (r.get("Preco detalhe") or r.get("Preco visivel no momento") or "").strip(),
                       "Descricao atual": "", "Referencia atual": "", "Preco atual embalagem": "", "Preco antigo site": "",
                       "Preco por kg": "", "Data consulta": "", "Situacao": "NAO_CONSULTADO", "Observacao": "", "EAN": ""})
    return linhas[:limite] if limite else linhas


def resumo(linhas):
    ok = sum(r["Situacao"] in ("OK", "OK_REFERENCIA_ALTERADA") for r in linhas)
    rev = sum(r["Situacao"] in REVISAR for r in linhas)
    return ok, rev, sum(r["Situacao"] == "NAO_CONSULTADO" for r in linhas)


# ---------------------------------------------------------------- coleta
def coletar(depto, limite=None, lista=None):
    from robo_ig_etapa6 import extrair_exato
    arq = SAIDA / f"cotacao_{depto}_{datetime.now():%Y%m%d}.csv"
    linhas = ler_csv(arq) if arq.exists() else []
    if linhas:
        log(f"{depto}: continuando a coleta de hoje ({resumo(linhas)[2]} faltam) -> {arq.name}")
    else:
        linhas = montar_lista(depto, limite, lista)
        if not linhas:
            log(f"{depto}: nenhuma URL encontrada na lista de coleta")
            return False
        salvar_csv(arq, linhas)
        log(f"{depto}: {len(linhas)} produtos para coletar -> {arq.name}")
    if not resumo(linhas)[2]:
        log(f"{depto}: nada pendente")
        return True
    motivo, parar, seguidos_500 = "fim da lista", False, 0
    with edge() as (ctx, pg):
        categoria = f"{SITE}/categoria/{depto}"
        resp = pg.goto(categoria, wait_until="domcontentloaded", timeout=60000)
        if resp and resp.status == 403:
            registrar_http_403(depto, "categoria", categoria, resumo(linhas)[2])
            log(f"{depto}: PAROU - HTTP 403 na categoria")
            return False
        pg.wait_for_timeout(4000)
        if not garantir_loja(ctx, pg):
            log("PAROU: não consegui escolher a loja")
            return False
        while not parar:
            pend = [r for r in linhas if r["Situacao"] == "NAO_CONSULTADO"]
            if not pend:
                break
            for i, r in enumerate(pend[:LOTE], 1):
                try:
                    resp = pg.goto(r["URL"], wait_until="domcontentloaded", timeout=45000)
                    agora = datetime.now().isoformat(timespec="seconds")
                    if resp and resp.status == 500:
                        r.update(Situacao="REVISAR_HTTP_500", Observacao="HTTP 500 do servidor", **{"Data consulta": agora})
                        seguidos_500 += 1
                        if seguidos_500 >= 3:
                            motivo, parar = "3 respostas HTTP 500 seguidas: site instável", True
                    elif not resp or resp.status >= 400:
                        if resp and resp.status == 403:
                            registrar_http_403(depto, "produto", r["URL"], resumo(linhas)[2])
                        motivo, parar = f"HTTP {resp.status if resp else 'sem resposta'}: site recusou, parei (não tento contornar)", True
                        break
                    else:
                        seguidos_500 = 0
                        if not loja_certa(ctx) and not garantir_loja(ctx, pg):
                            motivo, parar = "loja saiu de Porto Velho - Sete de Setembro", True
                            break
                        with contextlib.suppress(Exception):
                            pg.locator("script#__NUXT_DATA__").wait_for(state="attached", timeout=12000)
                        pg.wait_for_timeout(1200)
                        html = pg.content()
                        dados, erro = extrair_exato(html, r["URL"])
                        r["Data consulta"] = agora
                        if not dados:
                            r.update(Situacao="SEM_DADOS", Observacao=f"Dados insuficientes: {erro}")
                        else:
                            r["Descricao atual"], r["Referencia atual"] = str(dados.get("nome") or ""), str(dados.get("referencia") or "")
                            if not r["Descricao cadastro"]:
                                r["Descricao cadastro"] = r["Descricao atual"]
                            if norm(r["Descricao atual"]) != norm(r["Descricao cadastro"]):
                                r.update(Situacao="REVISAR_IDENTIDADE", Observacao="Descricao divergente; preco nao associado")
                            elif not r["Referencia atual"]:
                                r.update(Situacao="REVISAR_IDENTIDADE", Observacao="Referencia ausente; preco nao associado")
                            elif not price(dados.get("valor")):
                                r.update(Situacao="REVISAR_PRECO", Observacao="Preco invalido ou ausente")
                            else:
                                mudou = r["Referencia historica"] and r["Referencia historica"] != r["Referencia atual"]
                                r.update(Situacao="OK_REFERENCIA_ALTERADA" if mudou else "OK",
                                         Observacao="Cotacao programa IG (Edge, Porto Velho - Sete de Setembro)",
                                         **{"Preco atual embalagem": price(dados["valor"]),
                                            "Preco antigo site": price(dados.get("antigo")),
                                            "Preco por kg": price_per_kg(html)})
                    salvar_csv(arq, linhas)
                    print(f"   [{i}] {r['Situacao']:<16} {r['Preco atual embalagem']:>8}  {r['Descricao cadastro']}", flush=True)
                    if parar:
                        break
                    if i < min(LOTE, len(pend)):
                        time.sleep(INTERVALO)
                except Exception as ex:
                    motivo, parar = f"erro de rede/navegação: {str(ex)[:150]}", True
                    break
            salvar_csv(arq, linhas)
            ok, rev, falta = resumo(linhas)
            log(f"{depto}: {ok} ok, {rev} revisar, {falta} faltam")
            if parar or not falta:
                break
            log(f"{depto}: pausa de {COOLDOWN // 60} min entre lotes")
            time.sleep(COOLDOWN)
    ok, rev, falta = resumo(linhas)
    if falta:
        log(f"{depto}: PAROU — {motivo}. Rode de novo mais tarde para continuar.")
        return False
    log(f"{depto}: PRONTA — {ok} preços, {rev} para revisar -> saida\\{arq.name}")
    return True


def main():
    args = sys.argv[1:]
    if "--loja" in args:
        with edge() as (ctx, pg):
            pg.goto(SITE, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(4000)
            print("loja certa" if garantir_loja(ctx, pg) else "loja NÃO escolhida")
        return 0
    limite = lista = None
    if "--limite" in args:
        limite = int(args[args.index("--limite") + 1])
    if "--lista" in args:
        lista = Path(args[args.index("--lista") + 1])
    usados = {str(limite), str(lista)}
    deptos = [a for a in args if not a.startswith("--") and a not in usados]
    if not deptos:
        print(__doc__)
        print("Departamentos com catálogo:", ", ".join(departamentos()))
        return 0
    for d in deptos:
        if d not in departamentos():
            print(f"'{d}' não tem catálogo. Use um destes: {', '.join(departamentos())}")
            return 1
    for d in deptos:
        if not coletar(d, limite, lista):
            return 1   # site recusou/parou: não insiste nos outros
    return 0


if __name__ == "__main__":
    sys.exit(main())
