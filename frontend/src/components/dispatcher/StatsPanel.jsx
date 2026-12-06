import { useDispatcherStore } from '../../store/dispatcherStore.js';
import './StatsPanel.css';

// What each counter means, in the order the dispatcher reads them. Searching
// and in progress stay 0 until trips arrive (stage 3); the contract already
// has them.
const COUNTERS = [
  { key: 'online', label: 'Онлайн' },
  { key: 'available', label: 'Вільні' },
  { key: 'searching', label: 'Пошук' },
  { key: 'inProgress', label: 'У дорозі' },
];

/**
 * StatsPanel — the four counters of the city: drivers online, free ones,
 * orders looking for a driver, trips under way.
 *
 * A description list, so a screen reader reads each number with its name.
 * No live region: the numbers change every 2 s, and announcing them would
 * drown out everything else.
 */
export default function StatsPanel() {
  const stats = useDispatcherStore((state) => state.stats);

  return (
    <dl className="stats">
      {COUNTERS.map(({ key, label }) => (
        <div key={key} className="stats-item">
          <dt className="stats-label">{label}</dt>
          <dd className="stats-value">{stats[key]}</dd>
        </div>
      ))}
    </dl>
  );
}
