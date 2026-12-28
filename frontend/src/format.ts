// Numbers as text. A real minus sign, and never "-0.0".
const formats = [0, 1, 2].map(
  (digits) =>
    new Intl.NumberFormat("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits }),
);

export function number(value: number | null | undefined, digits: 0 | 1 | 2 = 0): string {
  if (value === null || value === undefined) return "no data";
  const text = formats[digits]?.format(value) ?? "";
  return /[1-9]/.test(text) ? text.replace("-", "\u2212") : text.replace("-", "");
}

/** EUR/MWh, as the market publishes it. */
export const price = (value: number | null | undefined): string => number(value, 1);

/** Cents per kWh: 100 EUR/MWh is 10 cents per kWh. */
export const cents = (eurPerMwh: number): string => number(eurPerMwh / 10, 1);

const UNITS: Partial<Record<string, string>> = { degC: "\u00b0C", "W/m2": "W/m\u00b2" };
export const unitName = (unit: string): string => UNITS[unit] ?? unit;
