"""IG Etapa 4 — cadastro histórico + captura de HTML + correspondências.

Windows: coloque este arquivo, historico.zip e HTMLs em uma pasta e execute INICIAR_IG_ETAPA4.bat.
Para capturar páginas com Chrome, execute CAPTURAR_PAGINAS_IG_ETAPA4.bat (opcional).
Nunca confirma EAN usando apenas similaridade de texto.
"""
import argparse
import csv
import io
import json
import re
import sys
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urljoin

BASE = Path(__file__).resolve().parent
SITE = 'https://www.irmaosgoncalves.com.br'


def normalizar(s):
    s = ''.join(c for c in unicodedata.normalize('NFKD', str(s or '').upper()) if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', re.sub(r'[^A-Z0-9]+', ' ', s)).strip()


def resolver(data, obj, key):
    value = obj.get(key)
    if type(value) is int and 0 <= value < len(data):
        return data[value]
    return value


def carregar_historico(arquivo):
    nomes = defaultdict(lambda: defaultdict(set))
    stats = Counter()
    with zipfile.ZipFile(arquivo) as z:
        for member in z.infolist():
            if not member.filename.lower().endswith('.csv'):
                continue
            with z.open(member) as raw:
                txt = io.TextIOWrapper(raw, encoding='utf-8-sig', errors='replace', newline='')
                reader = csv.DictReader(txt, delimiter=';')
                if not reader.fieldnames or not {'EAN', 'Produto IG'}.issubset(reader.fieldnames):
                    stats['csv_ignorados'] += 1
                    continue
                stats['csv_lidos'] += 1
                for row in reader:
                    stats['linhas_historicas'] += 1
                    ean = (row.get('EAN') or '').strip()
                    nome = (row.get('Produto IG') or '').strip()
                    if re.fullmatch(r'\d{5,14}', ean) and nome:
                        nomes[normalizar(nome)][ean].add(nome)
                        stats['linhas_validas'] += 1
    return nomes, stats


def ler_html(arquivo):
    # HTML de Nuxt utiliza JSON compactado em __NUXT_DATA__.
    from bs4 import BeautifulSoup
    html = arquivo.read_text(encoding='utf-8', errors='replace')
    soup = BeautifulSoup(html, 'html.parser')
    node = soup.find('script', id='__NUXT_DATA__')
    if not node:
        return [], 'sem __NUXT_DATA__'
    data = json.loads(node.get_text())
    if not isinstance(data, list):
        return [], '__NUXT_DATA__ inesperado'
    produtos = []
    for obj in data:
        if not isinstance(obj, dict) or not {'nome', 'referencia', 'valor'} <= obj.keys():
            continue
        nome = resolver(data, obj, 'nome')
        ref = resolver(data, obj, 'referencia')
        valor = resolver(data, obj, 'valor')
        antigo = resolver(data, obj, 'valorAntigo')
        url = resolver(data, obj, 'url')
        if not isinstance(nome, str) or not isinstance(ref, str) or not isinstance(valor, (int, float)) or isinstance(valor, bool):
            continue
        if not nome.strip() or not ref.strip():
            continue
        produtos.append({
            'referencia': ref.strip(), 'produto': nome.strip(), 'preco': valor,
            'preco_antigo': antigo if isinstance(antigo, (int, float)) and not isinstance(antigo, bool) else '',
            'url': urljoin(SITE + '/produto/', url.lstrip('/')) if isinstance(url, str) and url else '',
            'arquivo': str(arquivo.relative_to(BASE)) if arquivo.is_relative_to(BASE) else str(arquivo),
        })
    return produtos, ''


def salvar_csv(path, cabecalho, linhas):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f, delimiter=';')
        w.writerow(cabecalho)
        w.writerows(linhas)


