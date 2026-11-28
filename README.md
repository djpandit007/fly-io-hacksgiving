# Fine Print

Everyone has an uncle who reads the terms and conditions. This one lives on a [Fly.io Sprite](https://sprites.dev):
it watches the terms of service you agree to and tells you on Telegram when one changes in a way that matters.

Demo video: to be added

<!-- OWNER: put a screenshot of the Agreed Wrapped card at docs/demo/wrapped.png and replace this comment
with: ![An Agreed Wrapped card](docs/demo/wrapped.png) -->

Built for [Fly.io Hacksgiving](https://fly.io/hacksgiving), Nov 23–29, 2026. MIT licensed.

## For judges

The join link is in our submission notes. Open it in Telegram and press Start; then try three things.

1. **See a real alert.** Tap `🎬 See a real alert`. It opens a change a real company made to its terms, as
   a full card: what changed in plain English, who it favours, and buttons for `🔍 What changed` (the
   exact words, removed and added) and `🔬 How I checked` (where the old text came from, and Jev's typed
   answers). It adds that service to your watchlist; `🗑 Unwatch <Service>` on the card undoes it.
2. **Tell it what you use.** `/watch spotify`, or any service by name, domain or link. For a service in
   the census it first says what its terms say today, then reads a year of past versions and sums up
   the material changes. `🔎 Open a change` lists the ten newest and opens any of them as a full card.
   `/radar` shows how common each red flag is across about 80 popular services.
3. **Send it a contract.** A lease, a job offer or a freelance contract (or an app's terms), as a PDF, a
   link or a screenshot. You get a verdict card with red flags and the clauses behind them. Set
   `/jurisdiction` (for example `US-CA`) for local consumer-law notes. For a personal contract with red
   flags, tap `📝 Generate Redline Kit` within 10 minutes: it builds a tracked-changes `.docx`, an annotated
   PDF and a negotiation email on a separate Sprite, which tells you what it is doing as it goes.

Nothing is sent on your behalf unless you tap `✅ Approve & Send` on a draft opt-out notice; a redline kit
is only delivered to you. A shared bot has daily limits for everyone but its owner: 5 new services, 15
documents or links, 30 questions and 200 messages and taps. Everyone, the owner included, gets 5 redline
kits and 10 link checks that need the Scout a day. Limits reset at midnight UTC. Services someone already
watches stay instant.

## What it does

| Loop | How |
|---|---|
| **Terms watch** (daily) | Fetch each watched terms page → normalise → section diff against the last snapshot → Jev judges each changed section → material ones get a plain-English summary, sent to every member who watches that service |
| **History on day one** | A newly watched service is backfilled with a year of versions from Open Terms Archive or the Wayback Machine; the next member to watch it gets that history instantly |
| **Show the work** | Every change card has `🔍 What changed` (a word-by-word diff) and `🔬 How I checked` (the source of the old text and Jev's answers); `🔎 Open a change` on a `/watch` reply lists the ten newest material changes of the past year and opens any of them |
| **Census** | The owner grades about 80 popular services' terms and privacy policies against the red flags, with Jev; `/radar` shows how common each flag is, and the 📊 line on change and verdict cards says how severe a clause is next to comparable public clauses |
| **Before you agree** | Send a link, PDF or screenshot → red-flag card (auto-renewal, arbitration, data sharing…) with the ToS;DR community grade |
| **Deadline ledger** | Opt-out windows from changes, plus deadlines LlamaExtract pulls from your own documents (lease, offer letter) → your private calendar feed and nudges 3 days ahead |
| **Counter-measures** | An opt-out notice drafted for a change that offers one, sent only after you tap `✅ Approve & Send`; a redline kit for a contract you send |
| **Email intake** | Forward "we updated our terms" emails, receipts and contracts to the shared inbox → verdicts in Telegram and by email |
| **Agreed Wrapped** | Your year of accepted terms, as an image card and a written dissent |
| **Ask about your terms** | `/ask can Spotify raise my price?` (or just type the question) → a short answer from the terms you watch, with the clauses quoted word for word and checked against the stored text; says so when your terms don't cover it |

**Judged once, shared by everyone:** terms are public and identical for all members, so each service is
fetched, diffed and judged once and the result fans out to every watcher. Cost grows with the number of
distinct services, not members.

## Who does what

| Provider | Its one job | How the Sprite reaches it |
|---|---|---|
| **TypeSafe's Jev** (`jev-1.14`) | Judging changes and red flags, as typed answers: is a change material (Noul), its category and who it favours (Choice), how much it matters (Score), whether there is an opt-out (Noul); whether a contract or the census has each red flag | Served by OpenCode, through a Custom API connector |
| **OpenCode's chat models** | Writing: plain-language summaries, verdict cards, `/watch` overviews, the Wrapped dissent (`deepseek-v4.1-flash`); `/ask`'s researcher and writer agents, and a verifier on another model (`glm-5.3-flash`) that rejects claims the quoted clauses don't state; reading an opt-out instruction from a clause; the redline kit's two counsel passes, run on the Advocate | The same OpenCode Custom API connector |
| **Pinecone** | Embeddings and clause memory: "you already accepted similar wording from Spotify and Uber", limited to *your* services; the census clauses and the 📊 benchmark line | Pinecone connector |
| **AgentMail** | The shared inbox members forward mail to, email replies, and opt-outs a member approved | AgentMail connector; the Advocate has its own, send only |
| **Exa** | Finds a service's terms page from a name (`/watch notion`) and reads pages that block scrapers | Exa connector |
| **LlamaParse / LlamaExtract** | PDFs, scans, screenshots and attachments → per-page Markdown; dated obligations with page citations | Custom API connector to LlamaCloud |

Without a key or connector, the Gateway also reads public sources: ToS;DR for community grades, and
Open Terms Archive and the Wayback Machine for past versions. It drives the worker Sprites through the
Sprites API with a token, because the connector gateway refuses a connector whose base is the Sprites
API itself.

Code owns the workflow; models answer narrow questions. Every external response is validated with
Pydantic at the boundary, so an API change fails loudly instead of silently mis-judging.

## How it is built

Fine Print is three Sprites. The Gateway is the bot. The Scout reads pages that will not load plainly,
in headless Chromium, and has no connectors. The Advocate builds redline kits and sends opt-outs a
member approved, with only a send-only mail connector and a chat-completions-only model connector.

```mermaid
flowchart LR
    TG[Telegram members] --> GW
    EM[Forwarded email] --> AM
    AM[AgentMail] --> GW
    CRON[GitHub Actions daily tick] --> GW
    subgraph GWS [Gateway Sprite]
        GW[FastAPI bot and SQLite]
    end
    GW --> OC[OpenCode with Jev and chat models]
    GW --> PC[Pinecone clause memory]
    GW --> EXA[Exa search and page reads]
    GW --> LP[LlamaParse documents]
    GW --> AM
    GW -- Sprites API --> SC
    GW -- Sprites API --> AD
    subgraph SCS [Scout Sprite with no connectors]
        SC[Headless Chromium reads one page]
    end
    subgraph ADS [Advocate Sprite]
        AD[Redline kits and approved opt-outs]
    end
    AD --> AMS[AgentMail send only]
    AD --> OCS[OpenCode chat completions only]
```

Each worker runs one job at a time, and every job goes the same way:

```mermaid
sequenceDiagram
    participant G as Gateway
    participant W as Worker Sprite
    G->>W: Lock DNS egress to the hosts this job needs
    G->>W: Run the runner script with the job as JSON
    W-->>G: The result
    G->>W: Close egress
    G->>W: Restore the clean base checkpoint
    Note over G,W: The restore runs even when the job fails. It takes about 15 s warm and 48 s cold.
```

A worker whose clean-up failed is quarantined: no job runs on it until a restore succeeds. The progress
bubble in Telegram shows each step as it happens.

## Sharing Fine Print

- **Owner:** you. Claim the bot once with `/start <FP_OWNER_CLAIM_CODE>` (or fix it with `FP_OWNER_CHAT_ID`).
- **Members:** share the join link `https://t.me/<your_bot>?start=<FP_JOIN_CODE>`: opening it and
  pressing Start joins in one tap. Sending `/start <FP_JOIN_CODE>` to the bot works too. Put the link in
  your submission or send it to colleagues.
- **Email-only members:** someone without Telegram emails the shared inbox with the join code in the
  subject, and gets verdicts back by email.
- **Limits:** at most 50 members, the owner included. Every member but the owner has daily limits (5 new
  services, 15 documents or links, 30 questions, 200 messages and taps), and everyone, the owner included,
  has 5 redline kits and 10 Scout link checks a day. A message at a limit says so; past the 200-message
  ceiling only the first message of the day is answered, and the rest are ignored.
- **Revoking:** `/remove <id>` (see `/members`) stops serving one member. A removed member can rejoin with
  the join code while there is room, so change `FP_JOIN_CODE` and redeploy to stop joins with the old code.
- **A real alert for newcomers:** set `FP_SHOWCASE_SERVICE` to the name of a service you watch that has a
  material change, as the bot shows it (for example `Spotify`; case does not matter, and a domain does not
  match), and the welcome and `/help` get `🎬 See a real alert`. It opens that service's newest change that
  offers an opt-out, else its newest, and its `✉️ Review & Draft Opt-Out` works for guests too, so a guest
  can send a real opt-out notice to the real company from the shared inbox (at most 5 per member and 3 to
  one address or form a day). If nothing matches, the button is hidden and your own `/help` ends with a
  warning.

Each member's watchlist, deadlines, calendar feed and Wrapped are private to them.

## Bot commands

| Command | Who | What |
|---|---|---|
| `/start <code>` | anyone | claim the bot (owner code) or join it (join code) |
| `/watch <url, domain or name>` | members | watch a service's terms; for a census service, says what its terms say today; shows its past year of material changes, with `🔎 Open a change` |
| `/list` | members | your watchlist with community grades |
| `/ask <question>` | members | ask about the terms you watch; answered with quotes from them. A plain question typed without `/ask` works too. Answers come from each watched service's terms page only (not its privacy policy), and asking about a service you don't watch offers to watch it |
| `/radar` | members | what share of the census has each red flag, with a button per flag for the harshest and gentlest services |
| `/radar <service>` | members | one census service's standing red flags, with the clauses behind them |
| `/deadlines` | members | your upcoming deadlines and your private calendar link |
| `/wrapped` | members | your year in accepted terms: an image card, then a written dissent |
| `/jurisdiction <region>` | members | where you live (`US-CA`, `US-NY`, `US-OTHER`, `EU`, `UK`, `IN`, or an Indian state or union territory such as `IN-MH`, `IN-KA`, `IN-DL`; states use the India-wide rules), for local consumer-law notes on checks |
| `/redline` | members | then send a lease, job offer or client contract within 10 minutes for a tracked-changes redline kit |
| `/email <address>`, `/verify <code>` | members | link your email so forwarded mail reaches you |
| `/members` | owner | who has joined |
| `/remove <id>` | owner | remove a member |
| `/stats` | owner | the past 7 days: daily runs and failures, provider calls and response times, cost the providers reported, usage totals, answer feedback |
| `/census` | owner | the census's status |
| `/census run` | owner | grade the census services' terms and privacy policies, and publish their clauses to clause memory |
| `/census drop <domain>` | owner | remove a wrongly graded service; later runs skip it until `/census restore <domain>` |
| `/census restore <domain>` | owner | let a dropped service be graded again on the next run |
| *a link, PDF, screenshot or photo* | members | "before you agree" check |

Typing `/` shows the command menu; the owner's menu also lists the owner commands. Before someone joins,
the bot's description (shown in an empty chat) says it is private and how to get access.

**Buttons.** `/help` and the welcome have buttons for the main actions, led by `🎬 See a real alert` when
there is one to show. `/watch` on its own asks which service and takes the reply as the name. A single
word such as `notion` gets "Watch Notion?" with Yes/No. `/list`, change alerts and `/watch` results have
unwatch buttons, with Undo. Change cards have `🔍 What changed` and `🔬 How I checked`. Each red flag on a
verdict card has a 💡 button that explains it. Verdict cards, change alerts, `/watch` overviews, `/wrapped`
and `/ask` answers have 👍/👎, with an optional reason after 👎.

**While it works**, the bot puts 👀 on your message, shows a "Thinking…" draft with the current step, and
replies to your message with the result; 👀 becomes 👌, or 😢 if it failed. When a worker Sprite does the
job, the draft shows its steps: locking its network, the work, and rewinding to its clean checkpoint.

## Run locally

```bash
uv sync
cp .env.example .env    # fill in direct provider URLs and keys
uv run pytest
uv run uvicorn app.main:app --reload --port 8080
```

## Deploy to a Sprite

1. In the Fly.io dashboard → Sprites → Connectors, add **Pinecone**, **AgentMail**, **Exa**, and two
   **Custom API** connectors with bearer tokens: OpenCode (`https://opencode.ai/inference`) and LlamaCloud
   (`https://api.cloud.llamaindex.ai`). Restrict each to Sprite name prefix `fly-io-hacksgiving`.
2. Create the Pinecone index once (the connector can't): in the Pinecone console, a dense index named
   `fine-print`, 1024 dimensions, cosine, serverless — or `PINECONE_API_KEY=… ./scripts/setup_pinecone.sh`.
3. `cp .env.example .env.sprite`, fill in secrets, the Telegram token and `FP_JOIN_CODE`, then
   `./scripts/setup_sprite.sh`.
4. `./scripts/connectors.sh`, copy each gateway base into `.env.sprite`, set `FP_PUBLIC_URL`, redeploy.
5. Register the Telegram webhook (command printed by the setup script), then send
   `/start <FP_OWNER_CLAIM_CODE>` to your bot. Register it again (`POST /admin/telegram-webhook`) after
   upgrading from a version without buttons: the registration is what asks Telegram for button taps.
6. Set up the shared inbox and its webhook (see *Email intake*).
7. Add repo secrets `FINE_PRINT_URL` and `FINE_PRINT_SECRET`; the workflow in
   `.github/workflows/tick.yml` wakes the Sprite daily (Sprites cannot wake themselves on a schedule).
   The job page shows each run's summary, and the job fails (so GitHub emails you) when a service
   could not be checked or the Sprite could not be reached.

### Worker Sprites (optional)

Without them Fine Print runs on one Sprite: pages a direct fetch cannot read go to Exa and LlamaParse.
With them, the Gateway hands untrusted work to two private workers through the Sprites API:

| Sprite | Connectors | Does |
|---|---|---|
| `fly-io-hacksgiving-scout` | none | Renders bot-walled or JavaScript-only legal pages in headless Chromium, expands accordions, finds companion policy links, returns normalised text, a SHA-256 digest and (for public service pages only) a PNG evidentiary screenshot |
| `fly-io-hacksgiving-advocate` | AgentMail (send only), OpenCode | Member-approved counter-measures: opt-out notices and redline kits |

Every job locks the worker's DNS to the exact hosts of the page (where its URL lands after HTTP redirects)
and sends Chromium through a local egress proxy that only tunnels to those hosts at checked public addresses;
it runs the runner
script, then closes egress and restores the worker's clean base checkpoint, even when the job fails.

1. Label the Gateway (`sprite config update -s fly-io-hacksgiving --label fineprint`) and make every
   existing connector require the sprite label `fineprint`, not only the name prefix, since
   `fly-io-hacksgiving-scout` matches the prefix too. Check the label is on the Gateway *before*
   requiring it, or the bot loses its connectors.
2. Give the Advocate its own AgentMail and OpenCode connectors, both with name prefix
   `fly-io-hacksgiving-advocate` and required label `fineprint-advocate`. The dashboard has no field for
   allowed endpoints; set them through the API (`PATCH /v1/oauth/connections/<id>` with the full
   `access_policy`): AgentMail to `/v0/inboxes/<inbox>/messages/send` only, OpenCode to
   `/openai/v1/chat/completions` only.
3. `ADVOCATE_AGENTMAIL_BASE=… ADVOCATE_AGENTMAIL_INBOX_ID=… ADVOCATE_OPENCODE_BASE=…
   ./scripts/setup_swarm.sh` creates both workers (Python 3.12, Playwright + Chromium; the Advocate also
   gets `python-docx` and LibreOffice), writes the Advocate's connector URLs, takes each one's base
   checkpoint and saves `FP_SCOUT_BASE_CHECKPOINT` / `FP_ADVOCATE_BASE_CHECKPOINT` into `.env.sprite`.
4. Add `FP_SPRITES_API_BASE=https://api.sprites.dev` and `FP_SPRITES_TOKEN=<Sprites API token>` to
   `.env.sprite` and redeploy the Gateway (`./scripts/setup_sprite.sh`). A connector can't do this: the
   connector gateway refuses Custom API connectors whose base is the Sprites API itself. The token
   appears to be org-wide, so keep Fine Print's Sprites in an org of their own.

Workers sleep when idle. The first job after a quiet spell waits for the worker to wake (a restore took
~48 s cold, ~15 s warm), so a Scout crawl can add a minute to a check before it falls back.

Re-run `./scripts/setup_swarm.sh scout` (or `advocate`) after changing `workers/`: it takes a new base
checkpoint. Evidentiary screenshots are kept under `$FP_DATA_DIR/evidence/<service>/<document>/<sha>.png`;
nothing is kept from members' own links or files. `/stats` shows worker runs, DNS locks, checkpoint
restore times and counter-measures, as counts only.

The database upgrades itself on start-up (`PRAGMA user_version`); a `fineprint.db.v1.bak` copy is kept
when a single-owner database is migrated.

## Email intake

One shared [AgentMail](https://agentmail.to) inbox serves every member.

1. In the AgentMail console, create the inbox (e.g. `you-hacksgiving@agentmail.to`) and an **inbox-scoped**
   API key; add that key as the **AgentMail** connector in Fly.io (name prefix `fly-io-hacksgiving`).
2. Set `FP_AGENTMAIL_BASE` (the connector's gateway base), `FP_AGENTMAIL_INBOX_ID` and
   `FP_AGENTMAIL_ADDRESS` (both the inbox address) in `.env.sprite`.
3. The connector cannot create webhooks, so in the AgentMail console create a webhook:
   URL `https://<your-sprite>.sprites.app/agentmail`, event **`message.received`** only, inbox: the one
   above. Copy its signing secret (`whsec_…`) into `.env.sprite` as `FP_AGENTMAIL_WEBHOOK_SECRET`.
4. Redeploy (`./scripts/setup_sprite.sh`) and run `./scripts/check_agentmail.sh`.

How members use it:

- **Telegram members:** `/email you@example.com`, then `/verify <code>` from the email. Afterwards, forward
  terms-update notices, receipts and contracts (as attachments) to the inbox; replies arrive in Telegram
  and by email.
- **Email-only members:** email the inbox with the join code in the subject, then reply to the
  confirmation email with its code. Forwarding works the same way, with replies by email.
- Mail from unknown addresses, and mail AgentMail marks as spam or failing sender authentication, is
  ignored without a reply. Codes are rate-limited and repeated wrong codes pause linking for 24 hours.

## Privacy and limits

- Provider credentials stay in Fly.io connectors, not on the Sprite. The Telegram token and the AgentMail
  webhook secret have no connector and live in a `0600` env file on the Sprite.
- Documents and links members send are read by the operator's AI providers; Fine Print keeps only
  extracted deadlines, watchlists and verified email addresses — not message bodies or attachments.
- Questions you ask are read by the operator's AI providers and are not stored.
- Worker Sprite activity (`swarm_events`) and counters store only roles, generic labels and durations:
  never URLs, file names or who asked. Kept 90 days.
- Answer feedback (👍/👎) keeps only the kind of answer, the writer model and prompt version, and for
  public terms changes the change id: never the answer text, a URL, or who rated it. Kept 90 days.
- Button data is never trusted: every tap is checked against the tapping member's own data.
- Non-members get no service: a `/start` without a valid code gets one explanation; everything else is ignored.
- Links you send, links found on pages or in email, and search results are fetched only if every redirect
  hop resolves to a public address.
- The Telegram token is redacted from errors, and request URLs are not logged.
- The web API's documentation pages (`/docs`, `/redoc`, `/openapi.json`) are turned off.
- **Information, not legal advice.**
