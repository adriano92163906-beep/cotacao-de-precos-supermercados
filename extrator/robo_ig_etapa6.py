"""IG Etapa 6 - teste de captura de referencias em ate 20 paginas de produto.
Usa a navegacao normal do site, com pausas e sem contornar bloqueios.
Execute na mesma pasta de robo_ig_etapa4.py e etapa5_catalogo_visivel.csv.
"""
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from playwright.sync_api import sync_playwright
import robo_ig_etapa4 as parser

BASE = Path(__file__).resolve().parent
SAIDA = BASE / 'resultados'
ENTRADA = SAIDA / 'etapa5_catalogo_visivel.csv'
if not ENTRADA.exists():
    ENTRADA = BASE / 'etapa5_catalogo_visivel.csv'
ARQUIVO = SAIDA / 'etapa6_referencias_ig.csv'
LOG = SAIDA / 'etapa6_ocorrencias.csv'
MAX_NOVOS = 20
INTERVALO_SEGUNDOS = 4

COLUNAS = ['Nome visivel','URL','Preco visivel no momento','Referencia IG (se disponivel)',
           'Situacao da referencia','Preco detalhe','Preco antigo detalhe','Data consulta','Observacao']


def canonical(u):
    p = urlsplit(u.strip())
    return urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path.rstrip('/'),'',''))


def carregar():
    with ENTRADA.open('r', encoding='utf-8-sig',newline='') as f:
        itens = list(csv.DictReader(f,delimiter=';'))
    atual = {}
    if ARQUIVO.exists():
        with ARQUIVO.open('r',encoding='utf-8-sig',newline='') as f:
            atual = {canonical(r['URL']):r for r in csv.DictReader(f,delimiter=';') if r.get('URL')}
    registros=[]
    for r in itens:
        url=canonical(r['URL'])
        if url in atual:
            registros.append(atual[url])
        else:
            registro={k:'' for k in COLUNAS}
            registro.update(r)
            registros.append(registro)
    return registros


def gravar(registros):
    SAIDA.mkdir(exist_ok=True)
    tmp = ARQUIVO.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=COLUNAS,delimiter=';',extrasaction='ignore')
        w.writeheader();w.writerows(registros)
    tmp.replace(ARQUIVO)


def registrar(url, status, detalhe):
    exists=LOG.exists()
    with LOG.open('a',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f,delimiter=';')
        if not exists:w.writerow(['Data','URL','Status','Detalhe'])
        w.writerow([datetime.now().isoformat(timespec='seconds'),url,status,detalhe])


def extrair_exato(html, url):
    """Usa o parser Nuxt da Etapa 4 e aceita SOMENTE URL exatamente igual.
    Nunca atribui ao produto atual referencias de itens recomendados.
    """
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    script=soup.select_one('script#__NUXT_DATA__')
    if not script:return None,'SEM_NUXT'
    try:
        data=json.loads(script.get_text())
        if not isinstance(data,list):return None,'NUXT_INVALIDO'
        matches=[]
        for item in data:
            if not isinstance(item,dict) or not {'nome','referencia','valor'}<=item.keys():continue
            nome=parser.resolver(data,item,'nome')
            ref=parser.resolver(data,item,'referencia')
            valor=parser.resolver(data,item,'valor')
            antigo=parser.resolver(data,item,'valorAntigo')
            caminho=parser.resolver(data,item,'url')
            if not all([isinstance(nome,str),isinstance(ref,str),isinstance(valor,(int,float)),isinstance(caminho,str)]):continue
            if isinstance(valor,bool):continue
            from urllib.parse import urljoin
            url_prod=urljoin('https://www.irmaosgoncalves.com.br/produto/',caminho.lstrip('/'))
            if canonical(url_prod)==canonical(url):
                matches.append({'nome':nome,'referencia':ref,'valor':valor,'antigo':antigo})
        refs={m['referencia'] for m in matches if m['referencia']}
        if len(refs)!=1:return None,('SEM_CORRESPONDENCIA' if not refs else 'REFERENCIAS_CONFLITANTES')
        return matches[0],''
    except (ValueError,KeyError,IndexError,TypeError) as ex:
        return None,'ERRO_PARSE_'+type(ex).__name__


