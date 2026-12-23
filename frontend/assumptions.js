export function meaningOf(entry) {
  return typeof entry === "string" ? entry : entry?.meaning;
}

export function unitOf(context, symbol) {
  const entry = context[symbol];
  return entry?.unit ?? entry?.units ?? context.units?.[symbol] ?? "";
}

export function changeMeaning(context, symbol, meaning) {
  const entry = context[symbol];
  const next = entry && typeof entry === "object" ? { ...entry, meaning } : meaning;
  return { ...context, [symbol]: next };
}

export function changeUnit(context, symbol, unit) {
  const current = context[symbol];
  const entry = typeof current === "string" ? { meaning: current } : { ...current };
  const next = { ...context, [symbol]: entry };
  // Keep a single declaration even when the saved problem used a shared units map.
  if (Object.hasOwn(context.units ?? {}, symbol)) {
    next.units = { ...context.units };
    delete next.units[symbol];
    if (!Object.keys(next.units).length) delete next.units;
  }
  delete entry.units;
  delete entry.unit;
  if (unit) entry.unit = unit;
  else if (Object.keys(entry).length === 1 && entry.meaning) next[symbol] = entry.meaning;
  return next;
}

export function assumptionLabel(context, symbol) {
  const meaning = meaningOf(context[symbol])?.replaceAll("_", " ") || "unspecified";
  const unit = unitOf(context, symbol);
  return unit ? meaning + " (" + unit + ")" : meaning;
}

export function compareSolutions(previous, current) {
  const before = previous.steps_json;
  const after = current.steps_json;
  const changes = after.map((step, index) => {
    if (!before[index]) return "Added";
    return ["title", "latex", "note"].some(key => step[key] !== before[index][key])
      ? "Changed" : null;
  });
  return {
    changes,
    removed: before.slice(after.length),
    verificationChanged: previous.verification_status !== current.verification_status,
    noteChanged: previous.error_note !== current.error_note,
  };
}
