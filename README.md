# PMI_Organization

Gestionale per PMI (serramenti). Primo modulo: **inventario materiali**.
Moduli previsti dopo: fatture, certificazioni, commesse/cantieri, preventivi.

## Principio

Nessun dato viene sovrascritto. Prezzi, distinte e movimenti di magazzino hanno
sempre una data: il valore corrente è l'ultimo valido, e si può vedere com'era
a qualsiasi data passata. Ogni file importato resta registrato in `caricamenti`.

## Avvio rapido su Windows (doppio clic)

1. `1_INSTALLA.bat` (una volta sola; serve Python da python.org)
2. Metti i PDF in `input\` e lancia `2_IMPORTA_DISTINTE.bat`
3. `3_INVENTARIO_EXCEL.bat` per l'inventario a una data in `output\`
4. `4_COSTO_COMMESSA_EXCEL.bat` per il costo materiali di una commessa

Un file gia' importato viene saltato, quindi si possono rilanciare.

## Installazione (Windows o altro)

```
pip install -r requirements.txt
```

Il database è un file SQLite in `dati/gestionale.db` (cambiabile con `--db`
o la variabile `GESTIONALE_DB`). Le cartelle `dati/`, `input/` e `output/`
non vanno nel repository.

## Comandi

```
# Distinta materiale PDF del software serramenti (crea articoli e commessa)
python -m gestionale importa-distinta "input/Distinta materiale.pdf"
# ...e scarica i materiali dal magazzino SEDE
python -m gestionale importa-distinta "input/Distinta materiale.pdf" --scarica-da SEDE

# Prezzi: listino CSV/Excel con colonne codice, prezzo, um (+ descrizione, fornitore, finitura)
python -m gestionale importa-listino listino.xlsx --valido-dal 2026-01-01 --fornitore "Original Systems"
python -m gestionale prezzo R72C758 9.80 kg --valido-dal 2026-01-01
python -m gestionale storico-prezzi R72C758

# Magazzino
python -m gestionale carico R72C758 30 --magazzino SEDE --data 2026-03-01
python -m gestionale trasferisci 402.001.01 50 --da SEDE --a FURGONE
python -m gestionale inventario --data 2026-12-31 --excel output/inventario_2026-12-31.xlsx

# Costo materiali della commessa (base del preventivo)
python -m gestionale costo-commessa 2421/2026 --excel output/costo_2421.xlsx
```

## Unità di misura

| Famiglia | Unità di magazzino | Prezzo tipico | Conversione |
|---|---|---|---|
| Profili | barre | €/kg o €/m | lunghezza barra e kg/m letti dalla distinta |
| Accessori | pz | €/pz | - |
| Guarnizioni | m o pz | €/m o €/pz | - |
| Vetri | m² | €/m² | m² calcolati da L×H×pezzi |

## Test

```
python -m pytest -q
```
