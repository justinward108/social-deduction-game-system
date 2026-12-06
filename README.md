# remade-social-deduction

One Discord bot that runs two complete social deduction games:

| Game | Plays like | Command group | Default theme |
|---|---|---|---|
| `secret_gov` | Secret Hitler | `/gov` | **Council of Shadows** (Reformists, Usurpers, the Tyrant) |
| `quest` | The Resistance: Avalon | `/quest` | **The Expedition** (Explorers, Saboteurs, the Cartographer…) |

Both games can run at the same time, as many as you like. Each channel or thread can hold one
game of each kind, so a `/gov` game and a `/quest` game can even share a channel, and the same
people can play both. The games keep separate state, buttons and commands, so they never get in
each other's way. (You can still run just one game with `python -m hrbots secret_gov` or `quest`.)
There's no artwork: everything is text, emoji and Discord embeds. See `LICENSE.md` and `NOTICE.md`.

## What's implemented

**`/gov`** (5–10 players)
- Correct role counts and who-knows-whom for every player count
- 17-card deck (6 / 11), reshuffle when fewer than 3 cards remain
- Nomination with term limits (only the last chancellor is blocked with 5 left alive)
- Voting with live count and changeable votes; strict majority
- Election tracker, chaos on the third failure (top card, no power, term limits cleared)
- Every executive power for 5–6, 7–8 and 9–10 players: inspect loyalty (no repeats), peek,
  special election (turn order resumes correctly afterwards), execution
- Veto after 5 red policies, including a refused veto
- All four win conditions, plus "confirmed not the boss" announcements after 3 red policies

**`/quest`** (5–10 players)
- Team sizes for every player count; the 4th quest needs two fails at 7+
- Leader rotation after every vote; 5 rejected teams in a row loses for good
- Good players can only play success (enforced; they never see a fail button)
- Optional roles, toggled in the lobby: oracle, warden, mimic, phantom, rogue (the assassin is
  added automatically with the oracle), and the optional inspection token after quests 2–4
- Assassination phase after three successes

**Both**
- Lobby with Join / Leave / Start / Cancel buttons
- Everything private uses ephemeral messages (roles, hands, peeks, inspection results, quest
  cards), so the bot never DMs anyone and no one needs DMs open
- `role`, `notes` (your private results), `board`, `history`, `prompt` (re-post whose turn it is),
  `rules`, `replace @old @new` (host swaps in a replacement), `end`
- Restart-safe: games are saved to disk after every action and buttons keep working after a restart
- Stale buttons from earlier rounds or earlier games are refused
- Theme files rename everything players see

## Discord setup (once)

1. https://discord.com/developers/applications → **New Application**. Name it and set an avatar
   (use your own art; see Licensing below).
2. **Bot** tab → **Reset Token**, copy it. No privileged intents are needed; leave them off.
3. **OAuth2 → URL Generator**: scopes `bot` and `applications.commands`; permissions
   View Channels, Send Messages, Send Messages in Threads, Embed Links, Read Message History.
   Or use this URL with your application id:
   `https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot+applications.commands&permissions=274877991936`

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export DISCORD_TOKEN=...            # the bot's token
export DEV_GUILD_ID=...             # optional: your test server id, for instant slash commands
python -m hrbots                    # both games (or: secret_gov | quest for just one)
```

Without `DEV_GUILD_ID`, commands sync globally, which can take a while to show up the first time.

## Deploy on the Linode (systemd)

```bash
sudo mkdir -p /opt/hidden-role-bots /etc/hrbots
sudo chown modfather: /opt/hidden-role-bots
# copy or git clone this repo into /opt/hidden-role-bots, then:
cd /opt/hidden-role-bots
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

sudo cp deploy/example.env /etc/hrbots/hrbots.env      # paste the token in
sudo chmod 600 /etc/hrbots/hrbots.env
sudo cp deploy/hrbots.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hrbots
journalctl -u hrbots -f              # logs
```

The unit runs as `modfather`; change `User=` in `deploy/hrbots.service` to use a different account.
The two games save to separate subfolders (`data/secret_gov` and `data/quest`).

## How a game goes

1. `/gov new` or `/quest new` in a channel opens a lobby. Players press **Join**.
2. For `/quest`, the host toggles special roles on the lobby message.
3. The host presses **Start**. Everyone presses **See my role**.
4. The bot pings whoever needs to act and gives them a menu or button. Only that player's clicks
   count; anyone else gets a private "not your turn".
5. If someone drops out, the host runs `/gov replace @old @new`. The new player gets the same
   seat, role and private notes.

Each channel or thread holds one game of each kind at a time. For more simultaneous games, use more
channels or threads.

## Themes

Themes are JSON files in `themes/secret_gov/` and `themes/quest/`. Copy one, rename the values,
restart the bot, then pick it with `/gov new theme:<filename>`. Every key in the existing files
must be present.

Included:
- `themes/secret_gov/council.json` (default): original names
- `themes/secret_gov/classic.json`: the original Secret Hitler names, used under its CC license
- `themes/quest/expedition.json` (default): original names

## Licensing

Short version (I'm not a lawyer; this isn't legal advice):

- **Secret Hitler** is released under CC BY-NC-SA 4.0. Adapting it is allowed if you credit it,
  keep it non-commercial, and share changes under the same license. That license covers
  copyright only, not the trademark, so don't call the bot "Secret Hitler". The adapted files
  carry that license; see `LICENSE.md`.
- **Avalon / The Resistance** have no open license. Rules mechanics generally aren't protected
  by copyright, but rules text, names, art and trade dress are. The `/quest` game reimplements
  only the mechanics, with original names and text. Keep the publisher's names and art out of
  the bot's name, avatar and description. The publisher has threatened legal action against
  a game it saw as a clone before, so go further than the minimum.
- Don't use either game's art, logos or card layouts anywhere, including bot avatars and banners.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests cover:
- thousands of randomized full games through both rules engines
- targeted rules checks: term limits, special election order, investigations, veto, the
  2-fail quest, seer token passing, assassination
- complete games driven through the Discord layer with fake Discord objects: every click goes
  through the real custom IDs, and Discord's message/embed/component size limits are checked
- a game of each running at once in the same channel with overlapping players, plus both games
  loading together into one real discord.py bot
- save/reload after a restart
