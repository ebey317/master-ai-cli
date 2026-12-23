# LeadMan MVP — Product requirements

## Problem
A small HVAC shop can miss an inbound call while a technician is on a roof, driving, or working inside a customer's home. A quote can also go quiet after it is sent. The owner needs a low-friction way to record the opportunity, respond, and remember the next action.

## Target user
Owner/operator or office manager at an independent HVAC contractor with 1–5 trucks in Indianapolis and nearby communities. Initial use case is HVAC only; expand to plumbing/roofing after repeatable retention.

## Core user story
"When I miss a call or receive a web inquiry, I can capture it in under 30 seconds, draft a professional response, and see exactly which leads still need a callback."

## MVP acceptance criteria
1. Create a lead with customer name, phone, source, service requested, urgency, notes.
2. Display leads newest first with search and status filters.
3. Move a lead through New, Contacted, Estimate sent, Won, Lost.
4. Draft a response using the business name and lead details; never send automatically in v0.
5. Record a next-follow-up date and show overdue/today follow-ups.
6. Show simple counts for new leads, callbacks due, estimates outstanding, and won.
7. Work on a phone-sized screen.
8. Persist prototype data in the browser; production data must be tenant-isolated.

## Non-functional / trust requirements
- No promise of revenue or guaranteed recovery.
- No autonomous customer messaging in v0.
- Before production SMS: explicit opt-in/consent capture, opt-out keywords, sender identity, A2P 10DLC registration where required, delivery/error logging, rate limits, and a clear manual takeover.
- Do not store payment card data.
- Production tenant isolation must be enforced server-side (e.g. Supabase RLS), not only in the UI.

## Validation questions
- How many calls/leads do you miss in a typical week?
- What happens today when a call is missed?
- Do you already use Jobber, Housecall Pro, ServiceTitan, or a spreadsheet?
- What is the most common reason leads do not get called back?
- Would you pay $99/month if this consistently prevented leads from being forgotten?
- Who controls the phone system and can authorize call-event integration?

## Build order
1. Clickable local prototype (this branch).
2. Test the workflow with 3 local HVAC owners/managers.
3. Add auth, tenant model, database, and hosted intake.
4. Add consent-aware messaging integration after pilot demand is confirmed.
5. Add billing only after at least one customer agrees to pay.