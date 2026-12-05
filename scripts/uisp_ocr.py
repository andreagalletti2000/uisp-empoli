#!/usr/bin/env python3
"""Legge i comunicati ufficiali del calcio UISP Empoli Valdelsa (PDF scansionati) con Tesseract
e ne ricava risultati, classifiche e prossime partite di ogni girone.

Uso: uisp_ocr.py file.pdf [file2.pdf ...] > uscita.json
Richiede: pdftoppm (poppler-utils), tesseract con la lingua ita.
Le sanzioni disciplinari (nomi dei giocatori) NON vengono lette né salvate.
"""
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict

DPI = 300
RE_DATA = re.compile(r'^(\d{2})/(\d{2})/(\d{4})$')
RE_ORA = re.compile(r'^(\d{1,2})[:.](\d{2})$')
RE_RIS = re.compile(r'^(\d{1,2})\s*[-.,:;=–—_~]\s*(\d{1,2})$')
RE_GIORNATA = re.compile(r'^(\d{1,2})[°ºo*]?$')


def sh(args, **kw):
    return subprocess.run(args, check=True, capture_output=True, **kw)


def pagine(pdf, cartella):
    sh(['pdftoppm', '-r', str(DPI), '-gray', pdf, os.path.join(cartella, 'p')])
    return sorted(os.path.join(cartella, f) for f in os.listdir(cartella) if f.startswith('p') and f.endswith('.pgm'))


def parole(img):
    out = sh(['tesseract', img, '-', '-l', 'ita', '--psm', '6', 'tsv']).stdout.decode('utf-8', 'replace')
    righe = defaultdict(list)
    for r in csv.DictReader(io.StringIO(out), delimiter='\t', quoting=csv.QUOTE_NONE):
        t = (r.get('text') or '').strip()
        # date e orari: lettere scambiate per cifre (O→0, l/I→1, S→5, B→8)
        if re.fullmatch(r'[0-9OoIlSB]{1,2}[/:.][0-9OoIlSB]{2}(/[0-9OoIlSB]{4})?', t):
            t = t.translate(str.maketrans('OoIlSB', '001158'))
        if r.get('level') == '5' and t:
            righe[(int(r['block_num']), int(r['par_num']), int(r['line_num']))].append({
                't': t, 'x': int(r['left']), 'y': int(r['top']), 'w': int(r['width']), 'h': int(r['height'])})
    linee = [sorted(v, key=lambda w: w['x']) for v in righe.values()]
    linee.sort(key=lambda l: min(w['y'] for w in l))
    return linee


def gruppi(ws, soglia=60):
    """Divide le parole di una riga in colonne dove c'è uno spazio largo."""
    g = []
    for w in ws:
        if g and w['x'] - (g[-1][-1]['x'] + g[-1][-1]['w']) <= soglia:
            g[-1].append(w)
        else:
            g.append([w])
    return g


def testo(ws):
    return re.sub(r'\s+', ' ', ' '.join(w['t'] for w in ws)).strip(' -—_|')


def pulisci_nome(s):
    s = s.replace('’', "'").replace('`', "'")
    s = re.sub(r'[^A-Z0-9À-Ü\'\.\- ]', '', s.upper())
    return re.sub(r'\s+', ' ', s).strip(' .-')


def chiave(s):
    return re.sub(r'[^A-Z0-9]', '', s.upper())


def data_iso(t):
    m = RE_DATA.match(t)
    return f'{m.group(3)}-{m.group(2)}-{m.group(1)}' if m else None


def cella(img, x0, y0, x1, y1, cartella):
    """OCR di una sola cella numerica della classifica."""
    from PIL import Image
    im = Image.open(img).crop((x0, y0, x1, y1))
    w, h = im.size
    big = Image.new('L', (w + 40, h + 40), 255)
    big.paste(im, (20, 20))
    f = os.path.join(cartella, 'cella.png')
    big.save(f)
    out = sh(['tesseract', f, '-', '--psm', '7', '-c', 'tessedit_char_whitelist=-0123456789']).stdout.decode().strip()
    out = out.replace(' ', '')
    return int(out) if re.fullmatch(r'-?\d{1,3}', out) else None



def centro(ws):
    return (ws[0]['x'] + ws[-1]['x'] + ws[-1]['w']) / 2


