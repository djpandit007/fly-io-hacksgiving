# Fine Print: the demo video script

A 2:30 run for the Hacksgiving submission. Judges watch this first, so every shot shows something real:
a real change a real company made, opened on camera, and nothing sent from the app.

Each shot lists what to type or tap (buttons by their exact label), what appears, the line to say, and
where to cut a wait. Lines to say are in quotes; read them as written or in your own words.

## Before recording: the staging checklist

- [ ] **Deploy what is on `main`.** `./scripts/setup_sprite.sh` ships the files of the checkout it is run
  from, whatever branch that is. Switch that checkout to `main` and pull before each deploy.
- [ ] **Choose the real change. It must offer an opt-out.** A service you watch (Spotify or YouTube) with a
  material change in the past year whose card shows `✉️ Review & Draft Opt-Out` (the button appears only
  when Jev is at least 70% sure there is a way to opt out). The draft with `✅ Approve & Send` and
  `✖ Cancel` appears only when the opt-out is by email or by a web form on the service's own site; an
  account setting gives instructions instead, and a postal opt-out gives a notice to print, with no
  Approve button. Prefer an opt-out by email: the draft then shows the notice itself, as shot 1:10
  describes. For a web form it shows the form's address and the details it will be filled in with, and no
  notice text. Open the change once with `🔎 Open a change`, tap `🔍 What changed` and
  `✉️ Review & Draft Opt-Out`, check that the diff and the draft read well, then tap `✖ Cancel`.
- [ ] **Rehearse the opt-out draft more than once.** Every tap reads the clause again with a chat model,
  so there is a wait and the result can come out differently from the last time, including "I couldn't find
  a clear, verifiable opt-out instruction". If it does, pick another change.
- [ ] **Link the recording account's email** with `/email <address>` and `/verify <code>`, and make sure the
  account has a name. Without them the opt-out tap asks "To finish your opt-out notice…" instead of
  drafting. The draft shows the details it fills in (your name, your email address) on screen, so use ones
  you are happy to show.
- [ ] **YouTube's history.** YouTube gets its full history from the Open Terms Archive only if it is first
  watched after the archive name fix is deployed. A service that already has history is not read again.
- [ ] **Shot two's service is Spotify, and the census holds it.** Watch Spotify from a second account first,
  so its history is read and the reply arrives instantly, and check that the census line
  (`Spotify's own terms today: …`) appears during that watch. `/radar spotify` alone does not test this:
  the line needs `/watch spotify` to find a page on the site the census read. On the recording account,
  unwatch Spotify so it is new there.
- [ ] **A link that needs the Scout:** a terms page whose plain fetch fails or returns almost nothing
  (blocked, or rendered with JavaScript). Both worker Sprites must be configured. Send it once off camera
  to wake the Scout, so the take is the warm one. Scout link checks are limited to 10 a UTC day, the owner
  included.
- [ ] **A sample lease (PDF)** with a clause that is void under the chosen `/jurisdiction`. For `US-CA`, a
  clause where the tenant waives the landlord's duty to make repairs (California Civil Code § 1942.1).
  Set `/jurisdiction US-CA` before recording. Rehearse with this exact file: a PDF is read by LlamaParse,
  the **Where you live** section appears only if that flag is found and Jev confirms the rule at 70% or
  more, and `📝 Generate Redline Kit` appears only if the document is read as a personal contract with
  red flags.
- [ ] **Tap the kit button within 10 minutes of the verdict.** The lease waits in memory for 10 minutes
  only; after that the button no longer works.
- [ ] **Time the redline kit in rehearsal.** The bot says "This can take a minute or two"; note how long it
  really takes, so you know how much to cut.
- [ ] **The census.** Run `/census run` before recording. It runs in the background over 84 services, four
  at a time, and reports every ten; wait for the message that starts "Census finished:". Then spot-check
  ten services with `/radar <service>`. `/census drop <domain>` removes a wrongly graded one, and later
  runs skip it until `/census restore <domain>`. Check that the chosen change card shows its 📊 line.
- [ ] **The 📊 line on an older change.** A change opened before the census had run shows its 📊 line the
  next time it is opened. No restart is needed. Read the number of public services on the line in
  rehearsal and say that number at 0:40.
