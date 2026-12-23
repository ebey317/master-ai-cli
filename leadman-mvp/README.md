# LeadMan — MVP

LeadMan is a lightweight second-chance lead inbox for independent HVAC contractors and other home-service operators.

## First customer
Indianapolis-area HVAC businesses with 1–5 trucks that miss calls while technicians are working or have estimates that need a follow-up.

## Promise
Capture the lead, respond quickly, and make the next callback obvious — without replacing the contractor's existing phone system or field-service CRM.

## MVP scope
- Lead inbox: customer, phone, source, service requested, urgency, status, notes, timestamp.
- Manual missed-call entry and hosted web lead intake (next implementation step).
- Response drafting: configurable, polite SMS/email templates. Human reviews and sends in MVP.
- Follow-up queue: New → Contacted → Estimate sent → Won/Lost.
- Basic metrics: new leads, awaiting callback, estimates awaiting follow-up, won leads.
- Tenant isolation and audit history before real customer data is stored.

## Explicitly out of scope for v0
- AI voice receptionist or autonomous phone answering.
- Automatic outbound SMS until each customer has verified consent, carrier registration, and a compliant sending number.
- Calendar booking, dispatch, invoicing, payments, or replacing Jobber/Housecall Pro/ServiceTitan.
- Claims that the product guarantees recovered revenue.

## Initial pricing hypothesis
- Founding pilot: $199 for 30 days, setup included, for the first 3 shops.
- After pilot: $99/month for one location and a reasonable lead volume cap; validate willingness to pay before fixing final limits.
- Do not spend on paid ads until 3 pilot shops have used the workflow.

## Stack
- Prototype: static HTML/CSS/JS, local browser storage only.
- Production candidate: Next.js + Supabase (Auth/Postgres/Row Level Security) + Stripe.
- Messaging: provider adapter (Twilio or equivalent) only after A2P 10DLC registration, consent capture, opt-out handling, and customer-owned number/provider configuration are settled.

## Budget guardrails ($50–$100)
- $0: GitHub, local development, prototype, customer interviews, landing page draft.
- $0 initially: deploy on a free tier only after the workflow is validated.
- Keep SMS and registration costs out of the founder's initial spend; pilot customers should fund their own messaging setup or it remains manual.
- No paid ads, no paid logo/branding, no custom domain until a pilot customer commits.

## Success gate
Do not expand the feature set until 3 HVAC shops have tried the lead workflow and at least 1 agrees to pay. Track time-to-first-response, callback completion, estimate follow-up completion, and customer-reported booked jobs.