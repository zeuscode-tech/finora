/** Billing prices are server-supplied integer minor units, never ledger money. */
export function formatTestCents(cents: number | null | undefined, currency: string): string {
  if (cents == null || !Number.isSafeInteger(cents) || cents < 0 || !/^[A-Z]{3}$/.test(currency)) {
    return 'Amount unavailable';
  }
  const whole = Math.floor(cents / 100);
  const fraction = String(cents % 100).padStart(2, '0');
  return `${currency} ${whole}.${fraction}`;
}

export function formatUtcDeadline(value: string | null | undefined): string {
  if (!value) return 'Deadline unavailable';
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? 'Deadline unavailable'
    : date.toISOString().replace('T', ' ').replace('.000Z', ' UTC');
}
