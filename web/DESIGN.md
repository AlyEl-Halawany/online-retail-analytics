# DESIGN

This is the design rationale for the customer intelligence frontend in this repository. It
explains the system, the two token layers, the chart decisions, and the things this
interface refuses to do. It is written for whoever picks this up next, including me in six
months.

---

## 1. What this interface is for

The product answers questions about a book of about 5,900 identifiable retail customers
over two years: who is worth keeping, who is leaving, what a campaign would return, and
whether the numbers can be trusted this morning. Four roles use it: an analyst, a marketing
manager, an executive and an administrator.

That list of questions is why the screen looks the way it does. This is not a governance
console, where the job is to confirm that a process ran. It is a working surface over a
data set, and the data has to be the loudest thing on the page. A table is not a fallback
for a chart. A number with an interval is better than a number without one. A screen that
hides its assumptions is a screen that will be quoted out of context by lunchtime.

Three failures shaped the design more than any preference of mine:

1. **A score with no date and no version.** A number that cannot be traced to a scoring run
   cannot be defended a week later. Every scored response in this app carries an `asOf`, a
   model version, a feature set version and a run id, and the type system makes that
   mandatory rather than polite.
2. **A point estimate presented as a forecast.** Multiplying audience size by conversion
   rate by order value produces a number that looks like revenue and is not. The simulation
   screen computes that multiplication and shows it next to the honest range, because the
   gap is the argument.
3. **A retention curve that filled in months it had not observed.** The extract ends seven
   days into the current month. Anything past that diagonal is unknown, not zero, and a
   heatmap that paints it as a low value is lying with a colour ramp.

---

## 2. Structure

### The report canvas

There is one ground, and it is a report canvas. Every question a screen answers sits inside
a visual: a bordered container with a title bar, the way a page in a BI report is built. The
canvas is grey, the visuals sit one step above it, the field list runs down the left edge and
the page tabs run along the bottom.

This is a deliberate reversal of an earlier draft of this document, which argued that a box
around content says "this is a widget" and almost nothing here is a widget. That was wrong
for this product. Each block on these screens is a question with an answer in it, and a
reader comparing eight of them on one page needs to see where one ends and the next begins
without reading anything. The container earns its border by doing that job. Three rules keep
it from turning into a card:

1. **The container carries no colour of its own.** The border is a hairline, the title bar
   is the same fill as the body, and the only elevation is a single pixel of shadow that
   separates the visual from the canvas. Every colour on the page belongs to data or to
   signal.
2. **The title bar is a title and nothing else.** A label, the question, and the two
   affordances a report reader expects (focus, filters), which are decorative and marked
   `aria-hidden` because there is nothing behind them yet. It is not a toolbar.
3. **Nothing nests.** A visual inside a visual is a card, and a card is what this design is
   trying to avoid. Where a screen needs two levels, the inner level is a table, a list or a
   chart, never another container.

Provenance (as-of date, model version, run id) sits in a footer rule at the bottom of the
visual, not in the title bar. It is always present and it never competes with the question.

The headline figures across the top of a page are KPI cards: the one other element with a box
of its own, because a headline figure is a claim the page makes before the reader has read
anything. They carry a label, a value and a one-line basis, and the value is mono and
tabular so two of them can be compared by their digits.

### The field list

The field pane on the left is the report author's map of the model: the tables, the fields
inside them, and the page that shows each field. It answers the question a sceptical reader
asks first, which is what this number is made of. It is a map, not a query builder; clicking
a field takes you to the page that owns it. Below 1080px it collapses, and the page tabs
carry navigation alone.

### The command bar

One persistent bar across the top, holding the wordmark, the current scope, the scoring
basis, a search entry point, the theme switch and the role switch. It is the only piece of
chrome in the product, and it exists because three questions come before any screen: what
data am I looking at, how fresh is it, and who am I in this session. Putting those three
answers in one place means a screenshot of any screen carries its own provenance.

The palette opens with `Cmd/Ctrl + K`, groups results by kind (customer, segment, audience,
screen), traps focus, and closes on `Escape`. It is a search box, not a launcher: it finds
things that exist in the data, and it does not offer to create anything.

### Navigation shaped by role

The four roles do not share one list of eight links with some of them hidden. They have
different products:

