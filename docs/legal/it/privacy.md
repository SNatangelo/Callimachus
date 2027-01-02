# Privacy e IA in Callimachus

Aggiornamento: 22 dicembre 2026. Responsabile del progetto: Stefano Natangelo.

## Uso dei dati

Callimachus elabora i documenti che scegli per verificare le citazioni.
Estrazione e OCR incluso avvengono sul computer. Avviare o riprendere un'analisi
autorizza le operazioni online configurate descritte qui. Anche i comandi della
Console possono utilizzare servizi esterni: leggi queste informazioni prima di usarli.

- Risoluzione e recupero inviano query bibliografiche, titoli, autori,
  identificatori e metadati delle richieste a registri scientifici, archivi ed
  editori. I servizi ricevono l'indirizzo IP e possono ricevere l'email di contatto
  configurata per identificare le richieste. Le credenziali autenticano le
  richieste ai rispettivi servizi. Il controllo delle chiavi può contattarli
  all'avvio dell'analisi, anche nella modalità di sole referenze.
- Per le referenze il cui autore è un'organizzazione e che non hanno un URL (ad
  esempio i rapporti istituzionali), Resolve può cercare la fonte sul web. La
  query contiene il titolo tra virgolette, il nome dell'autore e l'anno. La
  ricerca usa Tavily o Mojeek, e solo se hai configurato le loro chiavi API;
  senza chiavi non viene fatta alcuna ricerca web. Il primo motore che risponde
  conclude la ricerca; se un motore non può rispondere si passa al successivo.
  Tavily riceve la query nel corpo della richiesta insieme alla chiave; Mojeek
  riceve query e chiave nell'URL della richiesta. Ogni motore riceve anche
  l'indirizzo IP e le intestazioni della richiesta e applica la propria
  informativa. `CITATION_VERIFIER_SEARCH_BACKENDS` può cambiare i motori e il
  loro ordine.
- Solo nella modalità `standard_web`, quando nessun'altra via ha ottenuto il testo
  completo di una fonte, l'app la cerca sul web con Tavily o Mojeek, usando la tua
  chiave API, e scarica le pagine trovate. La ricerca invia titolo, primo autore e
  anno della fonte, non il tuo manoscritto. Dopo Verify l'app cerca allo stesso modo,
  con gli stessi tre dati, pagine di terzi sulle fonti rimaste non lette o il cui
  abstract non ha chiarito la citazione, e apre le pagine trovate; i siti che le
  ospitano ricevono l'indirizzo IP. Per scegliere i passaggi che parlano della fonte,
  i dati bibliografici, le frasi del manoscritto che la citano ed estratti di quelle
  pagine vengono inviati al provider AI configurato per Verify. Quando è un agente AI
  a guidare l'analisi da riga di comando, la ricerca di queste pagine può essere
  chiesta all'agente: la richiesta gli fornisce i dati bibliografici e le frasi che
  citano la fonte, le sue ricerche seguono le regole del fornitore dell'agente, e
  l'app apre ogni pagina segnalata per controllare il passaggio citato.
- Verify invia affermazioni e passaggi delle fonti nei prompt ai modelli e ai
  backend selezionati. Possono contenere dati personali presenti nei documenti.
  I backend possono essere API remote, CLI esterne autenticate o server
  configurati dall'utente. Sono supportate anche LLM locali: se modello e server
  di inferenza operano interamente sul computer senza inoltrare richieste, i
  prompt della verifica semantica non vengono inviati a un servizio di modelli
  esterno. Un server locale può comunque inoltrare le richieste. Un backend senza
  chiave non garantisce un'elaborazione locale. Le ricerche bibliografiche e il
  recupero possono contattare servizi online anche con inferenza locale.
