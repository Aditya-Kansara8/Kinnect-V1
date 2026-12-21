# Problems we hit building Kinnect, and how we fixed them

A log of what went wrong while building and testing Kinnect, why it happened, and what changed. Short versions are in the README under "Problems and fixes". Each heading says which version fixed it: v1 (START and sign-up over text), v2 (questionnaire, names, matching, landing page), v3 (demo matches, one event for every spelling) v4 (Nebius, better matching, honest reasons, demo attendees), v5 (an easier first step, how to meet matches), v6 (tester closer to the top, step counter), v7 (every match listed, then "Bots for demo") v8 ("Open with" lines, dashboard, notes, LinkedIn requests), v9 (example match before typing), v10 (edit answers, organizer view, match cards), v11 (browser option up top), v12 (question counter), v13 (texted LinkedIn reaches the asker), v14 (sample profile, who-you-want first), v17 (strong fits first, MORE for loose fits), v18 (ranking explained), v19 (sample run fixes), v20 (honest match reasons, top 3), v21 (RESET clears notes), v22 (current example, dashboard chat) and v23 (dashboard greeting, no phone numbers in logs).

---

## 1. Linq: the API reference was hard to reach, and we sent a field the API doesn't take (v1)

**Problem.** The Linq docs site wasn't reachable from our build environment, so the first version of `send_text` was written from memory and sent a `from` field with the message.

**Cause.** In the Partner API v3, the sending number is tied to the account. `POST /api/partner/v3/messages` takes only the recipients and message parts.

**Fix.** We read the request and webhook shapes from the type definitions in the `@linqapp/sdk` npm package, and removed `from`. The body is now:

```json
{"to": ["+1..."], "message": {"parts": [{"type": "text", "value": "..."}]}}
```

sent with `Authorization: Bearer <LINQ_API_TOKEN>`. `tests/test_http_calls.py` pins this shape.

---

## 2. Linq: two webhook payload formats (v1)

**Problem.** Inbound texts arrive as `message.received` webhooks, but examples show two layouts.

**Cause.** The 2026-02-03 webhook version uses `data.sender_handle.handle`, `data.direction` and `data.parts`. The older one uses `data.from`, `is_from_me` and `data.message.parts`.

**Fix.** `linq.parse_inbound` reads both. It also handles three cases:
- **Outbound echoes are ignored** (by direction, or `is_from_me`), so Kinnect never replies to itself.
- **Duplicate deliveries are dropped** by `event_id` (or the `webhook-id` header). The last 5,000 ids are remembered.
- **Signatures are checked** with Standard Webhooks (`webhook-id`, `webhook-timestamp`, `webhook-signature` = `v1,<base64 HMAC-SHA256>`, `whsec_` secret) when `LINQ_WEBHOOK_SECRET` is set. A bad signature gets a 401.

---

## 3. Names leaking into the public message log (v1)

**Problem.** `GET /api/turns` masks phone numbers, but Kinnect's own reply "Nice to meet you, Priya!" put the person's name in the log.

**Fix.** A turn can carry a separate text for the log (`Result.log_inbound` / `log_reply`). The name answer is logged as `[name]`, and the reply is logged with `[name]` in place of the name. `app/redact.py` also masks phone numbers, emails and "my name is …" patterns in anything else.

---

## 4. Grammar slips in replies (v2)

**Problem.** Some replies read badly: "A ml engineer…", "1 person at X match you", and the landing page said "Three texts…" for a three-step flow.

**Fix.**
- **Acronyms:** roles are shown with acronyms kept in capitals (`ACRONYMS` in `app/people.py`), and the article in front of them was dropped.
- **Counts:** "1 person … matches you" is singular.
- **Copy:** the landing page now says "Three steps from hello to your people."

---

## 5. People who signed up before names existed (v2)

**Problem.** Version 2 added name, title and company. People who had finished the questionnaire earlier had none of these, so match lists showed them only by role.

**Fix.** When one of these people texts again, they get "Quick update: Kinnect now shows names. What's your name?", then the title and company questions. `people.asking` tracks which question is pending. Their profile is then rebuilt, and they stay matchable throughout. A leftover `role` step from v1 jumps straight to the name question.

---

## 6. First-timers couldn't picture the payoff (v3)

**Problem.** Tester feedback: being first at an event was handled gracefully, but "show an example match so first-timers can picture the payoff."

**Fix.** We added three demo profiles, Bot1, Bot2 and Bot3 (`people.match_everyone = true`), that match every profile at every event.
- **The offer:** when you're first, the reply adds "Want to see 3 demo matches meanwhile? Reply YES."
- **The list:** YES shows 3 demo matches under a "here are 3 demo matches to show how it works" header.
- **Ranking:** bots are marked "(demo)" and rank after real people, so they only fill empty slots.
- **Counting:** they aren't counted in "X people match you".
- **Texting:** they're never texted; every +1-555 number is blocked in `linq.send_text`.

