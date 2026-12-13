-- Schema del gestionale: modulo inventario.
-- Principio: nessun dato viene sovrascritto. Prezzi, distinte e movimenti
-- hanno sempre una data; il valore "corrente" e' l'ultimo valido e lo
-- storico resta consultabile.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS articoli (
    id                INTEGER PRIMARY KEY,
    codice            TEXT NOT NULL UNIQUE,
    descrizione       TEXT,
    famiglia          TEXT NOT NULL DEFAULT 'altro'
                      CHECK (famiglia IN ('profilo','accessorio','guarnizione','riempimento','altro')),
    sistema           TEXT,
    serie             TEXT,
    um                TEXT NOT NULL,            -- unita' di magazzino: barre, pz, m, m2, kg
    lunghezza_barra_m REAL,                     -- solo profili
    peso_kg_m         REAL,                     -- solo profili, per prezzi a kg
    creato_il         TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS fornitori (
    id   INTEGER PRIMARY KEY,
    nome TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS magazzini (
    id     INTEGER PRIMARY KEY,
    codice TEXT NOT NULL UNIQUE,
    nome   TEXT
);

CREATE TABLE IF NOT EXISTS ubicazioni (
    id           INTEGER PRIMARY KEY,
    magazzino_id INTEGER NOT NULL REFERENCES magazzini(id),
    codice       TEXT NOT NULL,
    UNIQUE (magazzino_id, codice)
);

-- Ogni file importato (distinta, listino, conteggio...) lascia traccia qui.
CREATE TABLE IF NOT EXISTS caricamenti (
    id               INTEGER PRIMARY KEY,
    tipo             TEXT NOT NULL,              -- distinta, listino, carico, inventario
    file_nome        TEXT,
    file_sha256      TEXT,
    data_riferimento TEXT NOT NULL,              -- data a cui si riferisce il documento
    caricato_il      TEXT NOT NULL DEFAULT (datetime('now')),
    note             TEXT
);

-- Prezzi storicizzati: mai UPDATE, solo INSERT con una nuova data di validita'.
CREATE TABLE IF NOT EXISTS prezzi (
    id            INTEGER PRIMARY KEY,
    articolo_id   INTEGER NOT NULL REFERENCES articoli(id),
    fornitore_id  INTEGER REFERENCES fornitori(id),
    finitura      TEXT,
    prezzo        REAL NOT NULL,
    um_prezzo     TEXT NOT NULL,                 -- pz, m, kg, m2, barre
    valido_dal    TEXT NOT NULL,
    caricamento_id INTEGER REFERENCES caricamenti(id),
    inserito_il   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_prezzi_articolo ON prezzi(articolo_id, valido_dal);

CREATE TABLE IF NOT EXISTS commesse (
    id      INTEGER PRIMARY KEY,
    numero  TEXT NOT NULL UNIQUE,                -- es. 2421/2026
    cliente TEXT,
    note    TEXT
);

-- Una commessa puo' avere piu' versioni di distinta: vale l'ultima caricata.
CREATE TABLE IF NOT EXISTS distinte (
    id             INTEGER PRIMARY KEY,
    commessa_id    INTEGER NOT NULL REFERENCES commesse(id),
    caricamento_id INTEGER NOT NULL REFERENCES caricamenti(id),
    data_documento TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS righe_distinta (
    id                   INTEGER PRIMARY KEY,
    distinta_id          INTEGER NOT NULL REFERENCES distinte(id),
    articolo_id          INTEGER NOT NULL REFERENCES articoli(id),
    quantita             REAL NOT NULL,          -- nell'unita' dell'articolo
    um                   TEXT NOT NULL,
    n_barre              INTEGER,
    peso_kg              REAL,
    lunghezza_utilizzata_m REAL,
    sfrido_pct           REAL,
    larghezza_mm         INTEGER,
    altezza_mm           INTEGER,
    n_pezzi              INTEGER,
    codice_ident         TEXT
);

-- Movimenti di magazzino: la giacenza e' la somma delle quantita' (con segno).
CREATE TABLE IF NOT EXISTS movimenti (
    id             INTEGER PRIMARY KEY,
    data           TEXT NOT NULL,
    tipo           TEXT NOT NULL CHECK (tipo IN ('carico','scarico','trasferimento','rettifica')),
    articolo_id    INTEGER NOT NULL REFERENCES articoli(id),
    magazzino_id   INTEGER NOT NULL REFERENCES magazzini(id),
    ubicazione_id  INTEGER REFERENCES ubicazioni(id),
    quantita       REAL NOT NULL,                -- positiva = entra, negativa = esce
    commessa_id    INTEGER REFERENCES commesse(id),
    caricamento_id INTEGER REFERENCES caricamenti(id),
    note           TEXT,
    inserito_il    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_movimenti_articolo ON movimenti(articolo_id, magazzino_id, data);