def dividi(ws, centri, campo):
    """Divide le parole in [campo,] casa, ospite: i nomi sono centrati nella loro colonna."""
    n = len(ws)
    if n < 2 + campo:
        return None
    best, bs = None, 1e9
    for i in range(campo, n - 1):
        if campo and i == 0:
            continue
        for j in range(i + 1, n):
            casa, osp = ws[i:j], ws[j:]
            sc = abs(centro(casa) - centri[-2]) + abs(centro(osp) - centri[-1])
            if campo:
                c = ws[:i]
                # il campo è allineato a sinistra e finisce prima della colonna di casa
                if c[-1]['x'] + c[-1]['w'] > casa[0]['x'] - 15:
                    sc += 1e4
            if sc < bs:
                best, bs = ([ws[:i]] if campo else []) + [casa, osp], sc
    return best


def pulisci_campo(c):
    c = c.upper().replace('©', 'C').replace('!', '1')
    c = re.sub(r'^\W*C\s*[1Il!]{1,2}\s*[-–—*:.]?\s*', '', c)
    c = re.sub(r'^\W*C\s*5\s*[-–—*:.]\s*', '', c)
    return re.sub(r'\s+', ' ', c).strip(' -—*').title()


COLONNE = ['punti', 'giocate', 'vinte', 'pari', 'perse', 'gf', 'gs', 'dr', 'disciplina']


def controlla(r):
    """True se la riga di classifica è coerente."""
    try:
        return (r['giocate'] == r['vinte'] + r['pari'] + r['perse']
                and r['dr'] == r['gf'] - r['gs']
                and r['punti'] <= 3 * r['vinte'] + r['pari']
                and r['punti'] >= 3 * r['vinte'] + r['pari'] - 6)
    except TypeError:
        return False


