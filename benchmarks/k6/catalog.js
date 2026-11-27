import http from 'k6/http';
import { check } from 'k6';
import { Trend } from 'k6/metrics';
import exec from 'k6/execution';

const base = __ENV.BASE_URL || 'http://api:8080';
const count = Number(__ENV.PRODUCTS || 1000000);
const rate = Number(__ENV.READ_RPS || 10000);
const writeRate = Number(__ENV.WRITE_RPS || 20);
const duration = __ENV.DURATION || '120s';
const pre = Number(__ENV.PREALLOCATED_VUS || 200);
const max = Number(__ENV.MAX_VUS || 1500);
const mode = __ENV.LOAD_MODE || 'arrival';
const search = __ENV.SEARCH === 'true';
const seed = Number(__ENV.SEED || 100);
const fresh = __ENV.FRESH_READS === 'true';
const tags = { baseline: __ENV.CASE || 'catalog' };
const readsMs = new Trend('read_duration', true);
const lookupMs = new Trend('lookup_duration', true);
const categoryMs = new Trend('category_duration', true);
const filteredMs = new Trend('filtered_duration', true);
const patchMs = new Trend('patch_duration', true);
const writeMs = new Trend('write_workflow_duration', true);

const reads = mode === 'closed'
  ? {executor: 'constant-vus', vus: pre, duration, exec: 'read'}
  : {executor: 'constant-arrival-rate', rate, timeUnit: '1s', preAllocatedVUs: pre, maxVUs: max, duration, exec: 'read'};
const writes = {executor: 'constant-arrival-rate', rate: writeRate, timeUnit: '1s',
  preAllocatedVUs: 12, maxVUs: 100, duration, exec: 'write'};
export const options = {
  scenarios: writeRate > 0 ? {reads, writes} : {reads},
  summaryTrendStats: ['min', 'med', 'p(95)', 'p(99)', 'max', 'count'],
  systemTags: ['name','method','status','scenario','error_code','expected_response'],
};

function hash(x) {
  x = Math.imul(x ^ (x >>> 16), 0x45d9f3b);
  x = Math.imul(x ^ (x >>> 16), 0x45d9f3b);
  return ((x ^ (x >>> 16)) >>> 0) / 4294967296;
}

export function read() {
  const t = exec.scenario.iterationInTest + seed;
  const bucket = hash(t);
  if (bucket < 0.60) {
    const fraction = hash(t + 17);
    const hot = hash(t + 29) < 0.8 ? Math.min(count, 10000) : count;
    const id = 1 + Math.floor(fraction * hot);
    recordRead(http.get(base + '/v1/products/' + id + (fresh ? '?fresh=true' : ''), {tags: {...tags, name: 'lookup'}}),
      lookupMs, 'lookup succeeded');
  } else if (bucket < 0.85) {
    const id = 9 + Math.floor(hash(t + 17) * (hash(t + 29) < 0.6 ? 24 : 120));
    recordRead(http.get(base + '/v1/categories/' + id + '/products?limit=20', {tags: {...tags, name: 'category'}}),
      categoryMs, 'list succeeded');
  } else {
    const brand = 1 + Math.floor(hash(t + 31) * 100);
    const path = search ? '/v1/search?q=wireless&attr.color=black' : '/v1/categories/9/products?limit=20';
    recordRead(http.get(base + path + '&brand_id=' + brand + '&in_stock=true&min_price=500&max_price=100000',
      {tags: {...tags, name: search ? 'search' : 'filtered_sql'}}), filteredMs, 'filter succeeded');
  }
}

function recordRead(response, trend, name) {
  readsMs.add(response.timings.duration);
  trend.add(response.timings.duration);
  check(response, {[name]: r => r.status === 200});
}

export function write() {
  const start = Date.now();
  const id = 1 + Math.floor(hash(exec.scenario.iterationInTest + seed) * count);
  const current = http.get(base + '/v1/products/' + id + '?fresh=true', {tags: {...tags, name: 'write_read'}});
  if (!check(current, {'version loaded': r => r.status === 200})) {
    writeMs.add(Date.now() - start);
    return;
  }
  const next = JSON.stringify({version: current.json('version'), price: current.json('price') + 1});
  const update = http.patch(base + '/v1/products/' + id, next, {
    headers: {'Content-Type': 'application/json'}, tags: {...tags, name: 'update'},
  });
  patchMs.add(update.timings.duration);
  writeMs.add(Date.now() - start);
  check(update, {'update succeeded': r => r.status === 200});
}

export function handleSummary(data) {
  const trend = data.metrics.http_req_duration?.values;
  return {
    stdout: JSON.stringify({http_req_duration: trend, ...Object.fromEntries(Object.entries(data.metrics)
      .filter(([key]) => key !== 'http_req_duration').map(([key, value]) => [key, value.values]))}, null, 2) + '\n',
  };
}
