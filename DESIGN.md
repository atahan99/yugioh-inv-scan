---
name: Yu-Gi-Oh Inventory
description: A collection you can scan like a price list — dark slate, hairline rules, Inter, green only on commit and confirmed.
colors:
  bg: "#0f172a"
  bg-raised: "#1e293b"
  bg-hover: "#243044"
  ink: "#f8fafc"
  ink-soft: "#cbd5e1"
  muted: "#94a3b8"
  line: "#334155"
  void: "#020617"
  slate-mid: "#475569"
  slate-placeholder: "#64748b"
  accent: "#22c55e"
  accent-deep: "#16a34a"
  accent-ink: "#052e16"
  ok: "#4ade80"
  ok-bg: "#14532d"
  warn: "#fbbf24"
  warn-bg: "#422006"
  bad: "#f87171"
  bad-bg: "#450a0a"
  focus: "#38bdf8"
  link: "#7dd3fc"
  link-hover: "#e0f2fe"
typography:
  headline:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, sans-serif"
    fontSize: "1.35rem"
    fontWeight: 600
    lineHeight: 1.45
    letterSpacing: "-0.025em"
  title:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, sans-serif"
    fontSize: "0.95rem"
    fontWeight: 600
    lineHeight: 1.45
    letterSpacing: "normal"
  body:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "normal"
  label:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.45
    letterSpacing: "normal"
  table-head:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, sans-serif"
    fontSize: "11px"
    fontWeight: 600
    lineHeight: 1.45
    letterSpacing: "0.02em"
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "normal"
rounded:
  thumb: "3px"
  control: "6px"
  surface: "8px"
  pill: "99px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-ink}"
    rounded: "{rounded.control}"
    padding: "0.4rem 0.6rem"
  button-primary-hover:
    backgroundColor: "{colors.accent-deep}"
    textColor: "{colors.accent-ink}"
  button-default:
    backgroundColor: "{colors.bg-raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.4rem 0.6rem"
  button-default-hover:
    backgroundColor: "{colors.bg-hover}"
    textColor: "{colors.ink}"
  input:
    backgroundColor: "{colors.bg-raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.4rem 0.6rem"
    height: "34px"
  nav-link:
    textColor: "{colors.muted}"
    rounded: "{rounded.control}"
    padding: "0.35rem 0.65rem"
  nav-link-current:
    backgroundColor: "{colors.bg-raised}"
    textColor: "{colors.ink}"
  tag-confirmed:
    backgroundColor: "{colors.ok-bg}"
    textColor: "{colors.ok}"
    rounded: "{rounded.pill}"
    padding: "0.1rem 0.45rem"
  tag-needs-review:
    backgroundColor: "{colors.warn-bg}"
    textColor: "{colors.warn}"
    rounded: "{rounded.pill}"
    padding: "0.1rem 0.45rem"
  tag-unidentified:
    backgroundColor: "{colors.bad-bg}"
    textColor: "{colors.bad}"
    rounded: "{rounded.pill}"
    padding: "0.1rem 0.45rem"
  badge-review:
    backgroundColor: "{colors.warn-bg}"
    textColor: "{colors.warn}"
    rounded: "{rounded.pill}"
    height: "1.15rem"
    padding: "0 0.35rem"
  panel:
    backgroundColor: "{colors.bg-raised}"
    rounded: "{rounded.surface}"
    padding: "1rem 1.1rem 1.15rem"
  review-card:
    backgroundColor: "{colors.bg-raised}"
    rounded: "{rounded.surface}"
    padding: "1.1rem"
---

# Design System: Yu-Gi-Oh Inventory

## Overview

**Creative North Star: "The Dark Slate Price List"**

This is a local inventory you read the way you read a dealer list: name, type, price, status, next row. The field is one dark slate. Separation is a hairline. Type is Inter at body size. The only loud color is a green reserved for the act of committing and the state of being confirmed. Nothing here is a duel, a life-point board, or a dashboard of charts.

The craft bar is Linear-grade table chrome on a TCG collection job: sticky app bar, filter strip, full-width rows with a scan thumb. Review and process stay one click off the list. Card identity lives in the scan-versus-database pair, not in foil frames or rarity stamps. The rejected Set Register world (gold ink, foil stamps, newsprint) is not this system.

**Key Characteristics:**
- One dark slate field; raised slate only for controls, panels, and the current nav item
- 1px hairline rules; no drop shadows in use
- Inter 14px / 1.45 everywhere; 11px uppercase column heads; tabular numerals on prices and counts
- Accent green only on primary committing buttons; confirmed / review / unidentified are tinted pills
- Sticky translucent bar, then filters, then a dense table — not a card grid on desktop
- Review and detail compare the physical scan to official art in a two-up pair

