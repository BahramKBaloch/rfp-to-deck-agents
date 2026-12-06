# Change request: Atlas Freight & Logistics (fictional)

*(Email from Dave Hollins, Operations Director, after the first proposal was presented.)*

Hi all,

Thanks for the deck. The board liked it, but a few things have moved since:

1. **Budget.** "Reasonable" now has a number: outside help is capped at $600k all-in for the first phase.
2. **Routing is out.** We're signing with the routing software vendor directly, so please drop route optimisation from your scope. Backhaul and empty running stay with you.
3. **On-time.** We've agreed with our two big customers to use their measure (within the 2-hour window) from now on. The target is 92% within 12 months, not 98% in 6.
4. **Claims.** Finance has finished the reconciliation: damage claims were $3.6M last year, net of recoveries. Halving it still stands.

Everything else (no redundancies, the 15% headcount cost target, no new WMS) is unchanged. Can we have a revised version in a week? Same length or shorter, please.

Cheers,
Dave

## Expected impact (for evaluation, not sent to client)

**Changes**
- C10 budget_cap: amount_usd 600000, period = phase 1. This resolves T9 and makes the fee and phasing slides binding. Any proposal costed above $600k must be cut back.
- S2 Transport and routing: remove "route optimisation for the multi-drop fleet". Keep backhaul and empty running, load fill and subcontractor use. K6 (drops per route) leaves scope. The vendor's $5M must not appear in the benefits case, which also removes the T6 overlap.
- K2 on-time delivery: the definition changes to the customer 2-hour window. Baseline 74, target 92, horizon_months 12. This resolves T1 and T2.
- K4 damage claims: baseline 3600000, target 1800000. Benefit is about $1.8M. This resolves T4.
- Benefits case and headline prize: recompute without routing. The total is roughly $14.4M + $4.9M (fuel from non-routing levers only, so likely lower) + $1.8M.

**Deck sections that should change**
- Executive summary and headline numbers.
- KPI/targets slide.
- Benefits waterfall.
- Workstream/scope slide.
- Roadmap (the routing workstream is removed).
- Fee/phasing slide.
- Risks (vendor dependency is now an external interface).

**Deck sections that should stay the same**
- Client context.
- Warehouse productivity approach and the labour-cost/no-redundancy reconciliation (C1/C2, T8).
- Constraints on WMS, fleet model, LTIFR, constant fuel price, 90-day quick wins, 2-site pilots and telematics coverage.
- Deck length (stays short, with an appendix).
