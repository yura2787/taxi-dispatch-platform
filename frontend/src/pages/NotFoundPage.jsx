import { Link } from 'react-router-dom';
import './NotFoundPage.css';

/**
 * NotFoundPage — the catch-all for a URL no route matches, with a way back
 * to the home page instead of a dead end.
 */
export default function NotFoundPage() {
  return (
    <main className="nf">
      <p className="nf-code" aria-hidden="true">
        404
      </p>
      <h1 className="nf-t">Сторінку не знайдено</h1>
      <p className="nf-s">
        Такої сторінки немає, або посилання застаріло. Перевірте адресу чи
        поверніться на головну.
      </p>

      <div className="nf-cta">
        <Link className="btn btn-primary" to="/">
          На головну
        </Link>
      </div>
    </main>
  );
}
