# Fine Print: submission notes

Answers for the Hacksgiving submission form, ready to paste. Replace each `<…>` placeholder before
submitting.

## Code link

<code link: the GitHub repository URL>

## Demo link

<demo video link>

## Agent name

Fine Print

## What the agent does

Fine Print is a Telegram agent on a Fly.io Sprite that watches the terms of service its members agree
to and tells them in plain English when one changes in a way that matters, showing the exact words that
changed and how each change was judged. It also checks a contract or a link before you agree to it,
shows how common each red flag is across about 80 popular services, drafts opt-out notices that are sent
only when you approve them, and builds redline kits for contracts you send.

## Sprites connectors used

Trim this list to what is live on the Sprite at submission (`./scripts/connectors.sh` lists them).

- **Pinecone** (connector): embeddings and clause memory, the census clauses and the benchmark line.
- **AgentMail** (connector): the shared inbox members forward mail to and email replies; the Advocate
  Sprite has its own, scoped to sending, for opt-outs a member approved.
- **Exa** (connector): finds a service's terms page from its name and reads pages that block scrapers.
- **OpenCode** (Custom API connector to `https://opencode.ai/inference`): TypeSafe's Jev for judging
  changes and red flags, and the chat models that write. The Advocate has its own, limited to chat
  completions.
- **LlamaCloud** (Custom API connector to `https://api.cloud.llamaindex.ai`): LlamaParse for documents
  and screenshots, LlamaExtract for deadlines.

OWNER: confirm each line against the dashboard (see *Things only the owner can confirm* below).

Not a connector: the Gateway drives the Scout and Advocate Sprites through the Sprites API with a token,
because the connector gateway refuses a Custom API connector whose base is the Sprites API. ToS;DR, Open
Terms Archive and the Wayback Machine are public and read directly.

## Notes for judges

Join the bot: <join link>

Open it in Telegram and press Start. Three things to try:

1. Tap **🎬 See a real alert**: a change a real company made to its terms, with `🔍 What changed` (the
   exact words) and `🔬 How I checked` (where the old text came from and Jev's typed answers).
2. Send `/watch spotify` (or any service you use). For a service in the census it first says what its
   terms say today; then it sums up the past year's material changes, and `🔎 Open a change` lists the ten
   newest to open. `/radar` shows how common each red flag is across about 80 popular services.
3. Send a lease, job offer or freelance contract (or a terms page), as a PDF, a link or a screenshot, to
   check it before you agree; set `/jurisdiction` for local consumer-law notes. For a personal contract
   with red flags, tap `📝 Generate Redline Kit` within 10 minutes for a tracked-changes redline built on a
   separate Sprite.

Nothing is sent on your behalf unless you tap `✅ Approve & Send` on a draft opt-out notice; that sends a
real notice to the real company from our shared inbox, so tap it only if you mean it. A redline kit is
only delivered to you. Each guest has daily limits (5 new services, 15 documents or links, 30 questions,
200 messages and taps, 5 redline kits, 10 link checks that need the Scout), reset at midnight UTC.
Fine Print gives information, not legal advice.

## Social post (short), for X or Bluesky

At most 280 characters; X counts a link as 23. Attach the demo video.

> Fine Print reads the terms of service you agree to and tells you when one changes in a way that
> matters. It runs on three @flydotio Sprites, and TypeSafe's Jev judges every change and red
> flag as a typed answer. Demo: <demo video link> #Hacksgiving

## Social post (longer), for LinkedIn or a blog

> Everyone has an uncle who reads the terms and conditions. This one lives on a Sprite.
>
> Fine Print is a Telegram bot that watches the terms of service you agree to. When one changes in a
> way that matters (an arbitration clause, your data used for AI training, a price that now
> auto-renews), it tells you in plain English, shows the exact words that changed, and shows how it
> judged the change.
>
> It is three @flydotio Sprites. The Gateway is the bot. The Scout reads pages that will not load
> plainly, in a headless browser behind a network lock, and has no connectors. The Advocate builds
> redline kits and sends the opt-outs you approve, with a mail connector that can only send. After every
> job a worker rewinds to a clean checkpoint: about 15 seconds warm, 48 cold.
>
> Every change and red flag is judged by TypeSafe's Jev as a typed answer: a yes or no with a
> confidence, a choice, a score. Code decides what to do with them.
>
> Demo: <demo video link>
> Code: <code link>
>
> #Hacksgiving

## Things only the owner can confirm

Each of these is the owner's to confirm before submitting; the repository cannot show them.

- [ ] OWNER: which connectors are live on the Sprite, and that OpenCode and LlamaCloud are Custom API
  connectors (`./scripts/connectors.sh`).
- [ ] OWNER: that both worker Sprites (Scout and Advocate) are deployed.
- [ ] OWNER: that the Advocate's connectors are limited as the README says (AgentMail to sending only,
  OpenCode to chat completions only). This is dashboard configuration, not code.
- [ ] OWNER: that `FP_SHOWCASE_SERVICE` is set and matches a service the owner watches (`/help` as the owner
  shows a warning if not).
- [ ] OWNER: the hackathon's address and dates and the sprites.dev link in the README.
- [ ] OWNER: the demo link, the code link and the Wrapped screenshot (`docs/demo/wrapped.png`).
