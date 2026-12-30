# SLATE — Simple Linux Agent Terminal Environment

[English](README.md) | Italiano

La documentazione inglese è la versione di riferimento del progetto.
L'interfaccia del programma usa etichette in inglese, riportate in grassetto
anche in questa guida.

SLATE riunisce progetti, terminali persistenti, modifiche Git/Mercurial, file,
editor e pagine Web in un'unica applicazione GTK 3 per Linux.

È pensato per chi lavora contemporaneamente su più progetti e vuole ritrovare
terminali e strumenti nello stesso posto, senza creare file di stato nelle
directory di lavoro.

## Cosa offre

- un elenco ordinato di progetti e relativi terminali;
- terminali persistenti tramite un server tmux dedicato;
- avvio rapido di Codex, Claude Code o di qualsiasi comando shell;
- stato e operazioni essenziali per repository Git e Mercurial;
- esplorazione dei file con anteprima e azioni contestuali;
- editor GtkSourceView unico con diff modificabili compatti, unificati e
  affiancati, più rendering Markdown e HTML;
- riavvio della GUI senza interrompere le sessioni tmux;
- browser WebKitGTK con modalità normale, incognito e anteprima responsive;
- caricamento su richiesta: all'avvio non vengono aperti terminali, editor o
  pagine Web finché non vengono selezionati.

## Installazione rapida

### Requisiti

SLATE richiede:

- Linux con ambiente desktop e sessione grafica;
- Python 3.11 o successivo con PyGObject;
- GTK 3, GtkSourceView 4, Vte 2.91 e WebKitGTK 4.1;
- tmux 3.x;
- Git per clonare SLATE e gestire repository Git.

#### Debian, Ubuntu e Linux Mint

Su Debian 12 o successivo, Ubuntu 24.04 o successivo e Linux Mint 22 o
successivo, installare i componenti indispensabili con:

```console
sudo apt update
sudo apt install git gir1.2-gtk-3.0 gir1.2-gtksource-4 \
    gir1.2-vte-2.91 gir1.2-webkit2-4.1 python3 python3-cmarkgfm python3-gi tmux
```

#### Fedora

Installare i componenti indispensabili con:

```console
sudo dnf install git gtk3 gtksourceview4 python3 python3-gobject \
    tmux vte291 webkit2gtk4.1
```

#### Arch Linux

Aggiornare il sistema e installare i componenti indispensabili dai repository
ufficiali con:

```console
sudo pacman -Syu --needed git gtk3 gtksourceview4 python python-gobject \
    tmux vte3 webkit2gtk-4.1
```

### Strumenti opzionali

Questi strumenti abilitano funzionalità aggiuntive ma non sono necessari per
avviare SLATE. Su Debian, Ubuntu e Linux Mint, installarli con:

```console
sudo apt install meld mercurial ripgrep tortoisehg xdg-utils
```

Su Fedora, installarli con:

```console
sudo dnf install meld mercurial ripgrep tortoisehg xdg-utils
```

Su Arch Linux, installare quelli disponibili nei repository ufficiali con:

```console
sudo pacman -S --needed meld mercurial ripgrep xdg-utils
```

TortoiseHg è disponibile separatamente nell'Arch User Repository (AUR).

| Strumento     | Funzionalità                                        |
| ------------- | --------------------------------------------------- |
| Meld          | Confronti grafici                                   |
| Mercurial     | Repository Mercurial                                |
| TortoiseHg    | Interfaccia TortoiseHg per repository Mercurial     |
| ripgrep       | Ricerca nel contenuto dei file                      |
| `xdg-open`    | Apertura con l'applicazione desktop predefinita     |