- Un passaggio di Verify non segue la selezione dei modelli. Quando più fonti
  sono citate insieme e almeno una sostiene solo una parte dell'affermazione,
  Callimachus può chiedere se la sostengono nel loro insieme. Questo passaggio usa sempre
  Claude Haiku tramite Claude Code sul computer, anche se hai selezionato solo
  altri provider o modelli locali. Se Claude Code è installato e ha effettuato
  l'accesso con il tuo account Claude, invia ad Anthropic la frase con il testo
  che la circonda e i passaggi già selezionati da quelle fonti. Se Claude Code non
  è installato o non ha effettuato l'accesso, questi testi non vengono inviati: il
  passaggio viene saltato, i verdetti sulle singole fonti restano validi e il
  report lo segnala. Nessuna impostazione
  disattiva questo passaggio: per evitarlo, esci dall'account di Claude Code prima
  dell'analisi.
- Il fetch assistito apre siti esterni nel browser fornito dall'utente. Quei siti
  gestiscono cookie, autenticazione e privacy secondo le proprie regole.
  La cattura conserva i materiali che scegli di fornire. La coda delle catture
  elimina la propria copia di un file 30 giorni dopo che hai salvato o applicato
  quella cattura, se la Libreria o la cartella della run contiene ancora lo
  stesso file. Elimina anche il file di una cattura che hai scartato o
  sostituito, o che l'app ha rifiutato di sua iniziativa, 30 giorni dopo, una
  volta chiusa la sua richiesta e se il file conservato è ancora quello
  registrato; non occorre che ne esista un'altra copia. Restano le catture in
  attesa di te e lo storico delle catture. I trasferimenti non conclusi vengono
  rimossi dopo 24 ore.

Conservazione, trasferimenti internazionali, addestramento dei modelli, costi e
requisiti degli account dipendono dal servizio e dagli accordi con esso. Consulta
la sua informativa e l'endpoint prima di abilitarlo. Non inviare materiale
riservato, personale o sensibile senza autorizzazione e i consensi necessari.
Callimachus non vende i documenti né li invia automaticamente al responsabile
del progetto. L'app non include servizi di pubblicità o analisi dell'utilizzo.

## Controllo degli aggiornamenti

Nei pacchetti desktop pubblicati su GitHub (non negli avvii da sorgenti, nel
Microsoft Store o in altri pacchetti) l'app controlla se esiste una versione più
recente una volta a ogni avvio, poco dopo l'apertura della finestra, e di nuovo
quando premi **Verifica aggiornamenti** nella finestra Informazioni. Gli avvii da
sorgenti e le versioni del Microsoft Store non eseguono mai il controllo. La
richiesta è una semplice GET HTTPS a
`https://callimachus.science/app/v1/latest.json`, con timeout di cinque secondi,
senza seguire reindirizzamenti e con risposta limitata a 1 KB. Con il profilo HTTP
predefinito (`browser_like`) invia queste intestazioni:
`User-Agent: Mozilla/5.0 (compatible; Callimachus/<versione>; +https://callimachus.science)`
(`<versione>` è quella installata; l'impostazione `CITATION_VERIFIER_USER_AGENT`
può sostituirlo), `Accept: application/json`,
`Accept-Language: en-US,en;q=0.9,it-IT;q=0.8,it;q=0.7`
(sostituibile con `CITATION_VERIFIER_ACCEPT_LANGUAGE`), `DNT: 1`,
`Cache-Control: no-cache`, `Pragma: no-cache`, `Sec-Fetch-Dest: empty`,
`Sec-Fetch-Mode: cors` e `Sec-Fetch-Site: none`. Non vengono inviati manoscritti,
riferimenti, dati delle analisi, impostazioni, credenziali o email di contatto. Il
sito è ospitato su Cloudflare Pages: Cloudflare e il gestore del sito possono
vedere indirizzo IP, User-Agent, orario e percorso richiesto, come per qualsiasi
richiesta web, e conservare log di accesso secondo le proprie regole. Nessuna impostazione
disattiva il controllo in quei pacchetti. Se il
controllo fallisce, l'app non mostra alcun avviso. Il file ricevuto viene solo
confrontato con la versione installata; nulla viene scaricato o installato.

