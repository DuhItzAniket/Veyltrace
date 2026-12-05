// Offline Help content (#685, Phase 3, decision 4): bundled with the console, so Help works with no
// server and no network. Plain typed data, rendered by views/Help.tsx with React elements only (no
// markdown parser, no HTML strings). Every statement comes from the repository: README.md,
// docs/13-glossary.md, docs/06-gateway-and-console.md §5, docs/02-architecture.md, docs/guide/,
// SECURITY.md, docs/security/threat-model.md and the console's own views. No benchmark results here.

/** The help topics, in the order the topic list shows them. */
export type TopicId =
  | "getting-started"
  | "cases"
  | "run"
  | "live"
  | "devices"
  | "connection"
  | "import"
  | "search"
  | "settings"
  | "verdict"
  | "evidence"
  | "receipt"
  | "ai-modes"
  | "pairing"
  | "live-mode"
  | "reports"
  | "shortcuts"
  | "privacy"
  | "troubleshooting"
  | "glossary";

/** One piece of running text: plain words, or a code word, a key, a link or the shortcuts list. */
export type Span =
  | string
  | { readonly code: string }
  | { readonly kbd: string }
  | { readonly strong: string }
  /** A page of this console, e.g. "/welcome". */
  | { readonly to: string; readonly text: string }
  /** Another help topic. */
  | { readonly topic: TopicId; readonly text: string }
  /** A web page outside the console (opens in the browser; needs the internet). */
  | { readonly href: string; readonly text: string }
  /** Opens the keyboard shortcuts list (views/Shortcuts.tsx listens for the event). */
  | { readonly action: "shortcuts"; readonly text: string };

export type Inline = readonly Span[];

export type Block =
  | { readonly kind: "p"; readonly text: Inline }
  | { readonly kind: "list"; readonly ordered: boolean; readonly items: readonly Inline[] }
  | { readonly kind: "defs"; readonly items: readonly { readonly term: string; readonly text: Inline }[] }
  | { readonly kind: "tip"; readonly tone: "info" | "warn"; readonly text: Inline };

export interface Section {
  /** A sub-heading; the first section of a topic usually has none. */
  readonly heading?: string;
  readonly blocks: readonly Block[];
}

export interface HelpTopic {
  readonly id: TopicId;
  readonly title: string;
  /** One sentence: shown in the topic list and as a search result's fallback snippet. */
  readonly summary: string;
  /** Words people may search for that the text does not use. */
  readonly keywords: readonly string[];
  readonly sections: readonly Section[];
  readonly related: readonly TopicId[];
  /** The repository file with the full text, for the "full documentation on GitHub" link. */
  readonly docs?: string;
}

/** Where the "full documentation" links point (external and optional; Help never fetches it). */
export const DOCS_BASE = "https://github.com/DuhItzAniket/Veyltrace/blob/main/";

/** The event that opens the keyboard shortcuts list (decision 7; views/Shortcuts.tsx listens). */
export const SHORTCUTS_EVENT = "veyltrace:shortcuts";

// ---------- small builders, so the content below reads as text ----------

const code = (text: string): Span => ({ code: text });
const kbd = (text: string): Span => ({ kbd: text });
const b = (text: string): Span => ({ strong: text });
const page = (to: string, text: string): Span => ({ to, text });
const see = (topic: TopicId, text: string): Span => ({ topic, text });
const web = (href: string, text: string): Span => ({ href, text });
const p = (...text: Span[]): Block => ({ kind: "p", text });
const ul = (...items: Inline[]): Block => ({ kind: "list", ordered: false, items });
const ol = (...items: Inline[]): Block => ({ kind: "list", ordered: true, items });
const dl = (...items: [string, Inline][]): Block => ({
  kind: "defs",
  items: items.map(([term, text]) => ({ term, text })),
});
const tip = (...text: Span[]): Block => ({ kind: "tip", tone: "info", text });
const warn = (...text: Span[]): Block => ({ kind: "tip", tone: "warn", text });

// ---------- the topics ----------

