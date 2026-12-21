// Pages Function: proxy /api/* to the Homebar FastAPI Worker so the whole app is served
// from one origin (https://homebar-8d5.pages.dev). FastAPI + D1 stay on the Worker.
const API_ORIGIN = "https://homebar.priceguess.workers.dev";

export async function onRequest(context) {
  const url = new URL(context.request.url);
  const target = new URL(url.pathname + url.search, API_ORIGIN);
  return fetch(new Request(target.toString(), context.request));
}
