# Player guide

The Social Deduction Game System runs two games: **Secret Hitler** (`/sh`) and **The Resistance: Avalon** (`/avalon`). For short
practice lessons, use `/learn`. This guide is also in the bot: `/guide`.

## Joining and your role

Press **Join** on the signup post. When the game starts, press **See my role**: only you can see it.
You also get a DM copy. `/sh role` (or `/avalon role`) shows it again any time.

Private results (an investigation, a policy peek, the Lady of the Lake) appear privately when you get them, by
DM, and in `/sh info` / `/avalon info`.

The bot pings you when it's your turn and gives you a menu or button. If a message gets buried,
`/sh prompt` re-posts it.

## Secret Hitler in one minute

- Most players are **Liberals**; a few secret **Fascists** include **Hitler**. Fascists know each
  other and Hitler. Hitler knows them only in 5–6 player games.
- Each round the **President** nominates a **Chancellor**; everyone votes **Ja!** or **Nein**; a strict
  majority elects them. The President draws 3 policies, discards 1 in secret, and passes 2; the
  Chancellor enacts 1.
- Liberals win with 5 Liberal policies or by executing Hitler. Fascists win with 6 Fascist policies, or
  by electing Hitler Chancellor after 3 Fascist policies.
- Some Fascist policies give the President a power: investigate someone's party, peek at the top 3,
  call a special election, or execute someone. After 5 Fascist policies the Chancellor can propose a
  veto.
- Three failed governments in a row force the top policy into effect.
- If you're executed, you can't post in the game channel. Use dead chat.

## Avalon in one minute

- Most players are **Loyal Servants of Arthur**; a few hidden **Minions of Mordred** know each other
  (except Oberon, if he's in play).
- The **Leader** picks a team; everyone votes **Approve** or **Reject**. Leadership passes after every
  vote. Five rejected teams in a row on one quest and evil wins.
- On a quest, good players can only play **Success**; evil players may play **Fail**. One Fail ruins
  it, except the starred 4th quest with 7+ players, which needs two.
- Three successes and good wins, unless **the Assassin** then names **Merlin**. Three failures and
  evil wins.

## Voting

Use the vote buttons. You can change your vote until everyone has voted. If the host turned typed
votes on, you can also type the vote word (for example `Ja`, `Nein`, `Approve`, `Reject`, or
`vote: approve`); the bot reacts ✅ when it counts. With deadlines on, a missing vote counts as no.

`/sh votes` shows how everyone voted (`history:True` lists every vote and change with times).
`/sh votestats` shows each player's voting record against what happened, using only public results
until the game ends.

## Claims

Claim whatever you like out loud, true or false. To put a claim on the record:

- `/sh claim cards:LLF` (3 letters as President, 2 as Chancellor; L = Liberal, F = Fascist),
  `inspected:@x result:`, `peek:`, `note:`.
- `/avalon claim role:`, `examined:@x result:`, `note:`.

`/sh claims` / `/avalon claims` show the board. It flags claims that can't both be true (like a
President's LLF and a Chancellor's FF), counterclaims, and inspections nobody publicly did. Claims are
**never** checked against the real cards or roles. `unclaim` withdraws yours.

## Private notes

`/notes edit` opens a private notebook (up to 4,000 characters per game) that only you can read; it
survives restarts and the end of the game. `/notes view` shows it; `/notes clear` empties it. If both
games are running in the channel, pick one with `game:`.

## Fair play

- Don't screenshot, paste or forward your role, hand or results. Claim in words instead.
- Team chat is for your team only (Hitler and Oberon aren't in it).
- Executed players stay quiet in the game channel.
- Need to leave? Press **Leave** or use `/sh quit`. The host will bring in a substitute.

## Quick command card

| | |
|---|---|
| `/sh role` · `/sh info` | your role · your private results |
| `/sh board` · `/sh history` | the board · every government |
| `/sh votes` · `/sh votestats` | votes on a government · voting records |
| `/sh claim` · `/sh claims` · `/sh unclaim` | claims |
| `/sh sub join` · `/sh quit` | substitutes · leaving |
| `/sh rules` · `/learn` · `/help` · `/guide` | rules · lessons · commands · this guide |
| `/notes edit` · `/notes view` | your private notebook |

(Swap `/sh` for `/avalon` in the other game.)
