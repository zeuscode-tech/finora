/** Display decisions only. Authoritative amounts, status and aggregation belong to Django. */
/** Link to a new authorized read, never pretend an HTML URL is a frozen snapshot. */
export function dashboardReportUrl(
  orgId: string, kind: 'cash-flow' | 'operating-result' | 'obligations',
  query: Record<string, string | string[]>, asOf: string,
): string {
  const search = new URLSearchParams();
  if (kind === 'obligations') {
    if (asOf) search.set('as_of', asOf);
  } else {
    for (const key of ['from', 'to_exclusive', 'account_id', 'bucket', 'display', 'comparison']) {
      const value = query[key];
      if (typeof value === 'string') search.set(key, value);
      else if (Array.isArray(value)) value.forEach((item) => search.append(key, item));
    }
  }
  const tail = search.toString();
  return '/o/' + encodeURIComponent(orgId) + '/reports/' + kind + (tail ? '?' + tail : '');
}

export function localInstant(value: string, zone: string): string {
  const time = new Date(value);
  if (Number.isNaN(time.valueOf())) return 'Time unavailable';
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: zone, day: '2-digit', month: 'short', year: 'numeric',
      hour: '2-digit', minute: '2-digit', hour12: false, timeZoneName: 'shortOffset',
    }).format(time);
  } catch {
    // An unsupported display zone never changes the report window. Keep the exact instant.
    return time.toISOString();
  }
}

const operatingKinds: Record<string, string> = {
  operating_revenue: 'Revenue', operating_expense: 'Expense',
  refund_revenue: 'Customer refund', refund_expense: 'Supplier refund',
};
export function operatingLabel(kind: string): string | null {
  return Object.hasOwn(operatingKinds, kind) ? operatingKinds[kind] : null;
}
