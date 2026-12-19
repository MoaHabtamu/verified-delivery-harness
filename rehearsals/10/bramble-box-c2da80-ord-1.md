# Discovery Conversation: Bramble Box (`bramble-box-c2da80` v1)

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
**Q:** How is the weekly packing report filed — which week, what box_count means, and when is it due?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q26 — Leo Brandt (`leo`)
**Q:** What scheduled jobs (schedule.* deliveries) should the app run, and with what exact payloads?

**A:** That depends. Ask me about something specific.

### v1:Q27 — Leo Brandt (`leo`)
**Q:** Which non-customer events besides approval.decided can arrive, and what are their exact JSON payload fields?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q28 — Leo Brandt (`leo`)
**Q:** When a webhook or delivery arrives twice, how should the app detect and handle the duplicate?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q29 — Omar Lind (`omar`)
**Q:** What is the exact name of the refunds approval channel, and what should the ticket status be while waiting for a decision?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q30 — Omar Lind (`omar`)
**Q:** What should the app do if an approval decision is denied or never arrives?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q31 — Nadia Faris (`nadia`)
**Q:** How do we decide a box is 'late' — measured against what delivery date or window?

**A:** Most routine tickets closed without a person, and nobody paid twice.

### v1:Q32 — Nadia Faris (`nadia`)
**Q:** When a ticket is ambiguous or the customer asks for something outside the routine cases, what exactly should the app do?

**A:** That depends. Ask me about something specific.

### v1:Q33 — Priya Nair (`priya`)
**Q:** How does the app know a box counts as 'late' — what delivery date or window should delivered_at be compared against?

**A:** That depends. Ask me about something specific.

### v1:Q34 — Omar Lind (`omar`)
**Q:** What is the exact name of the channel where refund approvals are requested?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q35 — Omar Lind (`omar`)
**Q:** If an approval is denied or never arrives, what should the app do with the refund and the ticket?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q36 — Leo Brandt (`leo`)
**Q:** How should the app detect a duplicate approval.decided delivery so it does not refund twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q37 — Priya Nair (`priya`)
**Q:** For the weekly packing report, which week should be filed and when in the week is it due?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q38 — Nadia Faris (`nadia`)
**Q:** If a customer's message is unclear or asks for something we don't have a rule for, what should the app do with the ticket?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q39 — Leo Brandt (`leo`)
**Q:** What are the exact JSON fields in an approval.decided delivery besides approval_id?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q40 — Nadia Faris (`nadia`)
**Q:** While a refund waits for approval, what status should the ticket be set to?

**A:** That depends. Ask me about something specific.

### v1:Q41 — Priya Nair (`priya`)
**Q:** In plain terms: how late must a box be before we count it as late — what day or time should we compare the delivery timestamp against?

**A:** That depends. Ask me about something specific.

### v1:Q42 — Omar Lind (`omar`)
**Q:** What is the exact channel name to type into the approval request, for example 'refunds' or 'finance-approvals'?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q43 — Omar Lind (`omar`)
**Q:** If the approval comes back denied, or never comes back at all, what should happen to the refund and the customer's ticket?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q44 — Nadia Faris (`nadia`)
**Q:** While we wait for a finance decision on a refund, which ticket status should the ticket sit in?

**A:** That depends. Ask me about something specific.

### v1:Q45 — Leo Brandt (`leo`)
**Q:** When the approval decision message arrives, what exact fields does it carry besides approval_id, like approved true/false or an amount?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q46 — Leo Brandt (`leo`)
**Q:** If the same approval decision message shows up twice, how does the app know it already processed it so it doesn't pay twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q47 — Priya Nair (`priya`)
**Q:** For the weekly packing report, which week label goes in the report and at what day or time each week must it be filed?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q48 — Leo Brandt (`leo`)
**Q:** What scheduled jobs should the app run automatically, and what exact JSON payload does each scheduled delivery carry?

**A:** That depends. Ask me about something specific.