| Role | Destinations |
| --- | --- |
| Analyst | Segments, Customers, Audiences, Health |
| Marketing manager | Audiences, Segments, Simulation, Watchlist, Customers |
| Executive | Budget, Segments, Health |
| Administrator | Health, Admin, Segments, Customers, Audiences, Watchlist |

An executive has three destinations because an executive has three questions. Adding a
fourth would be a claim about how they work that I cannot support.

The destinations are the page tabs along the bottom edge, the way a report's pages are. There
is no second navigation: eight pages do not need a rail and a tab strip, and two lists of the
same links is one too many. Tabs are text only, because eight identical pictograms are a menu
a user has to learn twice, once to read and once to remember.

The active tab is marked three ways at once: it lifts out of the strip onto the canvas fill,
its ink takes the accent, and it carries `aria-current="page"` for assistive technology.
Colour is never the only signal that something is selected, because colour is the one signal
a meaningful share of users cannot rely on.

---

## 3. Two token layers

Colour, type, space and rule weights live in two files, and the split is the most important
structural decision in the stylesheet.

### Layer 1: primitives

`src/styles/tokens/primitive.css` holds context-free values: a neutral ramp, a slate ramp, a
pine accent, four signal hues, six series colours, six heat steps, spacing steps, type
sizes, rule weights, easings. These names say what a value *is* (`--p-neutral-700`,
`--p-space-6`). Nothing in the app uses them directly.

### Layer 2: semantic

`src/styles/tokens/semantic.css` holds two complete blocks, `[data-theme='light']` and
`[data-theme='dark']`, each declaring the same names in the same order. A name says what a
value is *for*: `--s-ground`, `--s-ink-secondary`, `--s-rule-strong`, `--s-series-3`,
`--s-heat-2`, `--s-focus`.

Both blocks are complete. There is no "dark theme plus overrides". A token that exists in
one block and not the other is a component that renders an invisible colour in the other
theme, so a test parses the file and fails if the two blocks diverge by a single name:

```
src/design/__tests__/tokens.test.ts
  - both blocks declare identical name sets
  - every token resolves to a colour or a dimension
  - every text pair clears 4.5:1 in both themes
  - every data mark and the focus ring clear 3:1 in both themes
  - heat cell ink clears 4.5:1 on its own fill, in all six steps
```

That test is the reason `--p-neutral-550` exists. The light theme's quaternary ink was
`neutral-500`, which measures 4.06:1 on the light ground, below AA for the 10px mono labels
that use it. The test caught it; I added a step rather than lowering the bar.

### What the themes actually differ on

Light and dark are not one design with the lightness inverted. Three things change:

- **The ground is warm in light, cool in dark.** The light ground is a paper neutral
  (`#f6f5f2`), because a pure white field makes hairline rules disappear and forces
  containers back into the design. The dark ground is a slate, not black, because black
  grounds make every 1px rule a bright line and every chart grid a distraction.
- **Ink is re-derived, not flipped.** Secondary and tertiary inks in dark are lifted further
  from the ground than their light counterparts, because small type on a dark ground gains
  apparent weight and needs more separation, not less.
- **The heat ramp inverts.** In light, a high retention cell is darker. In dark, it is
  lighter. The ramp encodes magnitude in both cases; only the direction of the ink changes.

Density is the same in both themes. A design that gets roomier in one theme is two designs.

---

## 4. Type

Two families, and the split is a rule about voice rather than taste.

**IBM Plex Mono carries every label, number, identifier, date, code and count.** Column
headers, field labels, metric values, invoice numbers, hashes, thresholds, keyboard hints.
When the product is speaking as the machine, it uses the machine's voice: fixed width, so
digits line up in a column and a table can be scanned vertically without the eye re-anchoring
on every row.

**IBM Plex Sans carries prose and names.** Segment names, customer names, titles, sentences,
empty-state copy, the notes that explain why a number is what it is.

The result is that a reader can tell at a glance whether they are looking at a value the
system produced or a sentence a person wrote. That distinction is doing real work on the
health screen, where the difference between "the model says" and "here is what that means"
is the whole point.

Numbers use tabular figures everywhere, and every numeric column is right-aligned. There is
no large display type. The biggest type in the product is a route title at 28px, and most of
the interface sits between 10px and 13px. Small type is not a style choice here; it is what
makes 25 rows of a segment table fit on a laptop screen without scrolling.

