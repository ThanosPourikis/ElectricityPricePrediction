// The market series of any stretch of days, from the month files. Only the months that a range
// needs are loaded.
import { load, loadLive, loadMonth, type Day, type Loaded, type SeriesMap } from "../data.ts";
import { DAILY_MODEL, delivery, joined, liveDays, monthsBetween, wholeMonths, type Dates } from "../logic.ts";

export interface Stretch {
  /** The quarter-hours of the whole months that hold the range. */
  at: number[];
  series: SeriesMap;
  /** What could not be loaded. */
  messages: string[];
}

export interface Market {
  /** The first and last delivery day with data. */
  days: Dates;
  read: (days: Dates) => Promise<Stretch>;
}

export async function market(): Promise<Loaded<Market>> {
  const index = await load("market-months");
  if (!index.ok) return index;
  const { months } = index.data;
  const read = async (days: Dates): Promise<Stretch> => {
    const loaded = await Promise.all(monthsBetween(months, days).map(loadMonth));
    return {
      ...joined(loaded.flatMap((month) => (month.ok ? [month.data] : []))),
      messages: loaded.flatMap((month) => (month.ok ? [] : [month.message])),
    };
  };
  const [first, newest] = [months[0], months.at(-1)];
  if (first === undefined || newest === undefined) {
    return { ok: false, absent: true, message: "No market data has been published yet." };
  }
  const end = await loadMonth(newest);
  if (!end.ok) return end;
  const last = end.data.ts.at(-1);
  return {
    ok: true,
    data: { days: [`${first}-01`, last === undefined ? `${newest}-01` : delivery(Date.parse(last)).day], read },
  };
}

/** Only the quarter-hours of the days of a range. */
export function clip({ at, series, messages }: Stretch, [from, to]: Dates): Stretch {
  const keep = at.map((ms) => {
    const { day } = delivery(ms);
    return day >= from && day <= to;
  });
  const clipped: SeriesMap = {};
  for (const [id, found] of Object.entries(series)) {
    if (found) clipped[id] = { ...found, values: found.values.filter((_, i) => keep[i]) };
  }
  return { at: at.filter((_, i) => keep[i]), series: clipped, messages };
}

/** The whole months of a range, cut to the days that have data. */
export const monthsOf = (range: Dates, [first, last]: Dates): Dates => {
  const [from, to] = wholeMonths(range);
  return [from < first ? first : from, to > last ? last : to];
};

/** Every stored day of the forecasts of the daily run, where market prices are not shown. */
export async function storedDays(): Promise<Day[]> {
  const index = await load("live-index");
  const years = index.ok ? (index.data.models[DAILY_MODEL]?.years ?? []) : [];
  const files = await Promise.all(years.map((year) => loadLive(DAILY_MODEL, year)));
  return liveDays(
    files.flatMap((f) => (f.ok ? [f.data] : [])),
    ["0000", "9999"],
  );
}
