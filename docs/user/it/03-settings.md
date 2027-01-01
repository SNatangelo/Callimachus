# 03 — Impostazioni e modelli

Apri **Impostazioni** per cambiare le preferenze dell’app e consultare le categorie curate: **Generali**, **Servizi bibliografici**, **Acquisizione** e **Integrità del report**. Le credenziali dei provider e la scelta dei modelli si configurano nel selettore delle giurie. I servizi utilizzabili dipendono dall’app e dal tuo account.

Per cambiare lingua, apri **Impostazioni → Generali → Lingua dell'applicazione** e seleziona una lingua. La scelta viene salvata automaticamente; riavvia Callimachus per applicarla al successivo avvio.

## Configura un provider di modelli

Apri il selettore delle giurie da Analisi e scegli un provider. Il relativo modulo mostra le impostazioni del provider. Inserisci i dati che già possiedi e premi **Salva configurazione**. Le impostazioni del provider sono condivise da Jury 1 e Jury 2: salvare le credenziali non assegna i modelli a nessuna delle due giurie. I campi riservati sono mascherati nell’interfaccia; la conservazione dipende da come viene avviato Callimachus, come descritto sotto.

Un provider remoto può richiedere un account, una chiave API, un piano a pagamento o autorizzazioni specifiche. Callimachus non crea account o chiavi: richiedili al provider e controllane condizioni e costi. Il comando di controllo verifica il provider configurato e può contattarlo.

### Configurazione guidata degli account CLI nativi

Nel selettore delle giurie, **ChatGPT** usa Codex CLI, **Claude** usa Claude Code e la scheda rapida **Gemini** usa Antigravity (`agy`). Per Gemini CLI (`gemini`), apri **Altri provider → Gemini CLI**. Il controllo della CLI e dell’account parte automaticamente per le tre schede rapide. Quando disponibile, il catalogo si aggiorna automaticamente. **Rileva modelli** ripete la ricerca senza provare un modello. Cambiare provider non interrompe un controllo in corso e dà priorità alla scheda visibile tra i controlli in attesa.

Il pulsante avvia direttamente l’azione indicata: **Installa CLI**, **Accedi** oppure **Aggiorna CLI**. Dopo l’installazione parte l’accesso, se necessario; dopo l’aggiornamento vengono ricontrollati CLI e account. L’avanzamento compare sul pulsante e la procedura continua anche cambiando schermata o chiudendo il selettore delle giurie. La pagina ufficiale di accesso si apre automaticamente. Quando il provider richiede un codice, una piccola finestra offre **Copia codice** oppure un campo per il codice restituito dal browser. Completi tu l’autenticazione e le conferme richieste dal provider. Se chiudi la finestra del codice, premi **Riprendi accesso** per riaprire la stessa operazione. **Annulla** nella finestra interrompe l’operazione; chiudere Callimachus arresta anche i processi di configurazione avviati dall’app.

Callimachus non crea account né gestisce password o codici di verifica in due passaggi. Installazione e aggiornamento richiedono Internet e possono richiedere autorizzazioni del sistema operativo. La disponibilità dipende da piattaforma, versione della CLI, account e rete; se il percorso ufficiale non è supportato, accedi dal client del provider e ripeti il rilevamento.

Questo accesso è distinto dalla configurazione API. Usa il collegamento al servizio API per impostare chiavi ed endpoint nel relativo modulo; le schede delle CLI native non chiedono una chiave API. L’accesso e il rilevamento non assegnano modelli alle giurie e non dimostrano che siano utilizzabili. Seleziona un modello nella tabella delle giurie, poi premi **Prova modello** per inviare una richiesta esplicita tramite quella CLI. Può consumare una piccola parte della quota e conferma solo quel modello in quel momento; non attesta un abbonamento né garantisce la disponibilità futura. Aprire una scheda, installare, aggiornare e accedere non avviano automaticamente questa prova. Le credenziali CLI e le sessioni browser restano nei rispettivi client nativi e non vengono incluse nell’export o nel backup delle impostazioni API di Callimachus.

Per gli altri provider, la ricerca dei modelli locali resta separata: usa il controllo o il rilevamento del provider dopo averlo installato o avviato. Un provider rilevato ma indicato come non supportato per le giurie non può essere selezionato. Usa **Altri provider** per consultare gli altri servizi supportati.

### Privacy e addestramento dei modelli

Ogni scheda provider, comprese le API, mostra una breve indicazione sull'uso dei
dati per addestramento e un pulsante privacy. **Privacy** apre un
controllo dell'account documentato; **Informativa** o **Guida privacy**
apre la policy o le istruzioni quando non esiste un controllo web diretto. Usa lo
stesso account del provider configurato. Le indicazioni descrivono le regole
pubbliche, senza verificare il tuo consenso attuale. Endpoint personalizzati e
servizi che instradano verso altri modelli possono avere regole diverse. Le
[fonti, condizioni e data di consultazione](../../reference/provider-data-training.md)
sono riportate nel riferimento tecnico.

