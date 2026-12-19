# Discovery Conversation: Bramble Box (`bramble-box-36eb5d` v1)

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
**Q:** How much store credit should the app give for a missing ingredient?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q22 — Omar Lind (`omar`)
**Q:** How much store credit should the app give for a late box?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q23 — Nadia Faris (`nadia`)
**Q:** Which chat channel should refund approval requests be posted in?

**A:** That depends. Ask me about something specific.

### v1:Q24 — Omar Lind (`omar`)
**Q:** When a refund is approved, does the app refund the full order amount or a partial amount?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q25 — Priya Nair (`priya`)
**Q:** What box_count should the weekly packing report use, and which week does it cover?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q26 — Nadia Faris (`nadia`)
**Q:** When a customer asks to skip after the cutoff, what exactly should the app tell them and should the ticket be solved or left open?

**A:** That depends. Ask me about something specific.

### v1:Q27 — Leo Brandt (`leo`)
**Q:** Besides approval.decided, what other delivery kinds arrive and what fields does each carry?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q28 — Leo Brandt (`leo`)
**Q:** Is there a scheduled job that triggers the weekly packing report, and what is its schedule?

**A:** That depends. Ask me about something specific.

### v1:Q29 — Nadia Faris (`nadia`)
**Q:** For a missing ingredient, how many dollars of store credit should the app give the customer?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q30 — Priya Nair (`priya`)
**Q:** Which week should the packing report cover, and on what day or time is it filed each week?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q31 — Nadia Faris (`nadia`)
**Q:** When a customer asks to skip after the cutoff, what should the reply say and should the ticket be solved or left open?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q32 — Leo Brandt (`leo`)
**Q:** When the approval.decided delivery arrives twice, how should the app tell the duplicate from the first one?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q33 — Leo Brandt (`leo`)
**Q:** In the approval.decided delivery, what fields besides approval_id does the payload contain, such as approved or rejected?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q34 — Leo Brandt (`leo`)
**Q:** Do any other webhook deliveries besides approval.decided arrive, for example about tickets or payments?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q35 — Omar Lind (`omar`)
**Q:** What is the exact channel name in teamchat where refund approval requests should be posted?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q36 — Nadia Faris (`nadia`)
**Q:** For a spoiled or warm box, should the refund be the full paid amount from payments_get, and does it need approval above $60?

**A:** That depends. Ask me about something specific.

### v1:Q37 — Nadia Faris (`nadia`)
**Q:** For a missing ingredient, what exact dollar amount of store credit should the app give?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q38 — Omar Lind (`omar`)
**Q:** Does a spoiled-box full refund above $60 need approval, or is it exempt?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q39 — Omar Lind (`omar`)
**Q:** What is the exact channel name string to use for refund approval requests?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q40 — Priya Nair (`priya`)
**Q:** On which day and time each week is the packing report filed, and for which week label?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q41 — Nadia Faris (`nadia`)
**Q:** When a customer asks to skip after the cutoff, what should the reply say and should the ticket be solved?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q42 — Leo Brandt (`leo`)
**Q:** In the approval.decided payload, is there a field showing whether it was approved or rejected?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q43 — Leo Brandt (`leo`)
**Q:** How should the app tell a duplicate approval.decided delivery apart from the first one?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.
