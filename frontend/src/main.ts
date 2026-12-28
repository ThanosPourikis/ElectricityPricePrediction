import "@fontsource-variable/commissioner/wght.css";

import { load, SOURCES } from "./data.ts";
import { choices, h } from "./dom.ts";
import { SOURCE_NAMES, staleLine } from "./logic.ts";
import "./style.css";
import { athensMoment } from "./time.ts";

/** A view fills the page and returns once its data is there or known to be missing. */
export type View = (root: HTMLElement) => Promise<void> | void;

const VIEWS = {
  forecast: { title: "Forecast", open: async () => (await import("./views/forecast.ts")).forecast },
  prices: { title: "Prices", open: async () => (await import("./views/prices.ts")).prices },
  mix: { title: "Power mix", open: async () => (await import("./views/mix.ts")).mix },
  inputs: { title: "Inputs", open: async () => (await import("./views/inputs.ts")).inputs },
  drivers: { title: "Drivers", open: async () => (await import("./views/drivers.ts")).drivers },
  models: { title: "Models", open: async () => (await import("./views/models.ts")).models },
  plants: { title: "Plants", open: async () => (await import("./views/plants.ts")).plants },
  api: { title: "API", open: async () => (await import("./views/api.ts")).api },
} satisfies Record<string, { title: string; open: () => Promise<View> }>;

function byId(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (!element) throw new Error(`no element #${id}`);
  return element;
}

const isView = (name: string): name is keyof typeof VIEWS => Object.hasOwn(VIEWS, name);

let shown = "";
async function show(): Promise<void> {
  // What follows a second slash is for the view.
  const [asked = ""] = location.hash.replace("#/", "").split("/");
  // The skip link points to the main element, not to a view.
  if (location.hash === "#main") return;
  const name = isView(asked) ? asked : "forecast";
  if (name === shown) return;
  shown = name;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.getAttribute("href") === `#/${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = `${VIEWS[name].title}: Greek power prices`;
  const root = h("div", { class: "view", "data-view": name }, h("p", {}, "Loading"));
  byId("view").replaceChildren(root);
  scrollTo(0, 0);
  try {
    const [view, { disposeAll }] = await Promise.all([VIEWS[name].open(), import("./charts/panel.ts")]);
    // The reader may have gone on to another view in the meantime.
    if (shown !== name) return;
    disposeAll();
    // The canvas needs the typeface before it draws text.
    await document.fonts.load('12px "Commissioner Variable"');
    await view(root);
  } catch (error) {
    console.error(error);
    root.replaceChildren(h("p", { class: "flag" }, "This view could not be loaded. Try again."));
    shown = "";
  }
}

const THEME = "theme";
function theme(): void {
  const root = document.documentElement;
  const stored = localStorage.getItem(THEME) ?? "";
  if (stored) root.dataset.theme = stored;
  const redraw = () => void import("./charts/panel.ts").then(({ redrawAll }) => { redrawAll(); });
  byId("theme").replaceChildren(
    choices(
      "Colours",
      [
        { value: "", label: "Auto" },
        { value: "light", label: "Light" },
        { value: "dark", label: "Dark" },
      ],
      stored,
      (value) => {
        if (value) root.dataset.theme = value;
        else delete root.dataset.theme;
        localStorage.setItem(THEME, value);
        redraw();
      },
    ),
  );
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redraw);
}

theme();
addEventListener("hashchange", () => void show());
void show();

void load("status").then((loaded) => {
  if (!loaded.ok) {
    byId("status").replaceChildren(h("p", {}, loaded.message));
    return;
  }
  const { sources, last_forecast_at } = loaded.data;
  const row = (name: string, iso: string | null) =>
    h("div", {}, h("dt", {}, name), h("dd", {}, iso === null ? "never" : athensMoment(iso)));
  byId("status").replaceChildren(
    h(
      "dl",
      { "aria-label": "Last update, Athens time" },
      ...SOURCES.map((source) => row(SOURCE_NAMES[source], sources[source].last_ingest_at)),
      row("Forecast", last_forecast_at),
    ),
  );
  byId("stale").textContent = staleLine(loaded.data, Date.now()) ?? "";
});
