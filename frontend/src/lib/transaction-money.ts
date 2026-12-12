/** User input remains a string; temporary bigint counters are always in the selected account's minor units. */
export function minor(value: string, units: number): bigint {
  if (!/^-?\d{1,16}(?:\.\d{1,8})?$/.test(value)) throw Error('Enter a plain decimal amount.');
  const neg = value.startsWith('-');
  const [whole, part = ''] = value.replace('-', '').split('.');
  if (part.length > units) throw Error('This currency allows ' + units + ' fractional digits.');
  const n = BigInt(whole + part.padEnd(units, '0'));
  return neg ? -n : n;
}
export function decimal(n: bigint, units: number): string {
  const d = (n < 0n ? -n : n).toString().padStart(units + 1, '0');
  return (n < 0n ? '-' : '') + (units ? d.slice(0, -units) + '.' + d.slice(-units) : d);
}
export function allocationPreview(total: string, parts: string[], units: number) {
  const target = minor(total, units),
    values = parts.map((p) => minor(p, units));
  if (values.some((x) => x === 0n || x < 0n !== target < 0n))
    throw Error('Each allocation must be nonzero and have the movement sign.');
  const used = values.reduce((a, b) => a + b, 0n);
  return {
    allocated: decimal(used, units),
    remaining: decimal(target - used, units),
    complete: used === target,
  };
}
