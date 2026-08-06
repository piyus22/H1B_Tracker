# How to actually run this

**Nothing is running right now.** What you have is source code in a folder. It
won't check anything or send you anything until you start it. This page is how.

---

## Start here: 5 minutes on your Mac

1. Open the `H1B_Tracker` folder in Finder.
2. Double-click **`START_HERE.command`**.
3. Follow the prompts. It will install the free **ntfy** app's notification
   channel for you and send a test alert to your phone.
4. When it's done, double-click **`RUN_MONITOR.command`** to begin monitoring.

That's it. A Terminal window opens and stays open — that window *is* the
monitor. Close it to stop.

**If macOS blocks the file** ("cannot be opened because it is from an
unidentified developer"): right-click the file → **Open** → **Open** in the
dialog. You only need to do this once. Alternatively, open Terminal, type
`chmod +x ` (with the trailing space), drag the file into the window, and press
Return.

### What the setup script does

- checks you have Python 3 (tells you the one command to install it if not)
- installs dependencies into a `.venv` folder *inside this directory only* —
  nothing goes into your system, and deleting the folder undoes everything
- runs `check_safety.py` and refuses to continue if the safety check fails
- **asks how you want to be alerted** (see below) and saves it to `.env`
- offers to send a real test message so you know it works before relying on it

---

## Choosing how you're alerted

Step 4 of setup walks you through each option. Re-run it any time:

```bash
./.venv/bin/python setup_notifications.py
```

| Channel | Cost | Speed | What it asks you for |
|---|---|---|---|
| **Phone push (ntfy)** | free | ~2 sec | nothing — it generates a private channel and shows you what to type into the app |
| **Email** | free | 10 sec – 5 min | your Gmail address + a Google **App Password** |
| **SMS** | ~1¢ each | 5–30 sec | Twilio SID/token/number + **your mobile in +91… format** |
| **Phone call** | ~2¢ each | 10–40 sec | same Twilio details; the only thing that reliably wakes you at 3am |
| **Telegram bot** | free | ~2 sec | a bot token from @BotFather + your chat id |

Pick as many as you like — they all fire independently, and one failing never
blocks the others.

**On the Gmail app password.** Your normal Google password will be rejected;
Gmail requires a 16-character App Password from
[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords)
(2-Step Verification must be on first). Google displays it in four groups of
four — paste it however you like, the spaces get stripped for you. The setup
warns you if the length looks wrong instead of letting you find out later
through a cryptic authentication error.

**On the phone number.** It must be full international format — `+919876543210`,
not `9876543210`. The setup re-prompts until it is.

**On cost.** SMS and calls are the only paid parts, and they're deliberately
conservative: SMS only fires above 0.70 confidence, calls above 0.85, and both
are capped per hour so a burst of source data can't run up a bill. Everything
else is free forever.

At the end, setup prints exactly which channels are live — using the app's own
validation, so what you see is what will actually happen at 3am:

```
  ON  ntfy
  ON  email -> amrita661m@gmail.com
  off  telegram_bot
  off  sms
  off  call
```

---

## The honest limitation of running it on your Mac

**It only checks while your Mac is awake.** Closed lid, sleeping, or shut down
means no checks and no alerts. `RUN_MONITOR.command` uses `caffeinate` to stop
the Mac sleeping on its own while it runs, but it can't help if you close the
lid or shut down.

It does send the same **daily heartbeat** as the GitHub setup, so you'll know
each morning whether it's still watching. Set `heartbeat_hours: 0` in the config
to turn that off.

For slots that appear at 4am, that's a real gap. Which brings us to:

---

## Always-on, still free: GitHub Actions (~20 minutes, no server)

Runs the check on GitHub's computers every 5 minutes, forever, whether your Mac
is on or not. Free.

**Your repo already exists:** <https://github.com/piyus22/H1B_Tracker>
and this folder is already connected to it. Steps 1–2 are done.

**1–2. ~~Create the repo~~** — done.

**⚠️ Check it is Public.** Repo → *Settings* → scroll to the bottom. Public
repos get unlimited free Actions minutes; **private repos get 2,000/month,
which a 5-minute cron burns through in about a week** and then simply stops
running. Your secrets don't live in the repo either way — they go in GitHub's
encrypted secrets store, which stays private even on a public repo. That's
exactly why every config file here uses `${NTFY_TOPIC}` placeholders.

**3. Push the code.** In Terminal:

```bash
cd ~/Documents/Github_Repo/H1B_Tracker
git add .
git status          # confirm .env is NOT listed
git commit -m "Add visa slot monitor"
git push
```

`.gitignore` already excludes `.env`, `.venv`, the databases and any Telegram
session file — I verified each one with `git check-ignore`. The `git status`
line above is worth actually reading before you commit, though.

**4. Add your secret.** Repo → *Settings* → *Secrets and variables* → *Actions*
→ *New repository secret*:

| Name | Value |
|---|---|
| `NTFY_TOPIC` | the topic from your local `.env` file |
| `SMTP_USER` | your Gmail address (optional) |
| `SMTP_PASS` | a Gmail **App Password** (optional) |
| `TG_BOT_TOKEN` / `TG_BOT_CHAT_ID` | Telegram bot (optional) |

Copy each value straight out of your local `.env` — that's what
`setup_notifications.py` wrote them to.

**This step is not optional.** Without it the workflow would run, find slots,
and have no way to reach you. To stop that from happening quietly, the workflow
now begins with a preflight check that **fails the run with a red X** and an
explanation if no notification secret is set. A green checkmark therefore means
alerts can actually reach you — not merely that the code ran.

**5. Turn it on and test it.** Repo → *Actions* tab. If you see "Workflows
aren't being run on this forked repository", click the button to enable them.
Then: *H1B_Tracker* → *Run workflow* → choose **test_alert** → *Run
workflow*.

Your phone should buzz within a minute. If it doesn't, click into the run and
read the log — the preflight step names exactly what's missing.

### After that: what runs, and when

| Schedule | What happens |
|---|---|
| every 5 min | the actual slot check |
| daily 08:30 IST | **heartbeat** — "still watching" ping to your phone |
| daily 11:47 IST | **keepalive** — stops GitHub switching the monitor off |

**Why a daily keepalive is necessary.** GitHub disables scheduled workflows in
any repository with no activity for 60 days — and *scheduled runs don't count as
activity*. Only commits reset that clock. So a monitor running flawlessly every
5 minutes still gets switched off after 60 days, silently, and you'd only find
out by noticing you'd stopped getting alerts. During a visa wait, that's the
failure that actually costs you something.

`keepalive.yml` runs daily and defends twice over:

1. **Calls GitHub's "enable workflow" API.** Re-enabling something already
   enabled is a harmless no-op, but if GitHub ever does disable it, this switches
   it back on within 24 hours.
2. **Pushes a dated marker commit** — but only when the repo has been quiet for
   40+ days. That's what genuinely resets the 60-day timer. It's deliberately
   infrequent; committing daily would bury your real history in noise.

**The daily heartbeat is separate**, and answers a different question: *"is this
thing still working?"* You get a message each morning:

> Your visa slot monitor is running. Alerts sent so far: 3. Your measured
> precision: 67%. Source status: visagrader — last usable data 0.3h ago.

It's sent at **low notification priority**, so it won't buzz like a real slot
alert. That's deliberate: if routine reassurance felt as urgent as a genuine
opening, you'd start swiping both away.

**If a morning passes with no heartbeat, something is wrong** — check the
Actions tab. That's the whole point: it converts ambiguous silence into a
signal you can act on.

### How often it ACTUALLY checks (important)

The workflow asks for every 5 minutes. **You will not get every 5 minutes.**

GitHub's `schedule` event is explicitly best-effort. In practice a `*/5` cron
fires more like **every 15–60 minutes**, and under heavy load (around :00 and
:30 past the hour, and midnight UTC) runs get delayed or dropped entirely.
Five minutes is the shortest interval GitHub *accepts*, not one it honours.

Also: on a brand-new repository, GitHub takes **15 minutes to over an hour**
to even notice a new cron schedule. Your first automatic run may not appear
for a while. That is not a fault.

**Why this matters less than it sounds.** VisaGrader is crowdsourced — its
rows are already minutes-to-hours old by the time they're published. Polling it
every 5 minutes instead of every 20 would not have caught slots any sooner,
because the *source* is the bottleneck, not the poller. You lose much less to
GitHub's throttling here than you would against a live feed.

**If the cadence proves too slow**, the fix is an external scheduler (cron-job.org,
Google Cloud Scheduler, etc.) calling GitHub's `workflow_dispatch` API on a real
timer. That needs a personal access token, so only bother if you find the delay
is actually costing you.

### Is it working?

Go to the **Actions tab** (the list, not an individual run). You want to see
runs appearing that say **"visa-slot-monitor"** *without* "Manually triggered".

Give it an hour before worrying. If two hours pass with no automatic run at all,
something is wrong — tell me.

---

## Fastest possible: your own free VM (~1 hour, more fiddly)

Only worth it if you want sub-minute checks and real-time Telegram monitoring.

Oracle Cloud's **Always Free** tier gives a genuinely free-forever ARM VM. Sign
up at oracle.com/cloud/free, create an Ubuntu instance, then:

```bash
git clone <your-repo> && cd H1B_Tracker
sudo bash deploy/install.sh
sudo nano /opt/vsm/.env        # paste in your secrets
sudo -u vsm /opt/vsm/.venv/bin/python -m vsm.main --test
sudo systemctl start vsm
journalctl -u vsm -f           # watch it work
```

**Be warned:** Oracle's signup is genuinely annoying, and ARM capacity is often
exhausted in Indian and US regions — you may need to retry over several days or
pick a different home region. Don't start here.

---

## Which should you pick?

| | Effort | Coverage | Check interval |
|---|---|---|---|
| **Your Mac** | 5 min | only while awake | 5 min |
| **GitHub Actions** | 20 min | 24/7 | 5 min, often late |
| **Oracle VM** | ~1 hour | 24/7 | 90 sec + real-time Telegram |

**My suggestion:** do the Mac setup today so you're covered tonight, then move to
GitHub Actions this weekend. Skip the VM unless the first two prove too slow.

---

## Everyday commands

Open Terminal, `cd` into this folder, then:

```bash
source .venv/bin/activate                    # once per Terminal window

python -m vsm.main --config config.safe.yaml --test      # test your alerts
python -m vsm.main --config config.safe.yaml --once      # check once now
python -m vsm.main --config config.safe.yaml --once --dry-run   # check, alert nobody
python check_safety.py                       # re-verify it can't touch your visa account

python -m vsm.alertlog list                  # every alert it has sent
python -m vsm.alertlog mark 3 real           # you checked; the slot was there
python -m vsm.alertlog stats                 # your real precision
python -m vsm.main --config config.safe.yaml --heartbeat  # "still alive?" summary
python setup_notifications.py                # change email / phone / channels
```

---

## If something goes wrong

**No test alert on your phone.** Check the topic in the ntfy app matches `.env`
character-for-character, and that notifications are enabled for ntfy in iOS/Android
settings. Then run the `--test` command above and read the error.

**"Setup hasn't been run yet."** Double-click `START_HERE.command` first.

**It's been quiet for days.** That's ambiguous by design, so the tool watches
itself — if a source breaks you'll get a *"Visa monitor: SOURCE PROBLEM"* alert,
which is different from a slot alert. If you're unsure, run
`python -m vsm.main --config config.safe.yaml --once --dry-run` and see whether
it's finding rows at all.

**You want to remove everything.** Delete the folder. Nothing was installed
outside it. If you deployed to GitHub, delete the repo; on a VM,
`sudo systemctl disable --now vsm && sudo rm -rf /opt/vsm`.
