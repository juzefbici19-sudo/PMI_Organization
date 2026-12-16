# Piano del gestionale

Stato aggiornato al 16/12/2026.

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
- **Magazzino avanzato** (fase 5 ERP): materiale impegnato dalle commesse accettate, in produzione o in posa (distinta meno il prelevato), disponibile e da ordinare con Excel per fornitore preferito; prelievo dal magazzino per la commessa con anteprima e conferma; reso al fornitore e reso dal cantiere; elenco movimenti e resi con filtri.
- **Pannello "Da tenere d'occhio"** a sinistra su ogni pagina (si chiude e si riapre): scaduti, scadenze dei prossimi 7 giorni, materiale da ordinare e sotto scorta, commesse in consegna, preventivi inviati in scadenza.
- **Scorta minima** per articolo (colonna modificabile in Articoli e nella scheda dell'articolo): sotto la scorta l'articolo va tra quelli da ordinare.
- **Preventivi e magazzino**: interruttore "Impegna il materiale in magazzino" per preventivo (le revisioni non contano doppio; ad accettazione la commessa lo preleva) e controllo di cosa manca o va rifornito per restare alla scorta minima; Excel di tutto il magazzino.
- **Eliminare o disattivare un articolo**: si elimina solo se non è usato; altrimenti si disattiva (resta nello storico, sparisce da Articoli e dai nuovi preventivi) e si riattiva dalla scheda; se torna in una fattura, avviso sulla riga con "Riattiva" applicato alla conferma.
- **Report e storico** (fase 6 ERP): report del periodo (stessi filtri del Riepilogo) e report commesse previsto/consuntivo, da stampare o salvare in PDF e in Excel con più fogli; storico di ogni inserimento, modifica ed eliminazione con i valori prima e dopo, filtrabile, e link "Storico delle modifiche" su commessa, preventivo, fattura e articolo.
- **Nome della ditta nella barra in alto** (es. SBF Serramenti) da Impostazioni › Dati della ditta, se non c'è un logo caricato.
- **Documenti nel pannello laterale**: PDF e fatture XML (vista leggibile) a destra, linguetta Estendi, apertura in nuova scheda.
- **Solidità**: percorsi relativi alla cartella del programma, pagina d'errore con registro, copia di sicurezza giornaliera, niente file doppi, database pronto per la sincronizzazione (uid e data di modifica su ogni riga, registro delle eliminazioni), eseguibile GestionalePMI.exe.
- **Filtri automatici** ovunque: alla scelta si aggiornano solo i risultati, senza pulsante e senza ricaricare la pagina; periodi rapidi Questo mese, Trimestre, Anno precedente/corrente/successivo, Tutto.
- **Logo BCI PMI** nella barra in alto, cambiabile da Impostazioni › Dati della ditta (sfondo tolto e versione chiara in automatico).
- **Assistenza**: pulsante "?" in basso a sinistra su ogni pagina e link in Impostazioni (con il marchio BCI PMI e la versione); la segnalazione si salva in dati/segnalazioni e si invia per email se è impostato l'indirizzo dell'assistenza.
- **Gruppi da assegnare**: pagina con gruppo consigliato e assegnazione multipla con conferma.
- **Interfaccia** nel browser con avvio da doppio clic; dati di esempio [ESEMPIO] eliminabili.
- **Fatture collegate**: sulla fattura il riquadro "Fatture collegate" (integrazione, nota di credito, saldo, variante) con la catena e il totale di tutto il lavoro, visibile su tutte le fatture della catena; la commessa passa da una all'altra; 🔗 nell'elenco; all'import, se l'XML cita una fattura già in archivio, propone il collegamento.
- **Ripristino che tiene le differenze**: caricando un database (.db/.zip) o premendo Ripristina su una copia di sicurezza, prima di sostituire mostra le modifiche fatte qui dopo il file (nuove, modificate, eliminate), divise per tipo e già spuntate; si tengono quelle scelte, con quello che serve loro (es. il fornitore di una fattura). Se non ci sono differenze, sostituzione diretta come prima.
- **Storico prezzi modificabile**: matita per correggere data, prezzo, UM e fornitore, cerchio rosso per togliere una riga; le righe nate da una fattura sono bloccate (si corregge la fattura). Se un fornitore resta senza prezzi né fatture, propone di eliminarlo.
- **Elimina fornitore con i suoi prodotti**: riepilogo prima di confermare (articoli che ha solo lui eliminati, o disattivati se usati altrove; gli altri perdono solo i suoi prezzi e il preferito passa a un altro fornitore). Con fatture o movimenti si può solo disattivare.
- **Accesso da telefono e altri PC** (Impostazioni › Cartelle, copie e assistenza): spento di base; acceso mostra link e QR code della rete locale (porta 8766) e un PIN a 6 cifre chiesto una volta per dispositivo (30 giorni, max 5 tentativi sbagliati in 5 minuti, "cambia PIN" scollega tutti; "togli il PIN" per lo sviluppo: **da rimettere prima di consegnare ai clienti**). Pagine adattate al telefono (menu su seconda riga che scorre).
- **Carica preventivi da file** (Preventivi › Carica da file): legge i PDF fatti con Word (tabella DETTAGLI/IMPORTO): voci con prezzo e quantità ("cad N"), titoli come "Riparazioni", condizioni; cliente e oggetto dal nome del file, data dal PDF. Anteprima modificabile e conferma; avviso se esiste già un preventivo per lo stesso cliente e data.
- **Revisione del 16/12/2026** (lavoro notturno, branch `claude/revisione-generale-2026-12-16`):
  - **Server Waitress** al posto di quello di sviluppo (più richieste insieme, upload grandi); si torna al vecchio con `set GESTIONALE_SERVER=flask` nel .bat.
  - **Storico con "chi"**: nome del PC, o tipo e IP del dispositivo in rete; campo utente pronto per i profili; filtro Chi.
  - **Panoramica fissa a sinistra** in Articoli e Magazzino, separata dagli avvisi: grafici e barre cliccabili che filtrano l'elenco.
  - **Articoli**: pannello laterale cliccando il codice; **modifica di gruppo** (solo i campi toccati, riepilogo, una sola transazione); filtri senza prezzo, prezzo vecchio, senza ricarico.
  - **Ricerca globale** (pulsante Cerca, Ctrl+K o /): articoli, fatture, clienti, fornitori (anche per P.IVA), commesse, preventivi, dipendenti.
  - **Controllo date fatture**: avviso se la data è nel futuro o se una scadenza non pagata è prima della fattura.
  - **Calcoli**: arrotondamento al centesimo per riga (5 per eccesso), margine dei preventivi "costi mancanti" invece di 100% quando nessuna voce ha un costo.
  - **Prestazioni**: elenchi lunghi a pagine, prezzi dell'elenco in una sola query (Articoli da 416 a 99 ms con 3.000 articoli).
  - **Sicurezza**: blocco delle richieste che arrivano da altri siti (CSRF).
  - **Per iniziare** nel Riepilogo (5 passi, si nasconde quando sono fatti); **conferme uguali** ovunque con pulsante rosso per Elimina; **richiesta d'ordine** per fornitore dal "da ordinare".
  - **Codice**: pagine divise in moduli per area, nuovi test dei flussi completi (119 test).
  - **Interfaccia**: Impostazioni divise in Azienda / Contabilità / Dati / Sistema; nessuna pagina più larga dello schermo; "Carica esempio" solo a tabella vuota; codice morto tolto.
- **Fatture PDF con colonna SC/MG** (es. Prima Ferramenta): righe con sconto %, codici con spazi e dati tecnici esclusi dalla descrizione.
- **Configuratore serramenti, prima fase** (16/12/2026, ramo `claude/project-thread-thwcg4`):
  - **Cataloghi dei fornitori** (menu Cataloghi, e nella scheda del fornitore): uno o più per fornitore, si disattivano e non si cancellano; serie con parametri (Uf, aletta, tolleranze, spessore vetro, limiti dell'anta), tipologie con la distinta a formule (L, H, N, variabili come Hm e Ht), fermavetri per spessore del vetro, vetri (Ug, Rw, kg/m², minimo per lastra), colori con sovrapprezzo (%, €/kg, €/m²), kit di ferramenta per apertura e altezza (camera europea Giesse o nastro pista 16 Roto). Gli articoli del catalogo vanno nell'unica anagrafica Articoli, senza doppioni. Modello Excel per caricarli e catalogo PE75TT HI già incluso.
  - **Serramento nel preventivo**: misure di luce o punta lunga, ante con apertura e lato cerniere, vetro, fermavetro (predefinito per 23 mm, si cambia), colori interno ed esterno, maniglia a 40 cm (si cambia), posa, voci in più; anteprima con disegno, prezzo, Uw e avvisi mentre si scrive. Distinta correggibile a mano (riga segnata "modificata a mano", si ripristina) e prezzo a mano per articolo.
  - **Prezzi**: ultimo prezzo di fattura (o medio), altrimenti listino o catalogo; il prezzo a mano vince; fonte e data sempre visibili, ⚠ se manca o ha più di 6 mesi. Prezzo = (materiali + lavorazione) × spese generali × ricarico; ore, costi orari e percentuali in Impostazioni › Configuratore.
  - **Barre**: ottimizzazione dei tagli (lama, intestatura su uno o due lati), avanzi da 80 cm in su tornano in magazzino come spezzoni e non si pagano; lista di taglio stampabile con "Registra il taglio"; pagina Spezzoni nel Magazzino.
  - **PDF per il cliente**: per ogni serramento disegno visto dall'interno con i simboli d'apertura e le quote, materiale, sistema, vetro, colori, superficie, peso, Uw (UNI EN ISO 10077-1), Rw, posa e prezzo; nota Ecobonus con il limite di Uw della zona climatica. Costi e margini solo all'interno.
  - **Rivendita**: serramento comprato finito, con prezzo d'acquisto, scheda tecnica e ricarico; ordini di rivendita per fornitore. Ordine dei vetri per il preventivo.
  - Materiale dei serramenti nell'impegno di magazzino del preventivo; spese generali e utile stimato nei totali.
- **Configuratore, ferramenta e comodità** (16/12/2026, stesso ramo):
  - **Kit di ferramenta per sistema**: Giesse Futura 3D R (predefinito) e Futura 3D 130, anche nelle versioni lgc, dalle istruzioni di montaggio (taglie, portata, regole di taglio delle aste; pezzi senza codici, da completare dal listino); Roto NX pista 16 con i codici del catalogo (cremonese per altezza, guida e braccio per larghezza, pezzi destri o sinistri secondo il lato cerniere). Le aste si tagliano dall'asta della serie (PR50550) ed entrano nell'ottimizzazione delle barre. Con un kit anta-ribalta cremonese, aste, blocchetti e incontri della serie restano solo sulle ante a battente. Il sistema si sceglie nel serramento (vuoto = predefinito).
  - **Valori predefiniti** in Impostazioni › Configuratore: tipologia, sistema di ferramenta per tipo, vetro, colori, posa e misure; ogni serramento nuovo parte da lì e si cambia a mano.
  - **Copie del preventivo con i prezzi di oggi**: "Nuova revisione" (-R1, -R2) o "Copia come nuovo preventivo" (prossimo numero, senza commessa); serramenti ricalcolati e voci con articolo al costo di oggi con lo stesso ricarico. Il preventivo di partenza non cambia.
  - **Più serramenti insieme**: si selezionano nella tabella e si cambiano vetro, colori, sistema di ferramenta, posa e ricarico; tutto o niente.
  - **Salvataggio automatico** di serramento e dati del preventivo (1,5 s dopo l'ultima modifica) e **Annulla** dell'ultima operazione del preventivo, anche più volte di seguito; se nel frattempo le stesse righe sono cambiate per altre vie l'annulla non tocca niente e lo dice.
  - **Invio su WhatsApp**: PDF del preventivo fatto da Edge sul PC (senza programmi in più), messaggio pronto, chat aperta sul numero del cliente (app o WhatsApp Web), il numero si può salvare nella scheda del cliente; il preventivo passa a "inviato".
- **Cataloghi: punto unico, PDF e fornitori** (16/12/2026, stesso ramo):
  - **Catalogo del produttore, fornitori molti a molti**: il catalogo ha la marca (PR Building System, Giesse, Roto Frank); chi lo vende sta in `cataloghi_fornitori`, più fornitori per catalogo e più cataloghi per fornitore. I database di prima si aggiornano da soli (il vecchio fornitore unico diventa collegamento e marca, la colonna sparisce).
  - **Un solo "Aggiungi un catalogo"** (pagina Cataloghi e scheda del fornitore): PDF, modello Excel o catalogo già convertito. Tolti "Nuovo catalogo vuoto" e "Cataloghi già preparati". Niente si salva prima della conferma.
  - **PDF**: lettori per produttore in `gestionale/lettori_cataloghi/` (Roto dal codice CTL e versione, Giesse dal codice della scheda e revisione; il PE75 dai codici articolo). Edizione conosciuta: anteprima dei dati e conferma. Edizione nuova o formato sconosciuto: il programma prova lo stesso (pagine, codici con descrizione proposta, codici spariti rispetto all'edizione che hai) e poi scegli "Prosegui" (allega il PDF, poi scegli i codici da aggiungere) o "Fermati e giralo a Claude".
  - **Pagina del catalogo a schede**: PDF del catalogo, Serie e tipologie, Kit, Vetri (solo se servono), Articoli (usati dal catalogo con il prezzo, codici trovati nel PDF da aggiungere), Fornitori e prezzi, Dati. Visore del PDF con ricerca, ritaglio di un riquadro e collegamento a serie, tipologia, kit o articolo; le immagini compaiono nella tipologia, nell'articolo (con le pagine in cui compare il codice) e nel serramento.
  - **Scheda del fornitore**: selettore Prodotti e prezzi | Cataloghi.
  - **Semplificazioni**: nel serramento una sola scelta "Ferramenta" (il sistema porta con sé il tipo e il kit); distinta, barre e costi chiusi in "Dettagli tecnici" con il numero di righe da guardare; fermavetri come tabella spessore → fermavetro e asta della ferramenta nei parametri della serie; "Materiale e magazzino" del preventivo chiuso in riepilogo.

## Da valutare

Le richieste nuove entrano qui. Per ognuna scrivo il mio parere (ha senso? c'è un modo migliore?), poi decidiamo insieme se e quando farla.

| # | Richiesta | Chiesta il | Parere | Stato |
|---|-----------|------------|--------|-------|
| V1 | **Fatture collegate**: una fattura di integrazione o estensione dei lavori legata a quella iniziale | 14/12/2026 | Ha senso. Tutte le fatture dello stesso lavoro sulla stessa commessa (che somma già tutto) e, sulla fattura, un campo facoltativo "Collegata a" con il tipo: integrazione, nota di credito, acconto/saldo. Catena visibile su entrambe. | fatto 15/12/2026 |
| V2 | **IVA 10% e 22% insieme** sui serramenti (regola dei beni significativi) | 14/12/2026 | Utile solo se capita spesso: il preventivo dividerebbe l'importo tra la parte al 10% e quella al 22% secondo la regola. Da confermare col commercialista prima di farlo. | da decidere |
| V3 | **Più PC con database online** e funzionamento anche senza connessione | 14/12/2026 | Fattibile: database locale su ogni PC più uno online che si sincronizzano. Il database è già pronto (codice unico e data di modifica su ogni riga). | più avanti |
| V4 | **Password d'accesso e più aziende** | 14/12/2026 | Da fare insieme alla V3. | più avanti |
| V6 | **Account e personalizzazione per cliente**: il master (tu) crea i clienti; ogni cliente è moderatore e crea gli utenti per i suoi operai; logo e colori presi dal sito del cliente quando viene aggiunto | 14/12/2026 | Va fatto insieme a V3 e V4 (password, più aziende, database online). I colori dal sito li proporrei in automatico, ma con anteprima e conferma, perché non tutti i colori di un sito sono leggibili su un gestionale. Ruoli: master > moderatore (cliente) > utente (operaio), con permessi per sezione (per esempio l'operaio vede commesse e ore, non il bilancio). | più avanti |
| V7 | **Impegno anche dai preventivi** | 15/12/2026 | Fatto con l'interruttore per preventivo, come chiesto. | fatto |
| V8 | **Ordini ai fornitori** dal "da ordinare" | 15/12/2026 | Proposta mia. Fatto il primo passo (16/12): Magazzino › "Prepara gli ordini" crea una richiesta d'ordine per fornitore da stampare o mandare per email, senza registrare nulla. Il passo dopo, da decidere, è l'ordine registrato (materiale "in arrivo"), che si chiude da solo quando arriva la fattura. | bozza fatta, il resto da decidere |
| V5 | **Storico delle modifiche** (chi ha cambiato cosa e quando) | 14/12/2026 | Fatto nella fase 6. "Chi" oggi è il nome del PC o il dispositivo in rete; con le password (V4) si aggiunge il nome utente. | fatto 16/12/2026 |
| V9 | **Ripristina dallo storico** un dato eliminato o modificato per sbaglio | 15/12/2026 | Proposta mia. I valori di prima ci sono già. Va fatto con anteprima e conferma e solo per le righe semplici (commessa, voce del Bilancio, articolo). Per una fattura conviene restare sull'Annulla dell'import. | da decidere |
| V10 | **Costi straordinari** separati da quelli ordinari (es. un guasto, una multa, un acquisto una tantum) | 15/12/2026 | Ha senso. Oggi si mettono in una categoria (es. "Altre uscite" o una nuova) ma il Riepilogo li somma agli altri. Proposta: spunta "Straordinaria" sulla voce del Bilancio e sulla fattura, e nel Riepilogo il risultato "ordinario" (senza straordinari) accanto a quello totale, più un filtro. Niente categorie doppie. | in attesa del tuo ok |
| V11 | **Preventivi collegati ad articoli e magazzino** anche quando sono caricati da file | 15/12/2026 | Da vedere con calma, come hai detto. Idea: nell'anteprima del caricamento propongo l'articolo più simile per ogni voce (si può lasciare libera); le voci collegate contano per l'impegno di magazzino e per il margine. | da decidere |
| V13 | **Dividere web.py in moduli** (tecnico, proposta mia) | 16/12/2026 | Fatto: 12 moduli in gestionale/rotte/ (uno per area), stesse pagine e stessi indirizzi; web.py da 2.556 a 460 righe. Ogni passo verificato con la mappa delle rotte, i test e il controllo di tutte le pagine. | fatto 16/12/2026 |
| V12 | **Valore del magazzino a costo medio ponderato** (trovato nel controllo dei calcoli) | 15/12/2026 | Oggi il magazzino e i costi si valorizzano all'ultimo prezzo d'acquisto (del fornitore preferito). Va bene per i preventivi, ma per il bilancio la legge (art. 2426 c.c.) chiede il costo medio ponderato, FIFO o LIFO. Proposta: scelta del metodo in Impostazioni › Contabilità, con il medio ponderato per l'inventario di fine anno e l'ultimo prezzo per preventivi e commesse. | in attesa del tuo ok |

## Da fare

1. **Costi attivi e passivi** (richiesto il 13/12/2026)
   - Vista unica di ricavi (attivo) e costi (passivo), con crediti da incassare e debiti da pagare (fornitori, dipendenti, TFR, F24).
   - Costi e ricavi per commessa: materiali, manodopera, spese imputate e fatturato, con il margine.
3. **Fatture, prossimi passi**: invio delle fatture di vendita allo SdI (oggi si importano quelle già emesse), lettura di PDF con layout diversi.
4. **Certificazioni**: archivio dei documenti consegnati al cliente per commessa (DoP, etichette CE, conformità energetica, asseverazioni, verbale di posa, manuale) e certificazioni aziendali con scadenza.
6. **Clienti e fornitori**: anagrafiche complete (oggi si creano dalle fatture).
7. **Configuratore serramenti** (richiesto il 15/12/2026): prima fase fatta il 16/12/2026 (vedi Fatto).
   - **Dati da completare nel catalogo PE75TT HI** (lasciati vuoti apposta): codice del fermavetro per il vetro da 23 mm, regola di taglio dell'asta sulle ante a battente, codici e prezzi dei pezzi Giesse (dal listino), prezzi Roto, prezzi di vetri e accessori, peso al metro del PR75102.
   - **Ferramenta da verificare**: Roto NX, braccio e cerniera angolare 12/20-9, supporto e sostegno P 6/130, chiusure centrali e incontri lato telaio (dipendono dal profilo); mancano i kit Roto a battente e a ribalta.
   - **Righe da verificare sul catalogo (⚠)**: vetri della 3 ante, tappi della 3 ante, vetro inferiore e guarnizioni della portafinestra, cerniere di 3 ante e portafinestra, accessori della pista 16.
   - **Fase 2**: fissi, montanti e traversi intermedi, scorrevoli, porte; tipologie personalizzate salvate dall'editor; colori per serie (oggi per catalogo); lettore del PDF originale del PE75 (la conversione è venuta da un testo esportato).
   - **Dopo**: consuntivo della commessa dal preventivo, DoP e etichetta CE dai dati del serramento, versioni del preventivo, rilievo da telefono, etichette con QR.
8. **Materiali dei lavori e distinta materiali** (richiesto il 15/12/2026)
   - Gestione dei materiali per lavoro/commessa (previsti, usati, scaricati dal magazzino).
   - Distinta materiali generata dal prodotto o dal lavoro, quando serve.
9. ~~Server di produzione~~: fatto il 16/12/2026 (Waitress).

## Ricerca di mercato: cosa usano i serramentisti (16/12/2026)

Ho guardato i gestionali del settore (Infissi360, Window Designer e FeneVision di Cyncly, Emmegisoft, Infor e Fluentis per serramenti, gli ERP generici con commesse) e le regole che toccano un serramentista nel 2026 (detrazioni e pratica ENEA, IVA dei beni significativi, marcatura CE). In sintesi, quasi tutti hanno: preventivo grafico a configuratore, distinta e ottimizzazione dei tagli, ordini ai fornitori, documenti CE, agenda di rilievi e pose, assistenza dopo la vendita.

| Funzione | Da noi oggi | Priorità | Proposta |
|----------|-------------|----------|----------|
| **Preventivo a configuratore** (tipologia, misure, apertura, vetro, colore, accessori, prezzo calcolato) | Prima fase fatta (16/12/2026) | **Alta** | È il punto 7 del piano. Si parte con poche tipologie (finestra 1 e 2 ante, portafinestra, scorrevole, porta) e listini a misura (€/m², minimo fatturabile, maggiorazioni). Il disegno grafico dopo. |
| **IVA 10% / 22% con i beni significativi** (serramenti nella manutenzione) | Una sola aliquota per preventivo | **Alta** | È la V2. Il calcolo è fisso per legge: il bene significativo va al 10% fino alla parte che non supera il resto dei lavori, la parte in più al 22%; il valore del bene va scritto in fattura. Pochi campi, molto utile su ogni preventivo di sostituzione. |
| **Pratica detrazioni** (Bonus casa / Ecobonus: Uw prima e dopo, zona climatica, comunicazione ENEA entro 90 giorni dalla fine lavori) | Niente | **Alta** | Scheda "Detrazione" nella commessa: tipo di bonus, Uw, data fine lavori, scadenza ENEA con avviso in "Da tenere d'occhio", documenti da dare al cliente (fattura con dicitura, scheda tecnica, asseverazione se serve). Le aliquote cambiano ogni anno: le teniamo come le aliquote IVA, con le date. |
| **Marcatura CE e DoP** (EN 14351-1: DoP, etichetta CE, manuale d'uso e manutenzione per commessa) | Niente | Media | È il punto 4 del piano (Certificazioni): archivio per commessa e DoP generata dai dati del prodotto del configuratore. |
| **Distinta e ottimizzazione dei tagli** (barre da 6,5 m, sfrido) | Fatta col configuratore (16/12/2026) | Media | Dopo il configuratore: dalla distinta dei profili, piano di taglio per barra con lo sfrido, e fabbisogno di barre per l'ordine. |
| **Ordini a fornitore** (dal "da ordinare" a un ordine vero, con conferma e arrivo) | Excel "da ordinare" | Media | Ordine per fornitore con righe dal magazzino, stato (inviato, confermato, arrivato) e carico in magazzino all'arrivo, senza riscrivere nulla. |
| **Agenda rilievi, produzione e pose** (squadre, date, cantiere) | Data di consegna sulla commessa | Media | Calendario settimanale delle commesse (rilievo, ordine materiale, produzione, posa) con la squadra; collegato alle ore dei dipendenti. |
| **Assistenza dopo la vendita** (garanzia, interventi, regolazioni) | Niente | Bassa | Interventi legati alla commessa con data, problema, costo, e la garanzia che scade. |
| **Clienti e opportunità** (contatti, preventivi da richiamare) | Preventivi da sentire nel pannello | Bassa | C'è già la base: aggiungere note e promemoria di richiamo sul cliente. |
| **Valore del magazzino a costo medio** | Ultimo prezzo | Media | È la V12. |

Fonti principali: [Infor, serramenti](https://www.infor.com/it-it/industries/industrial-manufacturing/windows-doors), [Cyncly Window Designer](https://www.cyncly.com/it/prodotti/window-designer), [Fluentis per porte e finestre](https://www.fluentis.com/en/?p=8072), [Infissi360 su Capterra](https://www.capterra.it/software/1086289/Infissi360), [Bonus infissi 2026 (Sky TG24)](https://tg24.sky.it/economia/2026/03/13/bonus-infissi-2026-detrazioni-ecobonus-bonus-casa), [Pratica ENEA infissi 2026](https://studiomadera.it/news/511-enea-infissi), [IVA ristrutturazioni 2026 e beni significativi](https://www.lavoripubblici.it/news/iva-ristrutturazioni-2026-beni-significativi-10-percento-37447).

**Il mio ordine consigliato**: 1) IVA beni significativi (piccolo, serve subito), 2) configuratore con PDF per il cliente, 3) scheda detrazione con scadenza ENEA, 4) ordini a fornitore, 5) DoP e certificazioni, 6) ottimizzazione tagli e agenda.
