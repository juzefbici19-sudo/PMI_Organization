# Piano del gestionale

Stato aggiornato al 14/12/2026.

## Fatto

- **Inventario materiali**: import della Distinta PDF, articoli, magazzini, movimenti, inventario a data, export Excel.
- **Materiali**: nuovo articolo dall'app, gruppi, prezzi per fornitore con fornitore preferito, filtri per fornitore/gruppo/famiglia, ricarico di vendita (%, €, prezzo finale netto o lordo) anche su più articoli, aumento di listino con storico, caricamento di un nuovo inventario da Excel con modello.
- **Fornitori**: anagrafica, nuovo fornitore, disattivazione, prodotti e prezzi del fornitore, aumento del listino dal giorno X di € o % (tutti i prodotti o un gruppo) con anteprima.
- **Commesse**: costo materiali della distinta corrente e costo della manodopera.
- **Bilancio**: entrate e uscite, categorie modificabili, spese fisse e utenze variabili (stima da confermare), scadenze e pagamenti futuri, export Excel.
- **Dipendenti**: buste paga collegate al Bilancio (netto e F24), TFR maturato, ore sulle commesse.
- **Fatture**: import di XML FatturaPA, XML firmati .p7m, PDF (copia della fattura elettronica) e ZIP; anteprima modificabile, fornitore o cliente consigliato o scelto a mano, popup con le differenze (anagrafica e prezzi) e scelta per riga: aggiorna, non aggiornare o prezzo a mano; scadenze nel Bilancio, carico in magazzino, commessa; inserimento a mano; Annulla in ogni passo.
- **Impostazioni** (ingranaggio in alto a destra): dati della ditta, importa file, backup e condivisione del database (esporta, condividi con WhatsApp/email, importa con confronto, copia di sicurezza automatica e Annulla).
- **Gruppi di lavoro e costi/ricavi unificati** (fase 1 ERP): gruppi e sottogruppi (Serramenti, Zanzariere, Tende, Ferro, Manutenzioni, Generali); ogni voce con gruppo, imponibile, IVA, totale, documento di origine, costo diretto/indiretto; margini per gruppo e periodo; controllo dei doppioni tra fatture e voci a mano.
- **Commesse** (fase 3 ERP): stati dalla richiesta alla chiusura (sopralluogo, preventivo, accettata, produzione, posa, lavori finiti, fatturata, chiusa, annullata) con data, nota e storico; nuova commessa dall'app; conto economico previsto e a oggi (ricavi, materiali e acquisti, manodopera, margine); fatture e voci collegate.
- **Preventivi** (fase 4 ERP): voci di materiali, lavorazioni, posa e altro con costo e prezzo, materiali dalla distinta, ricarico, sconto, IVA, margine, revisioni, stampa/PDF con i dati della ditta; accettato → commessa con i valori previsti per il confronto con il consuntivo.
- **Documenti nel pannello laterale**: PDF e fatture XML (vista leggibile) a destra, linguetta Estendi, apertura in nuova scheda.
- **Solidità**: percorsi relativi alla cartella del programma, pagina d'errore con registro, copia di sicurezza giornaliera, niente file doppi, database pronto per la sincronizzazione (uid e data di modifica su ogni riga, registro delle eliminazioni), eseguibile GestionalePMI.exe.
- **Gruppi da assegnare**: pagina con gruppo consigliato e assegnazione multipla con conferma.
- **Interfaccia** nel browser con avvio da doppio clic; dati di esempio [ESEMPIO] eliminabili.

## Da fare

1. **Costi attivi e passivi** (richiesto il 13/12/2026)
   - Vista unica di ricavi (attivo) e costi (passivo), con crediti da incassare e debiti da pagare (fornitori, dipendenti, TFR, F24).
   - Costi e ricavi per commessa: materiali, manodopera, spese imputate e fatturato, con il margine.
2. **Filtri dal Riepilogo** (richiesto il 13/12/2026)
   - Dal Riepilogo filtrare ogni costo o elemento (periodo, categoria, gruppo, fornitore, cliente, commessa, dipendente, magazzino) e aprire il dettaglio con un clic.
3. **Fatture, prossimi passi**: invio delle fatture di vendita allo SdI (oggi si importano quelle già emesse), lettura di PDF con layout diversi.
4. **Certificazioni**: archivio dei documenti consegnati al cliente per commessa (DoP, etichette CE, conformità energetica, asseverazioni, verbale di posa, manuale) e certificazioni aziendali con scadenza.
5. **Preventivi**: dalla distinta e dai prezzi di vendita, più manodopera e posa, con confronto preventivo/consuntivo.
6. **Clienti e fornitori**: anagrafiche complete (oggi si creano dalle fatture).
