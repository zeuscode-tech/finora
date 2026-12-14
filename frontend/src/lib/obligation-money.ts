/** Independent exact magnitudes. No binary conversion and no implicit rounding of inputs. */
export function positiveMinor(raw: string, units: number) {
  if (!Number.isInteger(units) || units < 0 || units > 8)
    throw Error('Choose an enabled currency.');
  if (!/^\d{1,16}(?:\.\d{1,8})?$/.test(raw))
    throw Error(
      'Enter a positive plain decimal with at most 16 integer digits; no sign, commas or exponents.',
    );
  const [integer, fraction = ''] = raw.split('.');
  if (fraction.length > units)
    throw Error(
      'This currency accepts at most ' + units + ' fractional digits.',
    );
  const n = BigInt(integer + fraction.padEnd(units, '0'));
  if (n <= 0n) throw Error('The amount must be greater than zero.');
  return n;
}
/** Normalize a trusted server amount first. APIs may serialize trailing fixed-scale zeroes. */
export function nativeDisplay(raw: string, units: number) {
  if (
    !/^-?\d+(?:\.\d+)?$/.test(raw) ||
    !Number.isInteger(units) ||
    units < 0 ||
    units > 8
  )
    throw Error('Invalid stored amount.');
  const [integer, fraction = ''] = raw.split('.');
  if (/[1-9]/.test(fraction.slice(units)))
    throw Error('Unexpected stored minor-unit precision.');
  return (
    integer + (units ? '.' + fraction.slice(0, units).padEnd(units, '0') : '')
  );
}
export function withinCapacity(raw: string, available: string, units: number) {
  const value = positiveMinor(raw, units);
  const capacity = nativeDisplay(available, units);
  if (capacity.startsWith('-') || value > BigInt(capacity.replace('.', '')))
    throw Error('Amount exceeds available capacity.');
  return value;
}
