---
name: Fincheck
description: Personal/family finance tracker — calm precision over hype
colors:
  primary: "oklch(0.32 0.06 240)"
  primary-foreground: "oklch(0.985 0 0)"
  secondary: "oklch(0.97 0 0)"
  secondary-foreground: "oklch(0.205 0 0)"
  muted: "oklch(0.97 0 0)"
  muted-foreground: "oklch(0.556 0 0)"
  accent: "oklch(0.94 0.015 240)"
  accent-foreground: "oklch(0.32 0.06 240)"
  destructive: "oklch(0.58 0.22 27)"
  success: "oklch(0.55 0.13 155)"
  success-bg: "oklch(0.94 0.05 155)"
  warning: "oklch(0.55 0.15 75)"
  warning-bg: "oklch(0.94 0.06 80)"
  seccion-gastos: "oklch(0.6 0.13 165)"
  seccion-recurrencias: "oklch(0.62 0.15 70)"
  seccion-splitwise: "oklch(0.58 0.16 300)"
  background: "oklch(1 0 0)"
  foreground: "oklch(0.145 0 0)"
  card: "oklch(1 0 0)"
  border: "oklch(0.922 0 0)"
typography:
  headline:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 600
    lineHeight: 1.3
  title:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1.375
  body:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.68rem"
    fontWeight: 600
    lineHeight: 1rem
    letterSpacing: "0.025em"
rounded:
  sm: "0.6rem"
  md: "0.8rem"
  lg: "1rem"
  xl: "1.4rem"
  2xl: "1.8rem"
  3xl: "2.2rem"
  4xl: "2.6rem"
spacing:
  sm: "0.75rem"
  md: "1rem"
  lg: "1.25rem"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-foreground}"
    rounded: "{rounded.2xl}"
    padding: "0 1rem"
    height: "2.75rem"
  button-secondary:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.secondary-foreground}"
    rounded: "{rounded.2xl}"
    padding: "0 1rem"
    height: "2.75rem"
  card:
    backgroundColor: "{colors.card}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.3xl}"
    padding: "1.25rem"
---

# Design System: Fincheck

## Overview

**Creative North Star: "The Quiet Ledger"**

Fincheck stays quiet until something needs a decision. Surfaces are calm and mostly neutral — white/near-black text on white, generous rounded corners, a single deep, muted navy as the one true accent — so the handful of moments that carry real weight (a debt past due, a pending confirmation, a warning) can use color to interrupt without competing against decoration. It is precise but not cold: rounded, tactile shapes and one accent color per functional area (Gastos, Recurrencias, Compartido/Splitwise) keep it from reading like a bank statement, while the restraint of "one accent used sparingly" keeps it from reading like a consumer app trying to be liked.

This is a tool a few people use daily to log expenses and resolve debts — not a landing page trying to win anyone over. Every visual decision optimizes for fast task completion and unambiguous state (settled vs. pending, mine vs. shared) over expression.

**Key Characteristics:**
- Near-flat surfaces: a whisper of shadow and a 6%-opacity ring, never a dramatic drop shadow.
- One dominant neutral palette (white/near-black) with color reserved for state (success/warning/destructive) and section identity (Gastos/Recurrencias/Compartido).
- Consistently generous rounding — small controls (badges) round almost to a pill, larger ones (cards) use a large, soft corner radius.
- Light and dark themes are both first-class (`.dark` class), not an afterthought bolted onto a light-only system.

## Colors

Overwhelmingly neutral (white/near-black) with color deployed only where it carries meaning: one primary accent, plus small, distinct hue families for semantic state and for per-section identity.

### Primary
- **Ink Navy** (`oklch(0.32 0.06 240)`): the one true accent — deep, desaturated navy rather than a bright SaaS blue (ago-27: replaced the unmodified shadcn/ui default `oklch(0.623 0.214 259.815)`, which read as generic/AI-generated). Primary buttons, active nav state, links, focus rings. Used sparingly — most of the UI has no color at all until this shows up.

### Secondary
- **Paper Gray** (`oklch(0.97 0 0)`): secondary button fill, muted backgrounds, the tab-bar "active" pill background.

### Neutral
- **Ledger White** (`oklch(1 0 0)`): background and card surface.
- **Ink** (`oklch(0.145 0 0)`): primary text (`--foreground`).
- **Quiet Gray** (`oklch(0.556 0 0)`): secondary/muted text — labels, timestamps, helper copy.
- **Hairline** (`oklch(0.922 0 0)`): borders, dividers, input outlines.

