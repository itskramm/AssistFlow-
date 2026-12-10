import assert from 'node:assert/strict';
import test from 'node:test';
import { isAuthenticationFailure } from '../src/chatFailures.js';

test('Firebase authentication errors are not treated as offline connectivity', () => {
  assert.equal(isAuthenticationFailure({ code: 'auth/network-request-failed' }), true);
  assert.equal(isAuthenticationFailure({ code: 'auth/user-token-expired' }), true);
});

test('authorization HTTP responses are classified as authentication failures', () => {
  assert.equal(isAuthenticationFailure({ status: 401 }), true);
  assert.equal(isAuthenticationFailure({ status: 403 }), true);
});

test('backend and transport failures remain eligible for offline fallback', () => {
  assert.equal(isAuthenticationFailure(new TypeError('Failed to fetch')), false);
  assert.equal(isAuthenticationFailure({ status: 503 }), false);
});
