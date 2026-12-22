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

// Before the first snapshot: no data, so no age.
function renderFirstConnection() {
  return render(<ConnectionStatus ageMs={null} stale={false} />);
}

// After snapshots came in: the data has an age, fresh or not.
function renderWithData({ ageMs = 1000, stale = false } = {}) {
  return render(<ConnectionStatus ageMs={ageMs} stale={stale} />);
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
    renderFirstConnection();

    setStatus(status);

    expect(screen.getByRole('status')).toHaveTextContent(text);
  });

  it.each(['connecting', 'authenticating'])(
    'says it is reconnecting while %s again after data had come in',
    (status) => {
      renderWithData();

      setStatus(status);

      // Each new attempt goes through these states; for the dispatcher it is
      // all one outage, not a first connection.
      expect(screen.getByRole('status')).toHaveTextContent('Перепідключення…');
    }
  );

  it('says the same thing for the whole outage, so a screen reader hears it once', () => {
    renderWithData();
    const said = [];

    // One outage: every reconnect attempt goes round these states.
    for (const status of [
      'reconnecting',
      'connecting',
      'authenticating',
      'reconnecting',
      'connecting',
    ]) {
      setStatus(status);
      said.push(screen.getByRole('status').textContent);
    }

    expect(new Set(said)).toEqual(new Set(['Перепідключення…']));
  });

  it('still says connecting on the very first connection', () => {
    renderFirstConnection();

    setStatus('connecting');

    expect(screen.getByRole('status')).toHaveTextContent('Підключення…');
    expect(screen.getByRole('status')).not.toHaveTextContent(
      'Перепідключення…'
    );
  });

  it.each([
    ['live', "На зв'язку"],
    ['unauthorized', 'Сервер не прийняв вхід'],
    ['failed', "З'єднання розірвано"],
  ])('keeps saying %s as it is once data had come in', (status, text) => {
    renderWithData();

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
      renderFirstConnection();

      setStatus(status);

      // Announced with the status: hearing only "failed" says nothing about
      // what to do next.
      expect(screen.getByRole('status')).toHaveTextContent(hint);
    }
  );

  it('gives no advice while things are fine', () => {
    renderFirstConnection();

    setStatus('live');

    expect(screen.queryByText(/Оновіть|DEV_AUTH|етапі 2/)).toBeNull();
  });

  it('says how old the data is once it went stale', () => {
    setStatus('live');

    render(<ConnectionStatus ageMs={7400} stale />);

    expect(screen.getByText('Дані 7 с тому')).toBeInTheDocument();
  });

  it.each(['reconnecting', 'connecting', 'authenticating'])(
    'adds that the page is reconnecting while %s',
    (status) => {
      setStatus(status);

      render(<ConnectionStatus ageMs={12000} stale />);

      expect(
        screen.getByText('Дані 12 с тому · перепідключення…')
      ).toBeInTheDocument();
    }
  );

  it('shows no age while the data is fresh', () => {
    setStatus('live');

    renderWithData();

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

    renderWithData();

    expect(screen.getByRole('status')).not.toHaveTextContent(/застаріли/);
  });
});
