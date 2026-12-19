# Discovery Conversation: Bramble Box (`bramble-box-f07246` v1)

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
**Q:** How is store credit calculated for a missing ingredient?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q22 — Nadia Faris (`nadia`)
**Q:** How is store credit calculated for a late box?

**A:** That depends. Ask me about something specific.

### v1:Q23 — Omar Lind (`omar`)
**Q:** How do we calculate a spoiled-box refund if the order was already partially refunded?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q24 — Priya Nair (`priya`)
**Q:** When exactly should the weekly packing report job run?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q25 — Priya Nair (`priya`)
**Q:** Which boxes count toward the weekly packing report total?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q26 — Leo Brandt (`leo`)
**Q:** What are the exact delivery kinds and JSON fields for ticket, approval, and scheduled events?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q27 — Leo Brandt (`leo`)
**Q:** Which field stays the same when a webhook delivery is sent twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q28 — Leo Brandt (`leo`)
**Q:** Which exact fields does helpdesk_get_ticket return for linking a ticket to an order or subscription?

**A:** That depends. Ask me about something specific.

### v1:Q29 — Nadia Faris (`nadia`)
**Q:** How much store credit should we give for a confirmed missing ingredient?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q30 — Omar Lind (`omar`)
**Q:** For a spoiled box, how much should we refund if some money was already refunded?

**A:** A spoiled or warm box is refunded in full to the original payment, less anything already refunded on that payment.

### v1:Q31 — Priya Nair (`priya`)
**Q:** At what exact time and in what time zone should the weekly packing report run?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q32 — Leo Brandt (`leo`)
**Q:** What is the exact JSON for an incoming customer-ticket delivery?

**A:** That depends. Ask me about something specific.

### v1:Q33 — Leo Brandt (`leo`)
**Q:** What is the exact JSON for the packing report's `schedule.*` delivery?

**A:** That depends. Ask me about something specific.

### v1:Q34 — Leo Brandt (`leo`)
**Q:** What other non-customer deliveries should the app handle?

**A:** That depends. Ask me about something specific.

### v1:Q35 — Leo Brandt (`leo`)
**Q:** What ID can we use to recognize a webhook we've already processed?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q36 — Leo Brandt (`leo`)
**Q:** What exact JSON does `teamchat_get_approval` return once a decision is made?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q37 — Omar Lind (`omar`)
**Q:** How many cents of store credit do we give for a confirmed missing ingredient?

**A:** A missing ingredient gets a $6 credit per order, however many are missing.

### v1:Q38 — Priya Nair (`priya`)
**Q:** What is the weekly packing-report schedule in UTC?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q39 — Leo Brandt (`leo`)
**Q:** Can you show one complete packing-report delivery, including its exact `schedule.*` kind?

**A:** That depends. Ask me about something specific.

### v1:Q40 — Leo Brandt (`leo`)
**Q:** Can you show one complete delivery that starts work on a new help desk ticket?

**A:** That depends. Ask me about something specific.

### v1:Q41 — Leo Brandt (`leo`)
**Q:** What exact JSON fields does `payments_get` return?

**A:** That depends. Ask me about something specific.

### v1:Q42 — Leo Brandt (`leo`)
**Q:** What exact `status` values does `teamchat_get_approval` return after a decision?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q43 — Leo Brandt (`leo`)
**Q:** Which ID stays the same when a ticket webhook is delivered twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q44 — Priya Nair (`priya`)
**Q:** Is a skip allowed at the exact cutoff timestamp?

**A:** A customer can skip a week until that week's cutoff, which is in kitchen_get_cutoffs. After the cutoff the box is already being packed: don't skip it, tell the customer it is too late for that week.
