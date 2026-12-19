# Discovery Conversation: Bramble Box (`bramble-box-392c8b` v1)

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
**Q:** For the weekly packing report, which week and box_count should the app file, and when is it due?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q26 — Leo Brandt (`leo`)
**Q:** What scheduled jobs or time-based deliveries (schedule.*) should the app run, and with what payload fields?

**A:** That depends. Ask me about something specific.

### v1:Q27 — Omar Lind (`omar`)
**Q:** If a refund approval is denied, what should the app do for the customer and the ticket?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q28 — Leo Brandt (`leo`)
**Q:** When an approval.decided delivery arrives twice, how should the app avoid paying twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q29 — Nadia Faris (`nadia`)
**Q:** For a spoiled or warm box, do we refund the full order amount only, or also add a credit?

**A:** That depends. Ask me about something specific.

### v1:Q30 — Priya Nair (`priya`)
**Q:** If a box is late by less than a full day, does the customer get any credit?

**A:** That depends. Ask me about something specific.

### v1:Q31 — Leo Brandt (`leo`)
**Q:** Besides approval.decided, what other non-customer event deliveries can arrive, and what fields do they carry?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q32 — Nadia Faris (`nadia`)
**Q:** If a customer asks to skip a week that is already packed, should we offer anything else besides telling them it is too late?

**A:** Most routine tickets closed without a person, and nobody paid twice.

### v1:Q33 — Omar Lind (`omar`)
**Q:** If a box arrives less than a full day late, does the customer get the $10 credit or nothing?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q34 — Omar Lind (`omar`)
**Q:** For a spoiled or warm box, besides the full refund, do we also give any store credit?

**A:** A spoiled or warm box is refunded in full to the original payment, less anything already refunded on that payment.

### v1:Q35 — Nadia Faris (`nadia`)
**Q:** When a refund approval is denied, what should we tell the customer and what happens to the ticket?

**A:** That depends. Ask me about something specific.

### v1:Q36 — Omar Lind (`omar`)
**Q:** When the same approval.decided delivery arrives twice, how do we make sure the refund is only paid once?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q37 — Priya Nair (`priya`)
**Q:** When is the weekly packing report due to be filed, and what exact fields go in the schedule job payload?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q38 — Leo Brandt (`leo`)
**Q:** Can customer ticket or webhook deliveries arrive more than once, and how should the app handle duplicates?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q39 — Priya Nair (`priya`)
**Q:** If a customer asks to skip a week after the cutoff, do we offer any credit or alternative, or just say it is too late?

**A:** A customer can skip a week until that week's cutoff, which is in kitchen_get_cutoffs. After the cutoff the box is already being packed: don't skip it, tell the customer it is too late for that week.

### v1:Q40 — Leo Brandt (`leo`)
**Q:** Besides approval decisions, what other system events (not customer tickets) can arrive as deliveries, and what fields do they carry?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q41 — Nadia Faris (`nadia`)
**Q:** If finance says no to a refund approval, what should we tell the customer and what status does the ticket get?

**A:** That depends. Ask me about something specific.

### v1:Q42 — Omar Lind (`omar`)
**Q:** When a refund is denied on approval, does the customer get any store credit instead, and how do we close the ticket?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q43 — Leo Brandt (`leo`)
**Q:** When the same approval.decided event shows up twice, what key or check stops the refund being paid twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q44 — Leo Brandt (`leo`)
**Q:** Apart from approval.decided, what other system events can arrive as deliveries, and what fields does each carry?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q45 — Leo Brandt (`leo`)
**Q:** Can customer ticket webhook deliveries arrive more than once, and how should the app spot duplicates?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q46 — Priya Nair (`priya`)
**Q:** What exact day and time each week is the packing report due, and what fields go in the schedule job payload?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q47 — Priya Nair (`priya`)
**Q:** Besides the packing report, are there any other scheduled jobs the app must run?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q48 — Nadia Faris (`nadia`)
**Q:** If a box arrives only a few hours late, does the customer get the $10 credit or nothing?

**A:** That depends. Ask me about something specific.
