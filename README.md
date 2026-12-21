# Kinnect

Text Kinnect, answer seven quick questions, and get everyone at your in-person event you should meet, best fit first, with what you already have in common so the first hello isn't awkward. Built for the Merry Shipmas Linq challenge.

## Conversation

| Step (`people.step`) | Kinnect says | Their reply is saved to |
|---|---|---|
| *(first text, anything)* | "Hey! I'm Kinnect. I find the people at your in-person event you'll click with, and what you already share, so saying hi is easy. Which event are you going to? Send the Luma link or the name, like Merry Shipmas." | — |
| `event` | "Got it. What's your name?" (or "Did you mean <event>?", see Events) | `event_key`, `event_label`, `event_link` |
| `name` | "Nice to meet you, <first name>! What's your current title?" | `name` |
| `title` | "And which company are you at?" | `title` |
| `company` | "Thanks! What's your LinkedIn link? It's only shared with a match if you say yes to their request. Reply SKIP to skip." | `company` (and `what_they_do` = "<title> at <company>") |
| `linkedin` | "Nice. What are you into? A few interests is perfect." | `linkedin` (normalised to `https://www.linkedin.com/in/<name>`, or null on SKIP) |
| `interests` | "Last one: who do you want to meet tonight?" | `interests_raw` |
| `wants` | "You're in! X people at <event> match you. Want the list?" | `wants_raw`, then the profile |
| `ready` | On YES or MATCHES: every real person who fits, best fit first (up to 25, then "+N more"), each with a reason and an "Open with" line; then "Bots for demo:" with up to 3 demo profiles; then how to follow up and their private dashboard link | — |
| `waiting` | Nobody fit when they finished: "You're one of the first at <event>! I'll text you as soon as someone who fits joins." | — |

In match lists and "New match" texts, people are shown by first name, title and company, e.g. "1. Priya, ML Engineer at Ledgerly: <reason>". Phone numbers are never shown, and names are logged as `[name]` in `/api/turns`. People who signed up before names existed are shown by role. The next time they text, they're asked for name, title and company (tracked in `people.asking`), and their profile is then rebuilt. They stay matchable meanwhile. Demo bots show as "Bot N, <title> at <company> (demo)".

`RESET` starts over at any point. `BACK` while answering goes back one question. `MATCHES` re-sends the current list at any time after finishing. After finishing, these also work, by text, in the browser tester and in the dashboard chat:

| Text | What happens |
|---|---|
| `MET 1: we talked about evals` (or `MET Priya - coffee`) | Saves a private note on that person, with a two-sentence summary and a LinkedIn note under 300 characters, ready to paste. |
| `LINKEDIN 1` (or `LINKEDIN Priya`) | Asks them for their LinkedIn. They get a text and reply YES or NO (or send their link if they skipped it). Only on YES does it reach you. Once per pair, 5 asks an hour. Demo profiles can't be asked. |
| `LINKEDIN linkedin.com/in/you` | Saves or changes your own LinkedIn. |
| `DASHBOARD` | Sends your private dashboard link again. |
| `EDIT` (or `EDIT 3`, `EDIT title`) | Shows your profile numbered 1–7 (event, name, title, company, LinkedIn, interests, who you want to meet). Reply with a number, then the new answer. Role, tags and embedding are rebuilt, so MATCHES reflects it. A new event gets the same "Did you mean …?" check. DONE keeps everything. |
| an iMessage voice memo | Kinnect doesn't listen to audio. It replies with a tip: tap the mic on your keyboard and talk, and your phone types it. | The first message never contains a link: a link in a first text raises the risk of the line being flagged.

**Events.** A Luma link (`lu.ma/x` or `luma.com/x`, with or without `?tk=`) becomes `luma:x`. Another link becomes `url:host/path`, and a typed name becomes `name:` plus its lowercased letters and digits, so "Merry Shipmas" and "MerryShipmas" are the same event. People only match when their keys are equal, so different spellings are clubbed into one key before saving:

- **Aliases.** The `event_aliases` table (and `EVENT_ALIASES` in `app/event_match.py`, kept in sync) maps known spellings and links to one event. "Merry Shipma", "Mery Shipmas", "merryshipmas" and `luma.com/9t2p2jjs` all become "Merry Shipmas". Re-running `schema.sql` moves anyone saved under an alias. To add one, insert a row and add it to `EVENT_ALIASES`.
- **Typos.** A typed name of 5 or more letters is compared with the events people already joined (`known_events()`). A near-certain match (similarity 0.9 or more, e.g. "Croisant Club") is merged: "Got it: Croissant Club. What's your name?". A plausible one (0.75 or more, or one name inside the other, e.g. "Merry Shipmas NYC" or "Shipmas") gets a question with both options: "Did you mean Merry Shipmas? Which event are you at? 1. Merry Shipmas 2. Merry Shipmas NYC (a separate event). Reply 1 or 2." The browser demo shows the two event names as buttons. The person waits at step `event_confirm`, with the suggested key in `asking`. 1, YES or the suggested name joins it; 2, NO or the name they typed keeps theirs; anything else is treated as a new answer.

