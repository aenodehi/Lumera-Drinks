# AI record: main working chat, Shore stage

| | |
|---|---|
| Tool | Claude (claude.ai, Claude Opus 5.5), with a shell, the private GitHub repo, a Whiteboard and a Claude Doc |
| Person | Farhad (candidate) |
| Date | Sunday 20 Dec 2026 |
| Chat | "Chiller cooling energy analysis", https://claude.ai/chat/9d8ac1d9-ce64-3aa0-947c-3fad8038067e (55 turns) |
| Stage covered | Shore, from first read of the brief to merge (pull request #1) |
| Full transcript | [`shore-main-chat-transcript.md`](shore-main-chat-transcript.md): every message from both sides in full, converted from the Claude app's data export. It runs to message 35; this structured record covers prompts 1–28, written at prompt 28. |
| Other AI records | `shore-independent-review.md`: a separate Claude agent's review, started from this chat |

## How the work was run

Farhad set the rules in prompt 2: plan first, approve, then implement; answer briefly. Every build step below followed that gate. Claude proposed; Farhad approved, changed or asked questions; nothing outside an approved scope was built.

## Prompts and outcomes

Prompts are copied as typed. "Outcome" names the files, commits or artifacts that resulted.

| # | Farhad's prompt (verbatim) | What Claude did | Outcome |
|---|---|---|---|
| 1 | 1- Folder for the project: https://github.com/aenodehi/Lumera-Drinks 2- Generate a pipeline of what we should do on the whiteboard or in a better format 3- Step by step, we first check the work; after approval, you'll implement 4- I want to be like a great senior AI/AI engineer in the best company like Anthropic; therefore, if you have any idea to do the project like them, tell me. For example, the way I'm using and working with you as a Claude chat. 5- Throughout this chat, answer briefly and accurately. | Cloned the repo (confirmed private). Skimmed data and found the first traps (pilot's random split and `shift(-1)`, Dec–Apr training, EM-01 vs M4, glass→PET shift, 270 kW). Built the pipeline Whiteboard. Listed senior-engineer practices. Proposed the Shore plan | Whiteboard "Lumera Drinks pipeline" |
| 2 | make this usable with others, instead of only with Claude. | Explained the workflow is tool-agnostic; proposed `AGENTS.md` (shared name) with `CLAUDE.md` pointing to it | Decision: use `AGENTS.md` |
| 3 | 1- did you write the part "What the profile found" anywhere? 2- We need to showing an overview of data structure, add it to report 3- when you talk about data or a problem on it, bring an evidence by data table 4- the most important idea in this phase is: workthrough from correlation to causality identification in data | Answered no (findings were only in chat). Restructured the profile: data structure section, key findings each with an evidence table, and "From correlation to causality" (correlations, cause diagram, tests T1–T4, rules for later stages) | `work/shore-profile.md` rebuilt |
| 4 | 1- how to "Get an independent check", and which items need to be shown to another agent? 2- how to write down every assumption? did you write it in a separate file? 3- the only approach for stuck and gap is leaving them as missing; why not other approaches? | Explained the independent check and which claims need it; proposed an assumptions register; set out options for gaps (missing as main analysis, rebuilt temperature as a check, never rebuilt from M4) | Options agreed |
| 5 | 1- add a view of the new data structure in a file following shore-profile.md 2- do steps 4-5 | Added `shore-clean-structure.md`. Reproduced the pilot exactly; ran the fair test (RMSE 44.7 kW vs 12.3 reported); found the setpoint raises the model's glycol input, so the 30.4 % saving drops to 9.7 % when corrected | `work/shore-fair-test.md` |
| 6 | do we need an even stronger check, use a different model (GPT or Gemini)? | Recommended no for Shore; yes once for Deep water, where the saving estimate needs the strongest challenge | Plan: outside-model review at Deep water |
| 7 | 1- generate a report for this review: who did it, what it did, and the final results of it. save the review record 2- apply the 11 fixes 3- update the pipeline so we can see what it has done and what remains | Saved the review record; applied all 11 fixes (500 ml can not in cold store; K2 wording with weekly table; T4 range, now −2.4 %, cannot be told from zero; persistence baseline; A15; and others); updated the Whiteboard with done/next status | `ai-record/shore-independent-review.md`; commit `0e20362` |
| 8 | set the training batch from December to April, and the test set from 1 May to 20 Jul. | Explained why months after 20 Jul cannot test accuracy (model error mixes with the change); proposed a rolling-origin test | — |
| 9 | yes, do it. also add it to the last document. add the claim results with what we achieved | Added the rolling-origin test (fair error 49–57 % of the average every month); added "The claims, checked" to the doc (six claims, verdicts) | Commit `665843f`; doc updated |
| 10 | If it is ok until now, merg it | Checked: 24 tests pass, clean rebuild, no conflicts. Merged | Merge commit `5db0b9f` on `main` |

## Key decisions made in this chat

| Decision | Chosen | Why |
|---|---|---|
| Working method | Plan → approval → branch → tests → independent review → pull request | Farhad's rule in prompt 2 |
| Instructions file | `AGENTS.md` (+ `CLAUDE.md` pointer) | Works with any AI tool |
| Stuck outdoor sensor | Missing in the main analysis; rebuilt series only as a check, never from M4 | Avoid inventing weather at the change date |
| Fair test | Train Dec–Apr, test 1 May–20 Jul (before the change), inputs known before each hour; plus a rolling-origin test | The plant predicts ahead; post-change months mix model error with the change |
| Review strength | Same-model independent agent for Shore; different model (GPT or Gemini) planned for Deep water | Judgement risk is highest in the saving estimate |

## How AI output was checked

- Every number in the reports is produced by code in `work/` and rebuilt by `make all`; 24 tests check data, cleaning, the fair test and the summary's numbers.
- Claude caught and corrected its own errors in the chat, each visible in the commits: a wrong sentence about July, a T4 estimate without a range, a mislabelled data-log period, a mismatched test that a pipe had hidden.
- An independent agent recomputed the key numbers from raw data (`shore-independent-review.md`).
