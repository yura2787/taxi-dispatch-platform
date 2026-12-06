import CarsLayer from '../components/dispatcher/CarsLayer.jsx';
import ConnectionStatus from '../components/dispatcher/ConnectionStatus.jsx';
import DispatcherMap from '../components/dispatcher/DispatcherMap.jsx';
import Legend from '../components/dispatcher/Legend.jsx';
import StatsPanel from '../components/dispatcher/StatsPanel.jsx';
import { useDispatcherFeed } from '../hooks/useDispatcherFeed.js';
import { useSnapshotAge } from '../hooks/useSnapshotAge.js';
import './DispatcherPage.css';

/**
 * DispatcherPage — the live city at /dispatcher: a full-screen map with every
 * driver on duty and a panel with what the dispatcher needs to know.
 *
 * The page keeps the snapshot feed open while it is mounted. Without a token
 * (any build but the dev one, until login arrives in stage 2) no socket is
 * opened and the connection status says why.
 */
export default function DispatcherPage() {
  // The motion engine: the cars layer reads it on every frame, outside React.
  const motion = useDispatcherFeed();
  // One clock for both places that care how old the data is: the banner in
  // the panel and the dimmed cars on the map.
  const { ageMs, stale } = useSnapshotAge();

  return (
    <main className="dp">
      <DispatcherMap stale={stale}>
        <CarsLayer motion={motion} />
      </DispatcherMap>

      {/* Focusable: on a short screen the panel scrolls inside (see the
          CSS), and the keyboard must be able to scroll it too. */}
      <section className="dp-panel" aria-labelledby="dp-title" tabIndex={0}>
        <h1 id="dp-title" className="dp-t">
          Диспетчерська
        </h1>
        <ConnectionStatus ageMs={ageMs} stale={stale} />
        <StatsPanel />
        <Legend />
      </section>
    </main>
  );
}