**Profile.** After the last answer, the answers go to the LLM once, with the title as the main input for `role`. It returns JSON with `role`, 3 to 6 `tags` and `wants_roles`, which are saved to the row. The string `Role: … Title: <title> at <company>. Interests: … Wants to meet: …` is embedded and stored in `people.embedding` (pgvector).

**Matching.** `match_people(person_id, event, match_limit)` in Postgres returns finished profiles at the same event with their cosine similarity. The server then scores each one:

```
score = 0.5 × role fit + 0.3 × tag overlap + 0.2 × vector similarity
```

- **Role fit** is 1 if each is who the other wants to meet, 0.5 if it's only true one way, and 0 otherwise. "ML engineer" counts as an "engineer", and plurals are ignored. Related words count as the same (`_SAME` in `app/matching.py`): ML, AI, LLM, gen AI and machine learning are one field, and developer, dev and SWE are "engineer". So an "ML engineer" fits someone who wants an "AI engineer". The same applies to interest tags.
- **Tag overlap** is the Jaccard overlap of the two tag sets.
- **Vector similarity** is the cosine similarity, clamped to 0..1.

A person "matches you" at a score of 0.2 or more (`MATCH_MIN_SCORE`). On YES, the LLM writes one line per match. Matches are shown by role and reason only; no phone numbers or contact details are shared.

**Nobody clears the bar.** If people are at your event but none scores 0.2, Kinnect doesn't say you're first. It replies "You're in! No strong fit at <event> yet, but 2 others are here. Want to see who? Reply YES.", and YES or MATCHES lists them under "No strong fit at <event> yet, but here's who's there:". You stay `waiting`, and a heads-up still comes when someone who fits joins. Heads-up texts only ever go to people who clear the bar. "You're one of the first" is only sent when nobody else at the event has finished.

**Live match notifications.** When someone finishes, everyone already finished at the same event who scores 0.2 or more with them gets a text: "New match at <event>: <role>, <one-line reason>. Reply MATCHES to see your list." Scores are symmetric, so this is the same set as the newcomer's own matches. A waiting person who gets one moves to `ready`. The newcomer's reply is sent first, and the heads-ups follow.

- **No duplicates:** each (person, matched person) pair is notified at most once. This is a unique pair in `match_notifications`.
- **Hourly cap:** each person gets at most 3 heads-ups per rolling hour (`NOTIFY_MAX_PER_HOUR`). Heads-ups over the cap are skipped, not queued, and those matches still show up under MATCHES.
- **Atomic checks:** `claim_match_notification()` checks the pair and the cap and records the claim in one locked step, before the text is sent. If a text fails to send, that pair isn't retried.

**Demo bots Bot1, Bot2, Bot3.** These three profiles (`app/demo_bots.py`, `people.match_everyone = true`) match every profile at every event, from both texters and browser testers. They let a first-timer picture the payoff. When you're first at an event, the reply adds "Want to see 3 demo matches meanwhile? Reply YES.", and YES or MATCHES then shows the 3 demo matches. Bots:

- come after every real person, and get their own "Bots for demo:" section after the real people,
- are never counted in "X people match you",
- are always tagged "(demo)",
- are never texted or sent heads-ups.

`schema.sql` inserts them, so running it is enough. The app also creates them on startup if they're missing, and fills in their embeddings when an LLM key is set. Set `DEMO_BOTS=0` to stop the app creating them.

**15 demo attendees for Merry Shipmas.** `supabase/demo_attendees.sql` adds "Bot 1"–"Bot 15" (+1-555-0100 to 0114) at Merry Shipmas, built from the challenge's `attendees.csv` without names, emails or LinkedIn. Paste it into the Supabase SQL editor; it's safe to re-run. Unlike Bot1–Bot3 they only match at Merry Shipmas and score like anyone else, they're shown with "(demo)", and they're never texted. They have no embeddings. `scripts/load_bots.py` does the same from any CSV, with LLM-built profiles.

**One pool for texters and browser testers.** Everyone at an event matches everyone else there, whether they texted or used the browser tester, so both get the same results. Heads-ups go by the recipient: texters get a text, even when the newcomer is a browser tester; a browser tester's heads-up is only recorded in the turns log, since there's no phone to text.

**Without an LLM key.** If neither `NEBIUS_API_KEY` nor `LLM_API_KEY` is set or the provider fails, the flow keeps working. Answers are used as written, and there's no vector similarity.

## Nebius Token Factory

