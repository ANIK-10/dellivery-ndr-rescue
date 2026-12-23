# Walkthrough notes

## Demo order (about 6 minutes)
1. **Console** `/ops`: metrics, then the list filtered to "needs desk".
2. **Create a demo NDR**, open its chat link on a phone, answer in Hinglish: `kal shaam ko bhej do`, then `haan`.
3. Show the **timeline**: write requested, then confirmed by the TMS. Press "Check TMS record".
4. A wrong pincode (`400001` is not served), then a correct one (`400021`).
5. "10% off do toh lunga": the agent makes no promise. Type "10% off" as the desk: blocked.
6. **Take over**, reply as a person, hand back. Then **STOP**: the conversation goes silent.
7. **Voice call** from a conversation with no reply. Use Chrome and allow the microphone.

## Role-play: "Your bot booked the wrong day, and my courier was penalised"
Find out what happened before explaining it. The first answer should be short:

> "Ritu, that is on us until I show otherwise. Give me the AWB. The timeline shows what the customer wrote, what we read back, their yes, and what the TMS stored, each with a time."

| What the timeline shows | What to say | What changes |
|---|---|---|
| Read-back was right, customer said yes, then changed their mind | "We booked what they confirmed. I'll send the chat to the brand." | Nothing, or a day-before reminder if it is common |
| Read-back was wrong and the customer said yes without reading it | "We misunderstood them. The confirmation did not save us." | Fix the phrase today, add this chat to the test set, check other chats with the same phrase |
| Our record and the TMS differ | "This is a system fault." | Pause automatic writes for that brand, let the desk book, compare all bookings with the TMS |
| Two re-attempts in the TMS | "This is the thing you told us must never happen." | Same as above. Check the write keys and who else writes to that shipment |

Then: correct this shipment now, say when the cause will be known, and report back in writing. Do not blame the customer, the TMS or "the AI", and do not offer the courier or brand money.

## Scoping trade-offs
- **Rules first, AI second.** Rules are free, quick, testable and keep addresses in-house. The cost is that new phrasings are missed until added; the agent then asks again instead of guessing.
- **Always confirm.** It costs one extra message per rescue. A wrong booking costs a courier penalty and trust.
- **Fixed templates.** Less natural than free text, but it cannot promise a refund.
- **SQLite locally, hosted SQLite (Turso) online.** The same schema runs on a local file and on Turso, so the live site can run as serverless functions on Vercel. The cost: the TMS call budget, the per-chat locks and the sign-in throttle are kept per instance, so under load two instances could each use the full TMS budget. Moving those into the database comes before a larger rollout.
- **Web chat, not WhatsApp.** The conversation logic was the risk worth testing in five days.
- **Quiet hours** are on, 21:00–09:00 IST, as a default for Ritu to confirm. Late failures are first contacted at 09:00, which lowers "contacted within 30 min".
- **Left out on purpose:** delivered % (the TMS does not expose it).

## What to measure in week 1
Targets are for week 4. Week 1 is about whether it is safe and whether people answer.

1. **Safety, checked daily, target zero:** double bookings, messages after STOP, promises, phone numbers or addresses in AI requests or logs.
2. **Wrong bookings:** the desk reads 50 random "rescued" chats a day against the TMS.
3. **Funnel:** contacted within 30 min → replied → confirmed → written. The largest drop decides week 2.
4. **Reply rate against the desk's 35%,** by language and hour.
5. **Handed to the desk, and why.** Repeated reasons become rules.
6. **Next-run result of rescued parcels** against the held-back group. Too early to judge in week 1, but the data feed must work.
7. **Cost per rescue,** with the real WhatsApp price in place of our assumption.

**Stop rule:** any double booking or any message after STOP pauses automatic sending for that brand until it is explained.