## Colors

A cool slate field with one green accent and a three-state status trio. Sky is reserved for focus and inline links, never for brand fill.

### Primary
- **Inventory Green**: Primary committing actions only (Accept, and any `primary` submit). Ink on that fill is the near-black green. Hover deepens the fill; it does not spread onto the field.
- **Forest Ink**: Text on primary buttons. Not a background.

### Neutral
- **Slate Field**: Page background and sticky table heads.
- **Raised Slate**: Inputs, selects, buttons at rest, panels, review cards, current nav chip.
- **Hover Slate**: Row hover, control hover, nav hover.
- **Hairline**: Every divider — bar, table, panel, process box, review card.
- **Ink**: Body, names, values.
- **Soft Ink**: Column heads and long card descriptions.
- **Muted**: Labels, ledes, crumbs, FX, figcaptions, empty-state type.
- **Void**: Scan thumbs, art wells, raw OCR block — the well behind a card image.
- **Mid Slate**: Input hover border.
- **Placeholder Slate**: Input placeholders.

### Status (not a second brand accent)
- **Confirmed**: Light green on forest — the confirmed pill only. Not the primary button fill.
- **Needs Review**: Amber on dark amber — review pill and the Review nav count badge.
- **Unidentified**: Coral on dark red — unidentified pill only.

### Focus and links
- **Focus Sky**: Visible focus ring (2px, 2px offset) and the input focus border. Inputs add a 3px sky halo.
- **Link Ice**: In-content links (row IDs, pager). Nav links do not use this; they use muted ink and a raised chip.

### Named Rules
**The Green Scarcity Rule.** Accent green is a committing control, not a theme. It does not tint the field, the bar, nav, table chrome, or type. Confirmed state uses the ok pair, not the accent fill.

**The Hairline Rule.** Separation is the line token at 1px. Do not invent filled bands, inset wells, or drop shadows to divide regions.

## Typography

**Display Font:** Inter (ui-sans-serif, system-ui, -apple-system, sans-serif)
**Body Font:** Inter (same stack)
**Label/Mono Font:** ui-monospace, SFMono-Regular, Menlo, monospace — raw OCR only

**Character:** One UI sans at reading size. Weight does the hierarchy (400 body, 500 controls and names, 600 bar and headings). Tracking tightens only on the brand and page title. Numbers that get compared are tabular.

### Hierarchy
- **Headline** (600, 1.35rem, 1.45, −0.025em): Page titles — Review, the card name on detail. There is no display size.
- **Title** (600, 0.95rem, 1.45): Section heads inside panels (Canonical, OCR, Prices, Proposed match).
- **Body** (400, 14px, 1.45): Default UI and table cells. Names in the list go 500.
- **Label** (500, 12px, muted): Stacked field labels, FX, figcaptions, definition terms.
- **Table head** (600, 11px, 0.02em, uppercase, soft ink): Column labels. Sticky on the field color.
- **Mono** (400, 12px): Raw OCR dump only, inside the void well.

### Named Rules
**The One Sans Rule.** Inter is the only face. Do not add a display serif, a second UI sans, or a “TCG” decorative face. Mono stays inside the raw block.

**The Tabular Price Rule.** Prices, FX, confidence, counts, and pager numerals use tabular-nums so columns stay comparable.

## Layout

Desktop is a full-bleed field, not a centered column. The sticky bar is `0.7rem 1.25rem` with a `1.25rem` brand-to-nav gap; FX pushes to the trailing edge. Main pads `1.25rem 1.5rem 3rem`. The collection toolbar is a wrapping row: filters on the leading edge, process details on the trailing, `0.75rem 1.25rem` gap, `1.25rem` below. Filter and action clusters gap at `0.65rem`.

The collection itself is a full-width table: hairline on the wrap top and bottom, no side frame, cells `0.5rem 0.7rem`, nowrap except the name column (`min-width: 12rem`). Thumbs are `48×68`. Numeric columns right-align.

Review and detail use a two-column pair (`1fr 1fr`, `1rem`–`1.25rem` gap) for scan vs database, then a matching two-column grid for OCR vs match / Canonical vs OCR. Definition lists are `7.5rem` / `1fr`. Card text maxes at `42rem`.

One breakpoint: `800px`. Main pads down to `1rem`. Pair and two-column grids stack, except the review-card pair which stays two-up at a shorter image height. FX wraps onto its own row. The inventory table drops the thead and becomes a three-area row — thumb, name, status / type, prices — hiding ID, passcode, set, rarity, edition, ATK/DEF, separate currency columns, and confidence.

