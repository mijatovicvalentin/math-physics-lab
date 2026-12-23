import "https://esm.sh/mathlive";

const KEYPAD_TABS = {
  "Calculus & Limits": [
    { label: "∫_{-∞}^{∞} e^{-x²}", insert: "\\int_{-\\infty}^{\\infty} e^{-x^2}\\,dx" },
    { label: "lim", insert: "\\lim_{x \\to 0} " },
    { label: "∮", insert: "\\oint " },
    { label: "∂/∂x", insert: "\\frac{\\partial}{\\partial x}" },
  ],
  "Greek & Constants": [
    { label: "λ", insert: "\\lambda" },
    { label: "ℏ", insert: "\\hbar" },
    { label: "ε₀", insert: "\\varepsilon_0" },
    { label: "μ₀", insert: "\\mu_0" },
  ],
  "Vectors & Quantum": [
    { label: "Flux integral", insert: "\\oint \\vec{E} \\cdot d\\vec{A}" },
    { label: "v⃗", insert: "\\vec{v}" },
    { label: "Ĥ", insert: "\\hat{H}" },
    { label: "∇", insert: "\\nabla " },
    { label: "⟨ψ|Ĥ|ψ⟩", insert: "\\langle \\psi | \\hat{H} | \\psi \\rangle" },
  ],
  "Structures": [
    { label: "a/b", insert: "\\frac{#@}{#?}" },
    { label: "x^n", insert: "#@^{#?}" },
    { label: "x_i", insert: "#@_{#?}" },
    { label: "√", insert: "\\sqrt{#0}" },
  ],
};

const mf = document.getElementById("editor");
const tabsEl = document.getElementById("tabs");
const keypadEl = document.getElementById("keypad");
const disambigEl = document.getElementById("disambiguation");
const stepsEl = document.getElementById("steps");

let symbolContext = {};
let newEntryOnKeypad = false;
let activeTab = Object.keys(KEYPAD_TABS)[0];

function renderKeypad() {
  tabsEl.replaceChildren();
  for (const tabName of Object.keys(KEYPAD_TABS)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = tabName;
    btn.disabled = tabName === activeTab;
    btn.onclick = () => { activeTab = tabName; renderKeypad(); };
    tabsEl.appendChild(btn);
  }

  keypadEl.replaceChildren();
  for (const key of KEYPAD_TABS[activeTab]) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = key.label;
    btn.onclick = () => {
      if (newEntryOnKeypad) mf.select();
      newEntryOnKeypad = false;
      mf.insert(key.insert, { focus: true });
    };
    keypadEl.appendChild(btn);
  }
}

const API = "http://127.0.0.1:8000";
const solveBtn = document.getElementById("solve-btn");
const domainEl = document.getElementById("domain");
const solveStatus = document.getElementById("solve-status");
const requestError = document.getElementById("request-error");
const storageWarning = document.getElementById("storage-warning");
const stepTemplate = document.getElementById("step-template");
const matchTemplate = document.getElementById("match-template");
const similarList = document.getElementById("similar-list");
const similarStatus = document.getElementById("similar-status");
const similarError = document.getElementById("similar-error");
const similarPrompt = similarStatus.textContent;
let viewVersion = 0;