def impara(linee, stato):
    """Centri delle colonne casa/ospite ricavati dalle righe ben spaziate della pagina."""
    cr, cp = [], []
    for ws in linee:
        if len(ws) >= 4 and data_iso(ws[0]['t']) and RE_ORA.match(ws[1]['t']):
            if RE_RIS.match(ws[-1]['t']):
                gr = gruppi(ws[2:-1])
                if len(gr) == 2:
                    cr.append((centro(gr[0]), centro(gr[1])))
            else:
                gr = gruppi(ws[2:])
                if len(gr) in (3, 4):
                    cp.append((centro(gr[1]), centro(gr[2])))
    med = lambda v: sorted(v)[len(v) // 2]
    if len(cr) >= 2:
        stato['centri_r'] = [med([a for a, b in cr]), med([b for a, b in cr])]
    if len(cp) >= 2:
        stato['centri_p'] = [stato['centri_p'][0], med([a for a, b in cp]), med([b for a, b in cp])]


def leggi_pagina(img, cartella, gironi, stato):
    linee = parole(img)
    W = 2480
    stato['centri_r'] = [0.405 * W, 0.68 * W]
    stato['centri_p'] = [0.25 * W, 0.53 * W, 0.765 * W] if not stato.get('con_arbitro') else [0.25 * W, 0.47 * W, 0.68 * W]
    impara(linee, stato)
    intest = None  # colonne della classifica
    for ws in linee:
        tx = testo(ws)
        up = tx.upper()
        m = re.search(r'GIRONE\s+([0-9]?[A-Z0-9]{1,2}|UNICO)\b', up)
        if 'CALCIOGIOCANDO' in up:
            stato['girone'] = None
            stato['modo'] = None
            continue
        if m and ('EMPOLI GIRONE' in up or 'CLASSIFICA' in up or 'PROSSIMI' in up or 'DESIGNAZIONI' in up):
            stato['girone'] = m.group(1)
        if up.startswith('CLASSIFICA') and m:
            stato['girone'] = m.group(1)
            gironi.setdefault(m.group(1), {'risultati': [], 'classifica': [], 'prossimi': []})['risultati'].extend(stato.pop('attesa', []))
        g = stato.get('girone')
        G = gironi.setdefault(g, {'risultati': [], 'classifica': [], 'prossimi': []}) if g else None
        if not g and stato.get('modo') != 'risultati' and not up.startswith('PARTITE DAL'):
            continue
        if up.startswith('PARTITE DAL'):
            stato['modo'] = 'risultati'
            stato['attesa'] = []
            continue
        if up.startswith('CLASSIFICA'):
            stato['modo'] = 'classifica'
            hdr = [w for w in ws if w['t'].upper().replace('.', '') in ('PTI', 'G', 'V', 'N', 'P', 'GF', 'GS', 'DR', 'PD')]
            if len(hdr) == 9:
                cent = [w['x'] + w['w'] / 2 for w in hdr]
                bordi = [cent[0] - (cent[1] - cent[0]) / 2] + [(cent[i] + cent[i + 1]) / 2 for i in range(8)] + [cent[8] + (cent[8] - cent[7]) / 2 + 30]
                intest = bordi
            continue
        if up.startswith('PROSSIMI INCONTRI') or up.startswith('DESIGNAZIONI'):
            stato['modo'] = 'prossimi'
            stato['con_arbitro'] = up.startswith('DESIGNAZIONI')
            continue
        if up.startswith('SANZIONI') or 'P.TI DISCIPLINA' in up or up.startswith('UISP COMITATO TERRITORIALE EMPOLI'):
            stato['modo'] = None
            continue
        if len(ws) <= 3 and 'GIORNATA' in up:
            n = RE_GIORNATA.match(ws[0]['t'].translate(str.maketrans('OoBlIS', '008115')))
            stato['giornata'] = int(n.group(1)) if n else None
            continue
        modo = stato.get('modo')
        if modo == 'classifica' and len(ws) >= 3 and data_iso(ws[0]['t']) and RE_ORA.match(ws[1]['t']):
            # dopo la classifica vengono le prossime partite, anche se il titolo non è stato letto
            modo = stato['modo'] = 'prossimi'
            stato['con_arbitro'] = False
        if modo in ('risultati', 'prossimi') and len(ws) >= 3 and data_iso(ws[0]['t']) and RE_ORA.match(ws[1]['t']):
            data = data_iso(ws[0]['t'])
            o = RE_ORA.match(ws[1]['t'])
            ora = f'{int(o.group(1)):02d}:{o.group(2)}'
            resto = ws[2:]
            if modo == 'risultati':
                # il punteggio è l'ultima parola; a volte l'OCR lo spezza in "1", "-", "1"
                fine = 1
                ris = RE_RIS.match(resto[-1]['t']) if resto else None
                if not ris and len(resto) >= 3:
                    ris = RE_RIS.match(''.join(w['t'] for w in resto[-3:]))
                    fine = 3 if ris else 1
                if not ris and len(resto) >= 2:
                    ris = RE_RIS.match(''.join(w['t'] for w in resto[-2:]))
                    fine = 2 if ris else 1
                if not ris:
                    continue
                parti = dividi(resto[:-fine], stato['centri_r'], 0)
                if not parti:
                    continue
                casa, ospite = pulisci_nome(testo(parti[0])), pulisci_nome(testo(parti[1]))
                stato.setdefault('attesa', []).append({'giornata': stato.get('giornata'), 'data': data, 'ora': ora, 'casa': casa, 'ospite': ospite,
                                       'gc': int(ris.group(1)), 'go': int(ris.group(2))})
            else:
                if stato.get('con_arbitro'):
                    # designazioni del venerdì: servono solo per aggiornare data e ora (nomi degli arbitri non salvati)
                    if G is not None:
                        G.setdefault('designazioni', []).append({'data': data, 'ora': ora, 'chiave': chiave(testo(resto))})
                    continue
                parti = dividi(resto, stato['centri_p'], 1)
                if not parti or G is None:
                    continue
                campo, casa, ospite = testo(parti[0]), pulisci_nome(testo(parti[1])), pulisci_nome(testo(parti[2]))
                G['prossimi'].append({'giornata': stato.get('giornata'), 'data': data, 'ora': ora, 'campo': pulisci_campo(campo),
                                      'casa': casa, 'ospite': ospite})
                stato['ultima_fix'] = G['prossimi'][-1]
            continue
        if modo == 'prossimi' and stato.get('ultima_fix') and not data_iso(ws[0]['t']) and ws[0]['x'] > 350:
            # seconda riga del nome del campo (va a capo)
            f = stato['ultima_fix']
            if ws[0]['x'] < stato['centri_p'][0] + 300 and len(ws) <= 3 and ws[-1]['x'] < stato['centri_p'][0] + 400:
                f['campo'] = (f['campo'] + ' ' + testo(ws).title()).strip()
            continue
        if modo == 'classifica' and G is not None and intest and re.fullmatch(r'\d{1,2}[.°º]?', ws[0]['t']):
            nome = [w for w in ws[1:] if w['x'] + w['w'] < intest[0]]
            y0 = min(w['y'] for w in ws) - 8
            y1 = max(w['y'] + w['h'] for w in ws) + 8
            r = {'pos': int(re.sub(r'\D', '', ws[0]['t'])), 'squadra': pulisci_nome(testo(nome))}
            for i, c in enumerate(COLONNE):
                r[c] = cella(img, int(intest[i]), y0, int(intest[i + 1]), y1, cartella)
            r['verificata'] = controlla(r)
            G['classifica'].append(r)


def unisci_nomi(G):
    """Le classifiche OCR attaccano le parole: si usano i nomi letti nei risultati e nelle partite."""
    noti = {}
    for x in G['risultati'] + G['prossimi']:
        for n in (x['casa'], x['ospite']):
            noti.setdefault(chiave(n), n)
    for r in G['classifica']:
        k = chiave(r['squadra'])
        if k in noti:
            r['squadra'] = noti[k]
            continue
        # il più simile (distanza di modifica sulle chiavi)
        best, bd = None, 99
        for kk, n in noti.items():
            d = dist(k, kk)
            if d < bd:
                best, bd = n, d
        if best and bd <= max(2, len(k) // 6):
            r['squadra'] = best


def dist(a, b):
    p = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        c = [i]
        for j, cb in enumerate(b, 1):
            c.append(min(p[j] + 1, c[j - 1] + 1, p[j - 1] + (ca != cb)))
        p = c
    return p[-1]


def ripara(tab):
    """Completa e corregge le cifre perse dall'OCR usando i vincoli della classifica."""
    for r in tab:
        g, v, n, p = r['giocate'], r['vinte'], r['pari'], r['perse']
        vals = [g, v, n, p]
        if vals.count(None) == 1:
            if g is None: r['giocate'] = v + n + p
            elif v is None: r['vinte'] = g - n - p
            elif n is None: r['pari'] = g - v - p
            else: r['perse'] = g - v - n
        if r['punti'] is None and None not in (r['vinte'], r['pari']):
            r['punti'] = 3 * r['vinte'] + r['pari']
    # una sola cifra mancante tra gol fatti e subiti: il totale fatti = totale subiti
    mancanti = [(r, k) for r in tab for k in ('gf', 'gs') if r[k] is None]
    if len(mancanti) == 1:
        r, k = mancanti[0]
        if r['dr'] is not None and r['gf' if k == 'gs' else 'gs'] is not None:
            altro = r['gf' if k == 'gs' else 'gs']
            cand = [altro - r['dr'], altro + r['dr']] if k == 'gs' else [altro + r['dr'], altro - r['dr']]
            tot_f = sum(x['gf'] for x in tab if x['gf'] is not None)
            tot_s = sum(x['gs'] for x in tab if x['gs'] is not None)
            r[k] = (tot_s - tot_f) if k == 'gf' else (tot_f - tot_s)
    for r in tab:
        if r['gf'] is not None and r['gs'] is not None:
            d = r['gf'] - r['gs']
            if r['dr'] is None or abs(r['dr']) == abs(d) or r['dr'] != d:
                r['dr'] = d
        r['verificata'] = controlla(r)
    tf = sum(x['gf'] or 0 for x in tab)
    ts = sum(x['gs'] or 0 for x in tab)
    return tf == ts


def leggi_pdf(pdf):
    with tempfile.TemporaryDirectory() as d:
        gironi = {}
        stato = {}
        testo_p1 = ''
        for i, img in enumerate(pagine(pdf, d)):
            if i == 0:
                testo_p1 = sh(['tesseract', img, '-', '-l', 'ita', '--psm', '6']).stdout.decode('utf-8', 'replace')
            leggi_pagina(img, d, gironi, stato)
        m = re.search(r'N\.?\s*(\d+)\s+del\s+(\d{2}/\d{2}/\d{4})', testo_p1, re.I)
        for G in gironi.values():
            unisci_nomi(G)
            G['gol_tornano'] = ripara(G['classifica']) if G['classifica'] else None
        return {'numero': int(m.group(1)) if m else None, 'data': data_iso(m.group(2)) if m else None,
                'gironi': {k: v for k, v in gironi.items() if k != 'UNICO'}}


if __name__ == '__main__':
    print(json.dumps([leggi_pdf(p) for p in sys.argv[1:]], ensure_ascii=False, indent=1))
