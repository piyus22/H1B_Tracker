# H1B_Tracker

**US visa appointment slot monitor for India.**

Watches public sources for US visa appointment openings at the five Indian
consular posts and pushes an alert to your phone and email.

> **Just want to run it?** Double-click `START_HERE.command`, or read
> **[RUN_ME.md](RUN_ME.md)**. Nothing is running until you start it.

---

## Read this before you set anything up

**1. H-1B dropbox no longer exists.** The Department of State ended interview
waiver eligibility for H-1B on **1 October 2025**. All H-1B stamping, including
renewals, now requires an in-person consular interview. Interview waivers
survive only for diplomatic categories, B-1/B-2 renewals within 12 months, and
H-2A renewals. So the thing to watch is **interview** slots, plus **biometrics
(OFC)** — a separate mandatory appointment that also runs out. Dropbox is still
in the config in case the program returns; it will simply never fire until then.

**2. This cannot get your visa account banned.** See
[Will this get me banned?](#will-this-get-me-banned) below — it's the design
constraint the whole thing is built around.

**3. Every source here is second-hand.** VisaGrader is crowdsourced. Telegram is
strangers. Reddit is slow. An alert means *someone reported* a slot, typically
minutes to hours after it appeared. Treat it as "go check the real site now,"
never as "a slot is definitely waiting for you." Expect false positives and
expect misses. If a service promises otherwise, it is either scraping the
official portal against its ToS or lying to you.

**4. Anyone asking for money for a slot is a scam.** The parser drops those
messages on purpose. Appointments cannot legitimately be bought or resold.

---

## Will this get me banned? Is any of it illegal?

Short answer: **no, and no.** Here is the reasoning, so you can check it rather
than take my word for it.

### Is it legal?

What this tool does is read publicly published web pages — the same pages you
can open in your browser without logging in — on a timer, and email you about
what it found. Reading a public webpage is not a crime, and no account, login,
or access restriction is circumvented anywhere in this codebase. US computer
crime law (the CFAA) turns on *bypassing an authorization barrier*; the Supreme
Court's decision in *Van Buren v. United States* (2021) narrowed it further.
There is no barrier here to bypass.

I'm not a lawyer and this isn't legal advice. But there is a bright line in this
area, and it's worth naming: **the illegal thing in the visa-slot world is
buying or selling appointments.** Agents on Telegram who offer "guaranteed
slots" for money are running bots against the official portal or trading on
hijacked accounts. Engaging with them is what creates genuine legal and
immigration exposure — for you, not just them. This tool's parser is written to
**discard** those messages (`textparse.py`, `SCAM_MARKERS`) so they never reach
you as alerts. If you ever see one, the right response is to ignore it.

### Can my visa account get banned?

Not by this. Your account is never touched — and that isn't a promise, it's
enforced in two independent ways:

**1. The code doesn't call the portal.** No path to `usvisascheduling.com`,
`ais.usvisa-info.com`, `ustraveldocs.com`, or `cgifederal.com`. No config field
to store a portal login. No booking, rescheduling, or cancelling function.
[`tests/test_safety.py`](tests/test_safety.py) fails the build if anyone ever
adds one.

**2. The process physically cannot reach those hosts.**
[`vsm/egress.py`](vsm/egress.py) installs a runtime block on import, at four
layers — DNS resolution, proxy `CONNECT` tunnels, `http.client` construction,
and the `requests` adapter. Every one of these is refused:

```
requests.get / requests.post   -> refused
urllib.urlopen                 -> refused
raw socket connect             -> refused
http.client direct             -> refused
HTTPS through a proxy          -> refused
unlisted subdomains            -> refused
```

**Verify it yourself, any time** — this is the important part. Don't take my
word for it, run:

```bash
python check_safety.py
```

It tries to reach all 11 portal hostnames by four different routes each, plus
unlisted subdomains, confirms the legitimate sources still work, and confirms no
field exists anywhere to store portal credentials. It exits non-zero if
*anything* is off. Expected output ends with:

```
RESULT: SAFE -- the official portal is unreachable from
this process, and there is no way to configure it otherwise.
```

That fourth layer exists because a test caught a genuine hole: behind an HTTP
proxy, the DNS guard never sees the real destination, only the proxy. Worth
mentioning because it's the kind of gap that makes "we don't call that site"
untrue in practice — it's now closed and tested.

### The two risks that *do* exist

Neither has anything to do with your visa or the US government.

*Your IP getting rate-limited by VisaGrader or Reddit.* Consequence: a source
goes quiet. Mitigated in `politeness.py` — minimum intervals (90s / 10 min),
conditional `If-None-Match` requests so unchanged pages cost the server nothing,
`Retry-After` honoured, exponential backoff to an hour on any 429/403,
persisted to disk so cron runs respect it too.

*Your Telegram account getting flood-limited.* Consequence: Telegram
temporarily restricts your account. Mitigated by preferring the live listener
(an idle connection costs Telegram nothing), spacing channel reads 2s apart, and
aborting the sweep on `FloodWaitError` instead of pushing through.

**If even that is more than you want**, use the maximum-caution config, which
turns Telegram and Reddit off entirely and polls one public webpage every five
minutes. No personal account of yours is involved at all:

```bash
python -m vsm.main --config config.safe.yaml --once
```

You'll hear about slots a few minutes later than you otherwise would. Given how
worried you are about this, I'd take that trade.

### The one rule

**When an alert arrives, open the official site in your browser and book it
yourself.** Don't automate that step, don't let anyone do it for you, don't pay
anyone. This tool tells you *when to look*. That is all it should ever do, and
all it can do.

---

## What it watches, and how accurate it actually is

### The sources

| Source | What it actually is | Latency | Trust |
|---|---|---|---|
| **VisaGrader** | A public HTML table of slot sightings **submitted by other applicants**. Not an official feed. No login, no JS. | minutes–hours | Structured, but see below |
| **Telegram channels** | Messages from strangers in channels *you* join. Fastest signal, ~90% noise. | seconds–minutes | Scored per message |
| **Reddit** | Public RSS from r/h1b and similar. | hours | Corroboration only |

All five posts covered: New Delhi, Mumbai, Chennai, Hyderabad, Kolkata.

**Note what is *not* in that list: the US government.** There is no official
real-time slot API. The only authoritative source is the booking portal itself,
and reading it automatically is exactly what gets accounts banned. That
tradeoff is the whole design: this tool is deliberately built on second-hand
data because the first-hand data is off limits.

### I can't guarantee accuracy, and you should distrust anyone who does

Here is the actual evidence, not a disclaimer. VisaGrader publishes a table
headed **"Recent slot activity (last 2 days)"**. On 2026-08-05 I pulled it and
checked every row against that claim:

```
future-dated / impossible : 13/20  (65%)   <- one was 117 days in the future
genuinely within 2 days   :  7/20  (35%)
```

Two-thirds of the rows contradicted the table's own heading. That is a data
integrity problem at the source, and nothing on my end can fix it. Any service
that promises you "accurate, guaranteed, real-time slots" from sources like
these is either lying or quietly scraping the official portal against its ToS.

### What the tool does instead

**1. Score by freshness, not by source.** A sighting reported 10 minutes ago
and one dated 117 days in the future used to both score 0.80. Now:

| Report age | Multiplier |
|---|---|
| < 30 min | 1.00 |
| 30 min – 2 h | 0.85 |
| 2 – 6 h | 0.60 |
| 6 – 24 h | 0.40 |
| 24 – 48 h | 0.25 |
| older | 0.15 |
| **dated in the future** | **0.35** — source data is suspect |

Replaying that real table through the pipeline: **8 of 9 H-1B rows are now
suppressed**, and the one that alerts is the row genuinely reported two hours
earlier. Implausible batches (199 slots at once) and already-passed appointment
dates are discounted too.

**2. Reward independent agreement.** When VisaGrader *and* Telegram report the
same slot, confidence rises. Two Telegram channels agreeing does not count —
they're usually echoing each other. Cross-source agreement is the strongest
accuracy signal available without touching the portal.

**3. Tell you when it has gone blind.** This is the important one. A monitor
that silently breaks looks exactly like a quiet week with no slots — and you'd
keep waiting, reassured, for nothing. So it watches itself: if a source stops
returning usable rows, or if a large fraction of its data goes corrupt, you get
a distinct alert:

> **Visa monitor: SOURCE PROBLEM** — 13/17 rows (76%) are dated in the future…
> **This is NOT a slot alert.** Do not treat quiet as good news — check the
> official site manually until this clears.

Health warnings deliberately never use SMS or a phone call. A scraper problem
must not ring your phone at 3am, or you'll start ignoring the alerts that matter.

**4. Make precision measurable.** Every alert is logged with its score and
reasoning. After each one, check the real site and record what you found:

```bash
python -m vsm.alertlog list           # recent alerts with IDs
python -m vsm.alertlog mark 3 real    # slot was actually there
python -m vsm.alertlog mark 4 false   # nothing there
python -m vsm.alertlog stats          # precision, by source and confidence band
```

After a week you'll have *your* real precision number rather than my guess —
broken down by source and confidence band, so you can raise
`filters.min_confidence` past whichever band is wasting your time.

### What to actually expect

Expect false positives. Expect misses. Expect the useful signal to be "a slot
opened at this consulate recently, go look now" rather than "this exact slot is
waiting for you." Treat every alert as a prompt to check the official site, and
you'll get real value from it. Treat it as ground truth and it will let you down.

## How you get told

| Channel | Cost | Real-world latency |
|---|---|---|
| **ntfy push** | free | 1–3s — recommended primary |
| **Telegram bot** | free | 1–3s |
| **Email** | free | 10s–5min, at your mail app's mercy |
| **SMS** (Twilio) | ~$0.01 | 5–30s |
| **Voice call** (Twilio) | ~$0.02 | 10–40s — the only one that wakes you at 3am |

You asked for SMS and calls. Those are the only pieces that aren't free — Twilio
has no permanent free tier, though trial credit covers a few hundred messages.
They're disabled in the shipped config; turn them on once you've confirmed the
free channels behave and you trust the alerts.

---

## Where to run it — the honest tradeoff

Slots get taken in seconds. Polling cadence is the whole game.

**Option A — Oracle Cloud Always Free VM (best free option).** A genuinely
free-forever ARM VM, no time limit. Gives you 60–90s polling *and* the real-time
Telegram listener, which is the only configuration that catches fast slots.
Caveats: signup needs a card (not charged), and Ampere A1 capacity is frequently
exhausted in the India and US regions — you may have to retry over several days
or pick a different home region. As of June 2026 the free ARM allocation is
2 OCPU / 12 GB, which is far more than this needs.

**Option B — GitHub Actions cron (zero friction).** Works in ten minutes, no
card, no server. But: minimum 5-minute cron, firing is best-effort and routinely
runs 5–20 minutes late, and **the repo must be public** for unlimited minutes
(a private repo's 2,000 min/month is gone in about a week at this cadence).
Secrets stay private in a public repo, so this is safe — the config file is
written to keep every secret in env vars for exactly this reason. GitHub also
disables scheduled workflows after 60 days without a commit.

**Recommendation:** start on Option B today so you're covered tonight, and move
to Option A when you have a spare hour. Same codebase, no changes needed.

---

## Setup

### 1. Free push notifications (do this first — 2 minutes)

1. Install **ntfy** ([Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy) / [iOS](https://apps.apple.com/us/app/ntfy/id1625396347)).
2. Pick a long random topic name — **the topic name is the only thing protecting
   it**, since anyone who knows it can read your alerts. Generate one:
   ```bash
   python3 -c "import secrets; print('visa-' + secrets.token_urlsafe(16))"
   ```
3. Subscribe to that topic in the app.
4. Put it in `.env` as `NTFY_TOPIC=`.
5. In the app, allow the ntfy notification channel to bypass Do Not Disturb.

### 2. Email

Gmail needs an **App Password**, not your account password
(Google Account → Security → 2-Step Verification → App passwords).
Set `SMTP_USER` and `SMTP_PASS` in `.env`.

### 3. Run it

```bash
pip install -r requirements.txt
cp .env.example .env          # then fill it in
python -m vsm.main --test     # confirm alerts actually reach you
python -m vsm.main --once     # one real sweep
python -m vsm.main --dry-run --once   # see what it finds, alert nobody
```

Do not skip `--test`. A monitor you haven't verified is worse than none, because
you'll trust it.

### 4. Telegram source (optional, but it's the fast one)

Needs a *user* account — bots can't read channels they don't administer.

1. Get `api_id` / `api_hash` at <https://my.telegram.org/apps>.
2. Join the channels you want to watch, in the Telegram app.
3. Add their `@handles` to `config.yaml` under `sources.telegram.channels`,
   and set `enabled: true`.
4. Log in once interactively to create the session file:
   ```bash
   python -c "from telethon import TelegramClient; import os
   TelegramClient('tg.session', int(os.environ['TG_API_ID']), os.environ['TG_API_HASH']).start()"
   ```

I've deliberately left the channel list **empty**. Slot channels appear and
disappear constantly, and a large share are run by agents selling booking
services rather than reporting openings. Search Telegram for "US visa slots
India", lurk for a day, and add the ones that post actual sightings. Adding a
bad channel costs you nothing but noise — the scam filter drops selling posts —
but a channel that's pure spam is just wasted polling.

### 5. Deploy

**GitHub Actions:** push to a public repo, add secrets under
*Settings → Secrets and variables → Actions*, then run the workflow manually
with `test_alert: true` to verify before trusting the cron.

**VM:** `sudo bash deploy/install.sh`, then follow its printed instructions.

---

## Tuning the noise filter

Every sighting gets a confidence score from 0 to 1. VisaGrader rows start at
0.80; Telegram messages are scored on wording, and anything that looks like an
agent selling slots scores 0.

Each channel has its own `min_confidence`, so cheap channels can be chatty while
the phone call only rings for near-certain hits:

```yaml
ntfy:  { min_confidence: 0.35 }   # tell me about anything plausible
sms:   { min_confidence: 0.70 }
call:  { min_confidence: 0.85 }   # only ring the phone if you're sure
```

Getting woken by junk? Raise `filters.min_confidence`. Suspect it's missing real
slots? Run `--dry-run` for a day and read what it scored.

`max_per_hour` caps each channel so a 200-row data dump can't become 200 SMS.

---

## Layout

```
vsm/
  models.py       SlotEvent, consulate/visa/appointment-kind canonicalisation
  textparse.py    free-text -> events; date extraction; scam & noise scoring
  egress.py       runtime block: portal hosts unreachable from this process
  politeness.py   min-interval, conditional GET, exponential backoff
  scoring.py      freshness decay, plausibility, cross-source corroboration
  health.py       detects a blind/broken source and says so out loud
  alertlog.py     append-only log so precision can be measured, not guessed
  store.py        SQLite dedupe + per-channel rate limiting
  notify.py       ntfy / email / SMS / voice / telegram-bot fan-out
  config.py       YAML + ${ENV} expansion, so no secret is ever committed
  main.py         CLI: --once / --daemon / --live / --test / --dry-run
  sources/
    visagrader.py  HTML table scraper
    telegram.py    Telethon live listener + throttled poll
    reddit.py      RSS
tests/            163 tests, no network required
  test_safety.py  tripwire: fails if anything ever calls the official portal
  test_egress.py  proves the portal is unreachable at runtime
  test_scoring.py pinned against the real 2026-08-05 data anomaly
```

```bash
python -m pytest tests/ -q
```

## Known limitations

- **The scraper will break.** VisaGrader can change their markup at any time and
  the parser will silently return zero rows. There is no alert for "the source
  went quiet" — if you rely on this for weeks, run `--dry-run` occasionally and
  confirm it still finds rows.
- Cron mode can't catch anything that opens and closes inside its interval.
- Reddit RSS is rate-limited from datacenter IPs and may return nothing on a VM.
- Telegram session files are credentials. `chmod 600` them; anyone with the file
  has your Telegram account.

## Sources

- [Interview Waiver Update, US Dept of State (18 Sep 2025)](https://travel.state.gov/content/travel/en/News/visas-news/interview-waiver-update-sept-18-2025.html)
- [H-1B visa stamping in India: current rules and wait times, 2026](https://berardiimmigrationlaw.com/h-1b-visa-stamping-in-india-current-rules-wait-times-and-what-to-expect-in-2026/)
- [VisaGrader — India slot availability](https://visagrader.com/us-visa-time-slots-availability/india-ind)
- [Oracle Cloud Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [GitHub Actions billing and usage limits](https://docs.github.com/en/actions/concepts/billing-and-usage)