## Elevation & Depth

The system is flat. Depth is tonal: the field, then raised slate for anything you can operate or that groups facts. The sticky bar is the field at 92% over a `10px` blur. Table heads stick on the opaque field. Rows and controls shift one tonal step on hover. The only applied shadow is the input focus halo (`0 0 0 3px rgba(56, 189, 248, 0.18)`). A `--shadow` token exists in the stylesheet and is not used; it is not part of this system.

### Named Rules
**The Flat Field Rule.** Surfaces do not lift. If a region needs to read as a group, raise its fill one slate step and draw a hairline. Do not introduce drop shadows.

## Shapes

Controls (inputs, selects, buttons, nav chips) are slightly rounded (`6px`). Grouping surfaces (panels, review cards, process box) use the named radius (`8px`). Scan thumbs are nearly square (`3px`) so the card silhouette stays. Status tags and the review count are pills (`99px`). Art wells and empty official-art frames share the control radius and a hairline; an empty well is dashed, not solid.

No circles except the pill. No cut corners, no foil frames, no stamped tickets.

## Components

### Buttons
Hairline-bordered raised-slate chips, `6px` corners, `0.4rem 0.6rem`, weight 500. Default hover is the hover slate. Active presses `0.5px`. Disabled is 45% opacity.

- **Primary:** Accent fill, accent-ink type, accent border. Hover is the deep accent. Used for Accept and any explicit primary submit — not for Apply, Process, Save, Assign, or CSV.
- **Default:** Raised slate, ink, line border. Apply, Process, Save, Assign, Mark unidentified.
- **Focus:** Global sky outline, 2px / 2px offset.

### Chips
- **Status tags:** Pill, 11px / 600. Confirmed, needs_review, and unidentified map to the ok / warn / bad pairs. No other tag colors.
- **Review badge:** Same warn pair as the needs-review tag; 11px tabular; sits after the Review nav label.

### Cards / Containers
- **Panel:** Raised slate, hairline, `8px`, `1rem 1.1rem 1.15rem`. Canonical, OCR, and Prices on detail.
- **Review card:** Same fill and radius, `1.1rem` pad, `1.1rem` stack gap. Contains the scan pair, actions, compare grid, field edits, assign.
- **Process box:** Compact raised slate (`0.45rem 0.75rem`), hairline, `8px`. Summary is muted until open.
- **Art well:** Void fill, hairline, `6px`. Empty official art is the same well, dashed.

### Inputs / Fields
Raised slate, hairline, `6px`, `34px` min height, stacked 12px muted label above. Placeholder is placeholder slate. Hover border goes mid slate. Focus border is sky plus the sky halo; the global outline is suppressed on the field itself. Caret is accent green. Selects share the same chrome.

### Navigation
- **Sticky bar:** Translucent field, bottom hairline, blur. Brand is 600 / −0.02em ink, not a link color. Nav items are muted chips; hover ink on hover slate; current page is ink on raised slate.
- **Crumb:** 13px muted, ink on hover.
- **Pager:** Muted, 500 weight links, `1rem` gap, tabular page index.

### Inventory table
The signature surface. Full-width, tabular, hairline rows, sticky 11px uppercase heads on the field. Row hover is hover slate; a row with `data-href` is a pointer. Name is 500 and the only wrapping cell. Status is a pill, not a colored row. Desktop keeps every column; `800px` keeps thumb, name, type, combined prices, status.

### Scan pair
Two figures, equal columns: “Your scan” and “Database.” Images sit on void. This pair is how identity is checked; do not replace it with a single hero card.

## Do's and Don'ts

### Do:
- **Do** keep the collection a dense full-width table on desktop, with tabular prices and a 48×68 thumb.
- **Do** use accent green only on primary committing buttons; use the ok pair for confirmed.
- **Do** separate regions with the 1px line token and one raised-slate step.
- **Do** set Inter at 14px / 1.45 and reserve 11px uppercase for column heads.
- **Do** keep a visible sky focus ring; labeled controls stay required.

### Don't:
- **Don't** introduce foil, gold, holographic chrome, playmat felt, or rarity stamps (the rejected Set Register).
- **Don't** color monster / spell / trap as a type system — type is ink at 13px.
- **Don't** add a display face, a second sans, or paper-cream surfaces.
- **Don't** turn the collection into a card grid on desktop, or a dashboard of metric tiles.
- **Don't** apply the unused shadow token; the field stays flat.