## Archiviazione e backup delle impostazioni

Le app desktop compilate salvano chiavi API, token e password nel vault nativo:
Gestione credenziali di Windows, Portachiavi di macOS o Secret Service su Linux.
Le impostazioni non segrete, come endpoint, modelli ed email di contatto, usano
`settings.conf` nella cartella dati dell’utente; `settings.defaults` è l’inventario
incluso nell’app in sola lettura. Altre preferenze dell’interfaccia possono usare
file separati. Se l’accesso al vault fallisce, l’app segnala un errore senza
ripiegare su file di credenziali in chiaro.

L’avvio dai sorgenti (`python run.py app`) mantiene il file locale `.env`, incluse
le chiavi API in chiaro. Le app compilate ignorano i vecchi `.env` e non li
migrano o eliminano automaticamente. Reinserisci le credenziali necessarie nel
modulo del provider o in Impostazioni, poi controlla il provider. Gli override
dell’ambiente di processo hanno priorità: rimuovili prima di modificare quel
valore nell’app.

**Copie temporanee**, in Generali, cancella le risposte salvate degli archivi
bibliografici e i testi già estratti dai PDF. La Libreria e le analisi concluse non
vengono toccate; la prossima analisi dura di più.

Export e import delle impostazioni sono espliciti. Un export può contenere
credenziali; la cifratura con password è facoltativa. Copiare solo `settings.conf`
non copia le voci del vault. L’import sostituisce le impostazioni supportate e
nell’app compilata salva i segreti importati nel vault. Accessi dei client CLI
esterni e sessioni browser rimangono gestiti dai rispettivi client. Vedi
[Guida ai pacchetti desktop (in inglese)](https://github.com/SNatangelo/Callimachus/blob/main/docs/user/en/09-desktop-packages.md#settings-and-credentials)
per percorsi dei dati e comportamento delle configurazioni precedenti.

## Assegna i modelli alle giurie

Il selettore mostra il conteggio dei modelli scelti per provider e un riepilogo delle assegnazioni correnti. Assegna i modelli in modo indipendente: scegli uno o più modelli per **Jury 1** e, facoltativamente, un insieme diverso per **Jury 2**. Modificare una giuria non cambia l’altra. La severità di Jury 2 si trova nelle **Opzioni** di Analisi.

Quando avvii o riprendi un’analisi con Verify attivo, Callimachus controlla le impostazioni salvate delle giurie e i requisiti delle CLI che può verificare in anticipo. Se trova un blocco, il messaggio indica quando possibile il modello interessato e cosa correggere. Usa **Prova modello** per verificare che il modello CLI selezionato risponda. Quota, permessi e disponibilità del servizio possono cambiare durante un’analisi. Senza modelli selezionati, una nuova analisi si ferma dopo Resolve.

La sezione **Avanzate** del selettore contiene impostazioni come contesto e ragionamento. Queste impostazioni sono condivise tra le analisi, non separate per modello o giuria.

Se l’app richiede una chiave locale di firma, apri **Impostazioni → Integrità del report** e scegli **Genera chiave di firma**. La chiave locale sigilla i report e non viene mostrata nell’interfaccia. Le app compilate la creano o conservano nel vault del sistema operativo; l’avvio dai sorgenti usa un file di firma. I riferimenti espliciti a file già configurati conservano il loro comportamento. Il sigillo locale non fornisce l’autorità esterna separata necessaria per una run audit-ready.


### macOS: recuperare l’accesso dopo un aggiornamento

Callimachus si apre senza chiedere password del portachiavi durante lo splash. Se
le credenziali API salvate richiedono un’autorizzazione, la finestra principale
propone **Recupera credenziali salvate**. Premi **Conferma** per avviare le richieste
native di macOS, oppure **Annulla** per continuare senza quelle credenziali. In ogni
richiesta nativa, **Consenti sempre** (**Always Allow**) ricorda l’accesso per questa
build; un aggiornamento con firma locale può richiederlo di nuovo. Negare l’accesso
interrompe il recupero e non provoca richieste ripetute in background. Puoi riprovare
dalle impostazioni Generali.

Le API key di uno stesso profilo condividono una sola voce protetta del portachiavi,
insieme alla chiave segreta di firma dei report. Il primo recupero di una vecchia
installazione può richiedere un consenso per ciascuna vecchia voce; gli aggiornamenti
successivi accedono alla voce unica. Scegli **Consenti sempre** per ricordare il
consenso: una nuova build con firma locale può comunque richiederne uno nuovo.
Callimachus elimina soltanto le singole vecchie voci recuperate dopo aver verificato
la copia; conserva quelle negate, modificate o dubbie. Le impostazioni ordinarie
restano fuori dal portachiavi.