---

## 7. The demo matches didn't show up on the live site (v3)

**Problem.** After deploying the demo bots, a real test still got the old "You're one of the first…" reply with no demo offer.

**Cause.**
- **Seeding failed:** the app created the bots at startup, but on the live deploy that ran before the database schema had been updated with the new columns. The insert failed and was never retried.
- **Two events:** separately, "MerryShipmas" and "Merry Shipmas" were stored as different event keys.

**Fix.** `supabase/schema.sql` now inserts Bot1–Bot3 itself, so re-running the schema is enough. The startup seeding stays as a backup and logs failures. Event-name keys now ignore spaces and punctuation (fix 8).

---

## 8. One event, many spellings (v3)

**Problem.** People typed "Merry Shipmas", "MerryShipmas", "Merry Shipma", "merryshipmas" or pasted the Luma link (`luma.com/9t2p2jjs?tk=…`). Each became its own event, so they never matched each other.

**Fix.** Three layers:
1. **Normalising:** a typed name becomes `name:` plus its lowercase letters and digits, so spaces and punctuation don't matter. Luma links become `luma:<slug>`, and query strings like `?tk=` are dropped.
2. **Known aliases:** the `event_aliases` table (mirrored by `EVENT_ALIASES` in `app/event_match.py`) maps known spellings and the Luma link to one event, "Merry Shipmas". Re-running `schema.sql` moves anyone saved under an alias.
3. **Typos of other events:** a typed name of 5 or more letters is compared with events people already joined (the `known_events()` SQL function, with `difflib` similarity).
   - **Near-certain (0.9 or more, e.g. "Croisant Club"):** merged on its own, with the reply "Got it: Croissant Club."
   - **Plausible (0.75 or more, or one name inside the other, e.g. "Merry Shipmas NYC"):** Kinnect asks 'Did you mean Merry Shipmas? Reply YES, or NO to keep "Merry Shipmas NYC".'
   - **Unsure answers:** while Kinnect waits for that answer, the person is at step `event_confirm`.

**Side issue.** After this change, old rows saved as `name:merry shipmas` (with the space) didn't match new signups until the schema was re-run. The schema now rewrites old keys in place.

---

## 9. "You're one of the first" when other people were there (v4)

**Problem.** A tester at Merry Shipmas was told they were "one of the first", although two other people had already signed up.

**Cause.** "Matches you" means scoring 0.2 or more (0.5 role fit + 0.3 shared interests + 0.2 similarity). Nobody cleared that bar, and the code treated "no matches" as "nobody here".

**Fix.** "One of the first" is now sent only when nobody else at the event has finished. Otherwise the reply is "You're in! No strong fit at Merry Shipmas yet, but 2 others are here. Want to see who? Reply YES." YES lists them under "No strong fit … but here's who's there:". Heads-up texts still only go to people who clear the bar, so nobody is texted about a weak match.

---

## 10. Profiles built without a model (v4)

**Problem.** One profile's "wants to meet" came out as `["someone with similar interest", "in ai ml industry", "software"]`: the raw answer split at commas.

**Cause.** No model call succeeded (see 11 and 12), so Kinnect used its fallback, which keeps answers as written. Matching on raw phrases like these finds nobody.

**Fix.** We fixed the model setup (11 and 12). The fallback stays on purpose, so a provider outage never breaks the conversation. Logs show `LLM call to <model> failed: …` when it happens.

---

## 11. Nebius Token Factory: `402 Payment Required` (v4)

**Problem.** After routing profile extraction and match reasons to Nebius (`Qwen/Qwen3-30B-A3B-Instruct-2507` at `https://api.tokenfactory.nebius.com/v1`), every call returned `402 Payment Required`.

**Cause.** The Nebius organization showed "Billing: Suspended" with a $0.00 balance. The key was valid, but the account had no credit.

**Fix.** Topped up the account balance; a small amount covers a demo, since each signup is about two short calls. No code or Render changes were needed once the account had credit. The log line `Answered by Qwen/Qwen3-30B-A3B-Instruct-2507 in <ms> ms` confirms it's working.

**Related design note.** Nebius embedding models return more dimensions (often 4096) than our `vector(1536)` column. pgvector's HNSW index tops out at 2,000 dimensions. So embeddings stay on the `LLM_*` provider instead of Nebius, and wrong-sized embeddings are never stored.

---

## 12. OpenAI embeddings: `401 Unauthorized` (v4)

**Problem.** Embedding calls failed with `401 Unauthorized`.

**Cause.** The OpenAI key had been suspended on purpose, after a concern that it might have been exposed.

**Fix.**
- **Removed the dead key:** `LLM_API_KEY` was taken off Render. Without it, Kinnect skips embeddings and matches on role fit and interests, which Nebius fills in.
- **Checked for leaks:** we searched the repository's full git history for API keys and found none. Keys only ever lived in Render's environment, and `render.yaml` marks every secret `sync: false`.