async function request(path, data) {
  let response;
  try {
    response = await fetch(API + path, data === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
  } catch {
    throw new Error("Cannot reach the solver. Check the connection and try again.");
  }
  const result = response.headers.get("content-type")?.includes("application/json")
    ? await response.json() : null;
  if (!response.ok) {
    const detail = Array.isArray(result?.detail) ? result.detail[0]?.msg : result?.detail;
    throw new Error(detail || "Request failed (" + response.status + ")");
  }
  if (result === null) throw new Error("The API did not return JSON.");
  return result;
}

// Only row identifiers go in the page URL. Reload the math and comments from the API.
function updateLink(problemId, solutionId, stepIndex) {
  const url = new URL(location.href);
  const ids = { problem_id: problemId, solution_id: solutionId, linked_step_index: stepIndex };
  for (const [key, value] of Object.entries(ids)) {
    if (Number.isSafeInteger(value)) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  if (url.href !== location.href) history.replaceState(null, "", url);
}

function renderDisambiguation(candidates) {
  for (const [symbol, meanings] of Object.entries(candidates)) {
    for (const meaning of meanings) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.textContent = symbol + " — " + meaning.replaceAll("_", " ");
      chip.onclick = () => {
        symbolContext[symbol] = meaning;
        solveExpression();
      };
      disambigEl.append(chip);
    }
  }
}

function commentItem(comment) {
  const item = document.createElement("li");
  const body = document.createElement("p");
  body.textContent = comment.body;
  const time = document.createElement("time");
  time.dateTime = comment.created_at;
  time.textContent = new Date(comment.created_at).toLocaleString();
  item.append(body, time);
  return item;
}

function bindDiscussion(card, panel, problemId, solutionId, index) {
  const path = "/problems/" + problemId + "/discussions";
  const link = { solution_id: solutionId, linked_step_index: index };
  const list = panel.querySelector("ol");
  const message = panel.querySelector(".thread-status");
  const errorBanner = panel.querySelector(".error-banner");
  const form = panel.querySelector("form");
  const input = form.querySelector("textarea");
  const post = form.querySelector("button");
  panel.id = "discussion-" + solutionId + "-" + index;
  panel.setAttribute("aria-label", "Step " + (index + 1) + " discussion");
  card.setAttribute("aria-controls", panel.id);

  function setBusy(busy) {
    input.readOnly = busy;
    post.disabled = busy || !input.value.trim();
  }

  input.addEventListener("input", () => setBusy(false));
  card.addEventListener("click", async () => {
    panel.hidden = !panel.hidden;
    card.setAttribute("aria-expanded", String(!panel.hidden));
    card.querySelector(".toggle").textContent = panel.hidden ? "Discuss" : "Hide discussion";
    updateLink(problemId, solutionId, panel.hidden ? undefined : index);
    if (panel.hidden || input.readOnly) return;

    setBusy(true);
    errorBanner.textContent = "";
    message.textContent = "Loading discussion…";
    try {
      const comments = await request(path + "?" + new URLSearchParams(link));
      list.replaceChildren(...comments.map(commentItem));
      message.textContent = comments.length ? "" : "No comments yet.";
    } catch (error) {
      message.textContent = "";
      errorBanner.textContent = "Could not load comments. " + error.message;
    } finally {
      setBusy(false);
    }
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = input.value.trim();
    if (!body || input.readOnly) return;

    setBusy(true);
    errorBanner.textContent = "";
    message.textContent = "Posting…";
    try {
      const comment = await request(path, { ...link, body });
      list.append(commentItem(comment));
      input.value = "";
      message.textContent = "Comment posted.";
      if (panel.isConnected && !panel.hidden) updateLink(problemId, solutionId, index);
    } catch (error) {
      message.textContent = "";
      errorBanner.textContent = "Could not post comment. " + error.message;
    } finally {
      setBusy(false);
    }
  });
}

const verificationLabels = {
  verified: "Verified",
  numerical_only: "Numerical only",
  unverified: "Unverified",
};

function verificationInfo(result) {
  const status = Object.hasOwn(verificationLabels, result.verification_status)
    ? result.verification_status : "unverified";
  const note = result.error_note || result.error_notes?.join("\n") || "";
  return { status, label: verificationLabels[status], note };
}

function renderVerification(card, verification) {
  const badge = card.querySelector(".verification-badge");
  badge.dataset.status = verification.status;
  badge.textContent = verification.label;
  card.querySelector(".verification-note").textContent = verification.note;
}

function renderSteps({ steps_json, problem_id, solution_id }, verification) {
  steps_json.forEach((step, index) => {
    const fragment = document.importNode(stepTemplate.content, true);
    const card = fragment.querySelector(".step-card");
    card.querySelector("strong").textContent = "Step " + (index + 1) + " · " + step.title;
    renderVerification(card, verification);
    const formula = card.querySelector("math-field");
    if (step.latex) formula.value = step.latex;
    else formula.remove();
    // Review steps can repeat the verifier's explanation with a status prefix.
    const note = (step.note || "").replace(/^unverified\s*—\s*/i, "");
    if (note !== verification.note) card.querySelector(".note").textContent = note;
    if (Number.isSafeInteger(problem_id) && Number.isSafeInteger(solution_id)) {
      bindDiscussion(card, fragment.querySelector(".discussion"), problem_id, solution_id, index);
    } else {
      card.disabled = true;
      card.querySelector(".toggle").remove();
    }
    stepsEl.append(fragment);
  });
}

function clearResults() {
  viewVersion++;
  similarList.replaceChildren();
  similarStatus.textContent = similarPrompt;
  similarError.textContent = "";
  disambigEl.replaceChildren();
  stepsEl.replaceChildren();
  solveStatus.textContent = "";
  requestError.textContent = "";
  storageWarning.textContent = "";
}

function resetResults() {
  symbolContext = {};
  clearResults();
  updateLink();
}

function matchButton(match) {
  const fragment = document.importNode(matchTemplate.content, true);
  const button = fragment.querySelector("button");
  renderVerification(button, verificationInfo(match));
  button.querySelector("strong").textContent = match.title;
  button.querySelector("math-field").value = match.raw_latex;
  button.querySelector("small").textContent = match.overlap === 1
    ? "1 shared symbol" : match.overlap + " shared symbols";
  button.addEventListener("click", () => {
    clearResults();
    showSaved(match);
    mf.scrollIntoView({ block: "nearest" });
  });
  return fragment;
}

async function loadSimilar(result) {
  if (result.storage_warning) {
    similarStatus.textContent = "The verified library is unavailable.";
    return;
  }
  if (!result.symbols_found.length) {
    similarStatus.textContent = "This expression has no symbols to match.";
    return;
  }
  const version = viewVersion;
  const params = new URLSearchParams({ domain: domainEl.value, limit: 5 });
  params.set("exclude_problem_id", result.problem_id);
  for (const symbol of result.symbols_found) params.append("symbols", symbol);
  similarStatus.textContent = "Finding verified problems…";
  try {
    const results = await request("/problems/similar?" + params);
    if (version !== viewVersion) return;
    const matches = results.filter(match => match?.verification_status === "verified");
    similarStatus.textContent = matches.length ? "" : "No verified matches in this domain yet.";
    similarList.replaceChildren(...matches.map(matchButton));
  } catch (error) {
    if (version !== viewVersion) return;
    similarStatus.textContent = "";
    similarError.textContent = "Could not load similar problems. " + error.message;
  }
}

function showResult(result) {
  newEntryOnKeypad = true;
  updateLink(result.problem_id, result.solution_id);
  if (result.status === "needs_disambiguation") {
    solveStatus.textContent = "Choose a meaning for each symbol.";
    renderDisambiguation(result.candidates);
    return;
  }
  const verification = verificationInfo(result);
  const meanings = [];
  for (const [symbol, entry] of Object.entries(symbolContext)) {
    const meaning = typeof entry === "string" ? entry : entry?.meaning;
    if (meaning) meanings.push(symbol + " — " + meaning.replaceAll("_", " "));
  }
  solveStatus.textContent = result.steps_json.length ? meanings.join(" · ")
    : [verification.label, ...meanings, verification.note].filter(Boolean).join(" · ");
  storageWarning.textContent = result.storage_warning || "";
  renderSteps(result, verification);
  loadSimilar(result);
}

function showSaved(problem) {
  // Library matches carry their verified steps directly; problem details nest them.
  const { solution = problem } = problem;
  mf.setValue(problem.raw_latex, { silenceNotifications: true });
  domainEl.value = problem.domain;
  symbolContext = problem.symbol_context || {};
  if (solution) showResult(solution);
  else solveStatus.textContent = "No saved solution yet. Select Solve to begin.";
}

async function restoreProblem() {
  const params = new URLSearchParams(location.search);
  const id = Number(params.get("problem_id"));
  if (!Number.isSafeInteger(id) || id < 1) return;

  const query = new URLSearchParams({ include_solution: true });
  const solutionId = Number(params.get("solution_id"));
  if (Number.isSafeInteger(solutionId) && solutionId > 0) query.set("solution_id", solutionId);
  const version = viewVersion;
  solveBtn.disabled = true;
  solveStatus.textContent = "Loading saved solution…";
  try {
    const problem = await request("/problems/" + id + "?" + query);
    // The user may have started a new expression while the request was in flight.
    if (version !== viewVersion) return;
    showSaved(problem);
    if (params.has("linked_step_index")) {
      const index = Number(params.get("linked_step_index"));
      if (Number.isSafeInteger(index)) stepsEl.children[index]?.querySelector(".step-card").click();
    }
  } catch (error) {
    if (version !== viewVersion) return;
    solveStatus.textContent = "";
    requestError.textContent = "Could not reload the saved problem. " + error.message;
  } finally {
    solveBtn.disabled = false;
  }
}

async function solveExpression() {
  const latex = mf.getValue("latex");
  const domain = domainEl.value;
  if (solveBtn.disabled) return;
  if (!latex.trim()) {
    requestError.textContent = "Enter an expression before solving.";
    return;
  }
  if (latex.includes("$") || latex.includes("\x00")) {
    requestError.textContent = "Enter raw LaTeX without dollar delimiters.";
    return;
  }
  solveBtn.disabled = true;
  clearResults();
  solveStatus.textContent = "Solving…";
  try {
    const result = await request("/solve", { latex, domain, symbol_context: symbolContext });
    if (latex !== mf.getValue("latex") || domain !== domainEl.value) return;
    showResult(result);
  } catch (error) {
    if (latex !== mf.getValue("latex") || domain !== domainEl.value) return;
    solveStatus.textContent = "";
    requestError.textContent = "Could not solve. " + error.message;
  } finally {
    solveBtn.disabled = false;
  }
}

mf.addEventListener("input", () => {
  newEntryOnKeypad = false;
  resetResults();
});
// Explicit edits keep the cursor position for the next keypad insertion.
mf.addEventListener("pointerdown", () => { newEntryOnKeypad = false; });
mf.addEventListener("keydown", () => { newEntryOnKeypad = false; });
domainEl.addEventListener("change", resetResults);
solveBtn.addEventListener("click", solveExpression);

renderKeypad();
restoreProblem();
