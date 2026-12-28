const $ = id => document.getElementById(id);
const names = {csv: "CSV profile", text: "Text analysis"};
const labels = {done: "Completed", queued: "Queued", running: "Running",
                retry: "Retrying", dead: "Failed", cancelled: "Cancelled"};
const samples = {
  csv: "city,orders\nPune,24\nMumbai,\nPune,24\nDelhi,17",
  text: "Reliable jobs survive restarts. Reliable workers retry jobs."
};
let selected = null, version = 0, lastList = "", lastDetail = "";
const time = seconds => new Date(seconds * 1000).toLocaleTimeString();
function node(tag, text = "", cls = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
async function api(path, options = {}) {
  const response = await fetch("/api/jobs" + path, {cache: "no-store", ...options});
  const body = await response.json();
  if (!response.ok) throw Error(typeof body.detail === "string" ? body.detail : "Check your input.");
  return body;
}
function openForm() {
  $("problem").textContent = "";
  $("composer").showModal();
}
function renderJobs(jobs) {
  const signature = JSON.stringify([selected, jobs, $("filter").value]);
  if (signature === lastList) return;
  lastList = signature;
  const list = $("jobs");
  list.replaceChildren();
  if (!jobs.length) {
    const empty = node("div", "", "empty");
    empty.append(node("strong", $("filter").value ? "No matching jobs" : "Your queue is empty"));
    const start = node("button", "Try a sample job", "ghost");
    start.onclick = openForm;
    empty.append("Submit text or CSV data to see the worker in action.", start);
    list.append(empty);
  }
  for (const j of jobs) {
    const row = node("button", "", "job");
    row.setAttribute("aria-pressed", String(selected === j.id));
    row.append(node("code", "#" + j.id), node("span", names[j.kind]),
      node("time", time(j.created)), node("span", labels[j.status], "tag " + j.status));
    row.onclick = () => { selected = j.id; refresh(); };
    list.append(row);
  }
}
function renderDetail(j) {
  const signature = JSON.stringify(j);
  if (lastDetail === signature) return;
  lastDetail = signature;
  $("heading").textContent = j ? "Job #" + j.id + " · " + labels[j.status] : "Job details";
  $("cancel").hidden = !j || !["queued", "retry"].includes(j.status);
  const box = $("details");
  box.replaceChildren();
  if (!j) {
    box.append(node("p", "Select a job to inspect attempts and results.", "empty"));
    return;
  }
  const timeline = node("ol");
  for (const event of j.events) {
    const item = node("li", event.message);
    item.append(node("time", time(event.at)));
    timeline.append(item);
  }
  box.append(node("small", "ACTIVITY"), timeline);
  if (j.result) box.append(node("small", "RESULT"), node("pre", JSON.stringify(j.result, null, 2)));
}
async function refresh() {
  const ticket = ++version;
  try {
    const state = $("filter").value;
    const {counts, jobs} = await api(state ? "?status=" + state : "");
    if (ticket !== version) return;
    if (!jobs.some(j => j.id === selected)) selected = jobs[0]?.id ?? null;
    const detail = selected ? await api("/" + selected) : null;
    if (ticket !== version) return;
    $("waiting").textContent = (counts.queued || 0) + (counts.retry || 0);
    for (const key of ["running", "done", "dead"]) $(key).textContent = counts[key] || 0;
    renderJobs(jobs);
    renderDetail(detail);
    $("live").className = "";
    $("live").textContent = "Connected";
  } catch {
    if (ticket !== version) return;
    $("live").className = "off";
    $("live").textContent = "Offline";
  }
}
$("filter").onchange = () => { selected = null; refresh(); };
$("new").onclick = openForm;
$("close").onclick = () => $("composer").close();
$("data").value = samples.csv;
let priorKind = "csv", pending = null;
$("kind").onchange = () => {
  if ($("data").value === samples[priorKind]) $("data").value = samples[$("kind").value];
  priorKind = $("kind").value;
};
$("form").onsubmit = async event => {
  event.preventDefault();
  $("send").disabled = true;
  const body = JSON.stringify({kind: $("kind").value, data: $("data").value,
                              simulate_failures: Number($("fail").value)});
  if (pending?.body !== body) pending = {body, key: crypto.randomUUID()};
  try {
    const job = await api("", {method: "POST", body,
      headers: {"Content-Type": "application/json", "Idempotency-Key": pending.key}});
    pending = null;
    selected = job.id;
    $("filter").value = "";
    $("composer").close();
    $("error").textContent = "";
    await refresh();
  } catch (error) {
    $("problem").textContent = error.message;
  } finally {
    $("send").disabled = false;
  }
};
$("cancel").onclick = async () => {
  $("error").textContent = "";
  try { await api("/" + selected + "/cancel", {method: "POST"}); }
  catch (error) { $("error").textContent = error.message; }
  await refresh();
};
async function poll() {
  await refresh();
  setTimeout(poll, 1000);
}
poll();