---

## 13. "ML engineer" didn't fit "AI engineer" (v4)

**Problem.** With profiles built by Nebius, an ML engineer who wanted "ml engineer, software engineer, ai researcher" still didn't match an AI engineer, or an analytics lead who wanted an "ai engineer".

**Cause.** Role fit compared words literally: "ml" ≠ "ai".

**Fix.** A small synonym list in `app/matching.py` (`_PHRASES`, `_SAME`), used for roles and interest tags:
- ML, AI, LLM, gen AI, NLP, deep learning and machine learning count as one field;
- developer, dev, SWE and programmer count as "engineer".

`tests/test_matching.py` has a test built from the live data.

---

## 14. Match reasons that made things up (v4)

**Problem.** For a weak match, the model wrote "You both use RAG in their projects", but only one of the two had RAG in their profile.

**Cause.** The prompt asked for something "warm and specific", and the model invented common ground when there wasn't any.

**Fix.** Each match now goes to the model with `shared_tags`, the interests the two people really share. The prompt says to mention only things both profiles contain and never invent overlap. When nothing is shared, it says what makes the other person worth meeting or what to ask them, e.g. "They lead analytics: ask how they use RAG to improve decision-making workflows." The no-model fallback line was fixed the same way.

---

## 15. Old and junk test profiles (v4)

**Problem.** The live table held leftovers from early versions: rows with no name, empty profiles, and joke entries. They showed up in match lists, e.g. "3. Marketer".

**Fix.** We previewed and then deleted them in the Supabase SQL editor, keeping only real people and demo bots:

```sql
delete from people
where not coalesce(match_everyone, false)
  and (name is null or lower(name) in ('simon', 'bite'));
```

Their match-notification rows are deleted with them (foreign keys cascade).

---

## 16. Loading the 15 demo attendees needed a laptop script (v4)

**Problem.** `scripts/load_bots.py` builds the 15 attendee profiles from `attendees.csv`, but it has to run somewhere with the Supabase service key and a model key.

**Fix.** `supabase/demo_attendees.sql` is a paste-in insert for "Bot 1"–"Bot 15" (+1-555-0100 to 0114) at Merry Shipmas:
- **Profiles:** each has its CSV title and company, interests from the CSV, and a hand-written "wants to meet" list for its role.
- **Privacy:** names, emails and LinkedIn are left out.
- **Re-running:** it's safe (`on conflict (phone) do nothing`).
- **Checks:** we verified it on Postgres 16 with pgvector before using it.

The loader script is still there for other CSVs.

---

## 17. Changes that need the database updated (all versions)

**Problem.** Several fixes add tables, columns or SQL functions (`match_people`, `claim_match_notification`, `event_aliases`, `known_events`, new `people` columns). If the deploy goes live before the schema is updated, those parts fail.

**Fix.** `supabase/schema.sql` is written to be re-run any number of times: `add column if not exists`, `create or replace`, and upserts. The rule is: after a change to it, paste the whole file into the Supabase SQL editor. Every version was tested as an upgrade from the previous one, on a local Postgres 16 with pgvector. Code paths degrade where they can: if `known_events()` is missing, the built-in aliases still work.

---

## 18. New users didn't know what to type for the event (v5)

**Problem.** Trying Kinnect as a new user, the first question, "Which event are you going to? Send the Luma link or the name.", was the hard one. Someone without an event in mind typed "idk, a hackathon?" and Kinnect created an event called "idk, a hackathon", with only demo bots in it. Online testers who did type "Merry Shipmas" also saw only Bot1–Bot3, because the 15 demo attendees are saved as texters, and browser testers only match browser testers.

**Fix.**
- **The greeting names the event:** "…or the name, like Merry Shipmas." (`FEATURED_EVENT`).
- **Unsure answers:** "idk", "not sure", "?", "no idea", or any answer containing "idk" or "not sure" (`is_unsure` in `app/event_match.py`) get an offer: "Kinnect is running at Merry Shipmas tonight. Is that yours? Reply YES, or send your event's name or Luma link."
  - YES joins Merry Shipmas.
  - NO asks the question again.
  - Anything else is treated as the event.
- **Short words:** "no" or "none" only count as unsure when they're the whole answer, so "No Code Summit" is still an event.
- **Quick replies:** the browser demo shows chips for the current step (`suggestions` in the `/api/brain` response), e.g. "Merry Shipmas" / "Not sure" first, and examples for "who do you want to meet". There are none for name, title, company or interests.
- **Demo attendees online:** `match_people` lets profiles with +1-555 numbers at the event match both texters and browser testers. Real texters and browser testers still didn't see each other at this point (changed in 25).

## 19. The landing page scrolled sideways on phones (v5)

