export function amountError(value: string, units: number, allowNegative: boolean) {
  if (!/^-?\d{1,16}(?:\.\d{1,8})?$/.test(value))
    return 'Enter a plain decimal with up to 16 integer digits. Do not use commas or exponents.';
  if ((value.split('.')[1] ?? '').length > units)
    return 'This currency accepts at most ' + units + ' fractional digits.';
  if (!allowNegative && value.startsWith('-') && !/^-0+(?:\.0+)?$/.test(value))
    return 'A cash balance cannot be negative.';
  return '';
}
