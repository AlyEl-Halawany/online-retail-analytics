import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { Table, type Column } from '../Table/Table';

interface Row {
  id: string;
  name: string;
  value: number;
}

const rows: Row[] = [
  { id: 'a', name: 'Alpha', value: 3 },
  { id: 'b', name: 'Bravo', value: 2 },
  { id: 'c', name: 'Charlie', value: 1 },
];

const columns: Column<Row>[] = [
  { key: 'name', label: 'Name', render: (row) => row.name },
  { key: 'value', label: 'Value', numeric: true, render: (row) => String(row.value) },
];

describe('Table keyboard navigation', () => {
  const setup = () => {
    const onActivate = vi.fn();
    render(
      <Table
        columns={columns}
        rows={rows}
        getRowId={(row) => row.id}
        rowTestId={(row) => `row-${row.id}`}
        caption="Test rows"
        onActivate={onActivate}
        testId="table"
      />,
    );
    return { onActivate };
  };

  it('exposes grid semantics with a caption and a row count', () => {
    setup();
    const grid = screen.getByRole('grid');
    expect(grid).toHaveAttribute('aria-rowcount', '4');
    expect(grid).toHaveAttribute('aria-colcount', '2');
    expect(screen.getByText('Test rows')).toBeInTheDocument();
  });

  it('moves focus with the arrow keys and stops at the ends', async () => {
    setup();
    const user = userEvent.setup();
    const first = screen.getByTestId('row-a');
    first.focus();
    expect(first).toHaveFocus();

    await user.keyboard('{ArrowDown}');
    expect(screen.getByTestId('row-b')).toHaveFocus();

    await user.keyboard('{ArrowUp}');
    expect(screen.getByTestId('row-a')).toHaveFocus();

    await user.keyboard('{ArrowUp}');
    expect(screen.getByTestId('row-a')).toHaveFocus();

    await user.keyboard('{End}');
    expect(screen.getByTestId('row-c')).toHaveFocus();

    await user.keyboard('{Home}');
    expect(screen.getByTestId('row-a')).toHaveFocus();
  });

  it('activates the focused row with Enter and with Space', async () => {
    const { onActivate } = setup();
    const user = userEvent.setup();
    screen.getByTestId('row-a').focus();
    await user.keyboard('{ArrowDown}');
    await user.keyboard('{Enter}');
    expect(onActivate).toHaveBeenLastCalledWith(rows[1]);
    await user.keyboard(' ');
    expect(onActivate).toHaveBeenLastCalledWith(rows[1]);
  });

  it('keeps exactly one row in the tab order', () => {
    setup();
    const focusable = rows.filter((row) => screen.getByTestId(`row-${row.id}`).tabIndex === 0);
    expect(focusable).toHaveLength(1);
  });
});
