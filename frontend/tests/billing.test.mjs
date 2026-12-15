import test from 'node:test';
import assert from 'node:assert/strict';
import {formatTestCents, formatUtcDeadline} from '../src/lib/billing-format.ts';

test('illustrative plan cents are exact integer minor units', () => {
  assert.equal(formatTestCents(2900, 'USD'), 'USD 29.00');
  assert.equal(formatTestCents(5900, 'USD'), 'USD 59.00');
  assert.equal(formatTestCents(11900, 'USD'), 'USD 119.00');
  assert.equal(formatTestCents(1, 'USD'), 'USD 0.01');
});

test('unknown or unsafe invoice values never display a zero charge', () => {
  for (const value of [null, undefined, NaN, Infinity, -1, 1.5, Number.MAX_SAFE_INTEGER + 1]) {
    assert.equal(formatTestCents(value, 'USD'), 'Amount unavailable');
  }
  assert.equal(formatTestCents(2900, 'usd'), 'Amount unavailable');
});

test('trial deadline is displayed at the exact UTC boundary', () => {
  assert.equal(formatUtcDeadline('2026-12-15T00:00:00Z'), '2026-12-15 00:00:00 UTC');
  assert.equal(formatUtcDeadline('2026-12-15T06:00:00+06:00'), '2026-12-15 00:00:00 UTC');
  assert.equal(formatUtcDeadline(null), 'Deadline unavailable');
  assert.equal(formatUtcDeadline('invalid'), 'Deadline unavailable');
});
