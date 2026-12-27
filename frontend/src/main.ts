import "@fontsource-variable/bricolage-grotesque";

import { load, type Loaded } from "./data.ts";
import { h } from "./dom.ts";
import { hero } from "./hero.ts";
import { staleLine } from "./logic.ts";
import { dataStatus, leaderboard, recentRecord } from "./record.ts";
import "./style.css";

function byId(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (!element) throw new Error(`no element #${id}`);
  return element;
}

/** Fill one section, or say in it why there is nothing to show. */
function section<T>(id: string, loaded: Loaded<T>, render: (data: T) => Node[]): void {
  const content = loaded.ok ? render(loaded.data) : [h("p", { class: "flag" }, loaded.message)];
  byId(id).replaceChildren(...content);
}

// Each file loads and renders on its own, so one bad file leaves the other sections working.
const forecasts = load("forecasts");
// Which model made the forecast, if the forecast file can be read.
const model = forecasts.then((loaded) => (loaded.ok ? loaded.data.model : undefined));

void forecasts.then((loaded) => {
  section("forecast", loaded, (data) => hero(data, Date.now()));
});
void Promise.all([load("scores"), model]).then(([loaded, name]) => {
  section("scores", loaded, (data) => recentRecord(data, name));
});
void Promise.all([load("leaderboard"), model]).then(([loaded, name]) => {
  section("leaderboard", loaded, (data) => leaderboard(data, name));
});
void load("status").then((loaded) => {
  section("status", loaded, dataStatus);
  const stale = loaded.ok ? staleLine(loaded.data, Date.now()) : undefined;
  if (stale) byId("stale").textContent = stale;
});