def main():
    if not ENTRADA.exists():
        print('ERRO: nao encontrei',ENTRADA);return 1
    registros=carregar()
    faltantes=[r for r in registros if not (r.get('Referencia IG (se disponivel)') or '').strip()
              and not (r.get('Data consulta') or '').strip()]
    print('ETAPA 6 - TESTE CONTROLADO: maximo de',MAX_NOVOS,'paginas individuais.')
    print('Total no cadastro:',len(registros),'| Pendentes ainda nao tentados:',len(faltantes))
    gravar(registros)
    if not faltantes:
        print('Nenhum item novo para consultar. Arquivo:',ARQUIVO);return 0
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=False)
        context=browser.new_context(viewport={'width':1440,'height':900})
        page=context.new_page()
        try:page.goto('https://www.irmaosgoncalves.com.br/categoria/bebidas',wait_until='domcontentloaded',timeout=60000)
        except Exception as ex:print('Nao abriu a categoria:',str(ex)[:160]);browser.close();return 1
        input('Configure a cidade/loja e cookies no Chromium; depois pressione ENTER aqui: ')
        for numero,r in enumerate(faltantes[:MAX_NOVOS],1):
            url=r['URL'];print(f'[{numero}/{min(MAX_NOVOS,len(faltantes))}]',url)
            try:
                resposta=page.goto(url,wait_until='domcontentloaded',timeout=45000)
                if resposta is not None and resposta.status>=400:
                    print('HTTP',resposta.status,'- interrompendo o teste.')
                    registrar(url,'HTTP',str(resposta.status))
                    break
                try:page.locator('script#__NUXT_DATA__').wait_for(state='attached',timeout=12000)
                except Exception:pass
                page.wait_for_timeout(1200)
                html=page.content()
                dados,erro=extrair_exato(html,url)
                if dados:
                    r['Referencia IG (se disponivel)']=dados['referencia']
                    r['Situacao da referencia']='IDENTIFICADA'
                    r['Preco detalhe']=str(dados['valor']).replace('.',',')
                    r['Preco antigo detalhe']=str(dados['antigo']).replace('.',',') if isinstance(dados['antigo'],(float,int)) and not isinstance(dados['antigo'],bool) else ''
                    r['Observacao']='Referencia obtida por URL exata na pagina individual'
                    print('  OK:',dados['referencia'],dados['nome'],'R$',r['Preco detalhe'])
                else:
                    r['Situacao da referencia']='PENDENTE'
                    r['Observacao']=erro
                    print('  PENDENTE:',erro)
                r['Data consulta']=datetime.now().isoformat(timespec='seconds')
                registrar(url,r['Situacao da referencia'],r['Observacao'])
                gravar(registros)
                if numero<min(MAX_NOVOS,len(faltantes)):time.sleep(INTERVALO_SEGUNDOS)
            except KeyboardInterrupt:
                print('Interrompido pelo usuario; progresso salvo.');break
            except Exception as exc:
                r['Observacao']='ERRO_NAVEGACAO: '+str(exc)[:120]
                r['Data consulta']=datetime.now().isoformat(timespec='seconds')
                registrar(url,'ERRO',r['Observacao'])
                gravar(registros)
                print('  ERRO; progresso salvo:',str(exc)[:120])
                break
        browser.close()
    ok=sum(bool(r.get('Referencia IG (se disponivel)')) for r in registros)
    print('FINALIZADO. Referencias identificadas:',ok,'/',len(registros))
    print('Saida:',ARQUIVO)
    print('Nao e necessario executar novamente para ler o resultado.')
    return 0

if __name__=='__main__':sys.exit(main())