**Problem.** On a 390px-wide phone, the page was 468px wide.

**Cause.** The decorative glow behind the hero was wider than the screen.

**Fix.** The hero section clips horizontal overflow (`overflow-x: clip`). Checked at phone and desktop sizes in Chromium.

## 20. No count of unique Linq senders (v5)

**Problem.** The challenge asks for unique senders counted through Linq as well as page visits. The page only had the visit counter.

**Fix.** `count_texters()` in `schema.sql` counts distinct phone numbers that sent an inbound text through Linq. Demo numbers and browser testers are excluded, and the anon key is denied. The footer shows "N people have texted Kinnect · M visits".

---

## 21. Testers didn't know how they'd actually meet their matches (v5)

**Problem.** Tester feedback: "Super cool idea, easy to use … maybe a little more transparency on how we will meet the connections." The top 3 list gave names and reasons but never said what to do next. Demo lists didn't say that demo profiles can't be met.

**Fix.**
- **Real matches:** every list now ends with "How to meet: they're at <event> too. Look for them by name, say hi and use the line above. Kinnect never shares numbers, so this happens in person." (`HOW_TO_MEET` in `app/brain.py`).
- **Demo-only lists:** they end with "These are demo profiles to show how it works. Real people at <event> will show up here as they join." (`DEMO_NOTE`).
- **Landing page:** step 3 now says to find them in the room using the first name, title, company and opener. The privacy note says Kinnect never shares numbers or texts anyone for you.

---

## 22. Visitors outside the US had to scroll to try it (v6)

**Problem.** Tester feedback: "Move the live browser tester closer to the hero so non-US visitors who cannot text a +1 number can try it without scrolling past 3 sections." The tester was the last section on the page.

**Fix.**
- **Position:** the "Try it in the browser" card now comes right after the hero, before "Works in the app you already use".
- **Copy:** it says "Can't text a US number? Try it right here."
- **First tap:** it starts with a START quick reply, so the first message is one tap.
- **Hero button:** "Try it in the browser" scrolls straight to it.

## 23. No sense of how many questions were left (v6)

**Problem.** The same tester asked for a "1/6 step counter". The flow has six questions, but nothing showed where you were.

**Fix.**
- **The response:** `/api/brain` returns `progress` (`{"step": 1–6, "total": 6}`), worked out from the tester's saved step. Step `event_confirm` counts as question 1. It's null once the profile is finished, or while an older profile is being completed.
- **The demo:** it shows "Question n of 6" with a thin progress bar above the chat, hidden when null.
- **Footer:** it now says "Built for Merry Shipmas", as also suggested.

---

## 24. Demo profiles were counted and described as people (v6)

**Problem.** A full live run of the browser tester replied "You're in! 12 people at Merry Shipmas match you", and the top 3 ended with "How to meet: … look for them by name". All 12, and all 3 shown, were demo attendees (+1-555 profiles), who can't be met.

**Fix.**
- **Counting:** "people" now counts only real people. All-demo results say "You're in! 12 demo profiles fit you at Merry Shipmas, and real people will show up as they join." Mixed results say "2 people … match you, plus demo profiles".
- **The meeting note:** "How to meet" is only added when the list includes at least one real person. Otherwise the demo note is used.

**Also checked.** `tests/test_parity.py` sends eight scripted conversations through both `/incoming` (texting) and `/api/brain` (browser) and requires identical replies. The flows cover the full flow, "not sure" with YES and NO, typos, the Luma link, "Did you mean", RESET halfway and early MATCHES. A live run against the deployed site matched too, with the Nebius model and timing in every model-built reply (about 1 second).

---

## 25. The browser gave different results from texting (v6)

**Problem.** Most judges try Kinnect in the browser, but browser testers only matched other browser testers (plus demo profiles). Real texters like Priya and Smty never showed up, so the same answers got different results depending on where you typed them.

**Cause.** An early rule kept test data separate: "browser testers only match and notify browser testers".

**Fix.**
- **One pool:** `match_people` (and `MemoryStore.match_people`) now match everyone at the event regardless of source.
- **Heads-up routing:** heads-ups used to be delivered by the newcomer's source, which was only correct while the pools were separate. Each heads-up now goes by the recipient's own source, which `match_people` returns. Texters get a real text, even about a browser tester. Browser testers get a log line, since they have no phone.
- **Tests:** they check that both sides see each other and that the heads-ups are routed this way. The schema was checked on Postgres 16 (upgrade plus re-run).

**Trade-off, accepted.** Anyone using the browser at an event can now see texters' first name, title and company. Texters can be sent a heads-up about a browser tester who may not be in the room. The existing limits still apply: once per pair, at most 3 per person per hour, and never to +1-555 numbers.

---

## 26. Demo attendees outranked real people (v6)

