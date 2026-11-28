# Fine Print: the demo video script

A 2:30 run for the Hacksgiving submission. Judges watch this first, so every shot shows something real:
a real change a real company made, opened on camera, and nothing sent from the app.

Each shot lists what to type or tap (buttons by their exact label), what appears, the line to say, and
where to cut a wait. Lines to say are in quotes; read them as written or in your own words.

## Before recording: the staging checklist

- [ ] **Choose the real change.** A service you watch (Spotify or YouTube) with a material change in the
  past year, ideally one that offers an opt-out. Open it once with `🔎 Open a change`, tap
  `🔍 What changed` and `✉️ Review & Draft Opt-Out`, and check that the diff and the draft read well.
  Then tap `✖ Cancel` on the draft.
- [ ] **YouTube's history.** YouTube gets its full history from the Open Terms Archive only if it is first
  watched after the archive name fix is deployed. A service that already has history is not read again.
- [ ] **Shot two's service is Spotify, and the census holds it.** Check with `/radar spotify`. Watch
  Spotify from a second account first, so its history is read and the reply arrives instantly; on the
  recording account, unwatch it so it is new there.
- [ ] **A link that needs the Scout:** a terms page that blocks a plain fetch or renders with JavaScript.
  Send it once off camera to wake the Scout, so the take is the warm one.
- [ ] **A sample lease** with a clause that is void under the chosen `/jurisdiction`. For `US-CA`, a clause
  where the tenant waives the landlord's duty to make repairs (California Civil Code § 1942.1). Set
  `/jurisdiction US-CA` before recording.
- [ ] **The census.** Run `/census run` before recording, then spot-check ten services with
  `/radar <service>`. `/census drop <domain>` removes a wrongly graded one; the next run grades it again.
  Check that the chosen change card shows its 📊 line.
- [ ] **The 📊 line on an older change.** A change opened before the census had run shows its 📊 line the
  next time it is opened. No restart is needed.
- [ ] **The showcase.** After setting `FP_SHOWCASE_SERVICE`, send `/help` as the owner. If the setting
  matches nothing to show, the help ends with a warning line and the button is hidden for everyone.
- [ ] **Before sharing the join link.** A member removed with `/remove` can rejoin with the join code while
  there is room. Every button on a guest's "See a real alert" card is real, including the opt-out, which
  the app's existing send limits govern.
- [ ] **Redline kits:** at most five a UTC day. Rehearse with one, record with one, keep spares.
- [ ] **`/wrapped`** sends its card on the recording account.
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
- **Appears:** first a line saying what Spotify's terms say today, from the census
  (`Spotify today: 🔴 … (census, <date>)`); then the past year of material changes, summed up, with the
  `🔎 Open a change` button under it.
- **Say:** "I tell it what I use. It tells me what Spotify's terms say today, then reads a year of past
  versions and sums up the changes I agreed to by carrying on. Each service is read and judged once, and
  every member who watches it shares that work."
- **Cut:** any wait before the reply lands. Hold on the first line long enough to read it. The next shot
  taps `🔎 Open a change` on this reply.

### 0:40 🔎 Open a change

- **Tap:** `🔎 Open a change` on the reply from shot two. If the chosen change belongs to another service
  (YouTube), type `/watch youtube` first. A list of the past year's material changes appears, as buttons with a date
  and a heading. **Tap** the chosen one.
- **Appears:** the full change card: what changed in plain English, who it favours, and the line
  `📊 More severe than …% of comparable … clauses across … public services.`, which may end with
  `Gentler:` and up to three services.
- **Say:** "This is a real change this company made to its terms this year. Not a demo page. The 📊 line
  compares this clause with the same kind of clause across about eighty popular services, and names the
  ones that are gentler."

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
- **Appears:** the opt-out notice, addressed to the company, with the clause quoted, and the line that
  nothing is sent until you tap Approve & Send.
- **Say:** "This change has a way out, so it drafts the notice for me, quoting the clause it is about.
  Nothing goes out unless I approve it. I'll stop here: in this video, nothing is sent."
- **Stop.** Do not tap `✅ Approve & Send`. Cut before any further tap.

### 1:30 A lease

- **Send:** the sample lease (PDF) into the chat.
- **Appears:** the verdict card with its red flags and the clauses behind them, and a section
  **Where you live (California, USA)** saying the repair-waiver clause may be void under California law.
- **Say:** "Before I sign something, I send it here. This lease asks me to give up the landlord's duty to
  make repairs. Where I live, that clause may be void."
- **Tap:** `📝 Generate Redline Kit`, then `Balanced`.
- **Appears:** the progress bubble, as the Advocate says what it is doing in turn, ending with rewinding
  itself to a clean checkpoint. Then the redline kit: a tracked-changes
  `.docx`, an annotated PDF, the proposed changes from highest impact down, and a negotiation email.
- **Say:** "The redline kit is built on a separate Sprite, the Advocate, and it tells me what it is doing
  as it goes. When it is done, it rewinds itself to a clean checkpoint, so my lease does not stay there."
- **Cut:** the kit takes a few minutes. Keep a few seconds of the narration, cut, and come back as the kit
  arrives.

### 1:55 How it is built

- **Send:** the link that needs the Scout.
- **Appears:** the progress bubble as the Scout narrates: locking its network to the one host it needs,
  reading the page in a quarantined browser, rewinding itself to a clean checkpoint. Then the verdict card.
- **Say:** "Fine Print is three Sprites. The Gateway is the bot. The Scout reads pages that won't load
  plainly, in a headless browser behind a network lock. The Advocate builds redline kits and sends opt-outs
  I approve. Each has only the connectors it needs: the Scout has none, and the Advocate's mail connector
  can only send. After every job, a worker rewinds to a clean checkpoint: about fifteen seconds warm,
  forty-eight cold. And every judgment comes from Jev as a typed answer, not prose."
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
- The redline kit takes **a few minutes**, and that wait is cut in the video.
- The opt-out is **drafted on camera and not sent**.
- The census covers **about 80** popular services; say the number `/radar` shows.

Do not claim anything faster or more than this. Nothing in the video should be staged on a page we control.

## The two recordings

1. **The safe take, Sunday night.** Record the whole script with whatever is live, so a video exists
   whatever Monday brings. Skip or use the fallback for any shot whose feature is not deployed yet.
2. **The final take, Monday by 11 AM IST**, after the last merge (9 AM IST), the deploy and one rehearsal.
   Post and submit by 12:30 PM IST; the deadline is 1:29 PM IST.

## Optional hook for the post

The post and the video can open with the same line:

> Everyone has an uncle who reads the terms and conditions. This one lives on a Sprite.
