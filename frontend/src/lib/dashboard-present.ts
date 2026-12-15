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

/** Sealed coverage reasons describe the original check, not today's imports. */
const coverageReasons:Record<string, readonly [string, 'check'|'imports']> = {
  PROVIDER_GAP: ['Bank evidence did not establish continuous coverage at this check.', 'check'],
  PROVIDER_REVIEW_REQUIRED: ['Bank evidence still required review when this check was recorded.', 'check'],
  PROVIDER_CORRECTION_PENDING: ['A bank correction was unresolved at this check.', 'check'],
  SOURCE_GAP: ['Part of the exact account interval lacked attested coverage.', 'check'],
  SOURCE_STALE: ['A declaration no longer matched its source when this check was made.', 'check'],
  SOURCE_UNRESOLVED: ['A statement was pending or still had unresolved rows.', 'imports'],
  INVALID_ROWS: ['The source contained invalid rows without a reviewed non-cash explanation.', 'imports'],
  DATE_ONLY_BOUNDARY: ['A date-only source could not establish coverage at this cutoff.', 'check'],
};
export function coverageReason(code:string): readonly [string,'check'|'imports'|null] {
  return Object.hasOwn(coverageReasons,code) ? coverageReasons[code] : ['Additional recorded coverage issue.',null];
}