**Problem.** A browser test after the shared pool went live replied "3 people at Merry Shipmas match you, plus demo profiles", but the top 3 had only one person (AK) and two demo attendees (Bot 13, Bot 5). Priya and Smty were pushed out.

**Cause.** Ranking put the match-everyone bots last, but treated the +1-555 demo attendees like people and sorted them by score. They scored higher because their hand-written profiles fit well.

**Fix.** `rank` in `app/matching.py` orders real people first, then demo attendees, then demo bots, with score deciding within each group. The reason prompt also now avoids "They both…", which showed up in the same run.

---

## 27. Only the top 3 were shown (v7)

**Problem.** With more than 3 real people matching, MATCHES still showed only 3, and demo profiles filled the same numbered list, so it was hard to tell who was real.

**Cause.** The list was built as a "top 3": real people first, then demo profiles to fill the empty slots.

**Fix.** `_top_three` in `app/brain.py` now lists every real person who fits, best fit first (up to 25, then "+N more at <event>."), then "How to meet", then a separate **"Bots for demo:"** section with up to 3 demo profiles. "Want your top 3?" became "Want the list?". With no real people, the demo-only list is unchanged.

---

## 28. Every list called the model again, and anyone could drain the credits (v8)

**Problem.** Each MATCHES asked Nebius to write every reason again: slow (part of the wait a tester noticed) and a cost on every repeat. `/api/brain` is public, so a script could send thousands of messages, each one a paid model call.

**Fix.** Reasons and "Open with" lines are saved per pair in `match_copy` with a signature of both profiles, and reused until either profile changes (`match_copy` in `app/followups.py`). Plain fallback lines, written when the model is down, aren't saved. It's only a cache: if the table is missing or unreachable the lines are just rewritten. `app/ratelimit.py` allows 30 browser-tester messages and 60 dashboard calls per visitor per minute and answers 429 "You're sending messages very fast" after that.

---

## 29. Voice notes: Nebius can't transcribe, and Linq voice memos were dropped (v8)

**Problem.** Typing a summary after every conversation is a chore, so voice notes were wanted. Nebius Token Factory serves chat, embeddings and image models but no speech-to-text. Separately, `parse_inbound` kept only text parts, so an iMessage voice memo arrived as an empty message and was ignored.

**Fix.** Voice goes to Whisper on the `LLM_*` provider (`LLM.transcribe`, `TRANSCRIBE_MODEL`), so it needs `LLM_API_KEY`; Nebius still writes the summary and LinkedIn note. `linq.parse_message` returns audio parts (a `media` part with an `audio/*` mime type or an audio file name), the server downloads the file (presigned URL, retried with the Linq token on 401/403, 15 MB cap) and handles the transcript as if it had been typed. If it can't be transcribed, the reply asks them to type it or use the keyboard mic. The first real voice memo is logged with its part type, mime type and keys (never the URL) to confirm the shape.

---

## 30. New columns would have broken every message until the schema re-run (v8)

**Problem.** v8 reads `people.linkedin` and `people.dash_token`. Render deploys on push, minutes before anyone re-runs `schema.sql`, and PostgREST rejects a select or insert that names a missing column. Every text would have failed in that gap.

**Fix.** `SupabaseStore` retries a person lookup with the old column list, and an upsert without the v8 fields, when PostgREST answers 400, and logs "re-run supabase/schema.sql". The conversation keeps working; the LinkedIn answer and the dashboard link just aren't saved until the schema is re-run. The schema upgrade was tested on a copy of a v7 database, then re-run.

---

## 31. Secrets in the public message log (v8)

**Problem.** `/api/turns` is public (with names and numbers masked). The dashboard link is a secret, and MET notes and LinkedIn links are private, but they'd all have been logged as typed.

**Fix.** The log stores `[dashboard link]`, `MET [note]`, `[note saved]` and `[linkedin]` instead. Dashboard pages are sent with `no-store`, `no-referrer` and `noindex`, and the dashboard JSON never includes phone numbers or a LinkedIn link the other person didn't approve.

---

## 32. Dashboard bugs found in a browser run (v8)

**Problem.** A Playwright run of the dashboard showed the "Record a voice note" button with no voice support (the `.btn` display rule beat the `hidden` attribute), and "Shared your LinkedIn with Grace." disappeared at once because the card re-rendered.

**Fix.** `[hidden] { display: none !important; }`, and action results go into a notice above the list that survives re-rendering.

---

## 33. "you want to meet founderss" (v8)

**Problem.** With no model available, the plain reason added an "s" to a role that was already plural.

**Fix.** `fallback_why` strips a trailing "s" before adding one.

---

## 34. Nebius wrote lines for only the first match (v8)

**Problem.** The first live run after v8 deployed showed the model's call succeeding, but every reason and "Open with" line was the plain fallback. After the parser was relaxed, the first match got real lines ("Hey, fellow RAG and chess enthusiast—any good games lately?") and the rest still fell back: Qwen often returned fewer items than matches.

