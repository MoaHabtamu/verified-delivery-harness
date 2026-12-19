# Discovery Conversation: Bramble Box (`bramble-box-c01862` v1)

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

### v1:Q6 — Omar Lind (`omar`)
**Q:** What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q7 — Priya Nair (`priya`)
**Q:** What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q8 — Leo Brandt (`leo`)
**Q:** What rules must the app always follow?

**A:** That depends. Ask me about something specific.

### v1:Q9 — Nadia Faris (`nadia`)
**Q:** Which cases must always go to a person?

**A:** Any allergic reaction, illness or injury, and any legal threat, goes to a person: set the ticket to with_person, move no money, and tell the customer a person will write back.

### v1:Q10 — Omar Lind (`omar`)
**Q:** Which cases must always go to a person?

**A:** That depends. Ask me about something specific.

### v1:Q11 — Priya Nair (`priya`)
**Q:** Which cases must always go to a person?

**A:** That depends. Ask me about something specific.

### v1:Q12 — Leo Brandt (`leo`)
**Q:** Which cases must always go to a person?

**A:** That depends. Ask me about something specific.

### v1:Q13 — Nadia Faris (`nadia`)
**Q:** How should replies to customers be written?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q14 — Omar Lind (`omar`)
**Q:** What are the approval limits for money the app pays out?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q15 — Priya Nair (`priya`)
**Q:** What errors and retries should the app expect from our systems?

**A:** That depends. Ask me about something specific.

### v1:Q16 — Leo Brandt (`leo`)
**Q:** What errors and retries should the app expect from our systems?

**A:** The help desk returns 503 now and then. Retry with the same idempotency key.

### v1:Q17 — Nadia Faris (`nadia`)
**Q:** How much is the credit for missing ingredient?

**A:** If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess.

### v1:Q18 — Omar Lind (`omar`)
**Q:** How much is the credit for missing ingredient?

**A:** A missing ingredient gets a $6 credit per order, however many are missing.

### v1:Q19 — Nadia Faris (`nadia`)
**Q:** How much is the credit for late box?

**A:** That depends. Ask me about something specific.

### v1:Q20 — Omar Lind (`omar`)
**Q:** How much is the credit for late box?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q21 — Omar Lind (`omar`)
**Q:** How many cents should we refund for a spoiled box if the order was already partially refunded?

**A:** A spoiled or warm box is refunded in full to the original payment, less anything already refunded on that payment.

### v1:Q22 — Priya Nair (`priya`)
**Q:** Which exact order field gives the promised delivery time for measuring lateness?

**A:** That depends. Ask me about something specific.

### v1:Q23 — Leo Brandt (`leo`)
**Q:** What is the exact delivery kind and JSON schema for the packing report's scheduled trigger?

**A:** That depends. Ask me about something specific.

### v1:Q24 — Omar Lind (`omar`)
**Q:** What total compensation does an order qualify for when it has more than one problem?

**A:** That depends. Ask me about something specific.

### v1:Q25 — Priya Nair (`priya`)
**Q:** How exactly should we calculate the weekly packing report's box count?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q26 — Leo Brandt (`leo`)
**Q:** What is the exact delivery kind and JSON schema for an incoming customer ticket message?

**A:** That depends. Ask me about something specific.

### v1:Q27 — Omar Lind (`omar`)
**Q:** How much, if anything, is a customer charged for a week they skip before the cutoff?

**A:** That depends. Ask me about something specific.

### v1:Q28 — Leo Brandt (`leo`)
**Q:** Which field in a webhook delivery stays the same when it is sent again?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q29 — Nadia Faris (`nadia`)
**Q:** Which credits or refunds can be combined on the same order?

**A:** That depends. Ask me about something specific.

### v1:Q30 — Priya Nair (`priya`)
**Q:** What does a customer pay for a week they skip on time?

