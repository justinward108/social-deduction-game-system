# remade-social-deduction

One Discord bot that runs two complete social deduction games, built on the same systems as
[The Modfather](https://github.com/justinward108/the-modfather):

| Command | Plays like | Default theme |
|---|---|---|
| `/gov` | Secret Hitler | **Council of Shadows** (Reformists, Usurpers, the Tyrant) |
| `/quest` | The Resistance: Avalon | **The Expedition** (Explorers, Saboteurs, the Cartographer…) |

Both games can run at the same time: each channel or thread holds one game of each kind, so a
`/gov` game and a `/quest` game can even share a channel with the same people playing both.
There's no artwork: everything is text, emoji and embeds. See `LICENSE.md` and `NOTICE.md`.

**Hosting? Read the [host guide](docs/HOST_GUIDE.md).** **Playing? Read the [player guide](docs/PLAYER_GUIDE.md).**

## Features

**The games**
- `/gov` (5–10 players): correct role counts and who-knows-whom, 17-card deck with reshuffles, term
  limits, the failed-government tracker and chaos, every power for every player count (inspect,
  peek, special election, execution), veto, all four win conditions
- `/quest` (5–10 players): team sizes per player count, the two-fail 4th quest at 7+, leader rotation,
  five rejections losing, good players limited to success, optional roles (oracle + assassin, warden,
  mimic, phantom, rogue) and an optional inspection token, assassination

**From The Modfather**
- **Signups** post with Join / Leave / Sub list; a max player count; host add/remove; the post is
  pinned, kept after the start ("signups closed"), restorable with `host signups`, and repaired after
  a restart
- **Substitutes**: sub list, `quit`, automatic replacement requests when a player leaves the server,
  `host replace` (defaults to the first sub). **Re-entry rule:** anyone who has held a hidden-team
  seat can't take a majority-team seat
- **Hosts**: co-hosts, host transfer, scoped assistants (one player's room, the team chat, or a full
  GM overview for non-players)
- **Channels**: a host room, a hidden-team chat (on by default; **the Tyrant and the rogue are left
  out**, because they don't know their team), dead chat for eliminated players, optional private
  player rooms, game roles for pinging; `host cleanup` deletes them afterwards
- **Private information** is shown privately when you act, with durable DM copies (and player-room
  copies). If no host is playing, the host room gets the secret overview and every private result;
  **if any host is playing, the host room gets nothing secret**
- **Muting**: eliminated `/gov` players can't post in the game channel; the channel's original
  permissions are saved first and restored at the end
- **Pins**: signups, the game start, enacted policies and quest results, executions, special
  elections, the assassination phase, announcements, deadline changes and the result
- **Timing per game**: live, or a deadline on every step with reminders and a default action when it
  passes (or the host decides). `host deadline`, `host extend`, `host skip`; deadlines show in each
  reader's own timezone
- **Typed votes** (`Aye`, `Nay`, `vote: approve`…) alongside the buttons
- **Vote history** with times and changes; **vote stats** that only use public results while the
  game runs and show the full breakdown afterwards
- **Claims**: `/gov` card claims per government with impossible combinations flagged, inspection and
  peek claims checked against the public record; `/quest` role claims with counterclaims flagged
- **Host announcements**, manual channel lock/unlock, cancel, end (with or without naming a winner), modkill (`/gov`)
- `/help` command browser, `/learn` lessons with practice questions, the 4,000-character `/notes`
  notebook (kept after the game; stale edits are never saved over newer ones), `/config` for the
  admin role, host role and server timezone
- **Saved in SQLite** after every action; games, deadlines and buttons resume after a restart

Not brought over because they don't fit these games: the web dashboard and AI theme drafts (themes
are JSON files for now), role editing, custom night actions, death-reveal options, resurrection,
revives, and modkill in `/quest` (its team sizes are fixed, so replace the player instead).

## Setting up

### 1. Discord application

1. https://discord.com/developers/applications → **New Application**. Name it and give it your own avatar.
2. **Bot** tab → *Reset Token* → copy it. Under *Privileged Gateway Intents* turn on **Server
   Members Intent** (replacement requests when someone leaves) and, if you want typed votes,
   **Message Content Intent** (then set `TEXT_VOTES=true`).
3. Invite it (replace CLIENT_ID):
   `https://discord.com/oauth2/authorize?client_id=CLIENT_ID&scope=bot+applications.commands&permissions=2252074960112720`
   (View Channels, Send Messages, Send in Threads, Embed Links, Read History, Add Reactions,
   Manage Channels, Manage Roles, Pin Messages.)
4. In Server Settings → Roles, drag the bot's role **above** the roles it should manage.

### 2. Linode

```bash
git clone https://github.com/justinward108/remade-social-deduction.git && cd remade-social-deduction
sudo bash deploy/install.sh
sudo nano /opt/hrbots/app/.env        # DISCORD_TOKEN, DEFAULT_TIMEZONE
sudo systemctl start hrbots
journalctl -u hrbots -f               # logs
```

`install.sh` creates an `hrbots` system user and installs into `/opt/hrbots`; the database lives in
`/opt/hrbots/data/`. To update: `git pull && sudo bash deploy/update.sh` (it backs up the database
first; running games resume, deadlines included). It runs alongside The Modfather without clashing.

Slash commands registered globally can take up to an hour to appear the first time. Set
`DEV_GUILD_ID` to your server's id for instant registration while testing.

### 3. Running on your own machine

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                  # set DISCORD_TOKEN, and DB_PATH=hrbots.db
python -m hrbots                      # both games (or: secret_gov | quest for just one)
python -m pytest -q
```

## Themes

Themes are JSON files in `themes/secret_gov/` and `themes/quest/`. Copy one, change the words,
restart the bot, then use `/gov new theme:<filename>`. Every key in the existing files must be
present. Included: `council` (default) and `classic` (the original Secret Hitler names, used under
its CC license) for `/gov`; `expedition` (default) for `/quest`.

## Licensing (short version; not legal advice)

- **Secret Hitler** is CC BY-NC-SA 4.0. The adapted files carry that license: credit it, keep it
  non-commercial, share changes under the same license. The license doesn't cover its trademark, so
  don't call the bot "Secret Hitler".
- **Avalon / The Resistance** have no open license. `/quest` reimplements only the mechanics with
  original names and text. Keep the publisher's names and art out of the bot's name, avatar and
  description.
- Don't use either game's art, logos or card layouts anywhere.

## Tests

`python -m pytest -q` runs:
- thousands of random full games and deadline-only games through both rules engines, saving and
  reloading the game between steps
- complete games for every player count through the Discord layer with fake Discord objects (real
  custom IDs, Discord size limits checked), a real SQLite file, and a restart in the middle
- every feature above: signups, subs, replacements and the re-entry rule, hosts and secrets,
  channels and muting, deadlines, typed votes, claims, vote stats and history, modkill, end and
  cleanup, notes, config, help and lessons, and both games running in one channel
- any exception the bot logs fails the test

**Not yet run against a live Discord server.** Do a test game with a few alts first.
