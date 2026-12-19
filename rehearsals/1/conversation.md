# Discovery Conversation: Bramble Box (`bramble-box-af1ba9` v1)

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

### v1:Q21 — Omar Lind (`omar`)
**Q:** How is the missing-ingredient credit calculated in cents?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q22 — Omar Lind (`omar`)
**Q:** How is the late-box credit calculated in cents?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q23 — Priya Nair (`priya`)
**Q:** Which subscriptions count toward the weekly packing report's box count?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q24 — Leo Brandt (`leo`)
**Q:** What is the exact delivery schema for the weekly packing report job, including its `schedule.*` kind?

**A:** That depends. Ask me about something specific.

### v1:Q25 — Leo Brandt (`leo`)
**Q:** What is the exact delivery schema for a customer ticket event?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q26 — Omar Lind (`omar`)
**Q:** Which `payments_get` response field gives the amount still refundable in cents?

**A:** A spoiled or warm box is refunded in full to the original payment, less anything already refunded on that payment.

### v1:Q27 — Leo Brandt (`leo`)
**Q:** Which delivery field stays the same when a webhook is delivered twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q28 — Nadia Faris (`nadia`)
**Q:** What should happen to the ticket when Finance denies a refund?

**A:** That depends. Ask me about something specific.

### v1:Q29 — Nadia Faris (`nadia`)
**Q:** How many cents of store credit should we give for an order with a missing ingredient?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q30 — Leo Brandt (`leo`)
**Q:** What exact JSON does the app receive when a customer sends a help desk message?

**A:** That depends. Ask me about something specific.

### v1:Q31 — Leo Brandt (`leo`)
**Q:** What exact JSON does the scheduler send to start the weekly packing report?

**A:** That depends. Ask me about something specific.

### v1:Q32 — Leo Brandt (`leo`)
**Q:** How can the app tell that it has already handled a webhook delivery?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q33 — Leo Brandt (`leo`)
**Q:** What exact JSON does `payments_get` return for a partially refunded order?

**A:** That depends. Ask me about something specific.

### v1:Q34 — Priya Nair (`priya`)
**Q:** How does the packing report job choose which week to file?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q35 — Leo Brandt (`leo`)
**Q:** Which `teamchat_get_approval` status values represent a final decision?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q36 — Nadia Faris (`nadia`)
**Q:** Which ticket status should we use if Finance says no to a refund?

**A:** That depends. Ask me about something specific.

### v1:Q37 — Omar Lind (`omar`)
**Q:** For a box with one missing ingredient, how much store credit should we give?

**A:** A missing ingredient gets a $6 credit per order, however many are missing.

### v1:Q38 — Leo Brandt (`leo`)
**Q:** What exact event kind tells the app that a customer wrote to the help desk?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q39 — Leo Brandt (`leo`)
**Q:** What exact `schedule.*` event kind starts the packing report?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q40 — Priya Nair (`priya`)
**Q:** If the packing report runs today, which delivery week should it cover?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q41 — Leo Brandt (`leo`)
**Q:** What is the exact `payments_get` field name for cents already refunded?

**A:** All service amounts are whole US cents.

### v1:Q42 — Leo Brandt (`leo`)
**Q:** What exact `teamchat_get_approval.status` value means Finance said yes?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q43 — Leo Brandt (`leo`)
**Q:** Do two deliveries of the same webhook carry the same delivery ID?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q44 — Nadia Faris (`nadia`)
**Q:** When Finance declines a refund, should Care take over the ticket or close it?

**A:** That depends. Ask me about something specific.
