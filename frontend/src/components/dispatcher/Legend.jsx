import { CAR_MARKUP } from './carIcon.js';
import './Legend.css';

// Every kind of car marker, by the classes the map gives it. "No connection"
// is shown on a free car; on the map it keeps whatever shape its status has.
// The first mark carries the heading arrow, which the note below explains;
// the others leave it out to keep the shapes plain.
const ITEMS = [
  { classes: 'car--available', label: 'Вільна' },
  {
    classes: 'car--offered car--no-heading',
    label: 'Пропозиція замовлення',
  },
  { classes: 'car--on-trip car--no-heading', label: 'У поїздці' },
  {
    classes: 'car--available car--offline car--no-heading',
    label: "Немає зв'язку",
  },
];

// The marker markup is a fixed string from carIcon.js, never data, so
// rendering it as HTML is safe; it keeps the legend's shapes identical to
// the map's.
const MARK = { __html: CAR_MARKUP };

/**
 * Legend — what the car markers on the map mean. Each status has a shape as
 * well as a colour, and is named here in words, so it never rests on colour
 * alone.
 */
export default function Legend() {
  return (
    // A group, not another landmark: it already sits inside the panel's one.
    <div className="legend" role="group" aria-labelledby="legend-title">
      <h2 id="legend-title" className="legend-t">
        Позначення
      </h2>
      <ul className="legend-list">
        {ITEMS.map(({ classes, label }) => (
          <li key={label} className="legend-item">
            <span
              className={`car legend-mark ${classes}`}
              aria-hidden="true"
              dangerouslySetInnerHTML={MARK}
            />
            {label}
          </li>
        ))}
      </ul>
      <p className="legend-note">
        Стрілка біля позначки показує, куди їде машина. Сіра пунктирна —
        зв&apos;язок обірвався, форма лишається за статусом.
      </p>
    </div>
  );
}
