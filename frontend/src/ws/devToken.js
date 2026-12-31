// Where the realtime sockets get their token until login exists (stage 2).
//
// The realtime server accepts unsigned dev tokens ("dev:<role>:<id>") only
// with DEV_AUTH=1, which only the dev docker-compose sets; anyone with the
// format can be anyone. So the token exists only in the dev build:
// import.meta.env.DEV is replaced with false in `vite build`, the branch is
// dropped as dead code, and the string never reaches the production bundle
// (checked with `grep -r "dev:admin" frontend/dist`). The literal stays inside
// the branch on purpose: a named constant outside it would only go away if
// the bundler also dropped the unused constant.
// Without a token the pages do not open a socket at all.
//
// Stage 2 replaces only this module: getToken() returns the JWT of the user
// who logged in. The token always goes in the first (auth) message of the
// socket, never in the URL, where it would end up in server logs.

/** The token for the realtime sockets, or null when there is none. */
export function getToken() {
  // Admin 1: the dispatcher map is for dispatchers and admins (4403 for any
  // other role).
  return import.meta.env.DEV ? 'dev:admin:1' : null;
}
