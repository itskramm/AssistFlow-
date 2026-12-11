import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveApiBaseUrl } from '../src/apiBase.js';

test('local development can target the configured backend', () => {
  assert.equal(resolveApiBaseUrl(true, 'http://127.0.0.1:8000/'), 'http://127.0.0.1:8000');
});

test('production always uses the same-origin Vercel API proxy', () => {
  assert.equal(resolveApiBaseUrl(false, 'https://assistflow-backend-ctbq.onrender.com'), '');
});
