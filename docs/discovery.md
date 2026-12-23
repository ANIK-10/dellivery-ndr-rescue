# Discovery note: NDR rescue pilot

**For:** Ritu Malhotra (Last-Mile Ops), Fatima (NDR desk), Karan (TMS). **Sources:** client brief, kick-off call, 2,000 NDR events, 300 sample chats, the TMS sandbox.

## The problem in one paragraph
About 18% of COD first attempts fail. A 40-person desk calls customers from a spreadsheet, reaches about 35%, and usually gets there after the parcel is already marked for return. Each return costs the brand ₹150–200. The delay is the main problem: most of these customers still want the parcel, or can say clearly that they do not.

## Users
| Who | What they need |
|---|---|
| Customer | One clear message in their own language, a fix in two or three replies, no spam |
| NDR desk (Fatima's team) | Only the cases that need a person, with the full history, and a way to step in |
| Ops head (Ritu) | How many were rescued, what each rescue cost, and proof when something goes wrong |
| Courier | A correct stop on the next run, never the same parcel twice |
| Brand | Lower RTO, and nobody promising discounts in its name |

## Today's process, and where it breaks
Failed attempt → row in a spreadsheet → desk calls, often hours later → 65% never reached → courier marks RTO. The result of a call reaches the TMS by hand.

What the data adds (2,000 open NDRs, all COD):

| Reason | Count | What usually fixes it |
|---|---|---|
| Customer not reachable | 757 | New slot |
| Address issue | 462 | House number, landmark, served pincode |
| Asked for later delivery | 270 | New slot |
| Customer refused | 266 | One polite question, then RTO |
| COD not ready | 245 | Prepaid link, or new slot |

At least half (1,027) only need a date and a slot. 613 have no preferred language recorded, so the agent starts from the city and switches when the customer replies.

## Success metrics
| Metric | Today | 4-week target | Where it comes from |
|---|---|---|---|
| RTO rate, pilot brands | 31% | below 24% | Dellivery's own report |
| Re-attempt success | to be baselined | above 70% | Courier result of the next run |
| Median time to resolve | not tracked | under 2 hours | Console |
| Contacted within 30 min | not tracked | every NDR | Console |
| Cost per rescued shipment | not tracked | under ₹10 | Console |

**"Rescued" in the console means the customer agreed to a fix and the TMS holds it. It does not mean delivered.** The TMS API does not return the result of the next run, so the first two rows need a daily export from Dellivery. We should also hold back a small share of NDRs for the old process; without that we cannot say the agent caused the drop.

## In scope
- Chat in English, Hindi, Hinglish and Tamil, with an opening that fits the failure reason.
- Four fixes: new slot, corrected address, prepaid, confirmed return. Each is read back, and only a clear "yes" writes to the TMS.
- One reminder, then the desk. STOP opts out at the TMS and ends all contact.
- Console: live list, conversation, takeover, timeline, metrics, cost.
- Per-brand tone, languages and allowed actions.

## Out of scope for the pilot, and why
- **Real WhatsApp sending.** Needs a business number and approved templates, which take longer than five days. The web chat uses the same agent.
- **Phone-network calls.** The voice call runs in a browser and the desk starts it, so it never becomes a second automatic nudge.
- **Refunds, discounts, complaints, order changes.** Brand decisions. The agent says it cannot promise anything.
- **More languages, courier routing, predicting NDRs.** Worth doing only once the core numbers move.

## Risks
| Risk | What we do |
|---|---|
| **Double-booked re-attempt** | One stored key per decision, reused on every retry, even after a restart. The TMS answer is checked against what we asked for |
| **Agent misunderstands and books the wrong slot** | Read-back before every write. An unclear reply gets a question, never a guess |
| **TMS slow or down** | The customer's decision is saved first and finished later. The customer is told "booked" only when it is |
| **30 calls a minute** | This limits scale most. Customers get priority over polling. At this limit we can open about 8 new conversations a minute, so a backlog of 2,000 takes about 4 hours. Volume beyond the pilot brands needs a higher limit |
| **Personal data reaching an AI vendor** | Rules do the work. The optional AI only labels unclear messages after names, numbers and address words are masked. Messages recognised as addresses are never sent |
| **Someone promises a discount** | Agent text comes from fixed templates. Desk messages with such words are blocked |
| **Customers ignore chat** | One reminder, then desk or voice call. Reply rate is the first number to watch |

## Decisions we need
1. **Ritu:** quiet hours. Reaching everyone in 30 minutes means messaging late at night if an attempt fails late. We suggest 9 am to 9 pm. *Built with that default: from 21:00 to 09:00 IST no first message, reminder or voice call goes out, and replies to customers who write to us still do. `QUIET_HOURS` changes the window; Ritu confirms it.*
2. **Ritu:** which two or three brands go first, and what share is held back for comparison.
3. **Karan:** a daily export of next-run results, and a higher call limit for the rollout.
4. **Legal:** how long we keep chats and corrected addresses, and whether the AI step may be used at all. It is off until a key is added.
