# 04 — Revisioni e fonti

Un’analisi può fermarsi per permetterti di controllare come il testo del manoscritto si collega a un riferimento o di fornire una fonte che il recupero automatico non ha trovato. In questo modo l’incertezza resta visibile.

## Rivedi citazioni e bibliografia

La finestra di revisione Parse si apre quando ci sono elementi da decidere. Puoi riaprirla da Analisi o Cronologia con **Rivedi citazioni e bibliografia**. La finestra mostra il testo originale e i candidati disponibili.

Per ogni elemento:

- Abbina la citazione al riferimento che cita davvero, oppure lasciala irrisolta.
- Abbina il riferimento solo alla frase associata alla citazione. Questo registra l’abbinamento, ma non verifica da solo che la fonte sostenga la frase. Se non sei sicuro, lascia l’abbinamento irrisolto.
- Per le note, indica se non contengono fonti oppure inserisci ogni fonte separata esattamente come compare nel testo.
- Correggi il titolo o il DOI del riferimento solo se puoi confermare la correzione. Se l’identità resta ambigua, mantienila ambigua.

Usa **Riprendi analisi** per salvare le decisioni selezionate e continuare. **Rivedi più tardi** nasconde la finestra e lascia l’analisi in pausa. Le selezioni non inviate restano solo nella sessione corrente dell’app fino alla ripresa.

## Separa fonti aggregate

In Analisi seleziona una fonte e scegli **Dividi fonte**, anche se la fonte è già collegata a un’affermazione. Puoi aprire lo stesso editor dal dettaglio della fonte o dalla revisione degli abbinamenti orfani; nella revisione di una citazione, **Tutte le fonti…** permette di scegliere una fonte diversa dai candidati suggeriti. L’azione non dipende dagli avvisi automatici.

Il primo campo contiene il riferimento attuale e il secondo è vuoto. Modifica entrambi e usa **Aggiungi fonte** per altre opere. Ogni campo deve contenere una fonte diversa e non vuota; i dati bibliografici possono essere incompleti. Per ogni citazione mostrata, seleziona tutte le fonti pertinenti oppure lasciala esplicitamente irrisolta. L’abbinamento non afferma che la fonte sostenga l’affermazione.

Scegli **Elabora** per inviare la correzione. L’editor resta aperto finché l’analisi non registra la richiesta e conserva la bozza se l’invio fallisce. Un’analisi in corso applica la correzione a un punto sicuro. Un’analisi completata crea una revisione figlia collegata e conserva l’analisi e il report originali. Le fonti e gli input di verifica interessati vengono rielaborati; il lavoro non interessato prosegue o viene riutilizzato quando è valido.

## Usa Guided Fetch

Quando una fonte richiede un recupero manuale o una revisione dell’identità, scegli **Apri Fetch assistito** se il pulsante è disponibile. Seleziona una fonte per confrontare i dettagli estratti e risolti, il materiale acquisito e l’anteprima.

Usa **Apri in Chrome** per la fonte selezionata. Apri il pannello di Callimachus dalla barra degli strumenti di Chrome. La guida illustrata compare una volta per run fino al riavvio di Callimachus. Se manca l’estensione, **Sì** avvia la configurazione e apre la pagina Chrome Web Store, **No** apre la fonte e **Non chiedermelo più** evita di mostrare di nuovo la richiesta di installazione.

Durante una pausa in Fetch puoi cercare il testo integrale di una fonte di cui hai già l’abstract o confermare una sostituzione. **Carica fonte…** permette di allegare un file locale alla fonte selezionata. **Apri nel browser di sistema** apre la pagina per la consultazione. In Chrome, **Capture destination** permette di cercare una fonte della run per titolo, autore, anno, DOI o disponibilità del testo, oppure di salvare direttamente in Libreria.

**Installa estensione** prepara la connessione desktop di Callimachus e apre la [pagina Callimachus nel Chrome Web Store](https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk). Su Windows, Callimachus può chiedere l’autorizzazione di amministratore per installare l’estensione. Conferma la richiesta di attivazione di Chrome; se Chrome indica che l’estensione sarà disponibile al prossimo avvio, riavvia Chrome oppure scegli **Aggiungi a Chrome** nella pagina Store. Se l’autorizzazione viene annullata, scegli **Aggiungi a Chrome** dalla stessa pagina per completare manualmente. Su macOS Callimachus richiede l'installazione per l'utente corrente e Chrome può chiedere di confermare l'attivazione quando controlla la richiesta. Su Linux Callimachus richiede l'autorizzazione del sistema quando serve, poi richiede a Chrome di controllare l'estensione al successivo avvio. Se manca il servizio di autorizzazione grafica, scegli **Aggiungi a Chrome** nella pagina Store aperta. Se avevi rimosso l'estensione, reinstallala con **Aggiungi a Chrome**. L’estensione si collega da sola quando passi a Chrome con Fetch assistito aperto e si ricollega allo stesso modo se chiudi Chrome o il pannello. L’estensione risulterà connessa quando raggiunge l’app desktop. Se non si collega, resta disponibile **Ricollega**.