Il pulsante **Codex** richiede la
[Codex CLI](https://learn.chatgpt.com/docs/codex/cli), già installata e
autenticata.

Il pulsante **Claude Code** richiede [Claude Code](https://code.claude.com/docs/en/overview), già installato e autenticato.

Entrambe le integrazioni sono opzionali; le altre funzioni di SLATE restano utilizzabili senza di esse.

### Clone e avvio

```console
git clone https://github.com/badpenguin/slate.git
cd slate
./run-slate
```

Non è necessario eseguire `pip install`: il checkout contiene il codice Python
dell'applicazione e le librerie GTK provengono dai pacchetti di sistema.

## Primo utilizzo

1. Premere **New Project** e scegliere una directory esistente.
2. Selezionare il progetto nella colonna sinistra.
3. Premere **New Terminal** per creare il primo terminale del progetto.
4. Usare **Codex** per aprire `codex resume` oppure **Execute** per avviare e
   memorizzare un comando personalizzato.

SLATE associa ogni terminale al progetto selezionato. Passare a un altro
progetto non interrompe i processi e, tornando indietro, viene riutilizzato lo
stesso terminale.

## Interfaccia

La finestra è divisa in tre colonne:

1. **Projects**: progetti, terminali, editor e pagine Web aperte.
2. **Workspace**: terminale, editor o browser selezionato.
3. **Revisions/Files**: modifiche dei repository oppure albero dei file.

```text
New Project | New Terminal | Execute ▾ | Codex | Claude Code | Open URL | Incognito
┌────────────────────────┬──────────────────────────────────────────┬────────────────────────────┐
│ PROJECTS               │ WORKSPACE                                │ CHANGES | FILES            │
├────────────────────────┼──────────────────────────────────────────┼────────────────────────────┤
│ ▾ demo-project         │ $ npm run dev                            │ Git · main                 │
│   terminal-1           │ Starting the development server...       │                            │
│   codex-1              │                                          │ Modified                   │
│   src/app.py           │ The selected terminal, editor, or        │   [×] src/app.py           │
│   Web Page             │ browser occupies this column.            │                            │
│                        │                                          │ New                        │
│ ▸ second-project       │ Switching items does not interrupt       │   [ ] tests/test_app.py    │
│                        │ processes in other terminals.            │                            │
│                        │                                          │ Commit message             │
│                        │                                          │ [Select all] [Commit]      │
└────────────────────────┴──────────────────────────────────────────┴────────────────────────────┘
```

Il progetto attivo conserva separatamente terminali, file aperti e pagine Web.
Le dimensioni del testo di Revisions, Files ed Editor sono regolabili da
**Settings**.

In **Settings → Terminal** puoi mostrare la barra di stato tmux e scegliere **Background color**.

Il colore si applica subito a tutti i terminali aperti e viene salvato per quelli futuri.

**Reset** ripristina lo sfondo originale di VTE senza cambiare il testo o la palette ANSI.

Quando il focus è nella barra laterale dei progetti, premi `Ctrl+W` per chiudere il file o la pagina Web selezionata.

**Settings → Editor** permette di scegliere un font monospaziato installato
e la sua dimensione, oltre al tema sintattico, al colore del testo normale e
agli sfondi delle righe aggiunte e rimosse. Il selettore esclude i font
proporzionali; se il font scelto non è disponibile, viene usato il monospace
di sistema. Font e dimensione valgono per tutte le viste del codice e la preview.

L'anteprima contiene 15 righe di codice evidenziato, con righe aggiunte e rimosse,
e si aggiorna con le scelte. Il colore del testo normale non modifica quelli
della sintassi, che seguono il tema selezionato. **Reset colors and theme**
ripristina colori e tema automatici, conservando font e dimensione. Le preferenze
sono globali e vengono ricordate per i documenti esistenti e futuri.

**IntelliJ Light (PhpStorm)** è incluso in SLATE e non richiede installazione
separata. Altri temi XML compatibili con GtkSourceView 4 possono essere copiati
in `~/.local/share/gtksourceview-4/styles/`; riavviare SLATE per trovarli nel
selettore dei temi.

Il menu **More actions** include **Restart** subito prima di **Quit**. Restart
salva lo stato della finestra e riavvia soltanto la GUI, mantenendo tutte le
sessioni tmux, comprese le shell inattive. Per i file non salvati viene ancora
chiesto se salvarli o scartarli; annullando, SLATE resta aperto. Restart non
chiede se mantenere tmux in esecuzione.

### Profili separati

Per screenshot o verifiche manuali, avviare un profilo persistente inizialmente vuoto:

```console
slate --profile screenshots
```

La configurazione predefinita è `~/.config/slate/profiles/screenshots/config.json`.

Il profilo ha identità applicativa, lock, server tmux, cookie e cache del browser propri, quindi può restare aperto insieme
all'istanza personale senza mostrarne i progetti.

Mantiene le impostazioni tra gli avvii e con Restart; non viene copiata la configurazione personale.

I dati del browser sono in `~/.local/share/slate/profiles/screenshots/webkit` e la cache in
`~/.cache/slate/profiles/screenshots/webkit`, rispettando gli override delle corrispondenti directory XDG.

I nomi accettano 1–64 lettere ASCII, cifre, underscore e trattini, iniziando con una lettera o cifra.

Per la diagnostica in primo piano usare `slate --profile screenshots --debug`.

`--agent-debug` resta una modalità temporanea distinta e non si combina con `--profile`.


## Terminali

### Creazione e persistenza

**New Terminal** crea una shell persistente. **Execute** accetta una riga di
comando e assegna automaticamente un nome come `ssh-1` o `npm-1`. **Codex** crea
un terminale `codex-N` e avvia `codex resume`.

**Claude Code** crea un terminale `claude-N` e apre il selettore delle sessioni del progetto con `claude --resume`.

Entrambi i launcher attivano le notifiche tramite terminal bell per la sola invocazione, usando la campanella di SLATE
senza modificare le impostazioni globali degli agenti.

La sezione **Commands** di **Settings** definisce launcher globali riutilizzabili.
Ogni launcher ha una label, un comando shell e un'icona scelta fra quelle
disponibili nel tema GTK corrente. Se esiste almeno un launcher, la piccola
freccia accanto a **Execute** li apre come pulsanti nell'ordine configurato. La
scelta crea un nuovo terminale persistente nel progetto attivo; senza launcher
configurati, la freccia non viene mostrata. I terminali esistenti mantengono
l'icona scelta anche se il launcher viene poi modificato o rimosso.

SLATE ricorda anche il comando associato al terminale. Se la sessione tmux è
ancora attiva, si limita a riagganciarla; se non esiste più, la ricrea alla
prima selezione. Eseguendo `exit`, il terminale concluso viene rimosso
dall'elenco.

Le shell semplici hanno una history separata per ciascun terminale e progetto,
salvata fuori dalla directory di lavoro. La sua identità resta invariata quando
il terminale viene rinominato. Codex, Claude Code e i comandi personalizzati usano invece le
impostazioni di history già previste dalla loro shell.

Un terminale può essere rinominato con **Rename** o `F2`. Quando nel terminale
è attivo Codex o Claude Code, SLATE invia anche `/rename NOME` per rinominare la conversazione.

I riferimenti come `public/file.php:171` si aprono nell'editor interno alla riga indicata con un semplice clic sinistro.

Il menu del tasto destro sul riferimento offre anche **Open file**.

I link vengono risolti nel progetto del terminale; i riferimenti esterni, inclusi i link simbolici verso l'esterno, sono bloccati.


### Scorciatoie

| Azione                   | Scorciatoie                            |
| ------------------------ | -------------------------------------- |
| Copia                    | `Ctrl+Shift+C` oppure `Ctrl+Insert`    |
| Incolla                  | `Ctrl+Shift+V` oppure `Shift+Insert`   |
| Interrompi il processo   | `Ctrl+C`                               |
| Rinomina il terminale    | `F2`                                   |

`Ctrl+C` senza Shift raggiunge sempre il processo nel terminale.

## Revisioni Git e Mercurial

La scheda **Revisions** rileva i repository Git e Mercurial presenti nella
directory del progetto e nelle sue sottodirectory. Lo stato viene aggiornato
automaticamente quando cambiano file o metadati del repository.

Selezionando un file testuale modificato si apre il nuovo editor in modalità
**Compact**, inizialmente in sola lettura. Lo stesso comportamento vale in
**Files**. Le immagini supportate mantengono la propria anteprima, adattata allo
spazio disponibile. I file nuovi mostrano il contenuto corrente; quelli rimossi
mostrano lo storico immutabile del repository; gli spostamenti riconosciuti
appaiono come `origine → destinazione`.

Gli aggiornamenti automatici dello stato hanno un limite di 1.000 voci per
progetto. Al raggiungimento del limite il pannello Revisions di quel progetto
viene bloccato con un messaggio diagnostico. Risolvere manualmente il numero
eccessivo di file, per esempio ignorando quelli generati, poi usare **Scan**
per riprovare. I messaggi diagnostici dello scan sono selezionabili e copiabili.

### Commit e ripristino

- i file tracciati si includono nel commit tramite le checkbox;
- i file nuovi devono essere aggiunti esplicitamente con **Add**;
- **Select all** seleziona tutti i file tracciati;
- il commit diventa disponibile dopo aver scritto il messaggio;
- `Ctrl+Enter` esegue il commit;
- il ripristino e l'eliminazione richiedono conferma.

La vista Git è intenzionalmente simile a quella Mercurial: non separa staged e
unstaged e non esegue automaticamente `git add` prima del commit.

### Operazioni repository

Dal menu contestuale della radice del repository sono disponibili:

- **Verify**;
- **Update**;
- **Publish**;
- **New branch**;
- **Switch branch**;
- **Merge branch**;
- **Merge heads…** (Mercurial);
- **Assign tag**;
- apertura in Meld e, per Mercurial, in TortoiseHg.

Se **Update** segnala più head sullo stesso branch Mercurial, puoi aprire **Merge heads…** e scegliere la head da unire.

Prima del merge assicurati che la copia di lavoro sia pulita e che non ci siano altri merge in corso.

Dopo il merge verifica il risultato e crea il commit manualmente.

SLATE usa soltanto remote e upstream già configurati. Non configura
automaticamente destinazioni, non esegue force push o rebase e non crea commit
automatici durante i merge. Conflitti, divergenze e situazioni ambigue vengono
segnalati e lasciati alla gestione esplicita dell'utente.

Lo stato remoto viene verificato senza dialog una volta alla prima attivazione
del progetto e nuovamente dopo ogni **Scan** manuale. I controlli restano lazy
sul solo progetto attivo, procedono un repository alla volta e non richiedono
mai credenziali; possono soltanto riutilizzare quelle già disponibili nella
cache Git in memoria o in un agente SSH. **Verify** resta disponibile per un
nuovo tentativo esplicito.

Durante **Publish**, Git richiede automaticamente le credenziali necessarie per
un remote HTTPS. SLATE mostra una finestra per utente e password o token e usa i
valori tramite la cache Git esclusivamente in memoria per un massimo di 60 minuti.
Le credenziali non vengono mai scritte nella configurazione di SLATE, nel
repository o in un gestore di credenziali persistente. GitHub richiede un token
personale al posto della password dell'account.

Git worktree e submodule con `.git` in forma di file non sono supportati.

### Azioni rapide sui file

| Azione                                        | Scorciatoia   |
| --------------------------------------------- | ------------- |
| Visualizza con l'applicazione predefinita     | `V`           |
| Modifica nell'editor interno                  | `E`           |
| Aggiungi un file nuovo                        | `A`           |
| Elimina con conferma                          | `Delete`      |
| Uniforma le checkbox dei file evidenziati     | `Space`       |

## File ed editor

La scheda **File** mostra l'albero del progetto. Le directory vengono caricate
su richiesta e mantengono espansione e posizione passando fra progetti.

- **+ File** crea un file;
- il menu contestuale permette di creare directory, rinominare, eliminare e
  aprire un terminale nella posizione scelta;
- **Hidden** mostra i file nascosti;
- **Excluded** mostra i file ignorati dal repository;
- **Expand** apre ricorsivamente l'albero, fermandosi sulle directory escluse
  più pesanti;
- l'icona di refresh o `F5` aggiorna manualmente l'albero dei file.

I metadati `.git`, `.hg` e `.svn` non vengono mai mostrati. Files può esplorare
directory collegate tramite symlink fuori dal progetto e mostrarne i file in
anteprima di sola lettura. Su quei rami esterni sono bloccati modifica, terminali,
azioni contestuali e operazioni mutanti. Alias interni dello stesso file fisico
riutilizzano lo stesso documento editor.

I file di testo UTF-8 sono modificabili indipendentemente dall'estensione,
compresi `.hgignore`, `.gitignore`, `.env` e file senza estensione. Il loader
asincrono rifiuta file binari e file oltre i 5 MiB.

### Un editor, cinque viste

Selezionare un file testuale in Files o Revisions mostra un documento temporaneo
in sola lettura nell'area di lavoro. La sola selezione non aggiunge una scheda
editor in **Projects**. Usare **Edit**, **Edit in SLATE** o `E` per abilitare la
modifica e mantenere il documento nei Projects. Tutte le viste condividono lo
stesso contenuto sorgente, la cronologia undo e il salvataggio.

I pulsanti con icona e testo compaiono in questo ordine:

| Vista              | Contenuto                                                             |
| ------------------ | --------------------------------------------------------------------- |
| **Compact**        | Diff unificato modificabile con tre righe di contesto per modifica.   |
| **Unified**        | Diff modificabile con l'intero file e le righe rimosse.               |
| **Side by side**   | Versione repository a sinistra, file corrente modificabile a destra.  |
| **Editor**         | Sorgente corrente con evidenziazione sintattica e numeri di riga.     |
| **Renderer**       | Rendering Markdown o HTML; disponibile soltanto per questi formati.   |

Nelle viste diff, **Ignore whitespace** è attivo per impostazione predefinita.

Disattivalo per vedere anche le differenze di spaziatura e rientro senza modificare il testo del file.

L'evidenziazione sintattica è disponibile in **Unified** e in entrambe le
colonne di **Side by side**. Le due versioni vengono analizzate separatamente,
così commenti o stringhe rimosse non influenzano il codice corrente. **Compact**
mantiene soltanto i colori del diff.

La sintassi viene aggiornata in modo incrementale e gli aggiornamenti si fermano
quando il documento è nascosto. Le tre viste diff usano sfondi rosso e verde più
vivaci; Unified e Side by side li adattano al tema chiaro o scuro senza coprire
i colori della sintassi.

**Compact** è il default per i file modificati. Quelli senza modifiche si aprono
in Renderer per Markdown/HTML, altrimenti in Editor. I file non tracciati si
aprono in Editor. La modalità scelta appartiene al documento aperto e non viene
salvata tra riavvii. Passare a una modalità diff posiziona la vista sulla prima
differenza; gli aggiornamenti ordinari conservano la navigazione. I pulsanti
modifica precedente/successiva permettono di spostarsi fra i blocchi modificati.

Il doppio clic su un blocco omesso in Compact espande le righe invariate. Le
righe correnti sono modificabili direttamente in ogni modalità diff; le righe
rimosse e lo storico del repository restano in sola lettura. Il salvataggio
scrive soltanto il sorgente corrente, comprese le righe invariate nascoste da
Compact. Il rendering usa un contesto per documenti locali separato, con script
e risorse remote bloccati.

L'editor offre ricerca, annullamento/ripristino e salvataggio atomico. Se il file
cambia anche sul disco, SLATE chiede quale versione mantenere invece di
sovrascriverla automaticamente. Dopo il salvataggio di un file PHP, un controllo
asincrono `php -l` segnala gli errori di sintassi con un dialogo di errore;
il file rimane salvato.

L'editor supporta file testuali UTF-8 e non conserva bozze dei contenuti non
salvati.

### Ricerca nel progetto

Il pulsante **Project Search** o `Ctrl+Shift+F` apre una ricerca nel contenuto dei file
del progetto attivo. La ricerca parte automaticamente da quattro caratteri,
usa un confronto letterale smart-case e rispetta file ignorati, directory
escluse e limite testuale di 5 MiB.

La lista mostra a sinistra il testo corrispondente e a destra il percorso con
numero di riga; spostando la selezione, l'anteprima read-only centra la riga nel relativo contesto. Sono
mostrati al massimo 100 risultati. Dal menu contestuale o con `V`, `E` e `D`
è possibile rispettivamente aprire il file con l'applicazione desktop,
modificarlo in SLATE o visualizzarne la patch disponibile in Meld. `Esc` chiude
la ricerca.

Se `rg` non è installato, SLATE continua ad avviarsi normalmente e disabilita
soltanto questa funzione.

## Browser

**Open URL** aggiunge una pagina Web al progetto. Le pagine normali mantengono
URL, titolo e posizione e vengono caricate soltanto alla prima selezione.

**Incognito** crea un contesto effimero e isolato per ogni pagina. SLATE ricorda
la presenza della scheda e l'ultimo URL, ma elimina cookie e storage anonimi; al
riavvio viene creato un nuovo contesto incognito.

Il menu **Responsive** centra la pagina dentro dimensioni predefinite e la
riduce quando non entra nello spazio disponibile. Non emula touch, DPR o
user-agent. `F12` o `Ctrl+Shift+I` aprono gli strumenti di sviluppo WebKit.

| Azione                           | Scorciatoia                   |
| -------------------------------- | ----------------------------- |
| Attiva la barra URL              | `Ctrl+L`                      |
| Indietro/Avanti                  | `Alt+←` / `Alt+→`             |
| Ricarica                         | `Ctrl+R` oppure `F5`          |
| Interrompi                       | `Esc`                         |
| Chiudi la pagina                 | `Ctrl+W`                      |
| Apri gli strumenti di sviluppo   | `F12` oppure `Ctrl+Shift+I`   |

## Dati e sessioni tmux

La configurazione è salvata in:

```text
~/.config/slate/config.json
```

SLATE non scrive configurazioni, cache o file di stato nelle directory dei
progetti.

Le pagine Web normali condividono il profilo presente in:

```text
$XDG_DATA_HOME/slate/webkit
$XDG_CACHE_HOME/slate/webkit
```

I terminali usano esclusivamente il server `tmux -L slate`, separato dal server
tmux personale. Le sessioni sopravvivono a un crash della GUI, ma non a un
riavvio o a un logout che termini i processi utente.

Le sessioni ancora attive possono essere elencate e raggiunte manualmente:

```console
tmux -L slate list-sessions
tmux -L slate attach-session -t NOME_SESSIONE
```

Per scollegarsi da tmux senza terminare la sessione, premere `Ctrl+B` e poi `D`.

Sui sistemi configurati con `KillUserProcesses=yes`, la persistenza oltre il
logout può richiedere:

```console
loginctl enable-linger "$USER"
```

Valutare questa impostazione consapevolmente perché riguarda l'intera sessione
utente, non soltanto SLATE.

## Diagnostica

Usa `slate -h` o `slate --help` per vedere le opzioni disponibili senza avviare la finestra.

Se SLATE si chiude aprendo un Markdown, un HTML o il browser e la console segnala `EGL_NOT_INITIALIZED`,
riavvia SLATE con `slate --disable-gpu`.

L’opzione disattiva il rendering DMA-BUF e il compositing accelerato di WebKit per questo avvio.

Per vedere anche i messaggi in console dalla cartella dei sorgenti, usa `./run-slate --debug --disable-gpu`.

Per mantenere SLATE collegato al terminale e visualizzare errori e traceback:

```console
./run-slate --debug
```

La modalità debug usa configurazione e sessioni di produzione. Può inoltre
stampare URL completi: controllare l'output prima di condividerlo perché query e
frammenti possono contenere token o altri dati sensibili.

Per avviare un'istanza isolata con configurazione, ID applicazione e socket tmux
temporanei:

```console
./run-slate --agent-debug
```

Un secondo avvio normale non crea una nuova finestra: presenta l'istanza già
attiva.

## Test

La suite automatica non apre finestre GTK:

```console
./tests/run-final-checks.sh
```

La verifica manuale dell'interfaccia resta separata perché il window manager
può assegnare brevemente il focus a una finestra di test.

## Segnalazioni e contributi

Bug e proposte possono essere aperti nelle
[issue di GitHub](https://github.com/badpenguin/slate/issues). Indicare la
distribuzione Linux, la versione di SLATE, i passaggi per riprodurre il problema
e gli eventuali messaggi di diagnostica dopo aver rimosso dati sensibili.

## Licenza

- **SLATE** è software libero distribuito secondo i termini della GNU General
  Public License, versione 2 o, a scelta, una versione successiva. Il testo
  completo è disponibile nel file [`LICENSE`](LICENSE).
- Il **logomark Git** è opera di Jason Long ed è distribuito con licenza
  [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
- Il logo **“droplets” di Mercurial** è opera di Cali Mastny e Matt Mackall ed è
  distribuito con licenza GPLv2+.
- L'icona **Incognito** è un disegno originale di SLATE distribuito con licenza
  GPLv2+.
- Il pulsante **Codex** usa il Blossom in scala di grigi per identificare il
  servizio OpenAI che avvia; OpenAI e i relativi elementi grafici sono marchi
  di OpenAI.
- **Git e il logo Git** sono marchi registrati o marchi di Software Freedom
  Conservancy, Inc., organizzazione che ospita il progetto Git.