export const TOPICS: readonly HelpTopic[] = [
  {
    id: "getting-started",
    title: "Getting started",
    summary: "What Veyltrace does, the three ways to set it up, and a first run on a sample case.",
    keywords: [
      "start",
      "begin",
      "first",
      "introduction",
      "overview",
      "setup",
      "install",
      "wizard",
      "welcome",
    ],
    docs: "README.md",
    related: ["cases", "verdict", "pairing", "live-mode"],
    sections: [
      {
        blocks: [
          p(
            "Veyltrace looks at the telemetry of a microservice system during an outage (traces, metrics, logs and changes such as deploys) and works out which service caused it. ",
            "Statistical rankers and, if you want, a local AI model ",
            b("propose"),
            " candidates. A fixed set of checks written in code ",
            b("decides"),
            ". Every answer comes with a receipt, so it can be replayed and checked later.",
          ),
          p(
            "When the evidence is not strong enough, Veyltrace says so instead of guessing: see ",
            see("verdict", "What a verdict means"),
            ".",
          ),
        ],
      },
      {
        heading: "Three ways to set it up",
        blocks: [
          dl(
            [
              "PC only (the default)",
              [
                "You use Veyltrace on one computer. The desktop app runs the engine and shows this console. Nothing on the network can reach it, and no token is needed on this computer.",
              ],
            ],
            [
              "PC plus phone",
              [
                "Your computer runs the engine, and your phone app connects to it over HTTPS to follow runs and get alerts, at home or through Tailscale. In the desktop app, turn on ",
                b("Engine > Listen on the local network"),
                ", then pair the phone: see ",
                see("pairing", "Pairing a phone"),
                ".",
              ],
            ],
            [
              "Server with Docker",
              [
                "Veyltrace runs on a server, and you open it from a browser or the phone app. The files are in ",
                code("deploy/docker/"),
                ". Every device pairs with the server and uses its own token.",
              ],
            ],
          ),
          p(
            "The phone app is a client only: it runs no engine and always needs a Veyltrace server to connect to.",
          ),
        ],
      },
      {
        heading: "Your first run",
        blocks: [
          ol(
            [
              "Open ",
              page("/", "Cases"),
              " and choose the ",
              code("synth"),
              " dataset. It holds five small sample cases on a six-service toy system: a CPU hog, a network delay, injected errors, a change that caused a regression, and one with no fault.",
            ],
            ["Choose ", code("AI off"), " and press Run. No AI model is needed."],
            [
              "The run's page opens and shows its progress. When it is done, the first thing you see is the verdict: ",
              see("run", "The run page"),
              " explains every part.",
            ],
          ),
          tip(
            "The setup guide that opens on the first start can be reopened at any time: ",
            page("/welcome", "open the setup guide"),
            ".",
          ),
        ],
      },
    ],
  },
  {
    id: "cases",
    title: "The Cases page",
    summary: "Datasets, the cases in each, and how to start a run with the AI mode you choose.",
    keywords: ["case list", "dataset", "home", "start run", "run button", "synth", "sources"],
    docs: "docs/06-gateway-and-console.md",
    related: ["run", "ai-modes", "import", "search"],
    sections: [
      {
        blocks: [
          p(
            "The Cases page (",
            page("/", "Cases"),
            ") is where you start. A ",
            b("case"),
            " is one incident window from one dataset. Choose a dataset at the top; the page opens on the dataset you chose last on this device. ",
            b("Import telemetry"),
            ", beside the dataset choice, makes a case from your own files.",
          ),
          p("For each case the list shows:"),
          ul(
            ["its id and the system it comes from (the bundled sample cases are marked ", b("Sample"), ");"],
            [
              "which telemetry sources it has (metrics, logs, traces, events), with any missing one marked ",
              b("missing"),
              ";",
            ],
            [
              "each run of it so far, with the run's state, its AI mode and, once done, the verdict word (CONFIRMED, LIKELY, INCONCLUSIVE or NO_FAULT).",
            ],
          ),
        ],
      },
      {
        heading: "Start a run",
        blocks: [
          p(
            "Pick an AI mode next to a case and press Run. The choice starts on your server's default. ",
            code("AI off"),
            " needs no AI model. If the server cannot reach its model, ",
            code("AI record"),
            " reads “(model unreachable)” in the list, and a note under it warns that such a run will fail: see ",
            see("ai-modes", "AI modes"),
            ".",
          ),
          p("The run's own page then opens and shows its progress step by step."),
          tip(
            "Live diagnoses appear under the ",
            code("live"),
            " dataset. To make a case from your own telemetry files, see ",
            see("import", "Importing your own telemetry"),
            ".",
          ),
        ],
      },
    ],
  },
  {
    id: "run",
    title: "The run page",
    summary: "The parts of a finished run, from the verdict at the top to the receipt at the bottom.",
    keywords: ["run view", "result", "sections", "section bar", "progress", "steps", "provenance"],
    docs: "docs/06-gateway-and-console.md",
    related: ["verdict", "evidence", "receipt", "reports"],
    sections: [
      {
        blocks: [
          p(
            "While a run is queued or running, its page lists the 14 steps of the analysis as done, current, failed or pending, and says which step is running.",
          ),
          p(
            "A finished run opens with a section bar that stays under the header (it scrolls sideways on a phone). Its links jump to each part, in this order:",
          ),
          dl(
            [
              "Verdict",
              [
                "The status word, the root cause or leading candidate, the confidence level, the size of the candidate set, and how many mandatory trials passed. See ",
                see("verdict", "What a verdict means"),
                ".",
              ],
            ],
            [
              "Candidates",
              [
                "The candidate set as chips, then the ranked table: each candidate's rank, origin (from the rankers or proposed by the AI), scores, fault class, indicator, and one badge per trial T1 to T10. A badge opens the evidence for that trial.",
              ],
            ],
            [
              "Graph",
              [
                "The dependency graph between services, with the candidate set and the propagation path marked by shape, not only colour. ",
                b("Graph | Table"),
                " switches to a table of the same nodes and edges.",
              ],
            ],
            [
              "Timeline",
              [
                "The signals of the root (or leading candidate), the runner-up and the entry service, with the alert time, the onset, any changes and the analysis windows marked. ",
                b("Chart | Table"),
                " lists the same marks and points.",
              ],
            ],
            [
              "Card",
              [
                "The incident card: a summary, the card's evidence table, why not the others, asks and next steps. You can download it as Markdown, or share or copy it on a phone: see ",
                see("reports", "Reports and export"),
                ".",
              ],
            ],
            [
              "Evidence",
              [
                "Every evidence atom of the run, with filters, and the claim checks. See ",
                see("evidence", "Evidence"),
                ".",
              ],
            ],
            [
              "Receipt",
              [
                "The hashes that pin the run down, and the Replay button. See ",
                see("receipt", "The receipt and replay"),
                ".",
              ],
            ],
          ),
          p(
            "Between the candidates and the graph, the ",
            b("AI provenance"),
            " and ",
            b("Telemetry"),
            " panels show the AI mode, which candidates came from the AI, and which telemetry sources the case had. On a run with AI on, a ",
            b("Proposals"),
            " part before the receipt shows what the AI proposed and what the verifier did with it.",
          ),
          p(
            "Once the run is done, ",
            b("Export report"),
            ", beside its state and AI mode, saves it as Markdown or PDF: see ",
            see("reports", "Reports and export"),
            ". The keys ",
            kbd("j"),
            " and ",
            kbd("k"),
            " move to the next and previous part, and a ",
            b("?"),
            " beside a heading opens its Help topic.",
          ),
        ],
      },
    ],
  },
  {
    id: "live",
    title: "The Live page",
    summary: "What the Live page shows while your own system sends telemetry, and the Diagnose now button.",
    keywords: ["live view", "tiles", "buffer", "watcher", "events", "red", "entry services", "live runs"],
    docs: "docs/guide/live-setup.md",
    related: ["live-mode", "run", "troubleshooting"],
    sections: [
      {
        blocks: [
          p(
            "The ",
            page("/live", "Live"),
            " page shows what your server receives from your own system. It works only when live mode is on: see ",
            see("live-mode", "Live mode"),
            ". When it is off, the page says how to turn it on and still lists earlier live runs.",
          ),
          dl(
            [
              "Tiles",
              [
                "Whether telemetry is arriving and how old the last batch is; how much the buffer holds and the time it spans; the alert watcher's state and checks; and the receiver's request counts.",
              ],
            ],
            [
              "Entry services",
              [
                "Request rate, errors and latency of the services that receive outside traffic. ",
                b("Chart | Table"),
                " switches to a table.",
              ],
            ],
            ["Events", ["Alerts, snapshots and live runs as they happen, read out to screen readers too."]],
            ["Live runs", ["Every live diagnosis, newest first, with a link to its run page."]],
          ),
          p(
            b("Diagnose now…"),
            " opens a short confirmation that says when to click, how many minutes of data the buffer holds, and whether the AI run will fail because the model does not answer. It stays off while the buffer is empty.",
          ),
        ],
      },
    ],
  },
  {
    id: "devices",
    title: "The Devices page",
    summary: "See the phones and browsers paired with your server, make pairing codes, rename and revoke.",
    keywords: ["paired devices", "revoke", "rename", "lost phone", "admin", "pairing code", "qr"],
    docs: "docs/guide/connect-devices.md",
    related: ["pairing", "connection", "privacy"],
    sections: [
      {
        blocks: [
          p(
            "The ",
            page("/devices", "Devices"),
            " page lists every phone and browser paired with this Veyltrace server, with its name and when it was last seen. Each one has its own access token, so you can cut one off without touching the others.",
          ),
          ul(
            [
              b("Make a pairing code"),
              ", under Pair a device, makes a one-time code and its QR code. It shows the code, the server address, the certificate fingerprint and how long the code has left.",
            ],
            [
              b("Revoke"),
              " cuts a device off. It is refused on its very next request, and its alerts stop. To use it again, pair it again.",
            ],
            [
              b("Rename"),
              " changes the name a device is listed under; type the new name and press ",
              b("Save name"),
              ". The device stays paired. Two devices with the same name are told apart by the first characters of their ids.",
            ],
          ),
          p(
            "Only the computer that runs the engine (the desktop app's window, or a browser on that computer) and devices paired as admin may pair, rename and revoke. Other devices see a note that they may not. The Devices card in ",
            page("/settings", "Settings"),
            " lists the same devices with the same Rename and Revoke buttons.",
          ),
          warn(
            "Lost or stolen phone: revoke it at once. The audit log then shows what it did: see ",
            see("privacy", "Privacy and security"),
            ".",
          ),
        ],
      },
    ],
  },
  {
    id: "connection",
    title: "The Connection page",
    summary: "Which Veyltrace server this device uses, and pairing this device with it.",
    keywords: ["server address", "url", "gateway", "token", "scan", "pair this device", "replace token"],
    docs: "docs/guide/connect-devices.md",
    related: ["pairing", "troubleshooting", "settings"],
    sections: [
      {
        blocks: [
          p(
            "The ",
            page("/connection", "Connection"),
            " page says which Veyltrace server this device talks to. Open it from the Connection card in ",
            page("/settings", "Settings"),
            " (",
            b("Change the connection"),
            ", ",
            b("Engine and connection"),
            " in the desktop app, or ",
            b("Connect to a server"),
            " before pairing), or with ",
            b("Open Connection"),
            " in the panel of the header's status chip. The desktop app and a browser opened on the server need nothing here.",
          ),
          ul(
            [
              b("Pair this device"),
              ": tap ",
              b("Scan QR code"),
              " (phone app), or type the server address and the pairing code. The device's name is shown first, and you can change it before you pair.",
            ],
            [
              b("Paste pairing text"),
              ": paste the text of a pairing QR code and press ",
              b("Use pairing text"),
              ", for a browser on another computer.",
            ],
            [
              b("Gateway"),
              ": the server's address. ",
              b("Test connection"),
              " checks the address and the token before anything is saved. The access token is filled in by pairing and never shown: under ",
              b("Advanced: access token"),
              " a saved one reads ",
              b("Token saved"),
              ", with a ",
              b("Replace"),
              " button.",
            ],
          ),
          p(
            "In the phone app this page also has ",
            b("Phone alerts"),
            " (also in Settings): see ",
            see("live-mode", "Live mode"),
            ".",
          ),
          p(
            "The console opens this page by itself when the server refuses this device's token, when no server answers on the phone's first start, or when the server's certificate changed: see ",
            see("troubleshooting", "Troubleshooting"),
            ".",
          ),
        ],
      },
    ],
  },
  {
    id: "import",
    title: "Importing your own telemetry",
    summary: "Make a case from OTLP JSON files that your OpenTelemetry Collector wrote.",
    keywords: ["import", "upload", "otlp", "json", "files", "collector", "file exporter", "own data"],
    docs: "docs/guide/import-telemetry.md",
    related: ["cases", "live-mode", "verdict"],
    sections: [
      {
        blocks: [
          p(
            "Open ",
            page("/import", "Import telemetry"),
            " with the button on the ",
            page("/", "Cases"),
            " page (in the desktop app also ",
            b("File > Import telemetry…"),
            "). The page walks you through five steps:",
          ),
          ol(
            [
              b("What you can import"),
              ": traces, metrics and logs in OTLP/JSON, as the OpenTelemetry Collector's ",
              code("file"),
              " exporter writes them. ",
              b("Example Collector configuration"),
              " shows what to add to your Collector. Export at least a few minutes before the problem; 20 minutes or more is best.",
            ],
            [
              b("Choose the files"),
              ": drop them on the page, or press ",
              b("Choose files…"),
              ". Compressed files are refused; keep the exporter's default JSON format.",
            ],
            [
              b("When did the problem start?"),
              " (optional): the incident time, in this computer's time zone. Left empty, the newest data in the files is used. A name is optional too and only labels the import.",
            ],
            [
              b("Check and import"),
              ": the server checks every file and keeps the 20 minutes before the incident and a few minutes after it as a new case.",
            ],
            [b("Diagnose it"), ": press ", b("Run diagnosis"), " to start a run on the new case."],
          ),
          p(
            "Nothing is written while any file has a problem. Each problem names the file, the line and the reason, so you can fix it and try again. The same files always make the same case; importing them again says so. Imported cases join the ",
            code("live"),
            " dataset on the Cases page, and ",
            b("Your imports"),
            " lists them with their own Run diagnosis button.",
          ),
          p("Importing is done on the computer: the phone apps only list the earlier imports."),
          tip(
            "To diagnose a system while it runs, without exporting files, use live mode: see ",
            see("live-mode", "Live mode"),
            ".",
          ),
        ],
      },
    ],
  },
  {
    id: "search",
    title: "Search",
    summary: "Find a case or a run by its id, dataset, system, status, verdict or root service.",
    keywords: ["find", "lookup", "filter", "query"],
    related: ["cases", "shortcuts"],
    sections: [
      {
        blocks: [
          p(
            "Type in the search box in the header and press Enter, or open the ",
            page("/search", "Search"),
            " page (on a narrow screen the header has only its magnifier button). Search looks through every dataset on your server and finds:",
          ),
          ul(
            ["cases, by id, dataset or system;"],
            [
              "runs, by id, case, dataset, state, AI mode, verdict word (for example INCONCLUSIVE) or root service.",
            ],
          ),
          p(
            "Every word you type must match. Results come in two groups, Cases and Runs, with the matching parts marked. The arrow keys move through the results, and Escape goes back to the box.",
          ),
          p("Press ", kbd("/"), " on any page to jump to the search box."),
          tip(
            "To search these help pages instead, use the search box at the top of ",
            page("/help", "Help"),
            ".",
          ),
        ],
      },
    ],
  },
  {
    id: "settings",
    title: "Settings",
    summary:
      "The server this device uses, appearance, alerts, paired devices, the setup guide, updates and privacy.",
    keywords: [
      "preferences",
      "options",
      "theme",
      "dark",
      "light",
      "appearance",
      "updates",
      "data folder",
      "logs folder",
      "config folder",
      "forget connection",
    ],
    related: ["connection", "privacy", "getting-started", "troubleshooting"],
    sections: [
      {
        blocks: [
          p(
            "Open ",
            page("/settings", "Settings"),
            " from the header (in the desktop app also ",
            b("File > Settings…"),
            " or ",
            kbd("Ctrl+,"),
            "; on a Mac, ",
            b("Veyltrace > Settings…"),
            " or ",
            kbd("⌘,"),
            "). Its cards:",
          ),
          dl(
            [
              "Connection",
              [
                "The server this device uses, and the button to the ",
                see("connection", "Connection page"),
                ".",
              ],
            ],
            ["Appearance", ["Light, dark, or System, which follows your operating system."]],
            [
              "Alerts",
              [
                "On a computer, how to get alerts on your phone. In the phone app, the ",
                b("Phone alerts"),
                " switches: see ",
                see("live-mode", "Live mode"),
                ".",
              ],
            ],
            [
              "Devices",
              [
                "The paired devices, with Rename and Revoke, and a link to the ",
                page("/devices", "Devices"),
                " page to pair a new one.",
              ],
            ],
            ["First-run guide", [b("Open the setup guide again"), " reopens the guide of the first start."]],
            [
              "Updates (desktop app)",
              [
                "This version, whether the automatic check is on, and ",
                b("Check for updates…"),
                ", which opens the Updates window. A build without update signing says “Updates are off in this build”.",
              ],
            ],
            [
              "Privacy",
              [
                "What this device keeps and where. In the desktop app, ",
                b("Open folder"),
                " buttons for the data, settings files and logs folders; in a browser or the phone app, ",
                b("Forget this connection…"),
                ".",
              ],
            ],
            ["About", ["The app's and the server's versions, the licence and links to the documentation."]],
          ),
          p(
            "To restart the engine after you change its configuration, use ",
            b("Engine > Restart engine"),
            " in the desktop app.",
          ),
        ],
      },
    ],
  },
  {
    id: "verdict",
    title: "What a verdict means",
    summary: "CONFIRMED, LIKELY, INCONCLUSIVE and NO_FAULT, the candidate set, confidence and the trials.",
    keywords: [
      "status",
      "confirmed",
      "likely",
      "inconclusive",
      "no fault",
      "no_fault",
      "abstain",
      "abstention",
      "confidence",
      "candidate set",
      "trials",
      "mandatory",
      "uncalibrated",
      "root cause",
      "margin",
    ],
    docs: "docs/02-architecture.md",
    related: ["evidence", "receipt", "ai-modes", "glossary"],
    sections: [
      {
        blocks: [
          p(
            "Every run ends in a verdict with one of four status words. The console shows INCONCLUSIVE and NO_FAULT as prominently as CONFIRMED, and always with a word and a shape, never colour alone.",
          ),
          dl(
            [
              "CONFIRMED",
              [
                "One service is the root cause. The candidate set holds only it, it passed every mandatory trial, and it is clearly ahead: the runner-up's score is at least 30% below its own.",
              ],
            ],
            [
              "LIKELY",
              [
                "The leading service passed every mandatory trial and leads by a smaller margin (the runner-up's score is at least 15% below its own); the candidate set holds at most 3 services.",
              ],
            ],
            [
              "INCONCLUSIVE",
              [
                "No single root cause was established. The page reads “No single root cause established”, labels any leader “leading candidate, not confirmed”, and lists ",
                b("asks"),
                ": the telemetry, trial or context that would settle it.",
              ],
            ],
            [
              "NO_FAULT",
              [
                "Nothing was judged anomalous enough, and no service went silent. The candidate set is empty, and the page says so.",
              ],
            ],
          ),
        ],
      },
      {
        heading: "Why INCONCLUSIVE is an honest answer",
        blocks: [
          p(
            "Declining to name a cause when the evidence does not support one is called ",
            b("abstention"),
            ". It is deliberate: a wrong root cause sends people to fix the wrong service, while an INCONCLUSIVE verdict tells you what to look at and what is missing. No view turns an abstention into a best guess.",
          ),
        ],
      },
      {
        heading: "Confidence: a level, a set and trials, never a probability",
        blocks: [
          ul(
            [b("Level"), ": high (CONFIRMED), medium (LIKELY), low (INCONCLUSIVE with a leader) or none."],
            [
              b("Candidate set"),
              ": the services that cannot be ruled out. When calibrated, it aims to contain the true root cause in at least 90% of cases like the ones it was calibrated on. An empty set is shown as empty.",
            ],
            [
              b("Trials"),
              ": “k of n mandatory trials passed” for the leading service, naming any that did not.",
            ],
          ),
          p("Veyltrace never shows a percentage of certainty, because such numbers are easy to misread."),
        ],
      },
      {
        heading: "The trials",
        blocks: [
          p(
            "A trial is a fixed check, written in code, run on each candidate. Each one passes, fails, or is untestable (with the reason, for example a missing telemetry source). T1 to T4 are mandatory for every candidate; T10 is mandatory for a candidate the AI proposed.",
          ),
          dl(
            ["T1 Origin", ["The candidate has its own anomaly that the services it calls do not explain."]],
            ["T2 Precedence", ["Its anomaly starts no later than those of the services that depend on it."]],
            [
              "T3 Propagation",
              ["The anomalous services upstream of it, up to the entry, are reachable from it."],
            ],
            ["T4 Silence check", ["It is not judged healthy only because a service it calls went silent."]],
            ["T5 Latency accounting", ["Its own time explains enough of the entry's latency increase."]],
            [
              "T6 Change alignment",
              ["A change on it (a deploy, a config change) came shortly before the onset."],
            ],
            ["T7 Peer contrast", ["The affected replica behaves differently from its healthy peers."]],
            [
              "T8 Intervention",
              ["Its anomaly is not explained by its parents in the dependency graph (an independence test)."],
            ],
            [
              "T9 Leave-one-source-out",
              ["It stays among the top candidates when any one telemetry source is dropped."],
            ],
            [
              "T10 Claim checks",
              ["Every claim the AI made about it is true when code evaluates it on the data."],
            ],
          ),
          p(
            "On a run page, the Verdict fields glossary lists the same trials, and each badge in the ranked table opens that trial's evidence.",
          ),
        ],
      },
      {
        heading: "Uncalibrated verdicts",
        blocks: [
          p(
            "A verdict reads ",
            b("Uncalibrated: set = top candidate only; no coverage guarantee"),
            " when no calibration exists for its kind of case. Live verdicts are always uncalibrated: a CONFIRMED live verdict has no measured error rate on live data. See ",
            see("live-mode", "Live mode"),
            " for its other limits.",
          ),
        ],
      },
    ],
  },
  {
    id: "evidence",
    title: "Evidence",
    summary:
      "Evidence atoms, the evidence table, how every number links to its atom, the graph and the timeline.",
    keywords: [
      "atom",
      "evidence atom",
      "evidence table",
      "claim checks",
      "drawer",
      "numbers",
      "graph",
      "timeline",
    ],
    docs: "docs/06-gateway-and-console.md",
    related: ["verdict", "run", "ai-modes"],
    sections: [
      {
        blocks: [
          p(
            "An ",
            b("evidence atom"),
            " is one measured fact about one candidate service: what kind of observation it is, its value, the time window it covers, and references to the telemetry rows it came from. Only code makes atoms, and the same data always gives the same atom ids.",
          ),
          p(
            "Every number in the card, the trials and the summary links to its atom: select it to open a drawer with the atom's row and its references. Numbers that are verdict fields (scores, margin, the set's threshold) link to a one-line definition instead.",
          ),
        ],
      },
      {
        heading: "The evidence table",
        blocks: [
          ul(
            ["Filter by candidate, kind and origin (made by the engine, or a claim check)."],
            [
              "With no candidate chosen, the table shows the candidate set's atoms first, then the other ranked services, then the rest.",
            ],
            ["On a phone, a page starts with 10 rows; Show more adds 10 at a time."],
          ),
          p(
            b("Claim checks"),
            " is a table of every check the AI asked for, evaluated for every candidate, not only the one it favoured. Each cell says yes, no or n/a and opens its atom.",
          ),
        ],
      },
      {
        heading: "The graph and the timeline",
        blocks: [
          p(
            "The ",
            b("graph"),
            " shows which services call which, with anomalous calls drawn thick and dashed, candidate-set members with a double outline and the propagation path filled in. Zoom with the buttons, with Ctrl or ⌘ and the wheel, by pinching, or with + and − on the focused drawing; Fit shows it all.",
          ),
          p(
            "The ",
            b("timeline"),
            " plots the signals that matter on one time axis. It draws nothing the run did not record: the alert, the onset, changes and windows come from the run's files. Both have a table view.",
          ),
        ],
      },
    ],
  },
  {
    id: "receipt",
    title: "The receipt and replay",
    summary: "What the receipt proves, its hashes, and what replaying a verdict checks.",
    keywords: [
      "receipt",
      "replay",
      "hash",
      "sha-256",
      "verify",
      "audit",
      "reproduce",
      "exit code",
      "command line",
      "cli",
    ],
    docs: "docs/02-architecture.md",
    related: ["verdict", "ai-modes", "privacy"],
    sections: [
      {
        blocks: [
          p(
            "Every run writes a ",
            b("receipt"),
            ". It records fingerprints (SHA-256 hashes) of the run's inputs, its configuration, the code version, the AI model file and the AI's recorded answers, together with the hash of the verdict and of the card. If any of these changes, its hash changes too.",
          ),
          p(
            "So the receipt lets anyone check later that a verdict came from exactly these inputs and this code, and was not edited afterwards.",
          ),
          p(
            "The Receipt part of a run page shows the hashes and, for a run with AI on, whether the AI's step-by-step trace is intact (“chain intact”).",
          ),
        ],
      },
      {
        heading: "Replay",
        blocks: [
          p(
            b("Replay"),
            " runs the decision part of the analysis again from the stored files and compares the new hashes with the receipt. The result shows an exit code and what it means:",
          ),
          dl(
            ["ok (0)", ["Reproduced: the verdict, card and AI-trace hashes match the receipt."]],
            ["error (1)", ["The replay could not run to the end."]],
            ["hash_mismatch (2)", ["The verdict hash or the AI trace differs from the receipt."]],
            ["inputs_changed (3)", ["Stored inputs are missing or changed since the run."]],
            ["config (4)", ["The locked configuration is invalid."]],
            ["env_drift (5)", ["Python, library versions or the lock file differ from the run's."]],
            ["narrative_mismatch (6)", ["Only the card's wording differs; the verdict reproduced."]],
          ),
          p(
            "Under the result, “n of n checks passed” opens the list of every check the replay made. On a mismatch it names the first file that differs.",
          ),
          tip(
            "From a checkout, replay on the command line with ",
            code("veyltrace replay runs/<dataset>/<case_id>/<run_id>/receipt.json"),
            " (run it with ",
            code("uv run"),
            "). ",
            code("--full"),
            " also re-reads the raw telemetry and redoes every step.",
          ),
        ],
      },
    ],
  },
  {
    id: "ai-modes",
    title: "AI modes",
    summary: "AI off, record and replay; the AI proposes and the verifier decides; AI is optional.",
    keywords: [
      "ai",
      "llm",
      "model",
      "off",
      "record",
      "replay",
      "cassette",
      "proposals",
      "not verified",
      "rationale",
    ],
    docs: "docs/02-architecture.md",
    related: ["verdict", "evidence", "troubleshooting"],
    sections: [
      {
        blocks: [
          dl(
            [
              "off",
              [
                "No AI model is used. The rankers and the verifier work alone, and the card uses a template. Works on any computer.",
              ],
            ],
            [
              "record",
              [
                "A local AI model reads the evidence, proposes candidates and asks for checks. Every call to it is recorded with the run.",
              ],
            ],
            [
              "replay",
              [
                "The recorded AI answers are read back instead of calling the model, so the verdict hash comes out identical. A call that was not recorded fails.",
              ],
            ],
          ),
        ],
      },
      {
        heading: "The AI proposes, the verifier decides",
        blocks: [
          p(
            "The AI never decides a verdict. What it proposes is data: each check it asks for is run in code, on every candidate, not only its favourite. Only results computed by code move the verdict, and a candidate the AI proposed must also pass its claim checks (trial T10).",
          ),
          p(
            "Text the model wrote is labelled ",
            b("Model rationale, not verified"),
            ". The card's sentences are checked by code: numbers and names are filled in from the evidence, and if the AI's text fails the checks twice, the card uses the template instead.",
          ),
          p(
            "The AI provenance panel of every run shows its AI mode, which candidates came from proposals, and which proposals were rejected and why.",
          ),
        ],
      },
      {
        heading: "AI is optional",
        blocks: [
          p(
            "Everything works with AI off. The model runs on your own computer; Veyltrace talks to a model elsewhere only if you explicitly allow it. If the header says ",
            b("AI model offline (optional)"),
            ", nothing you have set up needs it. See ",
            see("troubleshooting", "Troubleshooting"),
            " if it says ",
            b("AI model offline"),
            " without “optional”.",
          ),
        ],
      },
    ],
  },
  {
    id: "pairing",
    title: "Pairing a phone",
    summary: "Connect a phone with a QR code or a one-time code, check the certificate, rename or revoke it.",
    keywords: [
      "phone",
      "android",
      "iphone",
      "mobile",
      "qr code",
      "scan",
      "pairing code",
      "token",
      "fingerprint",
      "certificate",
      "pin",
      "firewall",
      "wi-fi",
      "tailscale",
      "public network",
    ],
    docs: "docs/guide/connect-devices.md",
    related: ["devices", "connection", "troubleshooting", "privacy"],
    sections: [
      {
        blocks: [
          ol(
            ["Put the computer and the phone on the same Wi-Fi, or on the same Tailscale network."],
            [
              "In the desktop app, choose ",
              b("Engine > Listen on the local network"),
              ". The engine restarts.",
            ],
            [
              "Choose ",
              b("Engine > Pair a phone…"),
              ", or ",
              b("Make a pairing code"),
              " under Pair a device on the ",
              page("/devices", "Devices"),
              " page. It shows a QR code, a code such as ",
              code("ABCDE-FGHJK"),
              ", the address and the certificate's fingerprint.",
            ],
            [
              "In the phone app, open the Connection page: on the first start, ",
              b("Scan or type a pairing code"),
              " in the setup guide opens it; later, Settings > Connection. Tap ",
              b("Scan QR code"),
              ". The app asks for the camera only now. Pair within 5 minutes.",
            ],
          ),
        ],
      },
      {
        heading: "Typing the code instead",
        blocks: [
          p(
            "If the camera does not work, type the address and the code on the phone's Connection page, under Or type it in (dashes, spaces and case do not matter). The phone then shows the server's certificate fingerprint in groups of 4. Compare it, group by group, with the one on the computer, and confirm only if every group matches. If any group differs, cancel: something on the network may be pretending to be your computer.",
          ),
        ],
      },
      {
        heading: "Codes, tokens and the certificate",
        blocks: [
          ul(
            [
              "A pairing code works once, for 5 minutes. The QR code holds the code, the address and the fingerprint, never the token, so a photo of it is useless afterwards.",
            ],
            ["Each device gets its own token when it pairs. The token is never shown on a screen."],
            [
              "The phone accepts only the certificate it paired with. If the server's certificate changes, the phone refuses to connect and asks you to pair again.",
            ],
          ),
        ],
      },
      {
        heading: "Rename and revoke",
        blocks: [
          p(
            "A phone pairs under its model name (for example “Moto g35 5G”), never the name you gave the phone, and you can change it before you pair. Later, ",
            b("Rename"),
            " and ",
            b("Revoke"),
            " on the computer's ",
            page("/devices", "Devices"),
            " page (or in Settings > Devices) change its name or cut it off. A revoked phone stops working at once, and its alerts stop.",
          ),
        ],
      },
      {
        heading: "If the phone cannot connect",
        blocks: [
          ul(
            [
              "Both devices must be on the same Wi-Fi or Tailscale network. Guest networks often keep devices apart.",
            ],
            [
              "On Windows, a firewall window may ask about Python when the engine first listens for other devices. Allow it on ",
              b("Private networks"),
              " only, never Public ones.",
            ],
            [
              "Your home Wi-Fi must be set as a Private network in Windows (Settings > Network & internet > your Wi-Fi > Network profile type). If you blocked Python by mistake, allow it again under Windows Security > Firewall & network protection > Allow an app through firewall.",
            ],
          ),
          p("Veyltrace never changes your firewall for you. These are your choices to make."),
        ],
      },
    ],
  },
  {
    id: "live-mode",
    title: "Live mode",
    summary:
      "Let Veyltrace watch your running system: receiving OTLP, warm-up, Diagnose now, alerts and limits.",
    keywords: [
      "live",
      "otlp",
      "opentelemetry",
      "collector",
      "receiver",
      "buffer",
      "warm-up",
      "20 minutes",
      "diagnose now",
      "watcher",
      "alert",
      "alerts",
      "notification",
      "slo",
      "limits",
    ],
    docs: "docs/guide/live-setup.md",
    related: ["live", "verdict", "import", "troubleshooting"],
    sections: [
      {
        blocks: [
          p(
            "In live mode, your OpenTelemetry Collector sends traces, metrics and logs (OTLP over HTTP) to the server's receiver, which listens on this computer only (",
            code("127.0.0.1:4319"),
            " by default). The server keeps the last 30 minutes in memory. A diagnosis writes a snapshot of that buffer to disk and runs the same analysis as for any other case, so every live verdict can be replayed.",
          ),
          p(
            "Live mode is off by default. The live setup guide has every step and a Collector configuration to paste: ",
            web(`${DOCS_BASE}docs/guide/live-setup.md`, "live setup guide"),
            ".",
          ),
        ],
      },
      {
        heading: "Warm-up: about 20 minutes",
        blocks: [
          p(
            "Every diagnosis compares the incident with a baseline from the 20 minutes before it. So wait until the buffer holds 20 minutes of data; the Live page's buffer tile shows the time it spans. Restarting the engine empties the buffer, and the 20 minutes start again.",
          ),
        ],
      },
      {
        heading: "Diagnose now",
        blocks: [
          p(
            "Click ",
            b("Diagnose now…"),
            " on the ",
            page("/live", "Live"),
            " page when something is wrong now: about 90 seconds to 2 minutes after the problem starts. Earlier, little bad data has arrived; later, the start of the problem falls into the baseline and hides it. Diagnose now cannot look back at an earlier moment.",
          ),
        ],
      },
      {
        heading: "The alert watcher and phone alerts",
        blocks: [
          p(
            "Every 10 seconds the watcher checks the latency and error rate of the entry services. When one breaks its normal range for long enough, it fires an alert, waits 2 minutes for data after it, and starts a diagnosis by itself. The next alert can come 15 minutes later at the earliest.",
          ),
          p(
            "The phone app can notify you when an alert fires and when a live run is done (Settings > Phone alerts in the phone app). On Android, ",
            b("Keep watching with the screen off"),
            " keeps it watching in the background; on iPhone, alerts arrive only while the app is open. Alerts are a convenience, not a pager.",
          ),
        ],
      },
      {
        heading: "Limits: read them before you trust a live verdict",
        blocks: [
          ul(
            [
              b("No calibration."),
              " Live verdicts are uncalibrated: the set is the top candidate only, with no coverage guarantee.",
            ],
            [
              b("No change feed."),
              " Deploys, config changes and flag flips are not evidence in live mode, so the change trial (T6) is always untestable there.",
            ],
            [
              b("Quiet services."),
              " A service needs at least 5 spans in every 10 seconds to have a latency signal, and the watcher judges only the entry services. NO_FAULT means nothing judged was anomalous enough, not that all is well.",
            ],
          ),
          p(
            "Snapshots and runs hold your telemetry (span names, attributes and log text included) on this computer, so treat the data folder as you treat your logs.",
          ),
        ],
      },
    ],
  },
  {
    id: "reports",
    title: "Reports and export",
    summary: "Save a run's report as Markdown or PDF, or share it from the phone.",
    keywords: ["export", "report", "markdown", "pdf", "print", "share", "copy", "download", "card.md"],
    related: ["run", "receipt", "shortcuts"],
    sections: [
      {
        blocks: [
          p(
            "A finished run's page has an ",
            b("Export report"),
            " group beside the run's state and AI mode:",
          ),
          ul(
            [
              b("Markdown"),
              " downloads ",
              code("report-<run>.md"),
              ": the run's incident card with a header that names the case, the run, the verdict and the receipt hashes.",
            ],
            [
              b("PDF"),
              " opens a print-friendly report page. Press ",
              b("Save as PDF"),
              " there and choose “Save as PDF” (or “Microsoft Print to PDF”) as the printer in the print dialog. ",
              b("← Back to the run"),
              " returns.",
            ],
          ),
          p(
            "The phone apps cannot print, so they have no PDF button. There ",
            b("Share report"),
            " opens the phone's share sheet, or ",
            b("Copy report"),
            " copies the Markdown; the console then shows the text so you can see what was copied.",
          ),
          p(
            "The Card part of a run page also has ",
            b("Download card.md"),
            " (",
            b("Share card.md"),
            " or ",
            b("Copy card.md"),
            " on a phone).",
          ),
        ],
      },
    ],
  },
  {
    id: "shortcuts",
    title: "Keyboard shortcuts",
    summary: "Move around the console from the keyboard.",
    keywords: ["keys", "keyboard", "hotkeys", "shortcut", "navigation"],
    related: ["search", "reports"],
    sections: [
      {
        blocks: [
          dl(
            ["?", ["Show the list of shortcuts."]],
            ["/", ["Jump to the search box."]],
            ["g then c", ["Go to Cases."]],
            ["g then l", ["Go to Live."]],
            ["g then d", ["Go to Devices."]],
            ["g then i", ["Go to Import."]],
            ["g then h", ["Go to Help."]],
            ["g then s", ["Go to Settings."]],
            ["j", ["Next part of a run (on a run page)."]],
            ["k", ["Previous part of a run (on a run page)."]],
            ["Esc", ["Close a dialog or a panel."]],
          ),
          p(
            "Shortcuts do nothing while you type in a field, or while Ctrl, Alt or ⌘ is held down. Press the second key of “g then …” within about a second and a half.",
          ),
          p({ action: "shortcuts", text: "Show the shortcuts list" }),
          p(
            "Elsewhere: the graph takes the arrow keys, + or =, − and 0 when it has the focus, and “Skip to content” is the first stop of the Tab key on every page.",
          ),
        ],
      },
      {
        heading: "In the desktop app",
        blocks: [
          dl(
            ["Ctrl+,", ["Open Settings (⌘, on a Mac)."]],
            ["Ctrl+R", ["Reload the page (⌘R on a Mac)."]],
            ["Ctrl+Q", ["Quit Veyltrace (⌘Q on a Mac)."]],
          ),
          p("Help > Keyboard shortcuts in the menu bar opens this page."),
        ],
      },
    ],
  },
  {
    id: "privacy",
    title: "Privacy and security",
    summary: "No telemetry by default, what each device stores, the audit log and updates only when you ask.",
    keywords: [
      "privacy",
      "security",
      "data",
      "telemetry",
      "tracking",
      "stored",
      "storage",
      "keystore",
      "audit log",
      "updates",
      "token",
      "localstorage",
    ],
    docs: "SECURITY.md",
    related: ["pairing", "devices", "receipt", "settings"],
    sections: [
      {
        blocks: [
          p(
            b("No telemetry by default."),
            " Veyltrace sends nothing about you or your systems anywhere. The AI model runs on your own computer, and a model elsewhere is used only if you explicitly allow it. The phone app's own code connects only to the server you paired; system parts of the phone (such as Android System WebView and Google Play services) follow the phone's own settings.",
          ),
          p(
            b("Nothing listens on the network until you turn it on."),
            " By default the engine answers only on this computer. Other devices always connect over HTTPS, with their own token.",
          ),
        ],
      },
      {
        heading: "What each device stores",
        blocks: [
          dl(
            [
              "The computer that runs the engine",
              [
                "In its data folder (desktop app: File > Open data folder): the cases and runs with their evidence and receipts, live snapshots, paired devices (only a hash of each token, never the token), the server's certificate and the audit log. Live snapshots and runs hold your telemetry.",
              ],
            ],
            [
              "Each console (browser, desktop or phone app)",
              [
                "In that device's own storage: the server address, the certificate fingerprint it paired with, its token (except in the Android app, below), the theme, the last dataset and page, and whether the setup guide was finished. Settings > Privacy lists them.",
              ],
            ],
            [
              "The phone app",
              [
                "Runs no engine and keeps no runs; it shows what your server holds. On Android, the token is stored encrypted, with a key held in the phone's Android Keystore that cannot be copied off the phone; Connection shows only “Token saved”. On iPhone, the token is in the app's own storage. While phone alerts are on, the alert watcher keeps its own copy of the token in the app's private files.",
              ],
            ],
          ),
        ],
      },
      {
        heading: "The audit log",
        blocks: [
          p(
            "The server writes pairings, refusals, revokes, rate limits and analysis requests to ",
            code("gateway/audit.log"),
            " in its data folder, each line with the time, the event, the address and the device. The lines are chained by hashes, so a check shows a line that was edited, or removed between two kept lines. Copy the log somewhere safe if it matters. It never holds a token or a code.",
          ),
        ],
      },
      {
        heading: "Updates only when you ask",
        blocks: [
          p(
            "The desktop app looks for updates only when you ask. Open the Updates window with ",
            b("Help > Check for updates…"),
            " or ",
            b("Check for updates…"),
            " in Settings > Updates, then press ",
            b("Check now"),
            ". The switch ",
            b("Check for updates when Veyltrace starts"),
            " is off until you turn it on; then the app asks GitHub for the latest version number once per start and sends nothing about you or your data. An update downloads and installs only after you press ",
            b("Install and restart"),
            " and confirm with ",
            b("Install now"),
            ", and its signature is checked first. A build made without the update signing key says “Updates are off in this build” and never checks.",
          ),
        ],
      },
      {
        heading: "Good habits",
        blocks: [
          ul(
            ["Revoke a phone you lost, sold or replaced."],
            ["Never forward the server's port to the internet; use Tailscale to reach it from outside."],
            ["Install only builds from this project's releases, or builds you made yourself."],
          ),
        ],
      },
    ],
  },
  {
    id: "troubleshooting",
    title: "Troubleshooting",
    summary: "What to do when the engine does not start, the server cannot be reached, or a run fails.",
    keywords: [
      "problem",
      "error",
      "not working",
      "fails",
      "broken",
      "can't reach",
      "cannot reach",
      "offline",
      "unreachable",
      "certificate changed",
      "pin mismatch",
      "firewall",
      "ai model offline",
      "failed run",
      "engine",
      "logs",
    ],
    docs: "docs/guide/connect-devices.md",
    related: ["pairing", "connection", "ai-modes", "live-mode"],
    sections: [
      {
        heading: "The engine did not start (desktop app)",
        blocks: [
          p(
            "If the engine stops or never answers, the desktop app shows a window with the reason, the last lines of its log, and buttons to try again, open the logs or quit. Read the reason first, then press Try again. The full log is ",
            code("engine.log"),
            " in the logs folder (File > Open logs folder).",
          ),
        ],
      },
      {
        heading: "“Can't reach your Veyltrace server”",
        blocks: [
          p(
            "This banner means no answer came from the server. Every page keeps the data it last loaded, and the console keeps trying by itself; press ",
            b("Retry"),
            " to try at once. ",
            b("Details"),
            " has the technical reason.",
          ),
          ul(
            ["Check that Veyltrace is running on the computer or server."],
            [
              "On a phone, check that it is on the same Wi-Fi or Tailscale network as the computer, and see the next two answers.",
            ],
            [
              "Check the address on the ",
              page("/connection", "Connection"),
              " page (Settings > Connection, or Open Connection in the header's status panel).",
            ],
          ),
        ],
      },
      {
        heading: "The certificate changed",
        blocks: [
          p(
            "The phone refuses to connect because the server's certificate is not the one it paired with, and nothing was sent. If you know why (the data folder was reset, the files in ",
            code("gateway/tls/"),
            " were deleted, or the Docker volume is new), pair again and revoke the old entry on the Devices page. If you do not know why, do not continue: someone else may be answering at that address.",
          ),
        ],
      },
      {
        heading: "The phone cannot connect",
        blocks: [
          ul(
            ["Same Wi-Fi, or Tailscale on both devices; not a guest network."],
            ["Engine > Listen on the local network is on in the desktop app."],
            [
              "Windows Firewall allows Python on Private networks, and your home Wi-Fi is set as a Private network, not Public.",
            ],
            ["“Wrong, expired or already used”: make a new code. A code works once, for 5 minutes."],
            ["A revoked phone, or one whose app data was cleared, must pair again."],
          ),
          p("Step by step: ", see("pairing", "Pairing a phone"), "."),
        ],
      },
      {
        heading: "AI model offline",
        blocks: [
          p(
            b("AI model offline (optional)"),
            " in grey needs nothing: nothing you have set up uses the model. ",
            b("AI model offline"),
            " in amber means new runs, or live diagnoses, would use AI record and the model does not answer. Run with AI ",
            code("off"),
            " instead, or start your model runtime. The header chip's panel says which setting needs the model.",
          ),
        ],
      },
      {
        heading: "A run failed",
        blocks: [
          p(
            "The run page marks the step that failed and shows the error. If it ran with AI record, try again with AI off: an AI record run fails when the model does not answer. Otherwise the engine's log (desktop app: File > Open logs folder) has the details.",
          ),
        ],
      },
    ],
  },
  {
    id: "glossary",
    title: "Glossary",
    summary: "Short definitions of the words Veyltrace uses.",
    keywords: ["terms", "definitions", "words", "meaning", "dictionary", "vocabulary"],
    docs: "docs/13-glossary.md",
    related: ["verdict", "evidence", "receipt"],
    sections: [
      {
        blocks: [
          dl(
            ["Case", ["One incident window from one dataset, with an opaque id."]],
            ["Run", ["One analysis of a case with one AI mode; it ends in a verdict, a card and a receipt."]],
            ["Entry service", ["A service that receives outside traffic. Alerts are judged there."]],
            ["Evidence atom", ["One measured fact about one candidate, with its value, window and sources."]],
            ["Candidate", ["A service that might be the root cause."]],
            ["Slate", ["The rankers' top candidates (five by default) before the verifier runs its trials."]],
            [
              "Proposal",
              ["What the AI suggests: a candidate, claims and checks to run. Data, never a decision."],
            ],
            ["Claim check", ["A check the AI asked for, evaluated by code for every candidate."]],
            ["Trial", ["One of the fixed checks T1 to T10 run on each candidate: pass, fail or untestable."]],
            [
              "Verdict",
              ["The verifier's answer: status, root (or none), candidate set, confidence and asks."],
            ],
            ["Candidate set", ["The services that cannot be ruled out. Empty for NO_FAULT."]],
            ["Confidence level", ["high, medium, low or none; never a probability."]],
            ["Abstention", ["Declining to name a cause: an INCONCLUSIVE or NO_FAULT verdict."]],
            ["Asks", ["What would settle an inconclusive case: missing telemetry, a trial or context."]],
            ["Incident card", ["The run's written summary, with every number linked to its evidence."]],
            ["Receipt", ["The file of hashes that ties a verdict to its inputs, code and configuration."]],
            ["Replay", ["Re-running the decision from the stored files to check the receipt's hashes."]],
            [
              "Cassette",
              ["The recorded AI calls of a run, which replay reads instead of calling the model."],
            ],
            [
              "Uncalibrated",
              ["No calibration exists for this kind of case: the set is the top candidate only."],
            ],
            ["Onset", ["When the incident started, as estimated from the telemetry."]],
            [
              "Silence",
              ["A signal that drops to zero or disappears; treated as a problem, never as health."],
            ],
            ["Snapshot", ["The live buffer's last minutes, written to disk for a live diagnosis."]],
            ["Pairing", ["Giving a device the server's address and its own token, with a one-time code."]],
            [
              "Certificate fingerprint",
              ["The SHA-256 of the server's certificate, which a paired phone checks."],
            ],
          ),
        ],
      },
    ],
  },
];

