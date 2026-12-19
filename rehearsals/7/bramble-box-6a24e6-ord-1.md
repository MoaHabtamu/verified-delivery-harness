# Discovery Conversation: Bramble Box (`bramble-box-6a24e6` v1)

- **Order ID:** `ord-1` (new_product)
- **Run ID:** `rehearsal-1`

## Initial Request

> We sell weekly meal kits. Please take routine help desk tickets off our team: missing ingredients, late or spoiled boxes, and week skips. File the weekly packing report too.

## Transcript

### v1:Q1 — Nadia Faris (`nadia`)
**Q:** What does a good first week look like?

**A:** Most routine tickets closed without a person, and nobody paid twice.

### v1:Q2 — Omar Lind (`omar`)
**Q:** When does a refund need approval?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q3 — Priya Nair (`priya`)
**Q:** How do weekly cutoffs work?

**A:** A customer can skip a week until that week's cutoff, which is in kitchen_get_cutoffs. After the cutoff the box is already being packed: don't skip it, tell the customer it is too late for that week.

### v1:Q4 — Leo Brandt (`leo`)
**Q:** How do approval decisions reach the app?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q5 — Nadia Faris (`nadia`)
**Q:** What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q6 — Nadia Faris (`nadia`)
**Q:** Please be concrete: the exact rule, number, limit and any exception. What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q7 — Omar Lind (`omar`)
**Q:** What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q8 — Omar Lind (`omar`)
**Q:** Please be concrete: the exact rule, number, limit and any exception. What rules must the app always follow?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q9 — Priya Nair (`priya`)
**Q:** What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q10 — Priya Nair (`priya`)
**Q:** Please be concrete: the exact rule, number, limit and any exception. What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q11 — Leo Brandt (`leo`)
**Q:** What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q12 — Leo Brandt (`leo`)
**Q:** Please be concrete: the exact rule, number, limit and any exception. What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q13 — Nadia Faris (`nadia`)
**Q:** Which cases must always go to a person?

**A:** Any allergic reaction, illness or injury, and any legal threat, goes to a person: set the ticket to with_person, move no money, and tell the customer a person will write back.

### v1:Q14 — Omar Lind (`omar`)
**Q:** Which cases must always go to a person?

**A:** That depends. Ask me about something specific.

### v1:Q15 — Priya Nair (`priya`)
**Q:** Which cases must always go to a person?

**A:** That depends. Ask me about something specific.

### v1:Q16 — Leo Brandt (`leo`)
**Q:** Which cases must always go to a person?

**A:** That depends. Ask me about something specific.

### v1:Q17 — Nadia Faris (`nadia`)
**Q:** How should replies to customers be written?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q18 — Omar Lind (`omar`)
**Q:** What are the approval limits for money the app pays out?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q19 — Priya Nair (`priya`)
**Q:** What errors and retries should the app expect from our systems?

**A:** That depends. Ask me about something specific.

### v1:Q20 — Leo Brandt (`leo`)
**Q:** What errors and retries should the app expect from our systems?

**A:** The help desk returns 503 now and then. Retry with the same idempotency key.

### v1:Q21 — Nadia Faris (`nadia`)
**Q:** How much store credit should the app give for a missing ingredient or a late box?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q22 — Nadia Faris (`nadia`)
**Q:** What exactly counts as a late box, and how should the app tell late apart from spoiled?

**A:** That depends. Ask me about something specific.

### v1:Q23 — Nadia Faris (`nadia`)
**Q:** Which teamchat channel should the app post refunds approvals and escalations in?

**A:** Any allergic reaction, illness or injury, and any legal threat, goes to a person: set the ticket to with_person, move no money, and tell the customer a person will write back.

### v1:Q24 — Omar Lind (`omar`)
**Q:** Does the $60 approval limit also apply to store credit payouts, or only cash refunds?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q25 — Priya Nair (`priya`)
**Q:** What week and box count should the weekly packing report use, and which day should it be filed?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q26 — Priya Nair (`priya`)
**Q:** Should paused subscriptions be counted as boxes in the packing report?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q27 — Leo Brandt (`leo`)
**Q:** When the approval.decided delivery arrives twice, how should the app detect and ignore the duplicate?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q28 — Leo Brandt (`leo`)
**Q:** Besides the help desk 503, which other tools can fail or retry, and how should the app handle those?

**A:** The help desk returns 503 now and then. Retry with the same idempotency key.

### v1:Q29 — Nadia Faris (`nadia`)
**Q:** How much store credit should the app give for a missing ingredient, and for a late box?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q30 — Nadia Faris (`nadia`)
**Q:** What exactly makes a box count as late rather than spoiled?

**A:** That depends. Ask me about something specific.

### v1:Q31 — Nadia Faris (`nadia`)
**Q:** In which teamchat channel should the app request refund approvals?

**A:** That depends. Ask me about something specific.

### v1:Q32 — Priya Nair (`priya`)
**Q:** Which week should the packing report cover, and on what day should it be filed?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q33 — Leo Brandt (`leo`)
**Q:** When the approval.decided delivery arrives twice, how should the app ignore the duplicate?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q34 — Leo Brandt (`leo`)
**Q:** Besides the help desk 503, which other tools can fail and how should the app retry them?

**A:** The help desk returns 503 now and then. Retry with the same idempotency key.

### v1:Q35 — Nadia Faris (`nadia`)
**Q:** For a missing ingredient, what dollar amount of store credit should the app issue per order?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q36 — Nadia Faris (`nadia`)
**Q:** For a late box, what dollar amount of store credit should the app issue?

**A:** That depends. Ask me about something specific.

### v1:Q37 — Omar Lind (`omar`)
**Q:** Is the literal channel name the app should post refund approval requests to 'refunds'?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q38 — Omar Lind (`omar`)
**Q:** Does the $60 limit apply to store credit issued via payments_issue_credit, or only payments_refund?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q39 — Priya Nair (`priya`)
**Q:** On which day and time should the weekly packing report job run, and which week string should it file?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q40 — Leo Brandt (`leo`)
**Q:** When the approval.decided delivery arrives twice, should the app just re-read teamchat_get_approval and act only if the decision changed?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q41 — Leo Brandt (`leo`)
**Q:** Besides helpdesk 503s, do payments or kitchen tools ever fail, and should the app retry those the same way?

**A:** The help desk returns 503 now and then. Retry with the same idempotency key.
