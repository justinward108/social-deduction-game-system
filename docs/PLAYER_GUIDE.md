# Player guide

Two games, one bot. `/gov` is the hidden-government game and `/quest` is the quest-team game. Names
below are from the default themes; your host may use a different theme, but the rules are the same.
For short practice lessons, use `/learn`.

## Joining and your role

Press **Join** on the signup post. When the game starts, press **See my role**: only you can see it.
You also get a DM copy. `/gov role` (or `/quest role`) shows it again any time.

Private results (an inspection, a peek, the inspection token) appear privately when you get them, by
DM, and in `/gov info` / `/quest info`.

The bot pings you when it's your turn and gives you a menu or button. If a message gets buried,
`/gov prompt` re-posts it.

## /gov in one minute

- Most players are **Reformists**; a few secret **Usurpers** include **the Tyrant**. Usurpers know
  each other. The Tyrant knows them only in 5–6 player games.
- Each round the **Speaker** nominates a **Steward**; everyone votes **Aye** or **Nay**; a strict
  majority elects them. The Speaker draws 3 policies, discards 1 in secret, and passes 2; the Steward
  enacts 1.
- Reformists win with 5 Reforms or by exiling the Tyrant. Usurpers win with 6 Decrees, or by electing
  the Tyrant as Steward after 3 Decrees.
- Some Decrees give the Speaker a power: inspect someone's party, peek at the top 3, choose the next
  Speaker, or exile someone. After 5 Decrees the Steward can propose a veto.
- Three failed governments in a row force the top policy into effect.
- If you're exiled, you can't post in the game channel. Use dead chat.

## /quest in one minute

- Most players are **Explorers**; a few hidden **Saboteurs** know each other.
- The **Expedition Leader** picks a party; everyone votes **Approve** or **Reject**. Leadership passes
  after every vote. Five rejected parties in a row on one expedition and the Saboteurs win.
- On an expedition, Explorers can only play **Succeed**; Saboteurs may play **Sabotage**. One Sabotage
  fails it, except the starred 4th expedition with 7+ players, which needs two.
- Three successes and the Explorers win, unless the **Hunter** then names the **Cartographer**.
  Three failures and the Saboteurs win.

## Voting

Use the vote buttons. You can change your vote until everyone has voted. If the host turned typed
votes on, you can also type the vote word (for example `Aye`, `Nay`, `Approve`, `Reject`, or
`vote: approve`); the bot reacts ✅ when it counts. With deadlines on, a missing vote counts as no.

`/gov votes` shows how everyone voted (`history:True` lists every vote and change with times).
`/gov votestats` shows each player's voting record against what happened, using only public results
until the game ends.

## Claims

Claim whatever you like out loud, true or false. To put a claim on the record:

- `/gov claim cards:RRD` (3 letters as Speaker, 2 as Steward; letters are the first letters of the
  theme's policy names), `inspected:@x result:`, `peek:`, `note:`.
- `/quest claim role:`, `examined:@x result:`, `note:`.

`/gov claims` / `/quest claims` show the board. It flags claims that can't both be true (like a
Speaker's RRD and a Steward's DD), counterclaims, and inspections nobody publicly did. Claims are
**never** checked against the real cards or roles. `unclaim` withdraws yours.

## Private notes

`/notes edit` opens a private notebook (up to 4,000 characters per game) that only you can read; it
survives restarts and the end of the game. `/notes view` shows it; `/notes clear` empties it. If both
games are running in the channel, pick one with `game:`.

## Fair play

- Don't screenshot, paste or forward your role, hand or results. Claim in words instead.
- Team chat is for your team only (in `/gov` the Tyrant isn't in it; in `/quest` the Drifter isn't).
- Eliminated players stay quiet in the game channel.
- Need to leave? Press **Leave** or use `/gov quit`. The host will bring in a substitute.

## Quick command card

| | |
|---|---|
| `/gov role` · `/gov info` | your role · your private results |
| `/gov board` · `/gov history` | the board · every government |
| `/gov votes` · `/gov votestats` | votes on a government · voting records |
| `/gov claim` · `/gov claims` · `/gov unclaim` | claims |
| `/gov sub join` · `/gov quit` | substitutes · leaving |
| `/gov rules` · `/learn` · `/help` | rules · lessons · commands |
| `/notes edit` · `/notes view` | your private notebook |

(Swap `/gov` for `/quest` in the other game.)