---

## 5. Colour

Colour carries data, signal and selection. It never carries decoration.

There is exactly one accent: a blue, used for the selected page tab, the focus ring, the
active slicer tile, the primary action and the one series colour that means "this is the
thing you asked about". Nothing else in the product is blue. A reader who sees blue anywhere
can assume it marks a choice or a focus, and the palette stays free for the two things that
need the rest of it: the series and the signal states.

The series palette follows the familiar report-tool category order, one hue per category, the
same order on every page, so a reader who learns that the first category is blue reads every
visual the same way. The hues are darkened (and lightened in the dark theme) from the stock
palette until every mark clears 3:1 against its ground, which the stock values do not: the
stock light blue measures 2.9:1 on this canvas. `tokens.test.ts` enforces that bar, so the
palette cannot drift back into decoration.

**Signals** are four hues plus a neutral, each with a text colour, a fill and a wash:
`good`, `warn`, `bad`, `info`, `idle`. Every signal is also a glyph and a word (`✓ pass`,
`! warning`, `× fail`, `i note`, `· idle`). A red cell is never the only thing telling a
reader that a check failed.

**Series** are six colours chosen to stay separable in both themes and under the common
forms of colour blindness, used in a fixed order so the same series is the same colour on
every screen, and checked at 3:1 against the ground in both themes.

**Heat** is a six-step ramp plus a censored step. The censored step is deliberately not part
of the ramp: it is a grey with a hatch drawn over it, so a partially observed cell cannot be
mistaken for a low value.

---

## 6. Charts

I chose **d3** for scales, shapes and time formatting, and drew the marks myself in SVG.

The library decision: a chart component library gives you a good default chart and then
fights you on the one thing that matters here, which is telling the truth about what the data
does not contain. Censoring, bands that exist only on some points, small-sample flagging and
"this cell was not observed" are not styling options in a chart kit; they are geometry and
labels I need to place by hand. d3 gives me the arithmetic (scales, ticks, path generators)
without an opinion about the marks, so I get correct axes and total control over honesty.

Three charts, each with a rule:

### Cohort retention, as a triangle

Rows are acquisition cohorts, columns are months since first invoice, cells are the share of
the cohort that ordered in that month. Three rules:

- A cell that was not observed is not drawn as zero. It is an empty slot with a tick, so the
  triangle reads as a triangle and the missing region is visibly missing.
- A cell observed for part of its period is drawn hatched, its percentage is computed over
  the observed days only, and its accessible name says "partial period, 7 of 31 days
  observed". It is not comparable to a full cell and the chart does not average the
  difference away.
- The pooled row sits at the bottom, separated by a heavier rule. Pooled retention divides by
  every customer at risk, so a 40-person cohort cannot outvote a 600-person one. The
  unweighted mean is kept beside it, because an earlier version of this product published
  that number and someone will compare.

### Revenue over time, with a band

The band exists on three months and nowhere else. Realised revenue has no interval; a
scenario does. Drawing a band across the history would imply the past was uncertain, and
drawing none on the scenario would imply the future was a fact.

The band comes from the residuals of a rolling backtest of a seasonal-naive model: for each
of the last twelve months, predict the month from the same month a year earlier and record
how wrong it was. The 10th and 90th percentiles of those errors are the band, floored at
zero, because revenue cannot be negative and a band that dips below zero is the tell that
someone used a likelihood interval instead of an empirical one. The band's source and the
backtest MAPE are printed under the chart, not in a footnote.

The retired model is a toggle rather than a deletion. Its 95% interval is the reason it was
retired, and a reader deserves to see the thing that was replaced.

### Segment distribution

A pie chart of these ten segments is a lie: the largest segment holds most of the customers
and every other slice becomes a hairline, which reads as "small" when it means "thin". A log
axis is a second lie: it makes a 20-customer segment look the same width as a 3,000-customer
one. So the scale is linear and zero-based, the count is printed next to every bar, and a
segment whose sample is too small to support its own averages is hatched and flagged rather
than drawn small and left to be misread.

Two measures share each row, customer share and revenue share, because the interesting fact
is the gap between them: where customers sit and where money sits are not the same
distribution, and neither is a problem to fix.

### Charts and accessibility

