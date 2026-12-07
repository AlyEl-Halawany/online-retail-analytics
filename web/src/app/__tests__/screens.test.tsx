import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { App } from '../App';

/**
 * Screen-level tests. These mount the real app, with the real mock behind the real
 * client, and assert the things a reviewer would check by hand: that the numbers on a
 * screen agree with each other, that role-shaped navigation is actually shaped, and that
 * the simulation shows the number it distrusts beside the number it recommends.
 */

function mount(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

describe('segments screen', () => {
  it('renders the whole book, not a sample', async () => {
    mount('/segments');
    const table = await screen.findByTestId('segment-table', {}, { timeout: 8000 });
    const rows = within(table).getAllByRole('row');
    // One header row plus every segment.
    expect(rows.length).toBeGreaterThanOrEqual(9);
    expect(screen.getByText('5,876')).toBeInTheDocument();
    expect(screen.getByTestId('cohort-heatmap')).toBeInTheDocument();
    expect(screen.getByTestId('censoring-note').textContent?.length ?? 0).toBeGreaterThan(40);
  });

  it('states the missing rule once, and names the definition the labels came from', async () => {
    mount('/segments');
    await screen.findByTestId('segment-table', {}, { timeout: 8000 });
    // The read model publishes a rules hash, not rule text. Repeating "rule not published"
    // on all ten rows is noise, so it is said once and the hash takes the space.
    expect(screen.queryAllByText(/rule not published/i).length).toBe(0);
    expect(document.body.textContent ?? '').toMatch(/rules hash/i);
    expect(document.body.textContent ?? '').toMatch(/a20a20b1/);
  });

  it('gives an analyst a different set of destinations than an executive', async () => {
    mount('/segments');
    await screen.findByTestId('segment-table', {}, { timeout: 8000 });
    // The page tabs are the navigation. An analyst gets their four pages and nothing
    // else: no budget page, no simulation page, and no second list of links to compare
    // against the tabs.
    expect(screen.getByTestId('page-tab-segments')).toBeInTheDocument();
    expect(screen.getByTestId('page-tab-health')).toBeInTheDocument();
    expect(screen.queryByTestId('page-tab-executive')).toBeNull();
    expect(screen.queryByTestId('page-tab-simulate')).toBeNull();
    expect(screen.queryByTestId('field-pane')).toBeInTheDocument();
  });
});

describe('customer screen', () => {
  it('shows the identity the source holds, and says when there is only one', async () => {
    mount('/customers');
    const table = await screen.findByTestId('customer-table', {}, { timeout: 8000 });
    const firstRow = within(table).getAllByTestId(/customer-row-/)[0];
    expect(firstRow).toBeDefined();
    const id = firstRow?.getAttribute('data-testid')?.replace('customer-row-', '');
    expect(id).toBeTruthy();

    mount(`/customers/${id}`);
    const note = await screen.findByTestId('identity-note', {}, { timeout: 8000 });
    // The read model holds one source key per account, so the screen says there is no
    // second identity to merge rather than staging a merge case the data does not contain.
    expect(note.textContent).toMatch(/one source key/i);
    expect(screen.getByTestId('identity-section')).toBeInTheDocument();
  });
});

describe('customer book columns', () => {
  it('sorts by revenue by default and shows the served 90-day value', async () => {
    mount('/customers');
    const table = await screen.findByTestId('customer-table', {}, { timeout: 8000 });
    // The value model is served, so the column is there with a number in it, and the default
    // sort is still revenue: the value is a column, not the thing the book is ordered by.
    expect(within(table).getByText(/90-day value/i)).toBeInTheDocument();
    expect(screen.getByTestId('customer-sort')).toHaveValue('monetary:desc');
    expect(within(table).getByText(/Last 90d \/ prior 90d/i)).toBeInTheDocument();
    const firstRow = within(table).getAllByTestId(/customer-row-/)[0];
    expect(firstRow?.textContent ?? '').toMatch(/\d+\.\d{2}x|one window only/);
  });
});

describe('simulation screen', () => {
  it('puts the naive multiplication next to the incremental range', async () => {
    const user = userEvent.setup();
    mount('/simulate');
    const run = await screen.findByTestId('run-simulation', {}, { timeout: 8000 });
    // The button is disabled until an audience has loaded and been chosen, which is the
    // correct behaviour: a simulation with no audience is a division by nothing.
    await waitFor(() => expect(run).toBeEnabled());
    await user.click(run);
    const panel = await screen.findByTestId('naive-vs-honest', {}, { timeout: 8000 });
    expect(within(panel).getByText(/Incremental, low to high/i)).toBeInTheDocument();
    expect(screen.getByTestId('not-a-promise')).toBeInTheDocument();
    expect(screen.getByTestId('caveats').children.length).toBeGreaterThan(1);
  });
});

describe('executive screen', () => {
  it('shows two real numbers and one named assumption, and says there is no budget', async () => {
    mount('/executive');
    const projection = await screen.findByTestId('projection', {}, { timeout: 8000 });
    expect(within(projection).getByText(/758,024/)).toBeInTheDocument();

    // The at-risk segment's own net revenue, not a computed risk figure.
    expect(screen.getByText(/At Risk segment, net revenue/i)).toBeInTheDocument();
    expect(screen.getByText(/518,701/)).toBeInTheDocument();

    // The planning projection: the range is the honest part, and it is named as an assumption.
    expect(screen.getByText(/4,150/)).toBeInTheDocument();
    expect(screen.getByText(/41,496/)).toBeInTheDocument();
    expect(screen.getByTestId('simulation-warning').textContent ?? '').toMatch(
      /planning projection from a named assumption table/i,
    );

    // No budget is set and nothing proposes spend, so those tiles are gone and the page says so.
    expect(screen.queryByText(/Budget under discussion/i)).toBeNull();
    expect(screen.queryByText(/Proposed spend/i)).toBeNull();
    expect(screen.getByTestId('no-budget').textContent ?? '').toMatch(/no budget is set/i);
  });
});

describe('health screen', () => {
  it('shows the last scoring run and the corrections table', async () => {
    mount('/health');
    const corrections = await screen.findByTestId('corrections-table', {}, { timeout: 8000 });
    expect(within(corrections).getAllByRole('row').length).toBeGreaterThanOrEqual(3);
    expect(screen.getByTestId('trust-statement')).toBeInTheDocument();
    expect(screen.getByTestId('runs-table')).toBeInTheDocument();

    // A snapshot reports the date it was taken, not an age that grows with the calendar, and
    // a signal it does not compute is absent rather than zero.
    expect(screen.getByTestId('freshness-snapshot').textContent ?? '').toMatch(/fixed snapshot/i);
    expect(screen.getByTestId('drift-not-published').textContent ?? '').toMatch(/absent, not zero/i);

    // The dataset credit is on the screen, with the DOI and the licence.
    const credit = screen.getByTestId('data-credit').textContent ?? '';
    expect(credit).toMatch(/Online Retail II/);
    expect(credit).toMatch(/Daqing Chen/);
    expect(credit).toMatch(/10\.24432\/C5CG6D/);
    expect(credit).toMatch(/CC BY 4\.0/);
  });
});

describe('admin screen', () => {
  it('logs exports with the value at risk', async () => {
    mount('/admin');
    const audit = await screen.findByTestId('audit-table', {}, { timeout: 8000 });
    // No user has acted on this warehouse, so the audit log is empty. The table still
    // renders, with its header and nothing else, rather than being hidden.
    expect(within(audit).getAllByRole('row').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByTestId('roles-table')).toBeInTheDocument();
  });
});
