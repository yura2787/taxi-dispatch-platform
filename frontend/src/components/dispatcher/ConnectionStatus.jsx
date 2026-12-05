import { useDispatcherStore } from '../../store/dispatcherStore.js';
import './ConnectionStatus.css';

// What each connection status (ws/realtimeSocket.js) means to a person, the
// tone of its dot, and, for the ones that need it, what to do about it.
const STATES = {
  no_token: {
    tone: 'idle',
    text: 'Вхід не виконано',
    hint: "Вхід для диспетчерів з'явиться на етапі 2. Поки що машини на карті видно лише в режимі розробки.",
  },
  connecting: { tone: 'wait', text: 'Підключення…' },
  authenticating: { tone: 'wait', text: 'Підключення…' },
  live: { tone: 'ok', text: "На зв'язку" },
  reconnecting: { tone: 'wait', text: 'Перепідключення…' },
  unauthorized: {
    tone: 'bad',
    text: 'Сервер не прийняв вхід',
    hint: 'У режимі розробки перевірте, що realtime запущено з DEV_AUTH=1, і оновіть сторінку.',
  },
  failed: {
    tone: 'bad',
    text: "З'єднання розірвано",
    hint: "Сервер закрив з'єднання через помилку. Оновіть сторінку; якщо повториться, повідомте розробникам.",
  },
};

// Statuses in which the page is still trying to get its data back.
const RECONNECTING = new Set(['connecting', 'authenticating', 'reconnecting']);

/**
 * ConnectionStatus — whether the dispatcher's data is live, in words.
 *
 * One live region (role="status"), always in the page, so a screen reader
 * says what changed, and only when it changes: the state of the connection,
 * what to do about it when something is wrong, and that the data went stale
 * (which can happen while the connection still reads as live).
 *
 * The age of stale data ("Дані N с тому") changes every second, so the
 * visible banner sits outside the region and is never read out on its own.
 *
 * `ageMs` and `stale` come from useSnapshotAge(), which the page runs once
 * for this banner and for dimming the cars on the map.
 */
export default function ConnectionStatus({ ageMs, stale }) {
  const status = useDispatcherStore((state) => state.status);
  const { tone, text, hint } = STATES[status];

  return (
    <div className="conn">
      <div role="status">
        <p className="conn-state">
          <span className={`conn-dot conn-dot--${tone}`} aria-hidden="true" />
          {text}
        </p>
        {hint ? <p className="conn-hint">{hint}</p> : null}
        {stale ? <p className="conn-sr">Дані застаріли.</p> : null}
      </div>
      {stale ? (
        <p className="conn-stale">
          Дані {Math.floor(ageMs / 1000)} с тому
          {RECONNECTING.has(status) ? ' · перепідключення…' : null}
        </p>
      ) : null}
    </div>
  );
}
