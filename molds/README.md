# Molds

One file per release, copied unchanged from `mold.yaml` in the released commit (`RELEASES.md`). Each rule and decision has a `source` (the
question whose answer it rests on, such as `aoife:v1:Q25`, the request, or `default`), a `reason`, and `is_default`. The questions and answers are
in `conversations/`. `AUDIT.md` checks that no entry lacks a source or a reason and that every cited question exists.

## What the marks miss

`is_default` marks a whole rule, so a rule with a real source can still hold a detail nobody said. The harness has since gained a step that marks such
details one by one; `marked-afterwards/` shows what it finds in the two submitted molds (last section). After the run we read the submitted
Friday mold (`larkspur-pantry-063a36-v1.yaml`) against its interview by hand and found these unmarked guesses. The molds are left as they
were released.

| Rule | Its source says | The rule adds, unmarked | Why the model may have chosen it |
| :--- | :--- | :--- | :--- |
| R1 reading a ticket | The request names no such case | A demand for money without a reason gets a question | We asked twice (`v1:Q43`, `v1:Q50`) and got no answer to it |
| R3 merge duplicates | "Merge the second ticket into the first and act once" | When the order of arrival is unknown, keep the case already open | The records do not say which ticket came first |
| R4 cutoffs | The three cutoffs, and "a change after the cutoff applies to the following week" | A request at exactly the cutoff still counts for this week | We asked (`v1:Q36`) and got no answer to it; "after" suggests it |
| R5 skip and pause | The request only names pausing | A two-week pause covers exactly two boxes; the week given to the tool is the first one delivered again | The tool takes one week and does not say which |
| R6 cancel | The request only names cancelling | No second confirmation **and no review by anybody, although the tool is marked "needs review"** (skip, pause and swap are too; we asked and got no answer);  a box already packed is handed to a person | The tool can cancel only the whole subscription |
| R7 change of address | The request only names address changes | One order is changed; a permanent change is handed to a person | The tool changes one order |
| R8 allergens in a swap | "Never swap a meal into one that contains an allergen the subscription declares" (`v1:Q18`) | If the allergens are not recorded, the swap is not made: another meal is offered or a person decides | Nobody said; it is the careful reading |
| R9 complaint window | Cited to the request, which names no window; the policy page says "within 7 days" | The seventh day counts to the minute; a later photo does not restart the clock | The page gives no hour |
| R10 refunds | "Missing items are refunded to the card at the meal's price" | **A box that never came is refunded in full, with delivery and packing** | We asked twice (`v1:Q23`, `v1:Q30`) and got no answer to it |
| R10 again | The same answer | **A final-sale item that was missing is still refunded** | We asked (`v1:Q39`) and got only the general answer on missing items |
| R10 again | The same answer (`v1:Q25`) | A delivery time on the order does not by itself prove that the box arrived | The records can show a delivery the customer says never came |
| R10 again | The same answer (`v1:Q25`) | **A claim that does not name the item is paid at the meal's price if all matching items cost the same** | Nobody said; the amount is the same either way |
| R11 spoiled items | "only with a photo" | The customer's words "photo attached" count as the photo; **store credit is given without a review, although the tool is marked "needs review"** (`v1:Q41`, `v1:Q53` got no answer) | The help desk tool shows no attachments |
| R14 office orders | "any refund or change on an office order needs my approval" | A change that costs nothing is sent for approval as 0 cents | The approval tool asks for an amount |
| R14 again | The same answer | A correction to an office invoice is handed to Tomás, and nothing else is done instead | No tool changes an invoice; we asked (`v1:Q38`) and got only his general answer on approval |
| R15 large refunds | "Refunds of €300.00 or more need my approval" | Both approvals are needed when an office refund is that large; **store credit needs none of Aoife's, whatever the amount** | Two people each stated their own rule |
| R18 failures | Cited to the request, which does not mention failures | The whole rule: retry with a pause, keep the same key, hand over if it lasts | The harness's own instructions and the tool descriptions |
| R19 replies | How to sign, and "sorted the same day" | Which status means what; the day ends at midnight in Dublin; which open questions go to Aoife, Declan, Róisín or Tomás | Nobody described the statuses |
| R20 weekly report | "skips, pauses and swaps per delivery day" | A pause counts once in each week it covers | Not asked |

R10, R11 and R15 move money, so a client should confirm those three first. One marked default mattered most: R16 (`is_default: true`) has the app
"verify the expected approver". One of our own checks demanded that too. Sim Hours names every decider of this client `aoife`, so the app refused every
approval it had asked of "Aoife" or of Tomás, and three approved refunds were never paid
(`CLAIMS.md`, gap 1).

The mold of the change order (`larkspur-pantry-063a36-v2.yaml`) keeps 16 of the 20 rules word for word, so the guesses above stand in it too. It
changes R4, R11, R13 and R15. R11 now says that a refund for spoiled items needs Aoife's approval from 300 euros; that is her general rule (`v1:Q14`), but when we asked about spoiled items (`v2:Q9`) we got no answer to it, and it is not marked. What it had to decide alone is marked as a default: the new 20 euro limit counts all missing items of one
claim together, Tomás is asked before Aoife (he did say "first", `v2:Q5`), and how the switch treats work already started, which the
released app does differently (`CLAIMS.md`, gap 3). Its `approval_limit_usd` of 20.00, also
marked as a default, is the lowest of two limits and stops other refunds above 20.00 as well, against R15. In v1 the same field is empty
although Aoife had named 300 euros (`CLAIMS.md`, gaps 3 and 9). The app does not always add the items up
(`CLAIMS.md`, gap 3). The molds of attempts 2 and 3 were not read this way as a whole. One guess in attempt 3's is known:
its R9 lets a final-sale box be refunded and cites `v1:Q33`, which is about the price of a missing meal. The two questions about final sale
(`v1:Q30`, `v1:Q40`) got no answer. One is known in attempt 2's: its R13 says that an ordinary refund needs no approval at any amount, and cites `v1:Q29`,
which is about the meal's price. We asked for the amount (`v1:Q35`) and got that same answer. It moves money and is not marked.

The four Halden Trail molds mark no rule as a default. Their rules were written by hand for that client and each source was picked by
keyword, so some sources do not state their rule (`CLAIMS.md`, gap 14).

## The same molds with their guesses marked, made afterwards

`marked-afterwards/` was made on 20 December, after the runs, by `tools/mark_molds.py`. A second model (Claude Opus; GPT Sol wrote the molds) read each
submitted Friday mold against its own interview and listed every detail that no answer, document or request states. Each became a decision with
`is_default: true`, a reason, and the question that was asked without an answer, if there was one. The two `.yaml` files are full copies of the molds with the
marks of the first try; the `.json` files hold three tries for v1 and one for v2, with their cost. v2 starts from v1's marks, as in a real change: a mark whose words
still stand stays, and one that the change reworded is looked for again. The released molds above are unchanged, and nothing was built or
released from these copies.

We compared the three tries on v1 with the 20 details we had listed by then; the table above has grown since. They found 14, 15 and 15 of the 20, and missed the same four each time: which
ticket stays open when the order is unknown (R3), a permanent address change (R7), 0 cents for a free change (R14), and failures (R18). Two details of the longer table are in none of the tries either: a box already packed is handed to a
person (R6), and store credit never needs Aoife's approval (R15). They also marked details we had
not listed, such as: an approval for another amount does not count (R14), and a missing meal is refunded while a photo is awaited (R11).