- [ ] **The showcase.** After setting `FP_SHOWCASE_SERVICE` (the service's name as the bot shows it, for
  example `Spotify`; case does not matter), send `/help` as the owner. If the setting matches nothing to
  show, the help ends with a warning line and the button is hidden for everyone.
- [ ] **OWNER DECISION before sharing the join link: the opt-out on the showcase.** The showcase card
  prefers a change that offers an opt-out, and its `✉️ Review & Draft Opt-Out` button works for guests
  too. A judge who taps `✅ Approve & Send` sends a real opt-out notice to the real company from the shared
  inbox. The caps are 5 sent opt-outs per member a day, and 3 a day to any one address or form across
  everyone. Decide whether to point `FP_SHOWCASE_SERVICE` at a service whose newest change offers an
  opt-out, knowing this.
- [ ] **Before sharing the join link:** a member removed with `/remove` can rejoin with the join code while
  there is room.
- [ ] **Redline kits:** at most five a UTC day, the owner included. Rehearse with one, record with one,
  keep spares.
- [ ] **`/wrapped`** sends its card on the recording account. The card needs that account to watch
  services with stored text; without them no image is drawn.
- [ ] **Screen recording** of the Telegram desktop app at a readable size: large font, one chat, the window
  cropped to the conversation. Notifications off.

## The shots

### 0:00 Hook and the Wrapped card

- **Type:** `/wrapped`
- **Appears:** an image card captioned `Agreed Wrapped <year>`, then a written dissent on the year.
- **Say:** "Everyone has an uncle who reads the terms and conditions. This one lives on a Sprite. It's
  called Fine Print. It reads the terms of service I agree to, tells me when one changes in a way that
  matters, and at the end of the year it writes a dissent."
- **Cut:** the wait between sending `/wrapped` and the card.

### 0:15 /watch spotify

- **Type:** `/watch spotify`
- **Appears:** while the progress bubble is showing, a message of its own:
  `Spotify's own terms today: 🔴 <flag> · 🔴 <flag> (census, <day> <month>)`, with the next line
  `Now reading a year of its past versions…`. (If the census found none of its red flags, the line reads
  `🟢 none of the red flags I check for`.) Then the reply: the past year of material changes, summed up,
  with the `🔎 Open a change` button under it.
- **Say:** "I tell it what I use. It tells me what Spotify's terms say today, then reads a year of past
  versions and sums up the changes I agreed to by carrying on. Each service is read and judged once, and
  every member who watches it shares that work."
- **Cut:** any wait before the reply lands. Hold on the census line long enough to read it. The next shot
  taps `🔎 Open a change` on this reply.

### 0:40 🔎 Open a change

- **Tap:** `🔎 Open a change` on the reply from shot two. If the chosen change belongs to another service
  (YouTube), type `/watch youtube` first and tap `🔎 Open a change` on that reply. A list of the ten
  newest material changes of the past year appears, as buttons with a date and a heading. **Tap** the
  chosen one.
- **Appears:** the full change card: what changed in plain English, who it favours, and the line
  `📊 More severe than …% of comparable … clauses across … public services.`, which may add
  `; …% of them offer an opt-out` before the full stop, and may end with `Gentler:` and up to three
  services.
- **Say:** "This is a real change this company made to its terms this year. Not a demo page. The 📊 line
  compares this clause with the same kind of clause across the N public services it shows, and names the
  ones that are gentler." (Say the number on the card, read off it in rehearsal.)

### 0:55 🔍 What changed, then 🔬 How I checked

- **Tap:** `🔍 What changed`.
- **Appears:** the word-by-word diff: removed words struck through, added words in bold.
- **Say:** "Here are the exact words: what they took out, and what they added."
- **Tap:** `🔬 How I checked`.
- **Appears:** where the text came from (for example the Open Terms Archive, or the Wayback Machine with a
  link to the capture) and Jev's answers: would you want to know, what it is about, who it favours, how
  much it matters, and whether there is a way to opt out.
- **Say:** "And here is how it was checked. The old text came from a public archive, with a link. Jev,
  TypeSafe's decision model, answered five narrow questions. Each answer is typed: a yes or no with a
  confidence, a choice, a score. Code decides what to do with them."

### 1:10 ✉️ Review & Draft Opt-Out