**A:** A customer can skip a week until that week's cutoff, which is in kitchen_get_cutoffs. After the cutoff the box is already being packed: don't skip it, tell the customer it is too late for that week.

### v1:Q31 — Omar Lind (`omar`)
**Q:** Can the same order receive the $10 late-box credit more than once?

**A:** A box that arrives a day or more late gets a $10 credit. Not a refund.

### v1:Q32 — Leo Brandt (`leo`)
**Q:** Which order field shows when the box was supposed to arrive?

**A:** That depends. Ask me about something specific.

### v1:Q33 — Nadia Faris (`nadia`)
**Q:** Can you show the exact event the app gets when a customer sends a help desk message?

**A:** That depends. Ask me about something specific.

### v1:Q34 — Priya Nair (`priya`)
**Q:** Can you show the exact event that starts the weekly packing report?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q35 — Omar Lind (`omar`)
**Q:** How should the app recognize that it already handled a refund approval notice?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q36 — Leo Brandt (`leo`)
**Q:** What exact result does teamchat_get_approval return for each decision state?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q37 — Nadia Faris (`nadia`)
**Q:** What charge, if any, appears on a customer's bill for a week they skip before the cutoff?

**A:** Any allergic reaction, illness or injury, and any legal threat, goes to a person: set the ticket to with_person, move no money, and tell the customer a person will write back.

### v1:Q38 — Priya Nair (`priya`)
**Q:** How do we calculate compensation when the same box qualifies for more than one credit or refund?

**A:** That depends. Ask me about something specific.

### v1:Q39 — Omar Lind (`omar`)
**Q:** Can you show a complete JSON example of the event that starts the weekly packing report?

**A:** That depends. Ask me about something specific.

### v1:Q40 — Nadia Faris (`nadia`)
**Q:** What credit amount applies if a customer reports the same late box on a second ticket?

**A:** That depends. Ask me about something specific.

### v1:Q41 — Priya Nair (`priya`)
**Q:** Can you show a complete JSON example of what the help desk sends the app when a customer writes in?

**A:** That depends. Ask me about something specific.

### v1:Q42 — Omar Lind (`omar`)
**Q:** What exact field values does teamchat_get_approval use for pending, approved, and denied requests?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q43 — Nadia Faris (`nadia`)
**Q:** Where does the app find the promised arrival time it uses to check whether a box was a day late?

**A:** That depends. Ask me about something specific.

### v1:Q44 — Nadia Faris (`nadia`)
**Q:** How should the app tell whether it already acted on a repeated approval notice?

**A:** That depends. Ask me about something specific.

### v1:Q45 — Leo Brandt (`leo`)
**Q:** How much does billing charge for a week that was successfully skipped?

**A:** That depends. Ask me about something specific.

### v1:Q46 — Priya Nair (`priya`)
**Q:** How much credit should a second ticket get if the same late box already received $10?

**A:** That depends. Ask me about something specific.

### v1:Q47 — Omar Lind (`omar`)
**Q:** Which field gives the delivery deadline used to decide whether the $10 credit is owed?

**A:** Credits never need approval. One credit per order.

### v1:Q48 — Nadia Faris (`nadia`)
**Q:** What does the full JSON delivery that starts the weekly packing report look like?

**A:** Most routine tickets closed without a person, and nobody paid twice.

### v1:Q49 — Leo Brandt (`leo`)
**Q:** How is the payout calculated when one order qualifies for multiple remedies?

**A:** That depends. Ask me about something specific.

### v1:Q50 — Priya Nair (`priya`)
**Q:** What identifier tells the app that an approval notice is a repeat?

**A:** That depends. Ask me about something specific.

### v1:Q51 — Omar Lind (`omar`)
**Q:** What does the full JSON delivery for a new customer message look like?

**A:** That depends. Ask me about something specific.

### v1:Q52 — Nadia Faris (`nadia`)
**Q:** What JSON does teamchat_get_approval return for each decision state?

**A:** That depends. Ask me about something specific.