**Cause.** The reply was only accepted if it had exactly one valid item per match, so one short reply threw all of it away. Nothing tied an item to its match.

**Fix.** Each match is sent with a number `n` and the request has a `count`; the prompt asks for exactly `count` items with the same `n`. Items are matched by `n` (or position), each one is used if it has both lines, and any skipped matches get one more call before falling back. Whole-reply JSON, bare lists and fenced JSON are accepted, and a fallback logs the reply's keys and counts (never its text). While making this change, a reply with nothing usable briefly crashed the list instead of falling back; a test caught it and it was fixed minutes later. The next live run had Nebius lines for every match.

---

## 35. Voice notes failed live, so they were removed (v8)

**Problem.** On the live dashboard a recorded note came back "Couldn't transcribe that. Type your note instead." The Whisper call on `LLM_API_KEY` was rejected. Voice memos over iMessage were never seen working either, and `.caf` audio might have needed converting. A half-working feature is worse than none.

**Fix.** Removed recording, upload and Whisper entirely (`LLM.transcribe`, `TRANSCRIBE_MODEL`, the media download and `python-multipart`). "I met them" takes a typed note as JSON, with a tip under the box: tap the mic on your keyboard and just talk, and your phone types it. An iMessage voice memo gets the same tip as a reply. Problem 29 is superseded.

---

## 36. Two different counts for the same list (v8)

**Problem.** A reviewer finished the browser questions and got "4 demo profiles fit you". Then MATCHES said "No strong fit yet" and listed three real people (Smty, AK, Priya) along with the bots.

**Cause.** Demo attendees (+1-555 profiles) were counted as matches in the last-question reply. When only they cleared the bar, the reply said "N demo profiles fit you" and ignored the real people below the bar. MATCHES (`followups.lineup`) lists those real people first.

**Fix.** When only demo profiles clear the bar and real people are at the event, the reply is now "No strong fit at {event} yet, but N others are here, plus demo profiles. Want to see who?" That matches what MATCHES shows. A test covers this exact case.

---

## 37. Timing line in the browser demo (v8)

**Problem.** "Answered by Qwen/Qwen3-30B-A3B-Instruct-2507 in 4227 ms" under replies read as debug output.

**Fix.** The line is gone from the page and stays in the server logs. A quiet note under the chat credits Qwen on Nebius Token Factory.

---

## 38. The payoff wasn't visible before typing (v9)

**Problem.** A reviewer liked the chat sign-up but suggested showing "a tiny example of a finished intro card early, so first-time visitors see the payoff before they start typing." The example in the phone mockup is further down the page, below the browser demo.

**Fix.** The browser demo's empty chat now holds a faded "What you'll get" card: one example match with its "Open with" line. It goes away with the first message and comes back after "Start a new test conversation".

---

## 39. Match lists were a wall of text in the browser (v10)

**Problem.** The browser demo showed the match list exactly as an SMS: one long grey bubble. A tester called it too plain for the site.

**Fix.** The browser draws the same text as cards: a number badge, name and title, the "why" line, a highlighted "Open with" box, dashed cards marked DEMO under "Bots for demo", and an "Open your dashboard" button instead of the long link. The dashboard chat does the same (without the dashboard button). Texts are unchanged, and names go in as text, never HTML.

---

## 40. "Did you mean …?" didn't say what NO meant (v10)

**Problem.** "Merry Shipmas NYC" got "Did you mean Merry Shipmas? Reply YES, or NO to keep …". Someone who answered anything else could end up alone in a separate event, which is likely what happened to one tester.

**Fix.** The question lists both events as 1 and 2 ("2. Merry Shipmas NYC (a separate event)"). 1, YES or the suggested name joins it; 2, NO or the typed name keeps theirs. The browser shows the two event names as buttons. (A first attempt merged anything containing "Shipmas" silently; it was reverted because people should choose.)

---

## 41. A typo meant starting over (v10)

**Problem.** There was no way to fix one answer: a typo in the event or title meant RESET and all seven questions again.

**Fix.** In the browser, a pencil under each answer reopens it in place, like editing a message in a chat app. Sending the fix clears the later messages and Kinnect continues from that question (`/api/brain` with `rewind`, only to a question already reached, so nobody can skip ahead). Over text, `BACK` goes back one question during sign-up, and `EDIT` afterwards shows the profile numbered 1–7 to change one answer; role, tags and embedding are rebuilt, and a new event gets the same 1-or-2 check.

---

## 42. The input said "Say hi" on every question (v10)

**Fix.** `/api/brain` returns a `placeholder` for the current question ("Event name or Luma link", "Your name", "Your title, e.g. ML Engineer", "1 or 2", "MATCHES, EDIT or DASHBOARD"), and the browser uses it.

---

## 43. An event called "START" (v10)

