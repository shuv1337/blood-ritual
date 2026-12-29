// Node reference for the single-job validation and launch workloads.
const [action, path] = process.argv.slice(2);
if (action === "--version") {
  console.log(`node reference ${process.version}`);
} else {
  const {readFileSync} = await import("node:fs");
  try {
    validate(JSON.parse(readFileSync(path, "utf8")));
    console.log(JSON.stringify({ok: true, jobs: 1, diagnostics: [], events: []}));
  } catch (error) {
    console.log(JSON.stringify({ok: false, diagnostics: [error.message]}));
    process.exitCode = 1;
  }
}

function requireValue(condition, field) {
  if (!condition) throw new Error(field);
}

function fields(value, required, optional = []) {
  requireValue(value && Object.getPrototypeOf(value) === Object.prototype &&
    required.every(key => Object.hasOwn(value, key)) &&
    Object.keys(value).every(key => required.includes(key) || optional.includes(key)), "schema");
}

function validate(job) {
  fields(job, ["id", "revision", "argv", "schedule"], ["timezone", "dst_gap", "dst_fold"]);
  requireValue(typeof job.id === "string" && /^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$/.test(job.id), "id");
  requireValue(Number.isSafeInteger(job.revision) && job.revision > 0, "revision");
  requireValue(Array.isArray(job.argv) && job.argv.length &&
    job.argv.every(arg => typeof arg === "string" && !arg.includes("\0")) && job.argv[0].trim(), "argv");
  requireValue(!Object.hasOwn(job, "dst_gap") || ["Skip", "ShiftForward"].includes(job.dst_gap), "dst_gap");
  requireValue(!Object.hasOwn(job, "dst_fold") || ["First", "Second", "Both"].includes(job.dst_fold), "dst_fold");
  const zone = Object.hasOwn(job, "timezone") ? job.timezone : "UTC";
  requireValue(typeof zone === "string" && /^[A-Za-z_][A-Za-z0-9_+/-]*$/.test(zone), "timezone");
  new Intl.DateTimeFormat("en", {timeZone: zone});
  fields(job.schedule, ["type", "expression"]);
  requireValue(job.schedule.type === "Cron" && typeof job.schedule.expression === "string", "cron schedule");
  const macros = new Map(Object.entries({
    "@hourly": "0 * * * *", "@daily": "0 0 * * *", "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *", "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *",
  }));
  const expression = job.schedule.expression.trim();
  const parts = (macros.get(expression) ?? expression.toUpperCase()).split(/\s+/);
  requireValue(parts.length === 5, "five cron fields");
  const limits = [[0, 59], [0, 23], [1, 31],
    [1, 12, "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(" ")],
    [0, 7, "SUN MON TUE WED THU FRI SAT".split(" ")]];
  return parts.map((part, index) => cronField(part, ...limits[index]));
}

function cronField(text, low, high, names = []) {
  function parseValue(value) {
    const index = names.indexOf(value);
    if (index >= 0) return low + index;
    requireValue(/^[0-9]+$/.test(value) && Number(value) >= low && Number(value) <= high, "cron value");
    return Number(value);
  }

  const values = new Set();
  for (const entry of text.split(",")) {
    const [base, stride, ...extra] = entry.split("/");
    const step = stride === undefined ? 1 : Number(stride);
    requireValue(!extra.length &&
      (stride === undefined || (/^[0-9]+$/.test(stride) && Number.isSafeInteger(step) && step > 0)), "cron step");
    let [start, end] = [low, high];
    if (base !== "*") {
      const [first, last, ...tail] = base.split("-");
      requireValue(!tail.length && (last !== undefined || stride === undefined), "cron range");
      start = parseValue(first);
      end = last === undefined ? start : high === 7 && last === "SUN" && start > 0 ? 7 : parseValue(last);
      requireValue(start <= end, "cron reversed range");
    }
    for (let n = start; n <= end; n += step) values.add(high === 7 && n === 7 ? 0 : n);
  }
  return values;
}
