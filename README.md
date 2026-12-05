# Calcio UISP Empoli Valdelsa: risultati e classifiche

Legge i comunicati ufficiali del settore calcio di UISP Empoli Valdelsa
(https://www.uisp.it/empoli/calcio/comunicati-ufficiali-calcio-202627), che sono PDF scansionati,
e ne ricava con l'OCR (Tesseract) risultati, classifiche e prossime partite del Campionato
Nazionale Calcio a 11. I dati alimentano la sezione sport dell'app **Empoli in Tasca**.

- `scripts/uisp_ocr.py` legge un PDF e restituisce i gironi.
- `scripts/aggiorna.py` scarica solo i comunicati nuovi e ricostruisce `data/uisp.json`.
- `.github/workflows/uisp.yml` lo esegue due volte al giorno su GitHub Actions.

Le righe di classifica vengono controllate (vinte + pari + perse = giocate, gol fatti − gol subiti =
differenza reti, totale gol fatti = totale gol subiti): una classifica che non torna non viene pubblicata.
Le sanzioni disciplinari e i nomi di giocatori e arbitri non vengono letti né salvati.

Fonte dei dati: comunicati ufficiali UISP Comitato Territoriale Empoli Valdelsa APS.
