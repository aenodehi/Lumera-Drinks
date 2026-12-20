# How I used AI

*Draft written by Claude from the chat record, for Farhad to edit. Text in [square brackets] is for Farhad to fill in or delete; everything else should be checked and put in his own words.*

## Tools

- **Claude** (claude.ai, Claude Opus 5.5) as my main working partner: reading the brief and data, writing code, running it, drafting reports, and keeping a pipeline board and an explainer document.
- **A second Claude agent**, started fresh with no access to my chat, as an independent reviewer of the Shore stage.
- [Any other tools: an editor, Copilot, another chat? Name them, or delete this line.]

The complete record is in this folder: `shore-main-chat-transcript.md` (every message, from the app's data export), `shore-main-chat.md` (a guide to it), and `shore-independent-review.md`.

## How I worked with it

I set the rules in my second message: plan first, I approve, then it implements; keep answers brief and accurate. Every build step went through that gate: Claude proposed, I approved, changed or questioned it, and it built only what I approved, on a branch, with tests, ending in a pull request that I merged.

## Who did what

| I did | Claude did |
|---|---|
| Set the working method and the approval gates | Wrote all the code, the reports and the tests |
| Decided the direction at each gate | Ran the code and the tests in its workspace |
| Asked for evidence tables and a correlation-to-causality walkthrough, which shaped the whole profile | Proposed the physics checks, the traps and most of the analysis steps |
| Challenged choices: why gaps are only left missing (led to the rebuilt-temperature check), why only one test window (led to the rolling-origin test) | Made the commits and opened the pull requests (they carry my name as author) |
| Asked for an independent review, and decided when a stronger review was worth it | Ran the reviewer agent and applied the fixes I approved |
| Approved each merge after the checks | Built the pipeline board and the explainer document |
| [Anything you did yourself: reran `make all` on your machine, read the code, checked numbers against the raw files? Only list what you actually did.] | |

## How I checked the AI's work

- Every number in the reports comes from code, and `make all` rebuilds everything from the raw files; 24 tests check the data, the cleaning, the fair test and that the summary's numbers match their sources.
- An independent agent recomputed the key numbers from the raw data. It found no data leak and no time-alignment error, and 11 smaller problems, all fixed.
- Claude's own mistakes were caught and corrected in the open, each visible in the commits: a wrong sentence about the July product mix, an estimate first given without a range, a mislabelled period in the data log, and a summary-check test whose failure a command chain had hidden.
- [Your own checks: which claims did you verify against the raw files yourself?]

## What I would do differently

- [In your words. Ideas from the chat: open each stage with my own hypothesis and success criteria; challenge at least one of the AI's technical claims myself; use a different AI model for the review of the saving estimate.]
