// Fills in each fixture case's answer with jsonata-js, the language's reference
// implementation. A fixture file is its own source: `inputs` and each case's `expr` are
// written by hand, and `expected` or `error` is what this writes. Usage:
// node generate.mjs <directory holding node_modules> <fixture file>...
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";

const [modules, ...files] = process.argv.slice(2);
const jsonata = createRequire(`${resolve(modules)}/`)("jsonata");

// JSON writes a non-finite number as null, which would record a failure as an answer.
const isFinite = (value) =>
  typeof value === "number"
    ? Number.isFinite(value)
    : value === null || typeof value !== "object" || Object.values(value).every(isFinite);

async function answer(expr, input, params) {
  try {
    const value = await jsonata(expr).evaluate(input, { params });
    if (value === undefined) return { error: "no_value" };
    if (!isFinite(value)) return { error: "non_finite" };
    return { expected: JSON.parse(JSON.stringify(value)) };
  } catch (error) {
    return { error: error.code };
  }
}

for (const file of files) {
  const fixture = JSON.parse(readFileSync(file, "utf8"));
  for (const entry of fixture.cases) {
    const { expected, error, ...written } = entry;
    for (const key of Object.keys(entry)) delete entry[key];
    const input = structuredClone(fixture.inputs[written.input]);
    Object.assign(entry, written, await answer(written.expr, input, written.params ?? {}));
  }
  writeFileSync(file, `${JSON.stringify(fixture, null, 2)}\n`);
}
