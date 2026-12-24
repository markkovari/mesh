// k6 run -e URL=http://127.0.0.1:18001 -e OP=get|put|none [-e VUS=1] [-e OUT=file.json] bench.js
import http from "k6/http";

const url = __ENV.URL, op = __ENV.OP, value = "x".repeat(100);
const want = { get: 200, put: 204, none: 400 }[op];
export const options = {
  vus: Number(__ENV.VUS || 1), duration: __ENV.TIME || "2s", summaryTrendStats: ["med", "p(99)"],
  thresholds: { http_req_failed: ["rate==0"] },
};
http.setResponseCallback(http.expectedStatuses(want));
export function setup() { http.put(`${url}/bench-key`, value, { responseCallback: http.expectedStatuses(204) }); }
export default function () {
  if (op === "put") http.put(`${url}/bench-key`, value);
  else http.get(op === "get" ? `${url}/bench-key` : `${url}/`);
}
export function handleSummary({ metrics: m }) {
  const t = m.http_req_duration.values;
  const row = [op, options.vus, m.http_reqs.values.rate.toFixed(0), t.med.toFixed(3), t["p(99)"].toFixed(3), m.http_req_failed.values.passes].join(" ");
  return { [__ENV.OUT || "stdout"]: row + "\n" };
}
