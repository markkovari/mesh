// Driven by build/e2e apps: APPS=a0,a1,.. SIZE=bytes OP=get|put VUS TIME BASE=host:port
import http from "k6/http";

const { OP, BASE } = __ENV, apps = __ENV.APPS.split(","), size = Number(__ENV.SIZE), body = "x".repeat(size);
const want = OP === "get" ? 200 : 204;
const url = key => `http://${BASE}/${key}`;
// One connection per client however many apps there are: the app is only named in the header.
const to = i => ({ Host: `${apps[i % apps.length]}.localhost` });
export const options = {
  vus: Number(__ENV.VUS), duration: __ENV.TIME, discardResponseBodies: true,
  summaryTrendStats: ["med", "p(99)"], setupTimeout: "20s",
};
http.setResponseCallback(http.expectedStatuses(want));
export function setup() {
  const r = http.put(url(`get-${size}`), body, { headers: to(0), responseCallback: http.expectedStatuses(204) });
  if (r.status !== 204) throw new Error(`setup: ${r.status}`);
}
export default function () {
  const params = { headers: to(__VU + __ITER), tags: { name: OP }, timeout: "10s" };
  if (OP === "put") http.put(url(`put-${__VU}`), body, params);
  else http.get(url(`get-${size}`), params);
}
export function handleSummary({ metrics: m }) {
  // http_reqs also counts the one setup request.
  const t = m.http_req_duration.values, f = m.http_req_failed.values;
  return { stdout: JSON.stringify({ rps: m.iterations.values.rate, med: t.med, p99: t["p(99)"], failed: f.passes, total: f.passes + f.fails }) };
}
