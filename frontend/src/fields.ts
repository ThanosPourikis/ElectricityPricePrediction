// The fields that a JSON Schema describes, as rows of a table.

export interface SchemaNode {
  title?: string;
  description?: string;
  type?: string | string[];
  format?: string;
  const?: unknown;
  enum?: unknown[];
  properties?: Record<string, SchemaNode>;
  required?: string[];
  additionalProperties?: boolean | SchemaNode;
  items?: SchemaNode;
  anyOf?: SchemaNode[];
  $ref?: string;
  $defs?: Record<string, SchemaNode>;
}

export interface Field {
  /** The path from the top of the file: `days[].day`, `series.<id>.values`. */
  name: string;
  type: string;
  required: boolean;
  about: string;
}

export function fieldsOf(root: SchemaNode): Field[] {
  const resolve = (node: SchemaNode): SchemaNode =>
    node.$ref ? (root.$defs?.[node.$ref.replace("#/$defs/", "")] ?? {}) : node;

  const typeName = (given: SchemaNode): string => {
    const node = resolve(given);
    if (node.const !== undefined) return `always ${JSON.stringify(node.const)}`;
    if (node.enum) return `one of ${node.enum.join(", ")}`;
    // A list whose length is one of several values says so with anyOf beside its items.
    if (node.items) return `list of ${typeName(node.items)}`;
    if (node.anyOf) return node.anyOf.map(typeName).join(" or ");
    if (node.format === "date-time") return "time in UTC";
    if (node.format === "date") return "date";
    return [node.type ?? "object"].flat().join(" or ");
  };

  const found: Field[] = [];
  const walk = (given: SchemaNode, path: string): void => {
    const node = resolve(given);
    if (node.items) walk(node.items, `${path}[]`);
    const add = (name: string, child: SchemaNode, required: boolean) => {
      const about = child.description ?? resolve(child).description ?? "";
      found.push({ name, type: typeName(child), required, about });
      walk(child, name);
    };
    const prefix = path ? `${path}.` : "";
    for (const [name, child] of Object.entries(node.properties ?? {})) {
      add(prefix + name, child, node.required?.includes(name) ?? false);
    }
    if (typeof node.additionalProperties === "object") add(`${prefix}<id>`, node.additionalProperties, false);
  };
  walk(root, "");
  return found;
}