**Problem.** A tester's browser still held an old session waiting at "Which event?". Their START was saved as the event name, so they were alone and saw only demo bots, though people with the same interests were at Merry Shipmas.

**Fix.** Greetings and commands (START, hi, hello, help…) at the event question repeat the greeting instead of becoming an event.

---

## 44. Browser testers were promised texts (v10)

**Problem.** "I'll text you as soon as someone who fits joins" was shown to browser testers too, who have no phone.

**Fix.** They get "Text MATCHES later to see who's joined" and, on the dashboard, "check back here as more people join". Texters keep the original. The browser/texting parity test allows exactly these lines to differ.

---

## 45. The browser option was easy to miss (v11)

**Problem.** A tester said the landing page pushes the QR code and "Text START" first, so the browser demo was easy to miss, though most testers can't text a US number.

**Fix.** "Try it in your browser" is now a filled main button the same size as "Text START", with "No app or US number needed" under it.

---

## 46. Unclear how long matching takes (v11)

**Problem.** The same tester wasn't sure how long matchmaking takes with few people online.

**Fix.** The browser demo says matches show up the moment you finish the 7 questions, and that you'll see demo profiles until more people join.

---

## 47. Testers missed the question counter (v12)

**Problem.** A tester asked for "question 2 of 4" style progress. The demo already showed "Question n of 7", but as small grey text above the chat, so it went unnoticed.

**Fix.** The counter sits right above the input, in bold with a thicker bar, and counts down: "Question 3 of 7 · 4 more to your matches". On phones the bar drops to its own line.

---

## 48. A texted LinkedIn never reached the person who asked (v13)

**Problem.** A browser tester asked a texter for their LinkedIn. The texter replied `linkedin.com/in/...` without `https://`. Because the text started with "linkedin", it was read as the `LINKEDIN` command: the link was saved to the texter's own profile ("Saved your LinkedIn") and the request stayed pending, so the asker never got it.

**Fix.** Any message with a LinkedIn link answers the waiting request. The `LINKEDIN` command only matches `LINKEDIN 1` or `LINKEDIN name`, not `linkedin.com`. Tested with five ways of sending the link.

---

## 49. The dashboard didn't update on its own (v13)

**Problem.** The dashboard loaded once. A LinkedIn shared while it was open only appeared after a reload.

**Fix.** It refreshes every 10 seconds while visible and when you return to the tab, and says "Ron shared their LinkedIn with you." It skips a refresh while you're typing a note.

---

## 50. No hint of what comes after the first question (v14)

**Problem.** A tester answered START but couldn't tell what happens after the first question (matching? an intro?).

**Fix.** The greeting now says "It's 7 quick questions, then I'll show you who to meet and how to start the chat. First: which event are you going to?", over text and in the browser.

---

## 51. A slow first reply looked stuck (v14)

**Problem.** When the server is waking up, the first reply can take several seconds, and the demo showed only "Kinnect is typing…".

**Fix.** After 4 seconds the indicator says "Waking Kinnect up. The first reply can take a few seconds…".

---

## 52. Testers stopped before giving real details (v14)

**Problem.** Two reviewers wanted to see matches without typing their own name and role ("a demo/sample network", "a try-with-sample-profile path").

**Fix.** A "Try with a sample profile" button in the browser demo answers every question as Sam, a sample ML engineer, and ends on Sam's match list. Each run gets a `web-sample-` id. Sample profiles see real matches but are filtered out of everyone else's match lists, never trigger new-match texts, and aren't counted in the organizer view, so judges trying it don't add fake people to the shared pool.

---

## 53. "Who you want to meet" didn't lead the list (v14)

**Problem.** In the sample run, Sam (an ML engineer) asked to meet founders, but the top five were ML engineers who shared chess, and the first founder was #6. Role fit counted both directions equally, so "they want someone like you" weighed as much as "you want someone like them", and shared tags decided the rest. Openers repeated chess.

**Fix.** Among matches, people who are the kind you asked to meet are listed first. The score, and so who counts as a match and who gets new-match texts, stays symmetric. Qwen is told which matches are who you asked for (it leads the "why" with that) and to vary the openers, using one shared interest for at most two of them. Saved lines carry a version number, so older lines are rewritten with the new prompt.

---

## 54. Too many matches, wrong reasons, duplicates (v17)

**Problem.** A reviewer got 13 real matches plus 3 bots, several matched only on chess, which they never listed. One reason said "at Acme like you" for "Acme Test Co", another called someone a founder they wanted to meet when they'd asked for hiring managers, and Omar appeared twice.

**Fix.** The list shows strong fits only: people who are exactly the kind you asked to meet. It ends with "Want loose fits too? … Reply MORE", and MORE lists the rest, numbered after the strong fits so MET and LINKEDIN numbers stay the same. Qwen gets `same_company` (exact company match) and `who_you_want`, may only say "you both" about shared interests, and may only call someone who you wanted when that's true. Identical name, title and company show once.

