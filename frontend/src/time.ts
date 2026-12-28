// Times and days. The page speaks Athens time; a delivery day is a Brussels day, which starts at
// 01:00 in Athens.
export const QUARTER_MS = 15 * 60 * 1000;
export const HOUR_MS = 4 * QUARTER_MS;
export const DAY_MS = 24 * HOUR_MS;

const athens = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Athens", hourCycle: "h23", ...options });
const calendar = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", ...options });

const timeFormat = athens({ hour: "2-digit", minute: "2-digit" });
// The offset tells the two 03:00 hours of the autumn clock change apart.
const zonedTimeFormat = athens({ hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset" });
const momentFormat = athens({ day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const stampFormat = athens({
  weekday: "short",
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});
const fullDay = calendar({ weekday: "long", day: "numeric", month: "long" });
const shortDay = calendar({ day: "numeric", month: "short" });
const longDay = calendar({ weekday: "short", day: "numeric", month: "short", year: "numeric" });
const weekday = calendar({ weekday: "short" });
const month = calendar({ month: "short", year: "numeric" });

export const athensTime = (at: number | string): string => timeFormat.format(new Date(at));
export const athensZonedTime = (ms: number): string => zonedTimeFormat.format(ms);
export const athensMoment = (iso: string): string => momentFormat.format(Date.parse(iso));

/** A calendar day (YYYY-MM-DD) as a UTC instant, so that no time zone shifts it. */
export const atUtc = (day: string): number => Date.parse(`${day}T00:00:00Z`);
export const dayName = (day: string): string => fullDay.format(atUtc(day));
export const dayShort = (day: string): string => shortDay.format(atUtc(day));
export const dayLong = (day: string): string => longDay.format(atUtc(day));
export const dayWeekday = (day: string): string => weekday.format(atUtc(day));
export const monthName = (day: string): string => month.format(atUtc(`${day.slice(0, 7)}-01`));

const dateIn = (timeZone: string, at: number): string =>
  new Intl.DateTimeFormat("en-CA", { timeZone }).format(at);

/**
 * "Today", "Tomorrow" or "Yesterday", only while the reader's Athens date and the market's
 * Brussels date agree; in the hour where they differ, no relative word is safe.
 */
export function relativeDay(day: string, now: number): string | undefined {
  const today = dateIn("Europe/Athens", now);
  if (today !== dateIn("Europe/Brussels", now)) return undefined;
  const offset = Math.round((atUtc(day) - atUtc(today)) / DAY_MS);
  return ["Yesterday", "Today", "Tomorrow"][offset + 1];
}

/** A time of the day's clock, with the offset where the clock shows it twice. */
export function clock(all: readonly number[], ms: number): string {
  const label = athensTime(ms);
  const twice = all.filter((other) => athensTime(other) === label).length > 1;
  return twice ? athensZonedTime(ms) : label;
}

const offsets = new Map<number, number>();

/** How far the Athens clock is ahead of UTC, in ms. It only changes on a whole hour. */
export function athensOffset(ms: number): number {
  const hour = Math.floor(ms / HOUR_MS);
  let offset = offsets.get(hour);
  if (offset === undefined) {
    const zone = zonedTimeFormat.formatToParts(hour * HOUR_MS).find((p) => p.type === "timeZoneName");
    offset = Number(zone?.value.replace("GMT", "") ?? 0) * HOUR_MS;
    offsets.set(hour, offset);
  }
  return offset;
}

/** A Date whose UTC fields are the Athens wall clock. */
const wall = (ms: number): Date => new Date(ms + athensOffset(ms));

export const athensHour = (ms: number): number => wall(ms).getUTCHours();

/** Date and time, with the offset in the hour that the autumn clock shows twice. */
export function athensStamp(ms: number): string {
  const label = stampFormat.format(ms);
  const twice = [ms - HOUR_MS, ms + HOUR_MS].some((other) => stampFormat.format(other) === label);
  return twice ? `${label} ${athensZonedTime(ms).slice(6)}` : label;
}

/** Steps between axis labels: hours of the clock, then days. */
const HOUR_STEPS = [1, 2, 3, 4, 6, 12];
const DAY_STEPS = [1, 2, 7, 14];

/** Whole Athens hours, midnights or month starts between two instants, at most about `room`. */
export function timeTicks(from: number, to: number, room: number): number[] {
  const hours: number[] = [];
  for (let at = Math.ceil(from / HOUR_MS) * HOUR_MS; at <= to; at += HOUR_MS) hours.push(at);
  const step = HOUR_STEPS.find((h) => hours.length / h <= room);
  if (step !== undefined) {
    return hours.filter(
      // The second of two equal wall hours gets no label of its own.
      (at) =>
        wall(at).getUTCHours() % step === 0 &&
        wall(at).getUTCHours() !== wall(at - HOUR_MS).getUTCHours(),
    );
  }
  const midnights = hours.filter((at) => wall(at).getUTCHours() === 0);
  const days = DAY_STEPS.find((d) => midnights.length / d <= room);
  return midnights.filter((at) =>
    days === undefined
      ? wall(at).getUTCDate() === 1
      : // Day 4 of the epoch was a Monday, so weekly labels fall on Mondays.
        (Math.floor(wall(at).getTime() / DAY_MS) - 4) % days === 0,
  );
}

/** The label of a tick: the date at midnight, the time otherwise. */
export function timeTick(ms: number): string {
  const date = wall(ms);
  return date.getUTCHours() === 0 && date.getUTCMinutes() === 0
    ? shortDay.format(date)
    : athensTime(ms);
}

type Unit = "day" | "week" | "month" | "quarter" | "year";

/** The first day of the week (Monday), month, quarter or year of `day`. */
export function startOf(day: string, unit: Unit): string {
  if (unit === "day") return day;
  if (unit === "week") {
    const at = atUtc(day);
    const sinceMonday = (new Date(at).getUTCDay() + 6) % 7;
    return new Date(at - sinceMonday * DAY_MS).toISOString().slice(0, 10);
  }
  const year = day.slice(0, 4);
  if (unit === "year") return `${year}-01-01`;
  if (unit === "month") return `${day.slice(0, 7)}-01`;
  const quarter = Math.floor((Number(day.slice(5, 7)) - 1) / 3) * 3 + 1;
  return `${year}-${String(quarter).padStart(2, "0")}-01`;
}

/**
 * Which of the ordered `days` between two indexes get an axis label: every one, or the first of
 * each week, month, quarter or year, so that at most about `room` labels appear.
 */
export function dayTicks(days: readonly string[], from: number, to: number, room: number): number[] {
  const units: Unit[] = ["day", "week", "month", "quarter", "year"];
  let ticks: number[] = [];
  for (const unit of units) {
    ticks = [];
    for (let i = Math.max(0, Math.ceil(from)); i <= Math.min(days.length - 1, to); i++) {
      const [day = "", before] = [days[i], days[i - 1]];
      if (before === undefined || startOf(day, unit) !== startOf(before, unit)) ticks.push(i);
    }
    if (ticks.length <= room) break;
  }
  // A partial first period may start right before the next one.
  const [first = 0, second] = ticks;
  if (second !== undefined && ticks.length > 2 && second - first < (to - from) / room / 2) ticks.shift();
  return ticks;
}
