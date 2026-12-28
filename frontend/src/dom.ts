// Element builders. Text goes in as text nodes, never as HTML.
type Attributes = Record<string, string | number>;

function fill<T extends Element>(element: T, attributes: Attributes, children: (Node | string)[]): T {
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, String(value));
  }
  element.append(...children);
  return element;
}

export const h = <K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attributes: Attributes = {},
  ...children: (Node | string)[]
): HTMLElementTagNameMap[K] => fill(document.createElement(tag), attributes, children);

export const s = <K extends keyof SVGElementTagNameMap>(
  tag: K,
  attributes: Attributes = {},
  ...children: (Node | string)[]
): SVGElementTagNameMap[K] =>
  fill(document.createElementNS("http://www.w3.org/2000/svg", tag), attributes, children);

/** A table in its own scroll box; the first cell of each row is its header. */
export function table(caption: string, header: string[], rows: string[][]): HTMLElement {
  return h(
    "div",
    { class: "scroll", tabindex: 0, role: "region", "aria-label": `Table: ${caption}` },
    h(
      "table",
      {},
      h("caption", {}, h("span", {}, caption)),
      h("thead", {}, h("tr", {}, ...header.map((cell) => h("th", { scope: "col" }, cell)))),
      h(
        "tbody",
        {},
        ...rows.map(([first = "", ...rest]) =>
          h("tr", {}, h("th", { scope: "row" }, first), ...rest.map((cell) => h("td", {}, cell))),
        ),
      ),
    ),
  );
}

export interface Choice<T> {
  value: T;
  label: string;
}

/** A row of buttons of which one is chosen. */
export function choices<T>(
  label: string,
  options: Choice<T>[],
  current: T | undefined,
  choose: (value: T) => void,
): HTMLElement {
  const buttons = options.map((option) => {
    const button = h(
      "button",
      { type: "button", "aria-pressed": String(option.value === current) },
      option.label,
    );
    button.addEventListener("click", () => {
      for (const other of buttons) other.setAttribute("aria-pressed", String(other === button));
      choose(option.value);
    });
    return button;
  });
  return h("div", { class: "choices", role: "group", "aria-label": label }, ...buttons);
}

/** Show the button at `index` of a set of choices as chosen, and none for -1. */
export function press(control: HTMLElement, index: number): void {
  for (const [i, button] of control.querySelectorAll("button").entries()) {
    button.setAttribute("aria-pressed", String(i === index));
  }
}

/** A labelled select; a group of options can have a name. */
export function select(
  label: string,
  groups: { name?: string; options: Choice<string>[] }[],
  current: string,
  choose: (value: string) => void,
): HTMLElement {
  const element = h("select");
  for (const { name, options } of groups) {
    const items = options.map((o) => {
      const item = h("option", { value: o.value }, o.label);
      item.selected = o.value === current;
      return item;
    });
    element.append(...(name === undefined ? items : [h("optgroup", { label: name }, ...items)]));
  }
  element.addEventListener("change", () => {
    choose(element.value);
  });
  return h("label", { class: "select" }, h("span", {}, label), element);
}
