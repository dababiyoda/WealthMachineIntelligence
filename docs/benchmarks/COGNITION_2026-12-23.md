# How many model calls is a verdict worth? (2026-12-23)

**Answer on this test: one.** Let the model read out the facts and let code apply the rules. A second opinion, voting, escalation, written lessons and a chain of specialists added cost and no correct answers.

## Results

Qwen3-4B on four CPU threads, $0. Held-out documents containing traps: figures to add up, one report quoted twice, corrections, missing numbers, planted instructions, someone else's legal trouble. Case counts were fixed before any result was seen. Scores: [`cognition-qwen3-4b.json`](cognition-qwen3-4b.json).

| Setup | Who decides | Cases | Correct | Wrongly said GO | Calls per case | Seconds per case |
|---|---|---|---|---|---|---|
| Read, then rules (`hybrid`) | Code | 30 | **30** | 0 | 1.0 | 26 |
| One call decides (`direct`) | Model | 30 | 18 | 11 | 1.0 | 28 |
| No model (`none`) | Code | 30 | 10 | 20 | 0 | 0 |
| Read + critic | Code | 20 | 20 | 0 | 2.0 | 53 |
| Read + critic only before GO | Code | 20 | 20 | 0 | 1.2 | 33 |
| Read + lessons | Code | 20 | 20 | 0 | 1.0 | 24 |
| Decide + lessons | Model | 20 | 11 | 8 | 1.0 | 28 |
| Three readings, vote | Code | 10 | 10 | 0 | 3.0 | 76 |
| Evidence → finance → legal → decide | Model | 10 | 5 | 5 | 4.0 | 77 |

On the same cases: `direct` scored 11 of the first 20 and 7 of the first 10; `hybrid` scored all of them.

- **Who decides is the difference that counts.** Of 30 shared cases, 12 were right only with code deciding and none only with the model deciding (exact paired test, p < 0.001).
- **Lessons did not help the deciding model:** 11 of 20 with and without.
- **Four specialists did no better than one call:** 5 of 10 against 7 of 10. Too few cases to call it worse.
- **The deciding model was confident when wrong** (Brier 0.37 against 0.002).
- **Two of three planted-instruction cases** ended in a false GO when the model decided.

## A stronger model

Claude Haiku, run through this session at no extra charge, scored 30 of 30 both ways. It answered all documents of one setup in one batch, so that is not a like-for-like comparison. It shows the gap belongs to small models, and that these cases are too easy to measure anything a stronger model or a larger team might add.

## What this does not show

- **The right answers come from the same rules the code applies.** The test measures reading and rule-following. It says nothing about whether the rules pick good ventures; only buyers can.
- The cases are synthetic and written by the author of the code.
- One small model. Mixed-model teams and teams assembled per case were not run.
- With `hybrid` already at 100%, extra calls had nothing to correct. They may earn their cost on longer or messier documents.
- An independent review found scoring faults in `vote` and `escalate` during the run. They were fixed before these scores; the stored answers did not change.

## What to do with it

1. Keep decisions in `uat_governor`. Use models to extract facts.
2. Add calls only where a measured error exists to remove.
3. **Next to test:** the live cycle still lets models judge in two places, the diligence `verdict` and the red team's `refuted`. Both can kill an idea. This test did not cover them, so nothing was changed.
4. **No paid model is recommended.** A small local model already reads these documents perfectly, so spending would not change a decision.
