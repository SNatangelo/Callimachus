# 06 — Libreria e cache

La **Libreria** conserva le schede bibliografiche, i documenti originali archiviati e i testi parsati riutilizzabili delle fonti. Una scheda può esistere anche senza documenti o testo disponibile. È separata dalla **Cronologia**, che registra analisi e report.

## Aggiungi paper alla Libreria

Scegli **Importa paper**, poi seleziona i file o una cartella. I formati disponibili seguono i lettori di documenti abilitati in Callimachus; il selettore mostra quelli attuali. Callimachus controlla i dettagli locali dei documenti e mostra gli elementi in **Verifica importazioni in sospeso**. Le righe verdi sono pronte per il salvataggio; quelle ambra richiedono un controllo dell’identità. Seleziona una riga in sospeso, scegli **Modifica identità…**, correggi i dati e premi **Applica e verifica**. In alternativa, recupera i metadati tramite DOI, PMID, PMCID, ID arXiv o ISBN e controlla che i dati restituiti corrispondano al documento.

Solo le righe verificate possono essere selezionate per **Salva selezionati**. Il solo recupero dei metadati non salva un documento. Il salvataggio controlla il file revisionato e ne registra il testo nella Libreria; il file originale selezionato resta tuo.

## Copia e ripristina la Libreria

Per conservare una copia o trasferire la libreria su un altro computer, scegli **Esporta libreria…**. Il file ZIP contiene i documenti originali archiviati, i testi riutilizzabili attivi e i relativi metadati. Conserva questa copia in una cartella protetta: i documenti nell'archivio non sono cifrati.

Scegli **Importa libreria…** e seleziona una copia esportata da Callimachus. L'importazione controlla l'intero archivio prima di aggiungerne i contenuti, conserva gli elementi esistenti e ignora i duplicati. Puoi importare la stessa copia più volte. I contenuti ripristinati sono registrati come forniti dall'utente, quindi usa una tua copia o un archivio attendibile. Report, credenziali, impostazioni e importazioni ancora in attesa di revisione restano separati.

Durante l'esportazione e l'importazione, i singoli file assenti, incompleti, danneggiati o non leggibili vengono saltati: gli altri elementi validi vengono elaborati. Al termine un avviso riporta il numero degli elementi non elaborati e i dettagli con nomi e motivi. Un contenitore ZIP o un indice della libreria illeggibile impedisce invece l'importazione. Importare una copia può anche ripristinare testi precedentemente eliminati dalla cache.

## Gestisci gli elementi riutilizzabili

Usa il campo di ricerca e il filtro per trovare fonti per titolo, autori, pubblicazione o identificatore. **Elimina selezionate** elimina le schede e i documenti gestiti associati dalla Libreria e ne impedisce il riuso futuro. Le prove già materializzate nei run e i report esistenti vengono conservati.

**Apri libreria dei full text** apre la cartella degli originali archiviati. **Cancella tutti i full text originali** libera lo spazio occupato dagli originali, conservando le schede bibliografiche e i testi parsati: questi ultimi restano utilizzabili nelle analisi successive. I file selezionati originariamente nelle cartelle dell’utente non vengono eliminati. Dal menu contestuale di una fonte puoi aprire i documenti disponibili o copiarne il percorso.

## Importa ed esporta bibliografie

Usa **Importa BibTeX / RIS…** e **Esporta BibTeX / RIS…** per scambiare i metadati. Le voci importate si integrano con le schede esistenti senza duplicare le identità riconosciute. Una bibliografia importata non aggiunge automaticamente full text né abstract validati per la verifica. I metadati importati vengono controllati dal normale resolve prima di acquisire autorità nella pipeline.

Dopo il parse Callimachus cerca identità già verificate nella Libreria. Una corrispondenza univoca può evitare il resolve esterno; senza testo parsato riutilizzabile, il fetch continua a recuperare il documento e verificarne l’identità. I dati recuperati della scheda non riscrivono la citazione parsata.

La presenza di un abstract in cache non impedisce a Callimachus di provare a recuperare il testo integrale in un’analisi successiva, quando possibile. Controlla l’ambito delle prove indicato in ciascun report: un elemento in cache non è necessariamente il testo integrale.

## Carica e cerca librerie grandi

Gli elementi della Libreria vengono caricati in blocchi. Scorri fino in fondo oppure scegli **Mostra altro** per richiedere il blocco successivo. La ricerca e il filtro per disponibilità del testo si applicano a tutti gli elementi archiviati, anche oltre le righe già visualizzate. Una nuova ricerca avvia un nuovo elenco di risultati.
