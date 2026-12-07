# ADR 0002: append-only facts, two clocks, and what a restatement is

Status: accepted
Date: 2026-12-07

## Context

Online Retail II is not a transaction log. It is two spreadsheets of invoice
lines that somebody edited by hand between 2009 and 2011. Corrections were made
by typing a new line, not by amending the old one. That has three consequences
the warehouse has to survive:

- A cancellation is a separate invoice (`C` prefix) with **no pointer to the
  invoice it cancels**. The `C` prefix on the invoice number is all there is,
  and stripping it resolves zero of the 17,586 credit lines to a sale.
- The same line can appear twice because the two worksheets overlap: 22,523
  rows for 1,088 invoices (1–9 December 2010) exist in both sheets. A
  de-duplication keyed on the file boundary would drop real rows and keep
  duplicates.
- A price can be wrong on the line (`0`, negative, or a mistyped figure) and the
  fix arrives later, if at all.

If the warehouse overwrote rows in place, none of this would be answerable
after the fact: "why is December 2010 revenue lower than it was last week"
would have no answer, and a restatement could not be audited.

## Decision

**Facts are append-only.** One row per source line per load, never updated,
never deleted. A restatement is a new fact row that points at the fact it
replaces or reverses.

Two clocks, and they are different columns:

| column | means | used for |
| --- | --- | --- |
| `business_date` | the date on the invoice, the date the sale belongs to | every feature, every report, every `as_of` cutoff |
| `recorded_at` | when this fact entered the warehouse | restatement audit, "what did we believe on 3 March" |

Every feature snapshot is keyed by `(customer_key, as_of,
feature_set_version)` and built from facts with `business_date <= as_of`.
`as_of` is a business date, never a wall clock. Re-running the loader a year
later produces the same snapshot for the same `as_of`, because the facts have
not moved. That is the property the equality test pins.

### Reversal, not deletion

`fact` carries `supersedes_fact_id`: the fact this row supersedes, null on a
first statement. The link table `fact_link` carries `match_confidence`: how
sure we are that the pointer is right.

A credit line is the honest case: the source gives no pointer, so the loader
matches it on content and records how it matched. Four tiers, from strongest to
weakest, and the tier is what `match_confidence` stores:

| tier | rule | credit lines | may net against a specific sale line |
| --- | --- | --- | --- |
| `exact` | same customer, stock code, quantity and unit price, opposite sign, within 365 days | 6,116 | yes |
| `quantity` | same customer, stock code and quantity, price differs | 221 | no |
| `price` | same customer and stock code, quantity differs | 9,061 | no |
| `none` | nothing matched | 2,188 | no |

Total 17,586 credit lines. **34.8% is the `exact` share, and it is not a failure
rate.** It is the share of cancellations the data lets us tie to a specific
invoice. The other 65.2% are cancellations where the original line is simply
not in the extract, or was typed differently. Revenue still nets them out, a
credit reduces the customer's monetary value whether or not we know which sale
it belongs to, but only `exact` matches are allowed to move a *specific* sale
line's status, because a wrong pointer is worse than no pointer.

### What is never rewritten

- A fact's `business_date` is never moved to the load date, even when the load
  happens 15 years later.
- A credit is never folded into the sale it reverses. It stays its own row with
  its own `business_date`, which is why the credit lag is measurable at all:
  p50 12 days, p90 103 days, p99 362 days, max 707 days, and 11.24% of credits
  arrive more than 90 days after the sale they match.
- Duplicate rows are collapsed at ingest, and the collapse is recorded: the
  surviving fact carries `occurrences = 2`. Nothing is silently dropped, and the
  revenue measure counts the line once while the fact count still accounts for
  both source rows.

## Consequences

- The fact table only grows. 1,033,036 facts for 1,067,371 source rows today;
  the 34,335 difference is the collapsed duplicate rows, each of which survives
  as an `occurrences` count rather than as a row.
- Every load is idempotent: the loader writes facts under a content-derived
  `fact_id` and a re-run of the same file writes the same ids, so the second run
  adds zero rows. That is what makes the pipeline safe to retry.
- Correcting a price means appending a reversal plus a corrected fact. It does
  not mean an `UPDATE`. Reports that ran before the correction still reproduce.
- `recorded_at` is the only column that can differ between two runs over the
  same input, and no feature depends on it.
