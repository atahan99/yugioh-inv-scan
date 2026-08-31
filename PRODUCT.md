# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Collectors who want a private, local inventory of physical Yu-Gi-Oh! cards captured from flatbed scans or scan-quality PDFs. The current application is single-user and has no shared accounts.

## Product Purpose

Turn card-scan PDFs into a searchable local inventory with reference-assisted identification and marketplace price estimates in USD, EUR, or TRY. Success is being able to find a card and verify its name, printing, type, status, and estimated price without opening the binder.

Primary job when opening the site: browse and search the collection, see prices. Review-queue clearing and PDF processing remain required jobs; they are not the default focus.

## Positioning

Local-only pipeline: read-only PDFs → cropped scans + official art side by side → Apple Vision OCR (olmOCR only on weak matches) → YGOPRODeck match → SQLite. A generic TCG site cannot show *this copy’s* scan next to the database card.

## Operating Context

macOS with Apple Vision OCR, Flask on `127.0.0.1:5050`. Scans live in `yugioh scans/` and remain read-only. Work products go in `work/`, `data/collection.sqlite`, and `exports/`. Review shortcut: `A` accepts the focused card.

## Capabilities and Constraints

Collection list, review queue, card detail, CSV export, exchange-rate refresh, PDF processing with optional page ranges, search/filter/sort, assign/accept/unidentified actions, and edition/condition edits. The implementation uses Flask, vanilla HTML/CSS/JavaScript, and SQLite.

## Brand Commitments

Name: Yu-Gi-Oh Inventory. Visual world: category-standard inventory (canon), craft bar TCGPlayer collection + Linear/Airtable-grade tables. No foil/gold Yu-Gi-Oh chrome.

## Evidence on Hand

Local inventory rows, scan crops, official artwork, YGOPRODeck prices, and exchange-rate data. Documentation and tests must use synthetic or value-redacted examples; never invent or disclose a collector's totals, prices, or card identities.

## Product Principles

1. The physical scan is the source of truth for *this copy*; official art is the identity check.
2. Browse + price must be the fastest path; processing and review stay one click away.
3. Never fabricate cards, prices, or counts.
4. Stay local, stay vanilla, stay resumable.

## Accessibility & Inclusion

No product-specific standard was set. Keyboard review (`A`), visible focus, and labeled controls stay required.
