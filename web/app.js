let token = localStorage.getItem("scheduler_token") || "";

const $ = (id) => document.getElementById(id);

function toast(message) {
  const node = $("toast");
  node.textContent = message;
  node.style.display = "block";
  setTimeout(() => (node.style.display = "none"), 2600);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}),
    },
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error?.message || res.statusText);
  return data;
}

async function authenticate(mode) {
  const body = {
    email: $("email").value,
    password: $("password").value,
    organization: $("organization").value,
  };
  const data = await api(`/api/auth/${mode}`, { method: "POST", body: JSON.stringify(body) });
  token = data.token;
  localStorage.setItem("scheduler_token", token);
  toast(`${mode} succeeded`);
  await refresh();
}

async function refresh() {
  if (!token) return;
  const [projects, queues, policies, jobs, metrics] = await Promise.all([
    api("/api/projects"),
    api("/api/queues"),
    api("/api/retry-policies"),
    api(`/api/jobs?status=${encodeURIComponent($("statusFilter").value)}`),
    api("/api/metrics"),
  ]);
  fillSelect($("queueProject"), projects.items, "id", "name");
  fillSelect($("jobQueue"), queues.items, "id", "name");
  fillSelect($("retryPolicy"), policies.items, "id", "name");
  renderStats(metrics.status_counts);
  renderQueues(queues.items);
  renderWorkers(metrics.workers);
  renderJobs(jobs.items);
}

function fillSelect(node, items, valueKey, labelKey) {
  const current = node.value;
  node.innerHTML = items.map((item) => `<option value="${item[valueKey]}">${item[labelKey]}</option>`).join("");
  if (current) node.value = current;
}

function renderStats(counts) {
  const map = Object.fromEntries(counts.map((x) => [x.status, x.count]));
  $("stats").innerHTML = ["queued", "scheduled", "running", "completed", "dead", "failed"]
    .map((key) => `<div class="stat"><strong>${map[key] || 0}</strong><span>${key}</span></div>`)
    .join("");
}

function renderQueues(items) {
  $("queues").innerHTML = table(
    ["Name", "Project", "Priority", "Limit", "Pending", "Running", "State", ""],
    items.map((q) => [
      q.name,
      q.project_name,
      q.priority,
      q.concurrency_limit,
      q.pending_jobs || 0,
      q.running_jobs || 0,
      q.paused ? "Paused" : "Active",
      `<button class="secondary" onclick="toggleQueue(${q.id}, ${q.paused})">${q.paused ? "Resume" : "Pause"}</button>`,
    ])
  );
}

function renderWorkers(items) {
  $("workers").innerHTML = table(
    ["Name", "Status", "Last seen"],
    items.map((w) => [w.name, `<span class="badge">${w.status}</span>`, w.last_seen_at])
  );
}

function renderJobs(items) {
  $("jobs").innerHTML = table(
    ["ID", "Queue", "Type", "Status", "Attempts", "Run at", ""],
    items.map((j) => [
      j.id,
      j.queue_name,
      j.type,
      `<span class="badge ${j.status}">${j.status}</span>`,
      `${j.attempts}/${j.max_attempts}`,
      j.run_at,
      `<button onclick="inspectJob(${j.id})">Inspect</button> ${["dead", "failed"].includes(j.status) ? `<button class="danger" onclick="retryJob(${j.id})">Retry</button>` : ""}`,
    ])
  );
}

function table(headers, rows) {
  return `<table class="table"><thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows
    .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
    .join("")}</tbody></table>`;
}

async function toggleQueue(id, paused) {
  await api(`/api/queues/${id}/${paused ? "resume" : "pause"}`, { method: "POST" });
  await refresh();
}

async function inspectJob(id) {
  const data = await api(`/api/jobs/${id}`);
  $("jobDetail").textContent = JSON.stringify(data, null, 2);
}

async function retryJob(id) {
  await api(`/api/jobs/${id}/retry`, { method: "POST" });
  await refresh();
}

$("loginBtn").onclick = () => authenticate("login").catch((e) => toast(e.message));
$("registerBtn").onclick = () => authenticate("register").catch((e) => toast(e.message));
$("refreshBtn").onclick = () => refresh().catch((e) => toast(e.message));
$("statusFilter").onchange = () => refresh().catch((e) => toast(e.message));
$("createProjectBtn").onclick = async () => {
  await api("/api/projects", { method: "POST", body: JSON.stringify({ name: $("projectName").value, description: $("projectDesc").value }) });
  await refresh();
};
$("createQueueBtn").onclick = async () => {
  await api("/api/queues", {
    method: "POST",
    body: JSON.stringify({
      project_id: Number($("queueProject").value),
      name: $("queueName").value,
      priority: Number($("queuePriority").value),
      concurrency_limit: Number($("queueConcurrency").value),
      retry_policy_id: Number($("retryPolicy").value),
    }),
  });
  await refresh();
};
$("createJobBtn").onclick = async () => {
  const body = {
    queue_id: Number($("jobQueue").value),
    type: $("jobType").value,
    schedule_type: $("scheduleType").value,
    delay_seconds: Number($("delaySeconds").value),
    run_at: $("runAt").value,
    cron_expr: $("cronExpr").value,
    payload: JSON.parse($("payload").value || "{}"),
  };
  await api("/api/jobs", { method: "POST", body: JSON.stringify(body) });
  await refresh();
};

refresh().catch(() => {});
setInterval(() => refresh().catch(() => {}), 5000);
