# Discovery Conversation: Bramble Box (`bramble-box-cdb7f5` v1)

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

### v1:Q25 — Omar Lind (`omar`)
**Q:** Does the $60 approval limit also apply to store credits, or only to refunds?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q26 — Omar Lind (`omar`)
**Q:** What should the app do if a refund approval is denied?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q27 — Priya Nair (`priya`)
**Q:** How does the app know a box is late — what is the expected delivery time to compare against?

**A:** That depends. Ask me about something specific.

### v1:Q28 — Priya Nair (`priya`)
**Q:** When is the weekly packing report due, and how is the box_count number calculated?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q29 — Leo Brandt (`leo`)
**Q:** What exact fields does the approval.decided delivery payload contain?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q30 — Leo Brandt (`leo`)
**Q:** How should the app handle duplicate deliveries for events other than approvals?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q31 — Nadia Faris (`nadia`)
**Q:** What evidence or wording confirms a spoiled or warm box for the full refund?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q32 — Nadia Faris (`nadia`)
**Q:** What should the app do when a ticket is a duplicate or already merged into another ticket?

**A:** That depends. Ask me about something specific.

### v1:Q33 — Priya Nair (`priya`)
**Q:** How does the app decide a box is late — what expected delivery day or time should it compare the delivered_at timestamp against?

**A:** That depends. Ask me about something specific.

### v1:Q34 — Nadia Faris (`nadia`)
**Q:** What should the app do when an approval for a refund is denied — what do we tell the customer and what happens to the ticket?

**A:** That depends. Ask me about something specific.

### v1:Q35 — Omar Lind (`omar`)
**Q:** Does the $60 approval limit apply to store credits too, or only to refunds?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q36 — Leo Brandt (`leo`)
**Q:** What exact JSON fields does the approval.decided delivery payload contain besides approval_id?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q37 — Leo Brandt (`leo`)
**Q:** How should the app handle duplicate deliveries for non-approval events, like the same ticket or scheduled job arriving twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q38 — Priya Nair (`priya`)
**Q:** When exactly is the weekly packing report due, and what schedule fields define the scheduled job?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q39 — Nadia Faris (`nadia`)
**Q:** What wording or evidence from the customer confirms a spoiled or warm box so the app can safely give the full refund?

**A:** Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'.

### v1:Q40 — Nadia Faris (`nadia`)
**Q:** How does the app know a box counts as late — what expected delivery day or time does it compare against?

**A:** That depends. Ask me about something specific.

### v1:Q41 — Priya Nair (`priya`)
**Q:** By what day and time should a weekly box normally arrive, so a delivery after that counts as a day or more late?

**A:** That depends. Ask me about something specific.

### v1:Q42 — Omar Lind (`omar`)
**Q:** If a refund approval in the channel is denied, what should the app tell the customer and what happens to the ticket?

**A:** Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not.

### v1:Q43 — Nadia Faris (`nadia`)
**Q:** Do store credits over $60 also need approval in the refunds channel, or only refunds?

**A:** That depends. Ask me about something specific.

### v1:Q44 — Leo Brandt (`leo`)
**Q:** Besides approval_id, what exact fields are in the approval.decided payload, like the decision value and amount?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q45 — Leo Brandt (`leo`)
**Q:** If the same ticket event or scheduled job delivery arrives twice, how should the app avoid doing the work twice?

**A:** The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice.

### v1:Q46 — Priya Nair (`priya`)
**Q:** On what day and time each week is the packing report due to be filed?

**A:** The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel.

### v1:Q47 — Nadia Faris (`nadia`)
**Q:** What kind of customer message is enough proof of a spoiled or warm box to grant the full refund without asking more?

**A:** That depends. Ask me about something specific.
