#!/usr/bin/env python3
"""Scarica i comunicati UISP nuovi, li legge (uisp_ocr.py) e ricostruisce data/uisp.json per l'app."""
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request

import uisp_ocr as ocr

BASE = 'https://www.uisp.it'
PAGINA = os.environ.get('UISP_PAGINA', 'https://www.uisp.it/empoli/calcio/comunicati-ufficiali-calcio-202627')
STAGIONE = os.environ.get('UISP_STAGIONE', '2026/27')
DATI = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')
UA = {'User-Agent': 'Mozilla/5.0 (compatible; EmpoliInTasca/1.0; +https://intasca.codicegold.it)'}

PREFISSI = {'ASD', 'A.S.D.', 'POL.', 'POL', 'US', 'U.S.', 'ACD', 'APD', 'GS', 'G.S.', 'AC', 'SSD', 'FC', 'F.C.', 'SC', 'ASSD', 'USD', 'CS'}


def scarica(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def elenco():
    html = scarica(PAGINA).decode('utf-8', 'replace')
    out = {}
    for href, txt in re.findall(r'href="([^"]+\.pdf)"[^>]*>([^<]*)<', html, re.I):
        m = re.search(r'N\D{0,3}(\d+)\s+DEL\s+(\d{2})[.\-/](\d{2})[.\-/](\d{4})', urllib.parse.unquote(href) + ' ' + txt, re.I)
        if m:
            out[int(m.group(1))] = {'numero': int(m.group(1)), 'data': f'{m.group(4)}-{m.group(3)}-{m.group(2)}',
                                    'url': urllib.parse.urljoin(BASE, href)}
    return [out[k] for k in sorted(out)]


def bello(nome):
    parole = nome.split()
    while len(parole) > 1 and parole[0] in PREFISSI:
        parole = parole[1:]
    while len(parole) > 1 and parole[-1] in PREFISSI:
        parole = parole[:-1]
    out = []
    for w in parole:
        if re.fullmatch(r'[A-Z]{2,5}', w) and not re.search(r'[AEIOU]', w):
            out.append(w)
        else:
            out.append('-'.join(x[:1].upper() + x[1:].lower() for x in w.split('-')))
    s = ' '.join(out)
    return re.sub(r"\b(D|L)'?\s+(?=[A-Z])", lambda m: m.group(1) + "'", s)


def ident(nome):
    return re.sub(r'[^a-z0-9]', '', bello(nome).lower())


def main():
    os.makedirs(os.path.join(DATI, 'comunicati'), exist_ok=True)
    tutti = elenco()
    nuovi = 0
    for c in tutti:
        f = os.path.join(DATI, 'comunicati', f"cu{c['numero']:03d}.json")
        if os.path.exists(f) and '--rileggi' not in sys.argv:
            continue
        pdf = os.path.join('/tmp', f"cu{c['numero']}.pdf")
        open(pdf, 'wb').write(scarica(c['url']))
        try:
            d = ocr.leggi_pdf(pdf)
        except Exception as e:  # un PDF illeggibile non deve fermare gli altri
            print('errore', c['numero'], e, file=sys.stderr)
            continue
        d.update({'numero': c['numero'], 'data': c['data'], 'url': c['url']})
        json.dump(d, open(f, 'w'), ensure_ascii=False, indent=1)
        nuovi += 1
        print('letto', c['numero'], {g: (len(v['risultati']), len(v['classifica']), len(v['prossimi'])) for g, v in d['gironi'].items()})
    costruisci(tutti)
    print('comunicati nuovi:', nuovi)


def sistema_giornate(ris):
    """Se l'OCR ha letto male il numero di una giornata (es. 8 letto come 1), le partite finiscono
    in una giornata che si è giocata settimane prima: le si sposta nella giornata mancante giusta."""
    gg = lambda d: dt.date.fromisoformat(d).toordinal()
    per = {}
    for r in ris:
        if r.get('giornata'):
            per.setdefault(r['giornata'], []).append(r)
    if len(per) < 3:
        return
    def gruppi_date(lista):
        g = []
        for r in sorted(lista, key=lambda r: r['data']):
            if g and gg(r['data']) - gg(g[-1][-1]['data']) <= 12:
                g[-1].append(r)
            else:
                g.append([r])
        return g
    centro = {}
    for n, l in per.items():
        g = gruppi_date(l)
        if len(g) == 1:
            centro[n] = sum(gg(r['data']) for r in l) / len(l)
    mancanti = [n for n in range(1, max(per) + 1) if n not in per]
    for n, l in per.items():
        g = gruppi_date(l)
        if len(g) < 2:
            continue
        vicini = [centro[k] for k in (n - 1, n + 1) if k in centro]
        if not vicini:
            continue
        rif = sum(vicini) / len(vicini)
        g.sort(key=lambda c: abs(sum(gg(r['data']) for r in c) / len(c) - rif))
        for c in g[1:]:
            d = sum(gg(r['data']) for r in c) / len(c)
            for m in mancanti:
                prima = [v for k, v in centro.items() if k < m]
                dopo = [v for k, v in centro.items() if k > m]
                if prima and dopo and max(prima) < d < min(dopo):
                    for r in c:
                        r['giornata'] = m
                    mancanti.remove(m)
                    centro[m] = d
                    break

def costruisci(tutti):
    letti = []
    for c in tutti:
        f = os.path.join(DATI, 'comunicati', f"cu{c['numero']:03d}.json")
        if os.path.exists(f):
            letti.append(json.load(open(f)))
    gironi = {}
    # classifica: l'ultima completa e coerente di ogni girone
    for d in letti:
        for g, G in d['gironi'].items():
            if G['classifica'] and G.get('gol_tornano') and all(r['verificata'] for r in G['classifica']):
                gironi.setdefault(g, {})['classifica'] = G['classifica']
                gironi[g]['classifica_cu'] = d['numero']
    # nomi ufficiali: quelli delle classifiche; gli altri si avvicinano con la distanza di modifica
    nomi = {}
    for g, G in gironi.items():
        for r in G.get('classifica', []):
            nomi[ocr.chiave(r['squadra'])] = (r['squadra'], g)

    def norma(n):
        k = ocr.chiave(n)
        if k in nomi:
            return nomi[k][0]
        best, bd = None, 99
        for kk, (nn, _) in nomi.items():
            dd = ocr.dist(k, kk)
            if dd < bd:
                best, bd = nn, dd
        return best if best and bd <= max(2, len(k) // 5) else None

    oggi = dt.date.today().isoformat()
    for d in letti:
        for g, G in d['gironi'].items():
            Z = gironi.setdefault(g, {})
            for r in G['risultati']:
                casa, osp = norma(r['casa']), norma(r['ospite'])
                if not casa or not osp:
                    continue
                Z.setdefault('_ris', {})[(casa, osp)] = {**r, 'casa': casa, 'ospite': osp}
            for p in G['prossimi']:
                casa, osp = norma(p['casa']), norma(p['ospite'])
                if not casa or not osp:
                    continue
                Z.setdefault('_pro', {})[(casa, osp)] = {**p, 'casa': casa, 'ospite': osp}
            for x in G.get('designazioni', []):  # spostamenti di data e ora comunicati il venerdì
                for k, p in Z.get('_pro', {}).items():
                    if ocr.chiave(k[0])[:10] in x['chiave'] and ocr.chiave(k[1])[:10] in x['chiave']:
                        p['data'], p['ora'] = x['data'], x['ora']
    # solo i gironi della fase in corso: quelli con una classifica negli ultimi comunicati
    # (i gironi della fase preliminare, finiti da settimane, restano fuori)
    ultimo_cu = max((Z.get('classifica_cu') or 0) for Z in gironi.values()) if gironi else 0
    attivi = [g for g, Z in gironi.items() if Z.get('classifica') and (Z.get('classifica_cu') or 0) >= ultimo_cu - 4]
    squadre = {}
    out_g = {}
    for g in sorted(attivi):
        Z = gironi[g]
        ris = sorted(Z.get('_ris', {}).values(), key=lambda r: (r['data'], r['ora']))
        sistema_giornate(ris)
        giocate = {(r['casa'], r['ospite']) for r in ris}
        pro = sorted((p for k, p in Z.get('_pro', {}).items() if k not in giocate and p['data'] >= oggi),
                     key=lambda p: (p['data'], p['ora']))
        cl = Z.get('classifica', [])
        for r in cl:
            squadre[ident(r['squadra'])] = {'nome': bello(r['squadra']), 'ufficiale': r['squadra'], 'girone': g}
        conv = lambda x: {**x, 'casa': bello(x['casa']), 'ospite': bello(x['ospite']),
                          'casa_id': ident(x['casa']), 'ospite_id': ident(x['ospite'])}
        out_g[g] = {
            'nome': 'Girone ' + g,
            'classifica': [{**{k: r[k] for k in ('pos', 'punti', 'giocate', 'vinte', 'pari', 'perse', 'gf', 'gs', 'dr', 'disciplina')},
                            'squadra': bello(r['squadra']), 'id': ident(r['squadra'])} for r in cl],
            'classifica_cu': Z.get('classifica_cu'),
            'risultati': [conv(r) for r in ris],
            'prossimi': [conv(p) for p in pro],
        }
    ultimo = letti[-1] if letti else {}
    uscita = {
        'stagione': STAGIONE,
        'campionato': 'Campionato Nazionale Calcio a 11 UISP Empoli Valdelsa',
        'aggiornato': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
        'comunicato': {k: ultimo.get(k) for k in ('numero', 'data', 'url')},
        'fonte': PAGINA,
        'gironi': out_g,
        'squadre': squadre,
    }
    json.dump(uscita, open(os.path.join(DATI, 'uisp.json'), 'w'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