/** The topic with this id, if any (deep links may name one that does not exist). */
export function findTopic(id: string | undefined): HelpTopic | undefined {
  return TOPICS.find((t) => t.id === id);
}

/** A span as plain text, for search and for accessible names. */
export function spanText(span: Span): string {
  if (typeof span === "string") return span;
  if ("code" in span) return span.code;
  if ("kbd" in span) return span.kbd;
  if ("strong" in span) return span.strong;
  return span.text;
}

export function inlineText(text: Inline): string {
  return text.map(spanText).join("");
}

/** Every piece of body text of a topic, one string per paragraph, list item, definition or tip. */
export function topicPieces(topic: HelpTopic): string[] {
  const pieces: string[] = [];
  for (const section of topic.sections) {
    if (section.heading !== undefined) pieces.push(section.heading);
    for (const block of section.blocks) {
      switch (block.kind) {
        case "p":
        case "tip":
          pieces.push(inlineText(block.text));
          break;
        case "list":
          for (const item of block.items) pieces.push(inlineText(item));
          break;
        case "defs":
          for (const item of block.items) pieces.push(`${item.term}: ${inlineText(item.text)}`);
          break;
      }
    }
  }
  return pieces;
}

/** Every console route a topic links to (tested against App.tsx's routes). */
export function routeLinks(topics: readonly HelpTopic[] = TOPICS): string[] {
  const found = new Set<string>();
  const visit = (text: Inline) => {
    for (const span of text) if (typeof span !== "string" && "to" in span) found.add(span.to);
  };
  for (const topic of topics)
    for (const section of topic.sections)
      for (const block of section.blocks) {
        if (block.kind === "list") block.items.forEach(visit);
        else if (block.kind === "defs") for (const item of block.items) visit(item.text);
        else visit(block.text);
      }
  return [...found].sort();
}