### Controllo delle versioni delle CLI dei provider

Per ogni CLI di provider installata sul tuo computer (gli strumenti a riga di
comando di Codex, Claude Code e Antigravity che usi per la Giuria), l'app
confronta anche la versione installata, letta eseguendo lo strumento con
`--version`, con l'ultima versione pubblicata dal produttore. Una CLI non
installata non viene mai controllata. La richiesta è un semplice GET HTTPS verso
un indirizzo fisso per ciascun produttore, esattamente su questi host:
`releases.openai.com`, `downloads.claude.ai` e
`antigravity-cli-auto-updater-974169037036.us-central1.run.app`. Ha un limite di
dieci secondi, non segue reindirizzamenti e accetta al massimo 64 KB. Non vengono
inviati dati dell'account, credenziali, cookie, impostazioni o contenuti dei
documenti; l'unica intestazione identificativa è lo stesso `User-Agent` del controllo
precedente, risolto allo stesso modo: contiene la versione installata dell'app
(`Callimachus/<versione>`) e l'impostazione `CITATION_VERIFIER_USER_AGENT` può
sostituirlo. L'indirizzo di Antigravity contiene anche il tuo sistema operativo e
l'architettura della CPU (`/manifests/<os>_<architettura>.json`, ad esempio
`windows_amd64`); gli altri due indirizzi sono uguali per tutti. Il produttore
può vedere indirizzo IP, `User-Agent`, orario e percorso richiesto (quindi, per
Antigravity, sistema operativo e architettura), come per qualsiasi richiesta web,
e conservare log di accesso secondo le proprie regole.