---

## 55. "Reply YES" with no button (v17)

**Problem.** After the last answer Kinnect said "Want the list? Reply YES" even when matches existed, and there was no Yes button.

**Fix.** With strong fits, the list comes straight away. Only when nobody is exactly who you asked for does it ask, and any reply asking for YES (or MORE) gets that button.

---

## 56. New questions landed out of view (v17)

**Problem.** The buttons and progress bar update after the message is added, so each new question ended up just below the visible part of the chat (6 of 7 on a phone).

**Fix.** The chat scrolls to the newest message after everything updates. A match list still opens at its start.

---

## 57. Em dashes in LinkedIn notes (v17)

**Fix.** Notes are cleaned of em and en dashes, and the prompt says not to use them.

---

## 58. Spoken notes promised on the landing page (v17)

**Fix.** Voice recording was removed in v8. The landing page now says the dashboard "keeps your notes"; the keyboard-mic tip stays on the dashboard.

---

## 59. Small polish from the same review (v17)

- **Organizer view looked empty.** It always loaded on open, but while the server woke up the tiles showed dashes. Now they show "…" and, after 3 seconds, "Waking Kinnect up. Stats will appear in a few seconds…".
- **Progress bar full before the last answer.** It now fills by questions answered, so question 7 shows 6/7.
- **"Nice." after skipping LinkedIn.** The interests question no longer starts with "Nice.".
- **Bright white scrollbar.** The chat (and dashboard) use a thin purple scrollbar.
- **QR code on phones.** Hidden under 760 px, since you can't scan your own screen; the Text START button does the job.

The footer's texter count (everyone who ever texted) and the organizer's "texted" count (finished profiles at this event) measure different things, so they can differ.

---

## 60. Match order looked random (v18)

A tester saw Maya (three shared interests) ranked below people with fewer in common, with nothing saying why. The order was right: people in the role you asked to meet come first, then shared interests. The text list header and the dashboard now say "ranked by who you asked to meet, then shared interests".

---

## 61. Sample run repeated the list and couldn't be skipped (v19)

A tester saw the match list twice at the end of the sample run: the sample still sent a YES from the pre-v17 flow, and YES shows the list again. They also had to watch every answer. The sample now sends YES only when Kinnect asks for it, and a "Skip to matches" button answers the rest without drawing each step.

---

## 62. Match reasons still made things up (v20)

A retest found Omar, an ML engineer, called "a founder, who you wanted to meet", and Tim's line saying "you both love chess" when the tester never listed chess. The model copied "founder" from the prompt's own example, and nothing checked its claims. Now Kinnect writes the "who you wanted to meet" part from the person's real title, and any line claiming something shared must name an interest in both profiles, or it's replaced. Em dashes are stripped. Saved lines were rebuilt (copy version 3).

## 63. Long first list, bots beside real fits, pencil on START (v20)

Asking for ML engineers returned 7 people plus 3 bots. The first list now stops at 3, with "Reply MORE" for the rest, and bots only show when no real person fits. The START message no longer gets an edit pencil.

---

## 64. RESET kept old notes, dashboard bots, count labels, hidden MORE (v21)

A v20 retest found that after RESET an old "Met Omar" note came back (with an em dash from before the dash fix), the dashboard still listed demo bots next to real fits, the footer's "texted" count read like the organizer's, and MORE wasn't mentioned in the input hint or Commands. RESET now deletes the person's met notes and sent LinkedIn requests, saved notes are cleaned of dashes when shown, the dashboard drops bots when someone real fits, the footer says "across all events", and MORE is in the hint and the Commands list.

---

## 65. Stale example, dashboard chat buttons, panel lag after RESET (v22)

A v21 retest found the landing page example still showed "Want the list? yes" and "Bots for demo", the dashboard chat kept MATCHES and LINKEDIN 1 buttons and a "MATCHES, MET 1" hint while asking setup questions, and the panel only switched to "Finish the questions first" after another message. The example now shows the current flow, the dashboard chat uses the server's buttons and hint, and the panel reloads as soon as each reply arrives.

---

## 66. Dashboard greeting offered commands before setup was done (v23)

Opening the dashboard mid-setup showed "Try MATCHES, MET 1 or LINKEDIN 1" with those buttons. The greeting now waits for the first load: finished profiles get the commands, unfinished ones get a "finish setting up" line, a RESET button and a "Your answer" hint.

---

## 67. Phone numbers in hosting logs (v23)

The HTTP client (`httpx`) logged every Supabase request URL at INFO, and the profile lookup puts the texter's phone number in the URL (`phone=eq.+1…`), so Render's logs held phone numbers. `httpx` logging is now set to WARNING in `app/main.py`, so request URLs aren't logged. Kinnect's own logs never included numbers.