- **Tap:** `✉️ Review & Draft Opt-Out` on the change card.
- **Appears:** for an opt-out by email, the notice, addressed to the company and quoting the opt-out
  instruction its terms give, with the line "Nothing is sent until you tap Approve & Send. This draft
  expires in 15 minutes." and the buttons `✅ Approve & Send` and `✖ Cancel`. (For a web form, the same
  line and buttons appear under the form's address and the details it will be filled in with, and there
  is no notice text.)
- **Say:** "This change has a way out, so it drafts the notice for me, quoting the opt-out its terms
  give. Nothing goes out unless I approve it. I'll stop here: in this video, nothing is sent." (For a web
  form, say "it fills in the company's opt-out form for me" in place of the words about the notice.)
- **Cut:** the wait between the tap and the draft.
- **Stop.** Do not tap `✅ Approve & Send`. Cut before any further tap.

### 1:30 A lease

- **Send:** the sample lease (PDF) into the chat.
- **Appears:** the verdict card with its red flags and the clauses behind them, and a section
  **Where you live (California, USA)** saying the repair-waiver clause may be void under California law.
- **Say:** "Before I sign something, I send it here. This lease asks me to give up the landlord's duty to
  make repairs. Where I live, that clause may be void."
- **Tap:** `📝 Generate Redline Kit` (within 10 minutes of the verdict).
- **Appears:** "Which tone should the redline and the negotiation email take?" with `Polite`, `Balanced`
  and `Firm`. **Tap:** `Balanced`.
- **Appears:** "Building your Balanced redline kit on the Advocate. This can take a minute or two." Then
  the progress bubble, as the Advocate says what it is doing in turn, ending with rewinding itself to a
  clean checkpoint. Then the redline kit: a tracked-changes `.docx`, an annotated PDF, the proposed
  changes from highest impact down, and a negotiation email.
- **Say:** "The redline kit is built on a separate Sprite, the Advocate, and it tells me what it is doing
  as it goes. When it is done, it rewinds itself to a clean checkpoint, so my lease does not stay there."
- **Cut:** the wait for the kit (time it in rehearsal). Keep a few seconds of the narration, cut, and come
  back as the kit arrives.

### 1:55 How it is built

- **Send:** the link that needs the Scout.
- **Appears:** the progress bubble as the Scout narrates: locking its network to the page's host, reading
  the page in a quarantined browser, rewinding itself to a clean checkpoint. Then the verdict card.
- **Say:** "Fine Print is three Sprites. The Gateway is the bot. The Scout reads pages that won't load
  plainly, in a headless browser behind a network lock. The Advocate builds redline kits and sends opt-outs
  I approve. Each has only the connectors it needs: the Scout has none, and the Advocate's mail connector
  can only send. After every job, a worker rewinds to a clean checkpoint: about fifteen seconds warm,
  forty-eight cold. And every change and every red flag is judged by Jev, as a typed answer, not prose."
- **Cut:** the wait for the Scout. Keep the narration lines on screen while you talk.

### 2:15 /radar, and the card again

- **Type:** `/radar`
- **Appears:** the share of about 80 popular services that have each red flag, with buttons per flag for
  the harshest and gentlest. **Tap** one flag's button to show the harshest and gentlest.
- **Say:** "And across about eighty popular services, this is how common each red flag is, and who is
  harshest and gentlest."
- **Show** the Wrapped card again (scroll up or cut back to it).
- **Say:** "Fine Print. The uncle who reads the terms, on a Sprite."
- **End** at about 2:30.

## Honest numbers to say

- A worker's rewind to its clean checkpoint takes about **15 seconds warm and 48 cold**.
- The redline kit takes **a minute or two** by the bot's own message; time it in rehearsal, and cut the
  wait in the video.
- The opt-out is **drafted on camera and not sent**.
- The 📊 line compares with **the number of public services it shows**; say that number at 0:40.
- The census covers **about 80** popular services; say the number `/radar` shows.

Do not claim anything faster or more than this. Nothing in the video should be staged on a page we control.

## The two recordings

1. **The safe take, Sunday night.** Record the whole script with whatever is live, so a video exists
   whatever Monday brings. Skip any shot whose feature is not deployed yet.
2. **The final take, Monday by 11 AM IST**, after the last merge (9 AM IST), the deploy and one rehearsal.
   Post and submit by 12:30 PM IST; the deadline is 1:29 PM IST.

## Optional hook for the post

The post and the video can open with the same line:

> Everyone has an uncle who reads the terms and conditions. This one lives on a Sprite.
