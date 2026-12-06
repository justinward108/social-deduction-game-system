# Host guide

This bot runs two games: **Secret Hitler** (`/sh`) and **The Resistance: Avalon** (`/avalon`).
Everything below works the same for both; swap `/sh` for `/avalon`. The bot is the GM, so you can
host and play at the same time.

## Your first game

1. In the game channel: `/sh new` (options: `theme`, `timing`, `step_hours`, `players`).
   You're signed up automatically; press **Leave** if you're only hosting.
2. Players press **Join**. Full? Join puts them on the sub list.
3. Avalon only: toggle special roles on the signup post (Merlin comes with the Assassin; Percival, Morgana,
   Mordred, Oberon and the Lady of the Lake are optional).
4. Press **Start** (or `/sh start`). Everyone presses **See my role**. Roles are also DMed.
5. The bot pings whoever needs to act and gives them a menu or button. Only that player's clicks count.

## Who can host

`/config` (server admins only) sets an **admin role** (can control any game), a **host role** (can
open games) and the **server timezone** for reading deadlines. With no host role set, anyone can open
a game.

## Timing

Pick per game when you open it, or change it with `/sh host settings`:

- **Live**: no deadlines; play straight through.
- **Deadlines**: every step (nomination, vote, hands, powers, team proposal, quest cards…) gets a
  deadline of `step_hours` (default 24), optionally moved to a clock time (`clock: 20:00`).
  Reminders go out before it (`reminders: 6,1` = 6 hours and 1 hour before), pinging whoever the
  step is waiting on.

When a deadline passes, `on_timeout` decides:

- **auto** (default) applies the default action:
  - Secret Hitler: a missed nomination passes the presidency and counts as a failed government; missing
    votes count as no; a missed hand is played at random; a missed veto answer is a refusal; a missed
    power picks a random legal target. Any private result (a peek, an inspection) still reaches the president by DM if DM copies are on, and always in `/sh info`.
  - Avalon: a missed proposal passes leadership and counts as a rejected team; missing votes count
    as reject; missing quest cards count as Success; a missed Lady of the Lake use or Assassin guess is random.
- **host** posts that time is up and pings you; nothing happens until you act.

Host commands: `/sh host deadline when:` (`fri 9pm`, `Nov 24 8pm`, `6h`, or `none`),
`/sh host extend by:` (`2h`, `1d`), `/sh host skip` (apply the default action now).
Deadlines display in each reader's own timezone. The bot checks every 20 seconds and catches up after
a restart.

## Settings

`/sh host settings` (channel options lock when the game starts):

| Setting | Default | What it does |
|---|---|---|
| `timing` | live | live or deadline |
| `step_hours` | 24 | default length of each step's deadline |
| `clock` | — | move deadlines to this clock time |
| `reminders` | 6,1 | reminder hours before a deadline |
| `on_timeout` | auto | auto or host |
| `team_chat` | on | private chat for the Fascists / Minions of Mordred |
| `dead_chat` | on | chat for executed Secret Hitler players |
| `player_rooms` | off | a private room per player with copies of their role and results |
| `dm_private` | on | DM copies of roles and private results |
| `text_votes` | on | typed votes (also needs `TEXT_VOTES=true` on the bot) |

## Channels the bot makes

At the start it creates a category with:

- **host**: replacement requests, deadline notices, problems. **If you (or any co-host or GM
  assistant) are playing, it gets no secret information.** If no host plays, it gets the full role
  list and a copy of every private result.
- **team chat**: the Fascists (never Hitler) or the Minions of Mordred (never Oberon). Non-playing hosts
  can see it.
- **dead-chat** (Secret Hitler): executed players.
- **player rooms** (if on).

It also creates a mentionable "Players" role (and a "Dead" role in Secret Hitler). Executed players are
muted in the game channel; the channel's original permissions are saved first and restored when the
game ends. Players with Discord Administrator can bypass mutes; the bot warns you about them.

`/sh host cleanup` (after the game) deletes the channels and roles.

## People

- **Substitutes**: `/sh sub join|leave|list` or the **Sub list** button.
- **Leaving**: a player's **Leave** button or `/sh quit` after the start asks for a replacement; so
  does leaving the server.
- **Replacing**: `/sh host replace player:@old` (uses the first sub) or add `new:@someone`. The new
  player takes the seat, role and private results and gets them by DM. Anyone who has held a
  Fascist, Hitler or evil seat in this game can't take a Liberal or good seat.
- **Co-hosts**: `/sh host cohost member:@x` (full host controls). Once the host room holds secrets,
  a player can't be made co-host.
- **Transfer**: `/sh host transfer new_host:@x`.
- **Assistants**: `/sh host assistant member:@x scope:` `player` (one player's room), `team` (the team
  chat, e.g. an executed Fascist if your rules allow it) or `gm` (every room; non-players only).
  `remove:True` takes access away. Assistants can't act in the game or use host controls.

## During the game

- `/sh board`, `/sh history`, `/sh votes [round] [history]`, `/sh votestats`, `/sh claims` work
  for everyone. While the game runs, vote stats only use public results; a non-playing host sees the
  alignment-based version privately.
- `/sh prompt` re-posts whose turn it is if the message got buried.
- `/sh host announce text:` posts and pins an announcement (no pings).
- `/sh host lock` / `/sh host unlock` stop or allow living players posting in the game channel
  (executed and replaced players stay muted either way).
- `/sh host modkill player:@x` (Secret Hitler only, between governments) removes a player without using
  a power. If that was Hitler, the bot asks you to end the game with the winner your rules call for.
- `/sh host end winner:` ends now and reveals roles; `/sh host cancel` cancels.

Pinned automatically: signups, the start, enacted policies and quest results, executions, special
elections, the assassination phase, announcements, deadline changes and the result. If a pin fails
(permission or Discord's pin limit) the message stays posted and you get one warning; old pins are
never removed.

## Themes

Themes rename everything players see. They're JSON files in `themes/secret_gov/` and `themes/avalon/`
on the server; copy one, edit the words, restart the bot, and pick it with `theme:` in `/sh new`.

## Troubleshooting

- **Commands don't show up**: global registration can take up to an hour. Set `DEV_GUILD_ID`.
- **No channels were made**: the bot needs Manage Channels and Manage Roles, and its role must be
  above the roles it hands out. The game still works without channels.
- **Someone's DMs are closed**: they can always press **See my role** or use `/sh role` and
  `/sh info`. You're told privately whose DMs failed.
- **A button says it's out of date**: the game moved on; use the newest message or `/sh prompt`.
- **Two games in one channel**: fine. Typed votes that would fit both open votes are refused with a
  hint to use the buttons, and `/notes` asks which game you mean.