def analisar(args):
    zip_path = Path(args.historico)
    if not zip_path.exists():
        print(f'ERRO: não encontrei {zip_path}. Coloque historico.zip na mesma pasta do robô.')
        return 1
    nomes, stats = carregar_historico(zip_path)
    htmls = sorted({*BASE.glob('*.html'), *BASE.rglob('htmls/**/*.html')})
    registros = defaultdict(list)
    erros = []
    for path in htmls:
        try:
            itens, aviso = ler_html(path)
            if aviso:
                erros.append((path.name, aviso))
            for item in itens:
                registros[item['referencia']].append(item)
        except Exception as exc:
            erros.append((path.name, str(exc)[:180]))
    # Evitar multiplicar mesmo produto devido a páginas de categoria e recomendação.
    saida = BASE / 'resultados'
    saida.mkdir(exist_ok=True)
    refs = []
    for ref, itens in sorted(registros.items()):
        # Preferimos a última ocorrência por nome de arquivo (não presumimos preço em tempo real).
        item = itens[-1]
        chaves = {normalizar(i['produto']) for i in itens}
        eans = set().union(*(nomes.get(chave, {}).keys() for chave in chaves))
        if len(eans) == 1:
            status = 'CANDIDATO_NOME_EXATO'
        elif len(eans) > 1:
            status = 'AMBIGUO_VARIOS_EANS'
        else:
            status = 'SEM_CORRESPONDENCIA'
        valores = {i['preco'] for i in itens}
        refs.append([ref, item['produto'], ','.join(sorted(eans)), status, item['preco'], item['preco_antigo'], item['url'], len(itens), 'SIM' if len(valores) > 1 else 'NAO', ' | '.join(sorted({i['arquivo'] for i in itens}))])
    salvar_csv(saida / 'cadastro_referencias_ig.csv',
        ['Referencia IG', 'Produto IG atual', 'EAN candidato', 'Status', 'Preco salvo (nao atual)', 'Preco antigo salvo', 'URL', 'Ocorrencias HTML', 'Precos divergentes nos HTMLs', 'Arquivos de origem'], refs)
    historico_rows = []
    for chave, eans in sorted(nomes.items()):
        for ean, originais in sorted(eans.items()):
            historico_rows.append((ean, ' | '.join(sorted(originais)), chave))
    salvar_csv(saida / 'base_historica_ean.csv', ['EAN', 'Descricoes historicas IG', 'Descricao normalizada'], historico_rows)
    salvar_csv(saida / 'erros_html.csv', ['Arquivo HTML', 'Observacao'], erros)
    counts = Counter(r[3] for r in refs)
    texto = [
        f'Execucao: {datetime.now().isoformat(timespec="seconds")}',
        f'CSV historicos lidos: {stats["csv_lidos"]}',
        f'Linhas historicas: {stats["linhas_historicas"]}',
        f'EANs distintos: {len({ean for eans in nomes.values() for ean in eans})}',
        f'Arquivos HTML encontrados: {len(htmls)}',
        f'Referencias IG distintas: {len(refs)}',
        f'Candidatos por nome exato: {counts["CANDIDATO_NOME_EXATO"]}',
        f'Ambiguos: {counts["AMBIGUO_VARIOS_EANS"]}',
        f'Sem correspondencia: {counts["SEM_CORRESPONDENCIA"]}',
        f'HTMLs com erro/sem dados: {len(erros)}',
        'IMPORTANTE: nome exato NAO confirma o EAN. Precos sao dos HTMLs salvos, nao necessariamente atuais.',
    ]
    (saida / 'resumo.txt').write_text('\n'.join(texto) + '\n', encoding='utf-8')
    print('\n'.join(texto))
    print('\nResultados em:', saida)
    return 0


def capturar(args):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print('Instale: python -m pip install playwright && python -m playwright install chromium')
        return 1
    dest = BASE / 'htmls'
    dest.mkdir(exist_ok=True)
    print('O navegador sera aberto. Navegue nas paginas de categorias/produtos.')
    print('A cada pagina carregada, pressione ENTER aqui para guardar o HTML. Digite SAIR para encerrar.')
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(args.url, wait_until='domcontentloaded', timeout=60000)
        n = 0
        while True:
            comando = input('ENTER = salvar pagina atual; SAIR = finalizar: ').strip().lower()
            if comando in ('sair', 's', 'q'):
                break
            # IMPORTANTE: scripts JSON não são elementos visíveis.
            # O estado padrão do Playwright é "visible" e causava falso aviso.
            try:
                page.locator('script#__NUXT_DATA__').wait_for(state='attached', timeout=10000)
            except Exception:
                print('Aviso: script ainda nao anexado ao DOM; salvarei e verificarei o arquivo.')
            n += 1
            slug = re.sub(r'[^a-zA-Z0-9_-]+', '-', page.url.split('?',1)[0].strip('/').split('/')[-1])[:70] or 'inicio'
            arquivo = dest / f'{datetime.now():%Y%m%d_%H%M%S}_{n:03d}_{slug}.html'
            arquivo.write_text(page.content(), encoding='utf-8')
            try:
                produtos, aviso = ler_html(arquivo)
                refs = len({i['referencia'] for i in produtos})
                if refs:
                    print(f'CAPTURA VALIDADA: {refs} referencias IG com nome e preco no HTML.')
                else:
                    print(f'ATENCAO: arquivo salvo sem produtos estruturados. {aviso or "Nenhum produto detectado"}')
            except Exception as exc:
                print('ATENCAO: erro ao validar o arquivo salvo:', str(exc)[:150])
            print('Salvo:', arquivo.name, '|', page.url)
        browser.close()
    print('Execute INICIAR_IG_ETAPA4.bat para cruzar os dados capturados.')
    return 0


def main():
    p = argparse.ArgumentParser(description='IG: cruzar EAN historico e referencia IG atual')
    p.add_argument('--historico', default=str(BASE / 'historico.zip'))
    p.add_argument('--capturar', action='store_true', help='abre navegador para salvar paginas')
    p.add_argument('--url', default=SITE + '/categoria/bebidas')
    args = p.parse_args()
    return capturar(args) if args.capturar else analisar(args)

if __name__ == '__main__':
    sys.exit(main())
