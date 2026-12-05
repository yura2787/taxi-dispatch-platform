// ConnectionStatus: whether the dispatcher's data is live, in words, and how
// old it is once it went stale. The status comes from the dispatcher store;
// the age is given by the page (useSnapshotAge).
import { beforeEach, describe, it, expect } from 'vitest';
import { act, render, screen } from '@testing-library/react';

import { useDispatcherStore } from '../../store/dispatcherStore.js';
import ConnectionStatus from './ConnectionStatus.jsx';

function setStatus(status) {
  act(() => useDispatcherStore.getState().setStatus(status));
}

function renderFresh() {
  return render(<ConnectionStatus ageMs={1000} stale={false} />);
}

describe('ConnectionStatus', () => {
  beforeEach(() => {
    useDispatcherStore.getState().reset();
  });

  it.each([
    ['connecting', 'Підключення…'],
    ['authenticating', 'Підключення…'],
    ['live', "На зв'язку"],
    ['reconnecting', 'Перепідключення…'],
    ['unauthorized', 'Сервер не прийняв вхід'],
    ['failed', "З'єднання розірвано"],
    ['no_token', 'Вхід не виконано'],
  ])('says %s in words, as the status', (status, text) => {
    renderFresh();

    setStatus(status);

    expect(screen.getByRole('status')).toHaveTextContent(text);
  });

  it.each([
    ['no_token', /етапі 2/],
    ['unauthorized', /DEV_AUTH=1/],
    ['failed', /Оновіть сторінку/],
  ])(
    'tells what to do when the status is %s, in the live region',
    (status, hint) => {
      renderFresh();

      setStatus(status);

      // Announced with the status: hearing only "failed" says nothing about
      // what to do next.
      expect(screen.getByRole('status')).toHaveTextContent(hint);
    }
  );

  it('gives no advice while things are fine', () => {
    renderFresh();

    setStatus('live');

    expect(screen.queryByText(/Оновіть|DEV_AUTH|етапі 2/)).toBeNull();
  });

  it('says how old the data is once it went stale', () => {
    setStatus('live');

    render(<ConnectionStatus ageMs={7400} stale />);

    expect(screen.getByText('Дані 7 с тому')).toBeInTheDocument();
  });

  it('adds that the page is reconnecting when it is', () => {
    setStatus('reconnecting');

    render(<ConnectionStatus ageMs={12000} stale />);

    expect(
      screen.getByText('Дані 12 с тому · перепідключення…')
    ).toBeInTheDocument();
  });

  it('shows no age while the data is fresh', () => {
    setStatus('live');

    renderFresh();

    expect(screen.queryByText(/с тому/)).toBeNull();
  });

  it('announces that the data went stale, without the ticking seconds', () => {
    setStatus('live');

    render(<ConnectionStatus ageMs={9000} stale />);

    // Stale data while the connection still reads as live is exactly what a
    // screen reader user must hear; the age changes every second and must
    // not be read out each time.
    const region = screen.getByRole('status');
    expect(region).toHaveTextContent('Дані застаріли.');
    expect(region).not.toHaveTextContent(/с тому/);
  });

  it('says nothing about stale data while it is fresh', () => {
    setStatus('live');

    renderFresh();

    expect(screen.getByRole('status')).not.toHaveTextContent(/застаріли/);
  });
});