With `NEBIUS_API_KEY` set, the model calls that build matches run on [Nebius Token Factory](https://tokenfactory.nebius.com) through its OpenAI-compatible API:

- **Model:** `Qwen/Qwen3-30B-A3B-Instruct-2507` (set by `NEBIUS_MODEL_ID`; that's also the default).
- **Endpoint:** `https://api.tokenfactory.nebius.com/v1`, the global URL.
- **Where it's called:** `app/llm.py`. `LLM.__init__` creates the Nebius `AsyncOpenAI` client (`chat_client`), and `LLM._json` sends every chat completion through it. These calls use it:
  - `extract_profile`: one call per signup that turns the answers into role, tags and who they want to meet;
  - `match_copy`: the reason and the "Open with" line for every match in a list, in one call (saved per pair, so a repeat list makes no call);
  - `why_lines`: the reason in heads-up texts;
  - `memo`: the two-sentence summary and LinkedIn note for "I met them" notes.
- **Embeddings** stay on the `LLM_*` provider (`LLM.embed`). Without `LLM_API_KEY` there's no vector similarity, and matching uses role fit and tags.
- **Timing:** each call is timed in `LLM._json` and collected per message by `track_model_calls()`. `POST /api/brain` returns `model` and `latency_ms` (total for that reply). Every reply that used a model logs "Answered by Qwen/Qwen3-30B-A3B-Instruct-2507 in 812 ms". The browser demo no longer shows this line (a tester read it as debug output); it carries a quiet "Texting runs on Linq. … written by Qwen on Nebius Token Factory" note instead, and the footer credits both.

Without `NEBIUS_API_KEY`, the same calls go to the `LLM_*` provider, as before.

## What's new in v23

- **Dashboard greeting fits your setup state.** Opened before you've finished the questions, the dashboard chat says "You haven't finished setting up yet…", offers only RESET and hints "Your answer", instead of MATCHES, MET 1 and LINKEDIN 1.

## What's new in v22

- **Landing page example matches the app.** The example chat now goes from the last answer straight to "You're in!", the ranked top 3 and "Reply MORE", with no "Want the list?" step or bots.
- **Dashboard chat follows the question.** Its buttons and input hint come from the server, like the browser tester, so during setup you see the question's own options instead of MATCHES and LINKEDIN 1.
- **Dashboard updates right after a chat reply,** so RESET switches the panel to "Finish the questions first" at once.

## What's new in v21

- **RESET is a real fresh start.** It now also clears your met notes and the LinkedIn requests you sent. Older saved LinkedIn notes have em dashes removed when shown.
- **Dashboard matches the chat.** Demo bots only show when no real person fits.
- **Clearer counts.** The footer says "N people have texted Kinnect across all events", so it isn't read as the organizer's per-event count.
- **MORE is easier to find.** Once you're done, the input hint says "MORE, MATCHES or DASHBOARD", and the landing page lists MORE under Commands.

## What's new in v20

- **Match reasons can't make things up.** "Who you wanted to meet" is now written by Kinnect from the person's real title ("They're an ML engineer, who you wanted to meet."), never by the model, which had copied "founder" from its own example. Any reason or opener that claims something shared ("you both", "too") must name an interest the two people really share, or it's replaced with a plain line. No em dashes.
- **Saved lines rewritten.** Every saved match line is rebuilt the next time it's viewed, so old lists (like "at Acme like you") are gone.
- **Shorter first list.** The first list shows your top 3; "Reply MORE" shows the rest, then the loose fits. Demo bots only appear when there's no real fit.
- **No edit pencil on START.**

## What's new in v19

- **Sample run no longer shows the list twice.** The sample button used to send a final YES left over from before v17, which made Kinnect repeat the match list. It now sends YES only when the reply asks for it (an empty pool offering demo matches).
- **Skip to matches.** While the sample runs, a "Skip to matches" button answers the remaining questions in the background and jumps straight to Sam's match list.

## What's new in v18

- **Match lists say how they're ranked.** The header now reads "Your matches at {event}, ranked by who you asked to meet, then shared interests:", and the dashboard shows the same line under "Best fit first". A tester asked why someone with three shared interests ranked below someone with fewer: people in the role you asked for come first.

## What's new in v17

- **Strong fits first, loose fits on request.** The list shows only the people who are exactly who you asked to meet. Then: "Want loose fits too? 4 more people are not exactly who you asked for, but share an interest with you. Reply MORE." MORE lists them, numbered after the strong fits. The dashboard has a "Loose fits" section.
- **Matches right away.** When strong fits exist, the list comes straight after the last answer, with no "Want the list? Reply YES" step. Only when nobody is exactly who you asked for does Kinnect ask first, and then there's a Yes button.
- **Truthful reasons.** Qwen gets `same_company` and `who_you_want` flags and only says "you both" about interests you actually share. Exact duplicate profiles show once.
- **The chat scrolls to each new question** (before, most questions landed just below the visible part).
- **No em dashes in LinkedIn notes**, and the landing page no longer mentions spoken notes.
- **Polish:** the organizer page shows "Waking Kinnect up" instead of empty dashes while the server starts; the progress bar counts answered questions (not full until you finish); no "Nice." after skipping LinkedIn; a thin purple scrollbar in the chat; no QR code on phones.

## What's new in v14

- **The greeting says what's ahead:** "It's 7 quick questions, then I'll show you who to meet and how to start the chat." (texting and browser).
- **Try with a sample profile:** one tap in the browser demo answers the 7 questions as Sam, a sample ML engineer, and shows Sam's matches, so testers and judges see the result without entering their own details. Sample runs use a `web-sample-` id and are invisible to everyone else: never in anyone's matches, new-match texts or organizer counts.
- **Who you want to meet comes first.** Among the people who match, the ones you asked to meet (e.g. founders) are listed before people who match on shared interests, and their "why" line says so. Openers are varied across the list instead of repeating one shared interest. (Who counts as a match is unchanged.)
- **A slow first reply explains itself:** after 4 seconds of "typing…", the browser demo says "Waking Kinnect up. The first reply can take a few seconds…".

## What's new in v13

- **Texted LinkedIns reach the person who asked.** Replying to a LinkedIn request with `linkedin.com/in/...` (no `https://`) was read as the `LINKEDIN` command and only saved to your own profile, so the request stayed unanswered. Any LinkedIn link now answers the waiting request.
- **The dashboard updates itself** every 10 seconds (and when you come back to the tab), so a shared LinkedIn shows up without reloading, with "Ron shared their LinkedIn with you." It pauses while you're typing a note.

## What's new in v12

- **Progress you can't miss.** The browser demo's counter now sits right above the input in bold and counts down to your matches: "Question 3 of 7 · 4 more to your matches".

## What's new in v11

- **Browser demo is a main button.** "Try it in your browser" now sits next to "Text START" as an equal, filled button, with "No app or US number needed" under it.
- **When matches arrive:** the browser demo says matches show up the moment you finish the 7 questions, with demo profiles until more people join.
- **Same K logo on every page** (the landing page used a different mark).

## What's new in v10

- **Edit an answer like in a chat app.** In the browser demo, a pencil under each answer you sent reopens it in place; fix the typo and Kinnect picks up from that question (later messages are cleared). Over text: `BACK` during sign-up, `EDIT` afterwards (profile numbered 1–7, change one answer; role, tags and embedding rebuilt).
- **Organizer view** at `/organizer`, linked from the nav bar: live counts for an event (attendees texted vs browser, matches made, % with a match, matches per attendee, top interests and roles). Counts only, no names or numbers.
- **Two options when an event name is close:** "Did you mean Merry Shipmas? 1. Merry Shipmas 2. Merry Shipmas NYC", with both names as buttons.
- **Match lists as cards** in the browser demo and the dashboard chat (same text as the SMS).
- **Input hint follows the question** ("Your name", "Your title, e.g. ML Engineer", "1 or 2").
- **Fixes:** START or hi at the event question no longer becomes an event called "START"; browser testers aren't promised a text they can't get; clearer "Private: only you" label on the dashboard and "Back to Kinnect" on the organizer page.

## What's new in v9

- **Example match before typing:** the browser demo opens with a "What you'll get" card (a match with its "Open with" line), gone once you start.
- **Linq and Nebius credited** under the browser chat and in the footer.

## What's new in v8

Ideas brought over from the older Supabase-hackathon Kinnect, adapted so texting stays the front door.

- **"Open with" line for every match:** a ready-to-say first sentence under each reason, e.g. `Open with: "Which retriever are you using for RAG?"`. Nebius writes the reason and the opener in one call.
- **Saved match lines:** reasons and openers are saved per pair (`match_copy`) and reused until either profile changes, so a repeat MATCHES is instant and doesn't spend credits.
- **Request limits:** the browser tester allows 30 messages a minute per visitor, and the dashboard 60 calls a minute, so nobody can drain the model credits.
- **LinkedIn question (optional):** question 5 of 7. SKIP works. Nobody sees it unless they approve a request.
- **Private dashboard** at `/me/<token>`, reached only from the link Kinnect texts after your list. Your people, best fit first, with reasons and openers; "I met them" with a typed note (or dictated with the keyboard mic); "Ask for LinkedIn"; requests waiting on you (Share / No thanks); and "People I met" with summaries and LinkedIn notes to copy. The same chat sits on the right (a button on phones), so texting is never out of sight.
- **LinkedIn only with consent:** a request texts the other person, who replies YES or NO. Only on YES is their link shared. Declines are silent. Once per pair, 5 asks an hour. Numbers are never shared.
- **Talk instead of typing:** notes are text only. Fun fact: tap the mic on your phone's keyboard and just talk; your phone types the note, and Nebius writes the summary and LinkedIn note from it.
- **Text commands:** `MET 1: ...`, `LINKEDIN 1`, `DASHBOARD` (see Conversation).

## What's new in v7

- **Every match, not just 3:** MATCHES lists every real person who fits, best fit first ("Your matches at Merry Shipmas, best fit first:"), up to 25 and then "+N more". Demo profiles come after them under **"Bots for demo:"** (up to 3), so they never take a real person's place. "Want your top 3?" is now "Want the list?".
- **"Kinnect is typing…" in the browser tester** (tester feedback: "the next question took a few seconds with no typing indicator, so I wasn't sure it registered"). Three bouncing dots and "Kinnect is typing…" show the moment you send, and go away when the reply lands, including on errors. They stay still for people who turn motion off.
- **Made for the room:** the site and texts now say plainly that Kinnect is only for in-person events. A new "Only for in-person events" section explains why it helps (same room, same night; skip the awkward small talk because you already know what you share; fewer, better conversations). The first text says it too, and "How to meet" tells people to open with what they share.

## What's new in v6

From tester feedback on v5: "Move the live browser tester closer to the hero so non-US visitors who cannot text a +1 number can try it without scrolling past 3 sections" and "Update the footer line … to Merry Shipmas and show a 1/6 step counter."

- **The browser tester sits right under the hero,** headed "Can't text a US number? Try it right here." A START button is ready to tap, so nobody has to type to begin.
- **Step counter:** "Question 2 of 6" with a progress bar while the questionnaire runs (or while "not sure" is being answered). `POST /api/brain` returns it as `progress: {"step": n, "total": 6}`, or null outside the questions.
- **Footer** says "Built for Merry Shipmas".
- **One shared pool:** browser testers and texters now match each other, so the browser gives the same results as texting, real people first. Demo profiles are no longer counted as "people", and lists of only demo profiles don't get the "How to meet" note.

## What's new in v5

The tricky step for a new user was the first question, "Which event are you going to?". Someone who didn't know what to type ended up alone at an event called "idk, a hackathon". Online testers who typed the right event still only saw the three demo bots.

- **The greeting names the event:** "…Send the Luma link or the name, like Merry Shipmas." (`FEATURED_EVENT`, default "Merry Shipmas").
- **"Not sure" gets help:** "idk", "not sure", "?" or "idk, a hackathon?" get "No problem. Kinnect is running at Merry Shipmas tonight. Is that yours? Reply YES, or send your event's name or Luma link." YES joins it. NO asks again. Real names that start with "No" ("No Code Summit") still count as events.
- **Quick replies in the browser demo:** tap "Merry Shipmas" or "Not sure", "Yes" or "No", example people to meet ("Founders", "ML engineers", "Designers"), or "MATCHES". `POST /api/brain` returns them as `suggestions`. There are none for personal questions.
- **Online testers see the event's demo attendees** (+1-555 profiles), not only Bot1–Bot3. (Since v6, texters and browser testers share one pool.)
- **Unique texters:** the footer shows "N people have texted Kinnect", counted from distinct Linq senders (`count_texters()`), next to the visit counter.
- **Mobile fix:** the hero glow no longer makes the page scroll sideways.
- **How you meet your matches** (tester feedback: "maybe a little more transparency on how we will meet the connections"). Every match list now ends with "How to meet: they're at <event> too. Look for them by name, say hi and use the line above. Kinnect never shares numbers, so this happens in person." Demo lists say instead that the profiles are demos and real people will show up as they join. The landing page explains the same thing in step 3 and the privacy note.
- **"Try it in the browser"** is a button under Text START.

Re-run `supabase/schema.sql` for v5: it changes `match_people` and adds `count_texters()`.

## What's new in v4

- **Nebius Token Factory** builds every profile and match reason with `Qwen/Qwen3-30B-A3B-Instruct-2507`. Each reply logs "Answered by <model> in <ms> ms"; the browser demo credits Nebius under the chat.
- **Related roles fit:** ML, AI, LLM and gen AI count as one field, and developer = engineer, so an ML engineer matches someone who wants an AI engineer.
- **Never "alone" by mistake:** if people are at your event but none is a strong fit, Kinnect says so and shows who's there, instead of "You're one of the first".
- **Honest reasons:** match lines only mention interests both people really share. Otherwise they suggest what to ask.
- **15 demo attendees** for Merry Shipmas (`supabase/demo_attendees.sql`), plus a cleanup of early test profiles.
- **Problems and fixes** documented below and in [docs/PROBLEMS.md](docs/PROBLEMS.md).

Earlier versions: v1 START and sign-up over text; v2 the six-question flow with names, matching and the landing page; v3 demo matches for first-timers and one event for every spelling or Luma link.

## Problems and fixes

What went wrong while building and testing, in brief. Details, causes and code pointers are in [docs/PROBLEMS.md](docs/PROBLEMS.md).

| # | Problem | Fix | Version |
|---|---|---|---|
| 1 | Linq docs unreachable; we sent a `from` field Linq's v3 API doesn't take | Read shapes from the `@linqapp/sdk` types; body is just `to` + `message.parts` | v1 |
| 2 | Two Linq webhook formats, echoes and retries | Parse both; ignore outbound; dedupe by `event_id`; Standard Webhooks signature check | v1 |
| 3 | Names leaked into `/api/turns` through replies | Separate log text: names logged as `[name]` | v1 |
| 4 | Grammar: "A ml engineer", "1 person match you" | Acronyms kept, article dropped, singular counts | v2 |
| 5 | v1 signups had no name, title or company | Asked for them on their next text, then profile rebuilt | v2 |
| 6 | First-timers couldn't picture the payoff | Demo bots Bot1–Bot3, "(demo)", offered when you're first, never texted | v3 |
| 7 | Demo offer missing live: startup seeding ran before the schema update | Bots inserted by `schema.sql` itself | v3 |
| 8 | "Merry Shipmas", "MerryShipmas", typos and the Luma link were separate events | Keys ignore spaces; `event_aliases`; typo check with "Did you mean …?" | v3 |
| 9 | "You're one of the first" with others at the event | Only when truly alone; otherwise "No strong fit yet, but N others are here" | v4 |
| 10 | Profiles built from raw text (no working model) | Fixed model setup; fallback kept so the chat never breaks | v4 |
| 11 | Nebius `402 Payment Required` | Billing was suspended at $0; topped up | v4 |
| 12 | OpenAI `401` after we revoked a possibly exposed key | Removed `LLM_API_KEY`; matching runs without embeddings; git history checked, no keys | v4 |
| 13 | "ML engineer" didn't fit "AI engineer" | Synonyms: ML/AI/LLM/gen AI are one field, developer = engineer | v4 |
| 14 | Match reasons invented shared interests | Model gets the real `shared_tags` and must not invent overlap | v4 |
| 15 | Junk and early-version profiles in match lists | Previewed and deleted in SQL | v4 |
| 16 | Loading 15 demo attendees needed a laptop script | Paste-in `supabase/demo_attendees.sql` | v4 |
| 17 | Features failed until the database was updated | `schema.sql` re-runnable; re-run after every change | all |
| 18 | New users didn't know what to type for the event; online testers saw only 3 bots | Greeting names the event; "not sure" gets a YES/NO offer; quick replies; demo attendees visible online | v5 |
| 19 | The landing page scrolled sideways on phones | Hero glow clipped | v5 |
| 20 | No count of unique Linq senders | `count_texters()` shown in the footer | v5 |
| 21 | Testers didn't know how they'd actually meet their matches | Match lists end with "How to meet…"; demo lists say they're demos; page explains it | v5 |
| 22 | Visitors outside the US had to scroll past 3 sections to try it | Browser tester moved right under the hero, with a START button | v6 |
| 23 | No sense of how many questions were left | "Question n of 6" counter and bar in the browser demo | v6 |
| 26 | Demo attendees outranked real people in the top 3 | Real people first, then demo attendees, then demo bots | v6 |
| 67 | Phone numbers in hosting logs through `httpx` request URLs | `httpx` logging set to WARNING | v23 |
| 66 | Dashboard greeting offered MATCHES, MET 1 and LINKEDIN 1 before setup was done | Greeting picks finished or "finish setting up" with RESET | v23 |
| 65 | Landing example showed the old "Want the list?" step and bots; dashboard chat kept dashboard buttons during setup; panel lagged after RESET | Example matches the real flow; server buttons and hint; panel reloads after each reply | v22 |
| 64 | RESET kept old met notes; dashboard listed bots beside real fits; footer and organizer "texted" counts read as the same; MORE hidden | RESET clears notes and sent asks; bots only when nobody fits; "across all events"; MORE in hint and Commands | v21 |
| 63 | First list had 7 people plus 3 bots; pencil on START | Top 3 first, MORE for the rest; bots only when nobody real fits; no pencil on START | v20 |
| 62 | Reasons still invented things: an ML engineer called "a founder", "you both love chess" | "Who you wanted to meet" written from the real title; shared claims must name a shared interest; no dashes | v20 |
| 61 | Sample run showed the list twice and couldn't be skipped | YES only when asked; "Skip to matches" button | v19 |
| 60 | Match order looked random | Header says "ranked by who you asked to meet, then shared interests" | v18 |
| 59 | Organizer tiles showed dashes while the server woke; full progress bar before the last answer; "Nice." after skipping LinkedIn; white scrollbar; QR on phones | Loading and waking messages; bar counts answered questions; neutral wording; themed scrollbar; QR hidden under 760 px | v17 |
| 58 | The landing page promised spoken notes | Says "keeps your notes"; the dashboard keeps the keyboard-mic tip | v17 |
| 57 | LinkedIn notes had em dashes | Dashes replaced, and the prompt forbids them | v17 |
| 56 | New questions landed below the visible part of the chat | Scrolls to the newest message after buttons and progress update | v17 |
| 55 | "Reply YES" with no button, and a YES step even when matches existed | Strong fits show at once; Yes button whenever a reply asks for YES | v17 |
| 54 | Too many matches, wrong reasons ("at Acme like you"), duplicates | Strong fits first, loose fits with MORE; stricter reason rules; duplicates hidden | v17 |
| 53 | Sam asked for founders but saw five ML engineers first, all with chess openers | People you asked to meet are listed first; openers vary; saved lines rewritten | v14 |
| 52 | Testers didn't want to enter real details just to see matches | "Try with a sample profile" answers as Sam; sample profiles are hidden from everyone else | v14 |
| 51 | A slow first reply showed only "typing…" | After 4 s: "Waking Kinnect up. The first reply can take a few seconds…" | v14 |
| 50 | Testers didn't know what came after the first question | Greeting: "It's 7 quick questions, then I'll show you who to meet and how to start the chat." | v14 |
| 49 | The dashboard never updated on its own; a shared LinkedIn needed a reload | Refreshes every 10 s and on returning to the tab, with a "shared their LinkedIn" notice | v13 |
| 48 | A LinkedIn texted back as `linkedin.com/in/...` never reached the person who asked | Any LinkedIn link answers the waiting request; only `LINKEDIN 1` / `LINKEDIN name` is the command | v13 |
| 47 | Testers missed the question counter (small grey text above the chat) | Counter moved above the input, bold, "4 more to your matches" | v12 |
| 46 | Testers didn't know how long matching takes with few people online | Demo says matches appear as soon as you finish, with demo profiles until more people join | v11 |
| 45 | The browser option was easy to miss next to Text START and the QR | "Try it in your browser" is an equal main button, "No app or US number needed" | v11 |
| 44 | Browser testers were told "I'll text you" with no phone to text | Browser-only wording: check back with MATCHES or on the dashboard; texters keep the text promise | v10 |
| 43 | Sending START again at the event question made an event called "START" | Greetings and commands (START, hi, hello…) at the event question repeat the greeting instead | v10 |
| 42 | The input still said "Say hi" during later questions | The hint follows the question ("Your name", "Your title, e.g. ML Engineer", "1 or 2"…), sent as `placeholder` by `/api/brain` | v10 |
| 41 | A typo (e.g. in the event name) meant RESET and all 7 questions again | Browser: a pencil under each answer to retype it in place. Text: `BACK` while answering, `EDIT` once done | v10 |
| 40 | "Did you mean …? Reply YES or NO" didn't show what NO meant | The question lists both events as 1 and 2, with buttons named after each event | v10 |
| 39 | Match lists in the browser demo were a wall of plain text | Drawn as cards in the site's style: number, name, title, why, an "Open with" box, dashed demo cards and a dashboard button. Texts unchanged | v10 |
| 38 | First-time visitors didn't see the payoff before typing | An example match with an "Open with" line sits in the browser demo until the first message | v9 |
| 37 | Browser demo showed "Answered by Qwen… in 4227 ms" under replies, which read as debug output | Timing kept in the logs only; a quiet "written by Qwen on Nebius" note under the chat | v8 |
| 36 | After the last question: "4 demo profiles fit you"; then MATCHES said "No strong fit yet" and listed real people too | The last-question reply counts the same way as MATCHES: real people at the event first, then demo profiles | v8 |
| 35 | Voice notes failed live (Whisper call rejected), a half-working feature | Removed recording and Whisper entirely; notes are typed, with a tip to use the keyboard mic | v8 |
| 34 | Live, most "Open with" lines were plain fallbacks: Qwen answered only the first of several matches | Matches numbered with a count; one more call for any it skips; replies parsed more leniently | v8 |
| 33 | Fallback reason said "you want to meet founderss" | Plural built from the singular | v8 |
| 32 | Dashboard: mic button shown with no voice support, confirmations vanished on refresh | `[hidden]` always hides; results shown in a notice above the list | v8 |
| 31 | Secret dashboard links, notes and LinkedIn links would show in the public `/api/turns` log | Logged as `[dashboard link]`, `MET [note]`, `[linkedin]` | v8 |
| 30 | New columns before the schema re-run would break every message | Reads and writes fall back to the old columns until `schema.sql` is re-run | v8 |
| 29 | Nebius has no speech-to-text, and Linq voice memos were dropped | Whisper on `LLM_API_KEY`; audio parts parsed; "please type it" if transcription fails | v8 |
| 28 | Every MATCHES called the model again; the public tester could drain credits | Saved match lines per pair; 30 messages a minute per visitor | v8 |
| 27 | Only 3 matches shown, real people mixed with demo profiles | List every real person best fit first, then a separate "Bots for demo" section | v7 |
| 25 | Browser testers never saw real texters (and vice versa), so results differed | One shared pool; heads-ups routed by each recipient's own source | v6 |
| 24 | Demo profiles were counted as "people" and got a "How to meet" note | Counted as demo profiles; meeting note only when a real person is listed. Browser and texting replies tested to be identical | v6 |

Phone numbers no longer reach the hosting logs: `httpx` request logging is turned down (v23).

## Routes

| Route | What it does |
|---|---|
| `POST /incoming` | Linq webhook. Handles `message.received` (both webhook versions), checks the signature, and replies through Linq. |
| `POST /api/brain` | The shared logic. Body: `{"text": "...", "phone": "web-..."}` (add `"rewind": "event"` etc. to re-answer an earlier question: the pencil icon; only questions already reached, else 409; the reply's `answered` says which question a message answered), or `{"text": "...", "token": "<dashboard token>"}` from the dashboard chat (acts as that person; nothing is texted). 30 messages a minute per visitor. Returns `{"reply": "...", "model": ..., "latency_ms": ...}` (`model` and `latency_ms` are null when no model was called). Never sends a text. |
| `GET /organizer` | Organizer view for one event (`?event=` name or Luma link; Merry Shipmas by default): attendees (texted vs browser), matches made, share of attendees with a match, matches per attendee, top interests and roles shared by 2+. Counts only, no names or numbers; refreshes every 30 s. Linked from the landing page footer. |
| `GET /api/organizer?event=…` | The numbers behind it. Demo profiles and bots aren't counted; a pair is a match when either person clears the match-list bar. Rate-limited like the dashboard. |
| `GET /api/health` | Returns `{"status": "ok"}`. No auth. |
| `GET /api/turns` | Message log, with phone numbers replaced by `user-xxxxxxxx` and names, numbers and emails masked. |
| `GET /` | Landing page with a Text START button and QR code, how it works, commands, the browser tester and a visit counter. |
| `GET /me/<token>` | Private dashboard (no-store, no-referrer, noindex). 404 unless the token is a real link. |
| `GET /api/me/<token>` | Dashboard data: your people with reasons and openers, notes, LinkedIn request states, requests waiting on you. Never phone numbers, never a LinkedIn link that wasn't approved. |
| `POST /api/me/<token>/met` | JSON: `person_id`, `note` (up to 2000 characters). Saves the note with a summary and LinkedIn note. |
| `POST /api/me/<token>/linkedin-request` | `{"person_id"}`: ask someone in your list for their LinkedIn. |
| `POST /api/me/<token>/answer` | `{"request_id", "share", "linkedin"?}`: yes or no to a request waiting on you. |
| `POST /api/me/<token>/linkedin` | `{"linkedin"}`: save your own link (empty clears it). |
| `GET /qr` | Just the big QR code, the number and "Text START to meet people here", for printing or a projector. |

## Environment variables

Set these on Render. Never commit them.

| Variable | Purpose |
|---|---|
| `LINQ_API_TOKEN` | Linq partner API token. |
| `LINQ_NUMBER` | Your Linq number in E.164. Used for the START button. Defaults to +14152945508. The QR code is a static SVG for +14152945508: if you change the number, run `python scripts/make_qr.py +1...` and commit the new `app/static/qr-start.svg`. |
| `LINQ_WEBHOOK_SECRET` | The `whsec_...` signing secret of the Linq webhook subscription. |
| `SUPABASE_URL` | `https://<project>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Service role key. Server-side only. |
| `LLM_API_KEY` | Key for any OpenAI-compatible provider. |
| `LLM_BASE_URL` | Its `/v1` base URL. Leave empty for OpenAI. |
| `LLM_MODEL` | Chat model for profiles and match lines. Must support JSON mode. Default `gpt-4o-mini`. |
| `EMBED_MODEL` | Embedding model. Default `text-embedding-3-small`. |
| `FEATURED_EVENT` | Event suggested to new users who aren't sure what to type. Default `Merry Shipmas`. |
| `NEBIUS_API_KEY` | Nebius Token Factory key. When set, profile extraction and match reasons run on Nebius. |
| `NEBIUS_MODEL_ID` | Nebius chat model. Default `Qwen/Qwen3-30B-A3B-Instruct-2507`. |
| `PUBLIC_URL` | Where the app is served, for the dashboard links Kinnect texts. Default `https://kinnect-itvg.onrender.com`. |
| `BRAIN_RATE_LIMIT` / `DASH_RATE_LIMIT` | Requests per visitor per minute for the browser tester (default 30) and the dashboard (default 60). |
| `EMBED_DIM` | Embedding size. Default `1536`. Must equal `vector(1536)` in `schema.sql`; embeddings of another size aren't stored. |

## Setup

1. **Supabase:** run `supabase/schema.sql` in the SQL editor after every change to it. It's safe to re-run and upgrades older databases in place. People who signed up under v1 get the new greeting on their next text.
2. **Render:** create it as a Blueprint from this repo and fill in the variables above.
3. **Linq:** create a webhook subscription that points at `https://<app>.onrender.com/incoming?version=2026-02-03` for `message.received`, and put its secret in `LINQ_WEBHOOK_SECRET`.

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
```

```bash
uvicorn app.main:app --reload
```

```bash
python -m pytest -q
```