Puoi salvare in Libreria da Chrome anche con la finestra di Callimachus chiusa. Tra le estensioni di Chrome, il collegamento accetta soltanto quella autorizzata di Callimachus; avvia il componente di salvataggio in background, senza aprire l’interfaccia. Il successo viene confermato dopo il salvataggio e gli eventuali controlli d’integrità. Se il collegamento o il servizio d’integrità non sono disponibili, la cattura resta recuperabile e puoi riprovare.

In alto nel pannello, usa **Text**, **HTML** o **PDF** e seleziona **Full text** o **Abstract**. Prima di usare **PDF**, apri il documento nel browser o in un visualizzatore incorporato. Se lo scarichi da Chrome mentre il pannello è aperto, compare il nome del file. Controlla i campi bibliografici e conferma per salvare insieme PDF e metadati. Per allegare altri file locali, usa la Libreria di Callimachus. Il pulsante con il sole o la luna accanto al logo cambia il tema.

Quando scegli **PDF**, il pannello recupera anche i metadati esposti dal visualizzatore. Se la pagina dell’articolo già letta dal pannello dichiara esattamente quel PDF, l’estensione può riprendere la bibliografia e le modifiche che hai fatto.

Il pannello controlla la Libreria dopo aver letto i metadati. Se trova una corrispondenza, mostra il titolo, il primo autore, l’anno e il contenuto disponibile. Se è presente solo l’abstract o la scheda bibliografica, scegli **Add full text**. Se è già presente il testo integrale, premi **Replace full text**. L’abstract resta disponibile e le analisi precedenti conservano le prove originali.

Il pannello legge i metadati della pagina su cui lo apri. Per una nuova scheda o una nuova pagina nella stessa scheda, premi **Retrieve metadata**. Quando torni a una scheda ritrovi le modifiche della sua pagina corrente. Visitando un’altra pagina nella stessa scheda sostituisci la bozza.

Dopo aver confermato un PDF puoi cambiare scheda e confermare una seconda acquisizione in Libreria. Ogni salvataggio usa il PDF e i metadati che hai confermato nella sua pagina. Torna a quella scheda per vedere l’esito.

In Fetch assistito la citazione originale appare in alto, in sola lettura. I pulsanti di acquisizione recuperano i metadati quando servono. Se Callimachus ha già identificato la fonte e ha incontrato un challenge dell’editore, mostra subito i dati risolti nella pagina aperta per la richiesta. Premi **Use this capture** per inviare la fonte. Il desktop controlla il file prima di metterlo in coda. Puoi aprire più fonti e confermarle in qualsiasi ordine perché ogni scheda conserva la sua richiesta.

I campi principali si adattano al tipo di documento. Per un libro includono editore, edizione e ISBN, quando disponibili. Per una pagina web includono il sito, l’URL e la data locale di ultima consultazione.

Estensione e desktop mostrano stati distinti. **Pending** indica che la richiesta attende una fonte. **Staged** indica che il file ha superato il controllo del desktop ed è pronto per **Continua**. **Answered** indica che la fonte è stata inviata a Fetch. **Applied** indica che Fetch l’ha registrata per quella richiesta.

Callimachus conserva il file catturato finché attende te o una richiesta aperta. Trenta giorni dopo che una cattura è stata salvata in Libreria o applicata a una run, la copia nella coda delle catture viene eliminata, purché la Libreria o la cartella della run contenga ancora lo stesso file; altrimenti resta. Il file di una cattura che hai scartato o sostituito, o che l'app ha rifiutato di sua iniziativa, viene eliminato trenta giorni dopo, una volta chiusa la sua richiesta, che ne esista o no un'altra copia, quindi cattura di nuovo la fonte se ti serve ancora. Un trasferimento non concluso viene rimosso dopo 24 ore. La pulizia avviene quando apri Callimachus e quando Chrome avvia il collegamento, e lo storico delle catture rimane.

Per una decisione d’identità in sospeso, usa la stessa azione **Apri in Chrome** e controlla la fonte mostrata dall’estensione. Scegli **Attest identity** dopo aver verificato le prove. Per lasciare l’identità irrisolta, scegli **Keep unverified** e indica un motivo. Una fonte con identità irrisolta resta esclusa dalla verifica semantica. Completa le decisioni d’identità richieste prima di premere **Continua**.

Se un PDF è in attesa di OCR, premi **Esegui OCR** per estrarne il testo. Puoi anche scegliere **Continua / salta i rimanenti** (**Procedi / salta Fetch e OCR** finché un PDF attende l’OCR) per continuare con le fonti disponibili dopo aver risolto le decisioni d’identità richieste. I recuperi saltati saranno registrati; le identità irrisolte restano indisponibili per la verifica semantica e un PDF senza testo OCR non potrà essere valutato in base al testo integrale. I file restano conservati; l’app non inventa il testo mancante.
