// Legend: what each car marker on the map means, in words as well as shapes.
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import Legend from './Legend.jsx';

describe('Legend', () => {
  it('is a titled group, so a screen reader can find it', () => {
    render(<Legend />);

    expect(
      screen.getByRole('group', { name: 'Позначення' })
    ).toBeInTheDocument();
  });

  it('names every kind of car marker', () => {
    render(<Legend />);

    const labels = screen
      .getAllByRole('listitem')
      .map((item) => item.textContent);
    expect(labels).toEqual([
      'Вільна',
      'Пропозиція замовлення',
      'У поїздці',
      "Немає зв'язку",
    ]);
  });

  it('draws each mark with the same classes as the map markers', () => {
    const { container } = render(<Legend />);

    // The marks are pictures, hidden from screen readers: found by class.
    const marks = [...container.querySelectorAll('.legend-mark')];
    expect(marks.map((mark) => mark.className)).toEqual([
      expect.stringContaining('car--available'),
      expect.stringContaining('car--offered'),
      expect.stringContaining('car--on-trip'),
      expect.stringContaining('car--offline'),
    ]);
    for (const mark of marks) {
      expect(mark).toHaveAttribute('aria-hidden', 'true');
      expect(mark.querySelector('.car__svg')).not.toBeNull();
    }
  });

  it('shows the heading arrow on one mark, the one the note explains', () => {
    const { container } = render(<Legend />);

    const marks = [...container.querySelectorAll('.legend-mark')];
    const withArrow = marks.filter(
      (mark) => !mark.classList.contains('car--no-heading')
    );
    expect(withArrow).toEqual([marks[0]]);
    expect(screen.getByText(/Стрілка/)).toHaveTextContent(/пунктирна/);
  });
});
