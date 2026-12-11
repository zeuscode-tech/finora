export function formatCurrencyDecimal(value: string, currency: string, locale = 'en-US'): string {
  if (!/^-?\d+(\.\d+)?$/.test(value)) throw new Error('Invalid decimal string');
  // Display only; financial arithmetic belongs to the Decimal-based backend.
  const [integer, fraction = ''] = value.replace('-', '').split('.');
  const signed = value.startsWith('-') ? '−' : '';
  const grouped = BigInt(integer).toLocaleString(locale);
  return `${signed}${currency} ${grouped}${fraction ? '.' + fraction : ''}`;
}
export function formatDate(date: string, locale = 'en-US'): string {
  return new Intl.DateTimeFormat(locale, {year:'numeric',month:'short',day:'numeric',timeZone:'UTC'}).format(new Date(`${date}T12:00:00Z`));
}
