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
    nome TEXT NOT NULL          -- non unico: due ditte possono chiamarsi uguali, conta la P.IVA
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

-- =================================================================== BILANCIO
-- Categorie modificabili dall'app; "gruppo" raggruppa le voci nel riepilogo.
CREATE TABLE IF NOT EXISTS categorie_bilancio (
    id      INTEGER PRIMARY KEY,
    nome    TEXT NOT NULL,
    tipo    TEXT NOT NULL CHECK (tipo IN ('entrata','uscita')),
    gruppo  TEXT NOT NULL DEFAULT 'Altro',
    attiva  INTEGER NOT NULL DEFAULT 1,
    UNIQUE (nome, tipo)
);

-- Spese (o entrate) fisse che si ripetono: affitto, luce, rata furgone...
CREATE TABLE IF NOT EXISTS voci_ricorrenti (
    id            INTEGER PRIMARY KEY,
    descrizione   TEXT NOT NULL,
    categoria_id  INTEGER NOT NULL REFERENCES categorie_bilancio(id),
    importo       REAL NOT NULL,
    frequenza     INTEGER NOT NULL DEFAULT 1,     -- ogni quanti mesi: 1, 2, 3, 6, 12
    giorno        INTEGER NOT NULL DEFAULT 1,     -- giorno del mese di scadenza
    dal           TEXT NOT NULL,                  -- primo mese (AAAA-MM-GG)
    al            TEXT,                           -- ultimo mese, vuoto = senza fine
    controparte   TEXT,
    attiva        INTEGER NOT NULL DEFAULT 1,
    variabile     INTEGER NOT NULL DEFAULT 0      -- 1 = utenza: importo stimato, da confermare
);

-- Ogni entrata o uscita. importo sempre positivo, il segno lo da' il tipo.
CREATE TABLE IF NOT EXISTS movimenti_bilancio (
    id            INTEGER PRIMARY KEY,
    data          TEXT NOT NULL,                  -- data di competenza / scadenza
    tipo          TEXT NOT NULL CHECK (tipo IN ('entrata','uscita')),
    categoria_id  INTEGER NOT NULL REFERENCES categorie_bilancio(id),
    descrizione   TEXT,
    importo       REAL NOT NULL CHECK (importo >= 0),
    iva_pct       REAL,                           -- facoltativa, se l'importo e' IVA inclusa
    controparte   TEXT,                           -- fornitore o cliente
    commessa_id   INTEGER REFERENCES commesse(id),
    metodo        TEXT,                           -- bonifico, contanti, carta, RID...
    pagato        INTEGER NOT NULL DEFAULT 0,
    data_pagamento TEXT,
    ricorrente_id INTEGER REFERENCES voci_ricorrenti(id),
    da_confermare INTEGER NOT NULL DEFAULT 0,     -- importo stimato in attesa della bolletta
    note          TEXT,
    inserito_il   TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (ricorrente_id, data)
);
CREATE INDEX IF NOT EXISTS ix_bilancio_data ON movimenti_bilancio(data);

-- ================================================================= DIPENDENTI
CREATE TABLE IF NOT EXISTS dipendenti (
    id               INTEGER PRIMARY KEY,
    nome             TEXT NOT NULL,
    mansione         TEXT,
    tipo_contratto   TEXT,                 -- tempo indeterminato, determinato, apprendistato...
    data_assunzione  TEXT,
    data_cessazione  TEXT,
    ore_settimanali  REAL NOT NULL DEFAULT 40,
    lordo_mensile    REAL NOT NULL DEFAULT 0,
    netto_mensile    REAL NOT NULL DEFAULT 0,   -- dalla busta paga
    mensilita        INTEGER NOT NULL DEFAULT 13,
    inps_dip_pct     REAL NOT NULL DEFAULT 9.19,
    inps_ditta_pct   REAL NOT NULL DEFAULT 30.0,
    inail_pct        REAL NOT NULL DEFAULT 4.0,
    giorno_pagamento INTEGER NOT NULL DEFAULT 10,  -- giorno del mese successivo
    attivo           INTEGER NOT NULL DEFAULT 1,
    note             TEXT
);

-- Una busta paga per dipendente e mese, con i valori del cedolino.
CREATE TABLE IF NOT EXISTS buste_paga (
    id            INTEGER PRIMARY KEY,
    dipendente_id INTEGER NOT NULL REFERENCES dipendenti(id),
    anno          INTEGER NOT NULL,
    mese          INTEGER NOT NULL,
    lordo         REAL NOT NULL,
    netto         REAL NOT NULL,
    inps_dip      REAL NOT NULL,
    inps_ditta    REAL NOT NULL,
    irpef         REAL NOT NULL,            -- ritenute fiscali (lordo - INPS dip. - netto)
    inail         REAL NOT NULL,
    tfr           REAL NOT NULL,
    ore_lavorate  REAL,
    mov_netto_id  INTEGER,                  -- movimenti creati nel Bilancio
    mov_inps_id   INTEGER,
    mov_irpef_id  INTEGER,
    UNIQUE (dipendente_id, anno, mese)
);

CREATE TABLE IF NOT EXISTS ore_commesse (
    id            INTEGER PRIMARY KEY,
    dipendente_id INTEGER NOT NULL REFERENCES dipendenti(id),
    commessa_id   INTEGER NOT NULL REFERENCES commesse(id),
    data          TEXT NOT NULL,
    ore           REAL NOT NULL,
    descrizione   TEXT
);
