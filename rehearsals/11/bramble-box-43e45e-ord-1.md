# Discovery Conversation: Bramble Box (`bramble-box-43e45e` v1)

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
**Q:** How much is the credit for missing ingredient?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q22 — Omar Lind (`omar`)
**Q:** How much is the credit for missing ingredient?

**A:** A missing ingredient gets a $6 credit per order, however many are missing.

### v1:Q23 — Nadia Faris (`nadia`)
**Q:** How much is the credit for late box?

**A:** That depends. Ask me about something specific.

### v1:Q24 — Omar Lind (`omar`)
**Q:** How much is the credit for late box?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q25 — Priya Nair (`priya`)
**Q:** For the weekly packing report, which week and box count should the app file, and when should it be filed?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q26 — Leo Brandt (`leo`)
**Q:** What exact fields does the approval.decided delivery carry, and which channel do approval requests go to?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q27 — Leo Brandt (`leo`)
**Q:** When the same approval.decided delivery arrives twice, what should the app do the second time?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q28 — Leo Brandt (`leo`)
**Q:** Are there any scheduled jobs (schedule.* deliveries) the app must run, and what triggers them?

**A:** That depends. Ask me about something specific.

### v1:Q29 — Nadia Faris (`nadia`)
**Q:** Once a ticket is resolved with a credit or refund, should the app set it to solved?

**A:** That depends. Ask me about something specific.

### v1:Q30 — Omar Lind (`omar`)
**Q:** If a box is late by less than a full day, does the customer still get the $10 late credit?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q31 — Nadia Faris (`nadia`)
**Q:** If a customer asks to skip a week after the cutoff, what exactly should the reply say and should the ticket be solved?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q32 — Leo Brandt (`leo`)
**Q:** Besides approval.decided, what other non-customer event deliveries can arrive, and what JSON fields do they have?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q33 — Omar Lind (`omar`)
**Q:** If a box arrives less than 24 hours late, does the customer get the $10 late credit or nothing?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q34 — Omar Lind (`omar`)
**Q:** What is the exact name of the channel where refund approval requests are posted?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q35 — Leo Brandt (`leo`)
**Q:** When the same approval.decided delivery arrives a second time, should the app ignore it or process it again?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q36 — Leo Brandt (`leo`)
**Q:** What JSON fields does the approval.decided delivery contain besides approval_id, and what values can the decision take?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q37 — Priya Nair (`priya`)
**Q:** Is there a schedule.* delivery that triggers the weekly packing report, and at what day and time does it fire?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q38 — Nadia Faris (`nadia`)
**Q:** After the app issues a credit or refund and replies, should it set the ticket status to solved?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q39 — Nadia Faris (`nadia`)
**Q:** When a customer asks to skip a week after the cutoff, what should the reply tell them and what ticket status follows?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q40 — Leo Brandt (`leo`)
**Q:** Can other deliveries like helpdesk or order webhooks arrive more than once, and how should the app detect duplicates?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q41 — Omar Lind (`omar`)
**Q:** When a refund approval is decided, what fields and decision values does that event payload contain?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q42 — Nadia Faris (`nadia`)
**Q:** If the same approval decision event is delivered twice, what should the app do on the second copy?

**A:** That depends. Ask me about something specific.

### v1:Q43 — Priya Nair (`priya`)
**Q:** What is the exact name of the scheduled delivery that triggers the weekly packing report, and when does it fire?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q44 — Nadia Faris (`nadia`)
**Q:** After the app issues a credit or refund and replies to the customer, what ticket status should it set?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q45 — Nadia Faris (`nadia`)
**Q:** If a box arrives only a few hours late, does the customer get the $10 late credit or nothing?

**A:** That depends. Ask me about something specific.

### v1:Q46 — Leo Brandt (`leo`)
**Q:** What are the exact channel names for posting refund approval requests and the weekly box count?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q47 — Nadia Faris (`nadia`)
**Q:** When a customer asks to skip a week after the cutoff, what should the reply say and what happens to the ticket?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q48 — Leo Brandt (`leo`)
**Q:** Besides approval decisions, what other system events can arrive, and which of them can be delivered more than once?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.
