# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

A small group of people (an owner/admin plus a few other users), each with their own Google-account login. Each sees only their own financial data.

Separately, other people can appear inside the app only as *counterparts* in the shared-expense/debt ledger, without their own login. Don't conflate the two: a person can exist in the debt ledger without being a webapp user.

## Product Purpose

Personal/family finance tracker: logs expenses (card consumption, cash, transfers), tracks who owes whom across shared family expenses and cards, projects upcoming income/spending, and categorizes spending with a learned dictionary. It's the only interface for input; a companion Telegram bot only sends outbound notifications of detected consumption (see Operating Context).

## Positioning

Not a generic budgeting app — it models a household's real financial arrangements with high fidelity: who pays which card, how a shared purchase splits, how an advance/traslado (deferred settlement) works, how a Splitwise-style ledger reconciles. A generic budgeting tool could not reproduce these rules without becoming this app.

## Operating Context

Daily-use tool: logging expenses as they happen, reviewing pending payments, checking monthly summaries, importing card statement PDFs to reconcile consumption. Data lives in Postgres/Supabase (source of truth; Sheets was the original storage); Google Sheets only receives best-effort mirrors. The webapp is the only input surface. The Telegram bot has no commands, menu, or webhook left — it only pushes outbound notifications when new consumption is detected.

## Capabilities and Constraints

- Real multi-user with per-user data isolation (one owner/admin, other users with their own login).
- Own in-house shared-expense ledger (replacing direct Splitwise API integration, which is moving to a paid-only tier the project won't pay for).
- Learned categorization dictionary, expense projection, family payments/debt tracking.
- Original instance's constraint (a deployment choice, not a requirement of the code): no paid hosting. Everything runs on a single Cloud Run service (webapp plus the cron jobs that send the Telegram notifications); nothing new gets hosted. Design and product decisions should not assume a hosting budget.
- Postgres/Supabase is the only source of truth; Google Sheets is a legacy best-effort mirror, never read as authority.

## Brand Commitments

Name: "Fincheck". No formal brand identity beyond what's already implemented in code (existing neutral palette, Geist font, shadcn/radix components). Not a fact to invent further here — an existing visual system, if worth recording independently, is `/impeccable document`'s job, not init's.

## Product Principles

1. Personal/family tool first, not a product to persuade anyone into — design for a few people finishing daily tasks fast, not for conversion.
2. Fidelity to the household's actual money rules over generic budgeting-app conventions — reflect exactly how expenses/debts really split here.
3. Per-user data isolation matters and gets stricter as more people are onboarded — trust depends on each person seeing only their own data.
4. iPhone-as-installed-PWA is the primary target; desktop is a real secondary target, not an afterthought.
5. No assumption of hosting budget — the original instance runs on a single free-tier Cloud Run service; keep that possible.
