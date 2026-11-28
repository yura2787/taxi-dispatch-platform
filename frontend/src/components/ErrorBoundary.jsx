import { Link, isRouteErrorResponse, useRouteError } from 'react-router-dom';
import './ErrorBoundary.css';

// One line about what was thrown, or '' when there is nothing to show
// (`throw undefined` must not print the word "undefined").
function describeError(error) {
  if (isRouteErrorResponse(error)) {
    return `${error.status} ${error.statusText}`.trim();
  }
  if (error instanceof Error) {
    return error.message || error.name;
  }
  return error == null ? '' : String(error);
}

/**
 * ErrorBoundary — the router's errorElement: the last line of defence against
 * a blank screen when a route crashes while rendering or loading.
 *
 * Deliberately standalone (no shared layout): the layout itself may be what
 * broke. The router stays alive, so "На головну" recovers without a reload.
 * Error details are shown in development only, never to users in production.
 */
export default function ErrorBoundary() {
  const detail = describeError(useRouteError());

  return (
    <main className="eb">
      <div className="eb-card">
        <p className="eb-mark" aria-hidden="true">
          !
        </p>
        <h1 className="eb-t">Щось пішло не так</h1>
        <p className="eb-s">
          Сторінка завершилася з помилкою на нашому боці. Зазвичай допомагає
          перезавантаження. Якщо ні, спробуйте ще раз за хвилину.
        </p>

        {import.meta.env.DEV && detail && (
          <pre className="eb-dev">{detail}</pre>
        )}

        <div className="eb-cta">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => window.location.reload()}
          >
            Перезавантажити
          </button>
          <Link className="btn" to="/">
            На головну
          </Link>
        </div>
      </div>
    </main>
  );
}