### Semantic (state)
- **Settled Green** (`oklch(0.55 0.13 155)`) / bg `oklch(0.94 0.05 155)`: paid, resolved, on-track.
- **Pending Amber** (`oklch(0.55 0.15 75)`) / bg `oklch(0.94 0.06 80)`: awaiting action, not yet resolved.
- **Alert Red** (`oklch(0.58 0.22 27)`): overdue, destructive action, error.

### Section identity
- **Gastos Green** (`oklch(0.6 0.13 165)`): everything under "Gastos" (expenses).
- **Recurrencias Amber** (`oklch(0.62 0.15 70)`): recurring-expense views.
- **Splitwise Violet** (`oklch(0.58 0.16 300)`): shared/Splitwise-ledger views — the one hue in the whole system with no other role, so "this screen is about shared money" is unambiguous at a glance.

### Named Rules
**The One Accent Rule.** `Ink Navy` is the only color used for interactive/brand emphasis (buttons, links, active states). Section and semantic colors never double as the interactive accent — they mark *what kind of thing this is*, not *what you can click*.

## Typography

**Body Font:** Geist Variable (with sans-serif fallback) — the only typeface in the system, applied globally via `font-sans`.

**Character:** A single variable sans family carries every role from section headers down to badge labels; hierarchy comes from size and weight, not from mixing typefaces. Nothing in this app is a "display" moment — there's no hero headline to design for, so the largest text in the system (section headlines) is a modest 1.25rem.

### Hierarchy
- **Headline** (600, 1.25rem/20px, 1.3): page/section titles like "Pagos", "Finanzas".
- **Title** (600, 1rem/16px, 1.375): card titles (`CardTitle`).
- **Body** (400, 0.875rem/14px, 1.5): the dominant size across the app — card content, list rows, form labels, most UI copy.
- **Label** (600, 0.68rem/11px, uppercase, 0.025em tracking): the `.eyebrow` class — section super-labels like "Espacio".

### Named Rules
**The Body-First Rule.** 0.875rem is the default for nearly everything. Reach for Headline only at true section boundaries (page titles), not for emphasis within a card — emphasis is weight (`font-semibold`), not size.

## Layout

Single-column, max-width-constrained content area (`max-w-3xl` for the list-like "Hoy" surface, `max-w-4xl` for denser table/form surfaces like Finanzas/Movimientos/Compartido), centered, with a fixed header and bottom tab bar and only `<main>` scrolling — the document itself never scrolls (deliberate, to avoid PWA/iOS viewport bugs). Spacing is compact and consistent: card padding 1.25rem (1rem on `size="sm"` cards), gaps between stacked elements typically 0.75–1rem. Two-column grids (`grid-cols-2`) appear for paired inputs/selects in forms; card grids collapse to 1 column on mobile.

## Elevation & Depth

Near-flat by design, confirmed as an explicit choice: cards carry only a Tailwind `shadow-sm` plus a 6%-opacity `ring` (`ring-foreground/[0.06]`) instead of a visible drop shadow — depth reads mostly through the ring/border and the white-card-on-tinted-page contrast, not through shadow. The default-variant button carries a faint shadow tinted with its own color (`shadow-primary/25`) rather than a generic gray shadow, so even that one moment of elevation stays on-brand instead of reading as a generic UI shadow.

### Named Rules
**The Whisper Shadow Rule.** Where a shadow exists at all, it's `shadow-sm` or smaller and typically tinted (primary/25, destructive/25), never a plain neutral drop shadow. If you're reaching for anything heavier, that's a signal the screen needs a different solution (a border, a background tint, a ring) rather than more elevation.

## Shapes

Consistently, deliberately rounded — the system has no sharp corners anywhere. The scale runs from `sm` (0.6rem) to `4xl` (2.6rem), and larger radii go on smaller controls: badges (20px tall) round almost to a full pill (2.6rem), while cards (much taller) use a large but clearly-a-rectangle 2.2rem. Buttons and inputs (44px tall) sit in between at 1.8rem — rounded enough to feel soft, not so rounded they read as pills.

### Named Rules
**The Smaller-Is-Rounder Rule.** Corner radius scales inversely with control size: the shortest controls (badges) are the most pill-like, the tallest (cards) are the least. Never apply a flat/sharp corner anywhere in this system — the absence of any 0-radius surface is itself the rule.

