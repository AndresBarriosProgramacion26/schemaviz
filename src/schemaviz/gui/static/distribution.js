import { h, number, plural } from "./ui.js";

// Shows what the server calculated. The only arithmetic here turns counts into shares and lengths.

/** A percentage that never turns something into 0% or almost everything into 100%. */
function share(count, total) {
  const percent = (100 * count) / total;
  if (count && percent < 0.5) return "<1%";
  if (count < total && percent > 99.5) return ">99%";
  return `${Math.round(percent)}%`;
}

/** Values as people read them: "2024-03-01 09:30" and "1 d 2 h" instead of ISO 8601. */
export function readable(value, type) {
  if (value === null || value === undefined) return "NULL";
  if (value === "") return "(empty)";
  if (type === "datetime") {
    const [day, clock] = String(value).split("T");
    const time = clock?.slice(0, 5);
    return time && time !== "00:00" ? `${day} ${time}` : day;
  }
  if (type === "time") return String(value).slice(0, 8);
  if (type === "interval") {
    const [, days, hours, minutes, seconds] = String(value).match(/^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?)?$/) ?? [];
    const parts = [[days, "d"], [hours, "h"], [minutes, "min"], [seconds && Math.round(seconds), "s"]].filter(([n]) => Number(n));
    return parts.length ? parts.slice(0, 2).map(([n, unit]) => `${n} ${unit}`).join(" ") : "0 s";
  }
  return typeof value === "number" ? value.toLocaleString("en-US", { maximumFractionDigits: 4 }) : String(value);
}

const single = (bucket, type) => type === "integer" && bucket.to === bucket.from + 1;
const range = (bucket, type) => (single(bucket, type) ? readable(bucket.from, type)
  : `${readable(bucket.from, type)} – ${readable(bucket.to, type)}`);

/** Columns for the buckets. Pointing at one shows its range and count in the line below. */
function histogram(column, total, about) {
  const { histogram: buckets, type } = column;
  const highest = Math.max(...buckets.map((b) => b.count));
  const text = (b) => `${range(b, type)}: ${about}${number(b.count)} (${share(b.count, total)})`;
  const rest = `Most: ${text(buckets.find((b) => b.count === highest))}`;
  const line = h("p", { class: "readout" }, rest);
  const show = (e) => { const i = e.target.closest("[data-i]")?.dataset.i; line.textContent = i === undefined ? rest : text(buckets[i]); };
  return [
    h("div", { class: "histogram", role: "img", "aria-label": `Histogram with ${plural(buckets.length, "bucket")}. ${rest}`, onpointerover: show, onpointerleave: () => { line.textContent = rest; } },
      buckets.map((b, i) => h("span", { class: "slot", "data-i": i }, h("span", { class: b.count ? "mark" : "", "--size": `${(100 * b.count) / highest}%` })))),
    h("div", { class: "axis", "aria-hidden": "true" }, h("span", null, readable(buckets[0].from, type)),
      h("span", null, readable(single(buckets.at(-1), type) ? buckets.at(-1).from : buckets.at(-1).to, type))),
    line];
}

/** One row for each frequent value. The rest has no bar, because it is not one value. */
function frequencies(column, total, about) {
  const listed = column.frequencies.slice(0, 6);
  const highest = Math.max(...listed.map((f) => f.count));
  const other = total - listed.reduce((sum, f) => sum + f.count, 0);
  return h("ul", { class: "frequencies" }, listed.map((f) => {
    const name = readable(f.value, column.type);
    return h("li", { title: `${name}: ${about}${number(f.count)}` }, h("span", { class: "name mono" }, name),
      h("span", { class: "track" }, h("span", { class: "mark", "--size": `${(100 * f.count) / highest}%` })), h("span", { class: "num" }, share(f.count, total)));
  }), other > 0 && h("li", { class: "muted", title: `${about}${number(other)}` }, h("span", { class: "name" }, "All others"), h("span"), h("span", { class: "num" }, share(other, total))));
}