Il controllo avviene in background dopo l'apertura della finestra, al massimo una
volta ogni 24 ore per ciascun provider (prima di contattare il produttore l'app
verifica di poter salvare l'orario del controllo e, se non può, salta il
controllo; l'orario viene registrato quando il produttore ha risposto), e subito quando una CLI segnala di aver
bisogno di un aggiornamento. Se sei offline o la risposta non è valida, l'app non
mostra nulla e riprova al prossimo avvio o dopo 24 ore. Quando esiste una versione
più recente, l'app mostra un avviso con **Aggiorna ora** e **Più tardi**. **Più
tardi** nasconde quella versione per sette giorni. Nulla viene scaricato o
installato finché non fai clic su **Aggiorna ora**, e nessuna impostazione
aggiorna una CLI in automatico. L'aggiornamento vero e proprio è eseguito dallo
strumento del produttore, secondo le sue condizioni. Gli orari degli ultimi
controlli e le versioni rinviate sono salvati in un piccolo file
(`cli_update_checks.json`) nella cartella dei dati locale.

## Archiviazione locale e sicurezza

Configurazione, fonti, testo OCR, prompt, risposte, decisioni, report e log della
Console possono restare nelle cartelle locali. Le installazioni native usano
normalmente `%LOCALAPPDATA%/Callimachus` su Windows (`%USERPROFILE%/Callimachus`
per il pacchetto Microsoft Store, che la disinstallazione non rimuove),
`~/Library/Application Support/Callimachus` su macOS e
`~/.local/share/Callimachus` su Linux; percorsi personalizzati possono sostituire quelli predefiniti. Le cache dei
resolver e le impronte delle credenziali non valide possono essere separate.
Nella guida desktop consulta i capitoli Impostazioni e modelli, Risultati e
cronologia e Avvio rapido.

Le app desktop compilate salvano chiavi API, token, password e la chiave
locale di firma generata nell’app nel vault nativo dell’utente: Gestione
credenziali di Windows, Portachiavi di macOS o Secret Service su Linux. Se il
vault non è disponibile o è bloccato, l’accesso alle credenziali fallisce senza
ripiegare su file in chiaro. Le impostazioni non segrete, inclusi endpoint,
modelli ed email di contatto, usano `settings.conf`; l’inventario predefinito
incluso nell’app è `settings.defaults`, in sola lettura. Un valore non segreto
può comunque essere personale. Restano validi gli override dell’ambiente di
processo e i riferimenti espliciti a file di firma già configurati; client CLI
esterni e browser gestiscono autonomamente accessi e sessioni.

L’esecuzione dai sorgenti continua a usare `.env` o `.env.local`, dove le chiavi
API configurate sono in chiaro. Le app compilate ignorano i vecchi `.env`, senza
migrarli o eliminarli automaticamente: le credenziali vanno configurate
esplicitamente. La mascheratura è solo un controllo di visualizzazione. I backup
delle impostazioni possono includere credenziali e sono cifrati solo scegliendo
la cifratura con password all’esportazione. Callimachus non cifra gli artefatti
delle run o gli export HTML. Il vault non protegge ogni file locale né isola i
segreti dall’applicazione in esecuzione. Vedi
[Guida ai pacchetti desktop (in inglese)](https://github.com/SNatangelo/Callimachus/blob/main/docs/user/en/09-desktop-packages.md#settings-and-credentials-in-20).
Proteggi account, file e backup con i controlli del sistema operativo e la
cifratura del disco. I servizi ordinari usano HTTPS; endpoint personalizzati e strumenti
esterni seguono la propria configurazione. Non usare endpoint remoti non
affidabili o non cifrati per dati sensibili.

## Controlli disponibili

Scegli provider e credenziali in Settings e seleziona le giurie in Analysis.
Senza LLM selezionate una nuova analisi si ferma dopo Resolve e non invia prompt
ai modelli; continua però a usare i servizi bibliografici online. Per revocare
il permesso durante un'analisi premi Stop. Non è possibile richiamare richieste
già inviate. Non avviare o riprendere altre operazioni online finché non desideri
autorizzarle. Rimuovi le credenziali o cambia provider prima delle operazioni
successive. Una run in pausa può conservare la configurazione precedente:
controllala prima di riprenderla.

Consulta History, la cartella della run e la Console per accedere ai dati.
Puoi eliminare run e voci della cache riutilizzabile nell'app; elimina a parte
configurazione, log, cache esterne e backup non più necessari. Non esiste una
scadenza automatica di conservazione. Richiedi direttamente ai provider la
cancellazione dei dati ricevuti. La disinstallazione dipende dal pacchetto e non
elimina registrazioni dei provider o file esportati.

L'export pubblico rimuove il testo non necessario delle fonti, ma conserva
affermazioni, prove, decisioni, informazioni bibliografiche e la sintesi AI, che
è scritta a partire dal manoscritto completo. Controlla dati personali e diritti
di pubblicazione nell'HTML prima di condividerlo.
L'esportazione non pubblica il file.

## Contenuti generati e segnalazioni

Verdetti e spiegazioni delle LLM sono generati dinamicamente e possono essere
sbagliati o inappropriati. I controlli deterministici limitano le prove, ma non
garantiscono correttezza o sicurezza delle spiegazioni. È uno strumento di ricerca,
non una fonte di consulenza medica, legale o professionale.

Usa **Info → Segnala contenuti IA** o
[contatta il responsabile tramite GitHub](https://github.com/SNatangelo/Callimachus/issues/new)
per segnalazioni su contenuti, privacy o problemi dell'app. Si apre un modulo
nel browser: nulla viene inviato automaticamente. Le issue di GitHub sono
pubbliche; condividi solo una descrizione minima anonimizzata, mai chiavi API,
manoscritti riservati o archivi completi delle run. Alle segnalazioni si applica
la privacy di GitHub e serve un account per inviarle. Il responsabile esamina le
segnalazioni e può correggere o disabilitare il comportamento interessato;
i report locali esistenti non vengono modificati da remoto.