## Components

### Buttons
- **Shape:** `rounded-2xl` (28.8px) at default/lg size; smaller sizes (`sm`, `xs`) drop to `rounded-xl`.
- **Primary (`default`):** `Ink Navy` background, white text, faint tinted shadow (`shadow-primary/25`).
- **Secondary:** `Paper Gray` background, dark text.
- **Outline:** transparent background, hairline border, fills `muted` on hover.
- **Ghost:** no background/border at rest, fills `muted` on hover — used for low-emphasis actions (tab triggers, icon buttons).
- **Destructive:** two variants exist on purpose — a quiet `destructive` (10%-opacity red fill, for reversible/secondary destructive actions) and a loud `destructive-solid` (solid red, white text, for the one irreversible action on a screen).
- **Link:** text-only, `Ink Navy`, underline on hover.
- **Interaction:** all variants scale to 96% on `:active` (`active:scale-[0.96]`) — the one motion cue every button shares, giving tactile feedback without any other animation.

### Badges
- **Shape:** `rounded-4xl` (41.6px) — effectively a pill at its 20px height.
- **Variants:** `default` (primary-filled), `secondary`, `destructive` (quiet, 10%-opacity), `success`, `warning`, `outline`, `ghost`, `link` — badges reuse the exact same semantic-color vocabulary as the rest of the app (success/warning/destructive), never inventing a badge-specific palette.

### Cards
- **Corner Style:** `rounded-3xl` (2.2rem/35px).
- **Background:** `card` (white / near-black in dark mode).
- **Shadow Strategy:** `shadow-sm` + `ring-1 ring-foreground/[0.06]` (see Elevation & Depth) — never a heavier shadow.
- **Border:** none by default; the ring substitutes for a border.
- **Internal Padding:** 1.25rem default, 1rem on `size="sm"` cards; header/content share the same horizontal padding, footer gets a `border-t` and a `bg-muted/50` tint to separate it visually without a shadow.

### Inputs / Fields
- **Style:** hairline border (`border-input`), transparent/near-transparent background, `rounded-2xl` (28.8px), same 44px height as a default button so paired input+button rows align.
- **Focus:** border shifts to the ring color plus a soft 3px ring halo (`focus-visible:ring-3 focus-visible:ring-ring/50`) — no color change to the fill.
- **Error / Disabled:** invalid state gets a destructive-tinted border and ring instead of a red background; disabled drops to 50% opacity with a faint background tint.

### Navigation
- Bottom tab bar (4 items: Hoy, Pagos, Finanzas, Movs.) with icon + 0.65rem label; the active tab gets a `Paper Gray`-ish `bg-accent` pill behind the icon and switches text color to `primary`, everything else stays `muted-foreground`. A second-level "Espacio" switcher (Mis Finanzas / Gastos Compartidos) above it uses the same active-pill pattern, but each option carries its own section color (`--seccion-splitwise` for Compartido) instead of always using primary — the one place section color and the primary/active pattern intentionally overlap.

## Do's and Don'ts

### Do:
- **Do** keep `Ink Navy` as the only color used for "this is clickable/primary" — everything else (section colors, semantic colors) marks category or state, never interactivity.
- **Do** use the section-color vocabulary (`seccion-gastos`, `seccion-recurrencias`, `seccion-splitwise`) whenever a screen or component belongs unambiguously to one of those areas, so users can tell which part of the app they're in at a glance.
- **Do** keep shadows at `shadow-sm` or below, tinted to match the element's own color rather than generic gray.
- **Do** keep every new interactive control at or near 44px (`h-11`) touch target height to match the existing button/input baseline — this is an installed-PWA app used mostly on iPhone.

### Don't:
- **Don't** introduce a second "brand" accent color alongside `Ink Navy` — new emphasis needs go through weight/size/spacing, not a new hue.
- **Don't** add drop shadows heavier than `shadow-sm`, and never an untinted gray shadow — it reads as generic AI-generated UI, not this system.
- **Don't** use a sharp (0-radius) corner anywhere — even a "technical" or "data-dense" surface (tables, dense lists) should still round at least `rounded-sm` (0.6rem).
- **Don't** design for a landing-page/persuasion moment on any screen in this app — every surface is Operate mode: the visitor is already here to finish a task, not to be sold on Fincheck.