Every chart carries an `aria-label` describing what it shows, and every chart ships a
visually hidden table of the values behind it. A hover readout is an enhancement; the numbers
are in the DOM. Nothing in a chart depends on colour alone: cells carry their percentage,
series carry a line style or a marker, and the legend uses a swatch and a word.

---

## 7. States

Each route has a designed loading state, and the shape of the skeleton matches the shape of
what is coming: `table`, `chart`, `list`, `split` or `brief`. A skeleton tells a reader what
is about to arrive and roughly where; a centred spinner tells them only that something is
happening, which they already knew.

Errors are a first-class state, not an empty list. A failed request renders an error frame
with the message, the request id and a retry, and it never renders as "no results". The
distinction matters: "no customers match these filters" and "the customer service is down"
look identical if both are empty tables, and one of them is a lie.

Empty states are written as answers. The customer table's empty message says that no customer
matches the filters and suggests widening a bound, because an empty result from a working
query is information.

---

## 8. Accessibility

- Tables are `role="grid"` with `aria-rowcount`, `aria-colcount`, a caption, and roving
  tabindex. Arrow keys move between rows, `Home`/`End` jump, `PageUp`/`PageDown` move ten,
  `Enter` and `Space` activate. One row is in the tab order at a time, so a 25-row table is
  one tab stop, not 25.
- There is one focus treatment in the whole product: a 2px `--s-focus` outline with a 2px
  offset, plus a bottom rule on inputs. It is never removed, and it is checked at 3:1 against
  both grounds.
- Contrast is tested, not asserted. See section 3.
- No state is encoded by colour alone: signals carry a glyph and a word, selection carries a
  rule and a marker, censoring carries a hatch, trend carries an arrow and a word.
- `prefers-reduced-motion` disables the skeleton shimmer and every transition.
- A skip link is the first focusable element on every route.

---

## 9. What this design refuses to do

- **No cards.** Content is not a collection of bordered widgets. Rules and space separate
  things.
- **No sidebar of identical icons.** Text destinations, shaped by role.
- **No row of stat tiles.** Numbers appear in a line of figures separated by hairlines, with
  the label above the value, so the eye reads one sentence about the book rather than four
  unrelated objects.
- **No spinner as a loading state.** Skeletons shaped like the content.
- **No pie charts.** Shares of a whole with a long tail are read wrongly in a pie, always.
- **No dual-axis charts.** Two y-axes let a designer imply a correlation the data does not
  have.
- **No point estimate where a range exists.** If the model produces an interval, the interval
  is on screen.
- **No score without provenance.** Version, date, run and fallback state are mandatory in the
  type, so a component cannot render a score without them.
- **No merged identity.** When two source keys probably point at one person, both are shown,
  side by side, flagged. There is no key to merge on, so a merge would invent a customer.
- **No silent filter loss.** List filters live in the URL, so a refresh or a pasted link lands
  on the same question.
- **No dark-only.** Light is a first-class theme with a complete token layer, not an
  inversion.
- **No red/green as the only encoding.** Every signal has a glyph and a word.
- **No template look.** CSS Modules over token files, no utility framework, no component kit
  with its own opinions about padding.

---

## 10. Engineering notes that are design decisions

**One typed contract.** `src/api/contract.ts` is the only place a wire shape exists, and
`src/api/client.ts` is the only module that talks to a transport. The app is built against a
mock that implements the same interface the real service will implement, so swapping the mock
for HTTP is a one-file change and no component is touched. That is a design decision because
it is what lets this be built before the backend exists without the interface being a guess.

**Fixtures proportionate to the data.** The fixture layer is the load's own read models:
5,876 customers and GBP 16,358,614.54 of net revenue, with the ten segment ids the platform
assigns, served from the dumped JSON rather than a generator. A demo that shows five customers
when the product serves six thousand is a lie about scale, and it hides every layout problem
that only appears at ten thousand rows. Tests assert that segment counts and revenue sum
exactly to the totals, so the fixtures cannot drift.

**Route-level code splitting.** Every screen is its own chunk behind `React.lazy`, so an
executive opening the budget brief does not download the cohort geometry.

**No layout shift on data arrival.** Skeletons occupy the same grid as the content they
replace, and table columns are sized by `minmax()` fractions rather than by content, so a
table does not reflow when it fills.