function asTable(column, total) {
  const rows = [["Observations", number(column.observations)], ["NULL", number(column.nulls)]];
  if (column.invalid) rows.push(["Invalid", number(column.invalid)]);
  if (column.empty !== undefined) rows.push(["Empty", number(column.empty)]);
  const about = (name) => (column.estimated?.includes(name) ? "about " : "");
  const add = (label, value, name) => { if (value !== null && value !== undefined) rows.push([label, about(name) + readable(value, column.type)]); };
  if (column.min !== undefined) {
    add("Smallest", column.min); add("Largest", column.max); add("Mean", column.mean); add("Standard deviation", column.deviation);
    add("Median", column.median, "median");
    for (const [name, value] of Object.entries(column.percentiles)) add(`${name.slice(1)}% are at most`, value, "percentiles");
  }
  const counts = [...(column.histogram ?? []).map((b) => [range(b, column.type), b.count]),
    ...(column.frequencies ?? []).map((f) => [readable(f.value, column.type), f.count])];
  const mark = about("histogram") || about("frequencies");
  return h("details", null, h("summary", null, "All numbers"), h("table", { class: "data dense" }, h("tbody", null,
    rows.map(([label, value]) => h("tr", null, h("th", { scope: "row" }, label), h("td", { class: "num" }, value))),
    counts.map(([label, count]) => h("tr", null, h("th", { scope: "row" }, label), h("td", { class: "num" }, `${mark}${number(count)} (${share(count, total)})`))))));
}

function chart(column) {
  const total = column.observations - column.nulls - (column.invalid ?? 0);
  if (column.group === "other") return h("p", { class: "muted" }, "There are no statistics for this type.");
  if (!total) return h("p", { class: "muted" }, "Every value is NULL.");
  const about = column.estimated?.length ? "about " : "";
  const hint = about && h("p", { class: "muted" }, "Estimated from an even sample.");
  if (column.group === "categorical") {
    if (column.frequencies.length) return [frequencies(column, total, about), hint, asTable(column, total)];
    return [h("p", { class: "muted" }, column.distinct === total ? "Every value is different." : "No value is frequent."), asTable(column, total)];
  }
  return [histogram(column, total, about), hint, asTable(column, total)];
}

function facts(column) {
  const different = column.distinct ?? (column.distinct_above && `over ${number(column.distinct_above)}`);
  return [column.nulls > 0 ? `${share(column.nulls, column.observations)} NULL` : "no NULL",
    column.empty > 0 && `${share(column.empty, column.observations)} empty`,
    different !== undefined && different !== null && `${typeof different === "number" ? number(different) : different} different`].filter(Boolean).join(" · ");
}

function card(name, column) {
  const parts = column.group === "array"
    ? [["Number of elements", column.lengths], ["Elements", column.elements]].filter(([, c]) => c?.observations).map(([title, c]) => [h("h4", null, title), chart(c)])
    : chart(column);
  return h("li", { class: "dist" }, h("h3", { class: "mono" }, name, h("small", null, column.type, String(column.min).endsWith("+00:00") && " in UTC")),
    h("p", { class: "muted" }, facts(column)), parts.length === 0 ? h("p", { class: "muted" }, "There are no elements.") : parts);
}

/** The columns of one table, as the "distribution" of the server describes them. */
export function distributionView(table) {
  const columns = Object.entries(table.columns);
  if (!columns.length) return h("p", { class: "issues muted" }, "This table has no rows.");
  return h("div", { class: "distribution" }, h("ul", null, columns.map(([name, column]) => card(name, column))),
    table.omitted.length > 0 && h("p", { class: "muted" }, "Filled by the database, so not shown: ", h("code", null, table.omitted.join(", "))));
}

/** All tables of a report. The cards of a table are made when it is opened. */
export function distributionReport(distribution) {
  const tables = Object.entries(distribution?.tables ?? {});
  if (!tables.length) return null;
  return h("section", { class: "stack tight" }, h("h3", null, "How the values are distributed"), tables.map(([name, table]) => {
    const body = h("div");
    return h("details", { class: "box fold", ontoggle: (e) => { if (e.target === e.currentTarget && e.target.open && !body.firstChild) body.append(distributionView(table)); } },
      h("summary", { class: "mono" }, name), body);
  }));
}
