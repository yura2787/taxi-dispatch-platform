import CarsLayer from '../components/dispatcher/CarsLayer.jsx';
import DispatcherMap from '../components/dispatcher/DispatcherMap.jsx';
import Legend from '../components/dispatcher/Legend.jsx';
import StatsPanel from '../components/dispatcher/StatsPanel.jsx';
import { useDispatcherFeed } from '../hooks/useDispatcherFeed.js';
import { useDispatcherStore } from '../store/dispatcherStore.js';
import './DispatcherPage.css';

/**
 * DispatcherPage — the live city at /dispatcher: a full-screen map with every
 * driver on duty and a panel with what the dispatcher needs to know.
 *
 * The page keeps the snapshot feed open while it is mounted. Without a token
 * (any build but the dev one, until login arrives in stage 2) no socket is
 * opened and the page says why.
 */
export default function DispatcherPage() {
  // The motion engine: the cars layer reads it on every frame, outside React.
  const motion = useDispatcherFeed();
  const noToken = useDispatcherStore((state) => state.status === 'no_token');

  return (
    <main className="dp">
      <DispatcherMap>
        <CarsLayer motion={motion} />
      </DispatcherMap>

      {/* Focusable: on a short screen the panel scrolls inside (see the
          CSS), and the keyboard must be able to scroll it too. */}
      <section className="dp-panel" aria-labelledby="dp-title" tabIndex={0}>
        <h1 id="dp-title" className="dp-t">
          Диспетчерська
        </h1>
        {noToken ? (
          <p className="dp-note">
            Вхід для диспетчерів з&apos;явиться на етапі 2. Поки що машини на
            карті видно лише в режимі розробки.
          </p>
        ) : null}
        <StatsPanel />
        <Legend />
      </section>
    </main>
  );
}
