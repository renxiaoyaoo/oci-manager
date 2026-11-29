const state = { accounts: [], differences: [], selected: new Set(), preview: null, authMode: "token", differenceQuery: "" };
const $ = (selector) => document.querySelector(selector);

function token() { return sessionStorage.getItem("ociManagerToken") || ""; }

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.authMode === "token") headers.Authorization = `Bearer ${token()}`;
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error?.message || `Request failed: ${response.status}`);
    error.code = data.error?.code;
    throw error;
  }
  return data;
}

let toastTimer;
function toast(message, error = false) {
  const node = $("#toast");
  node.textContent = message;
  node.className = `toast visible${error ? " error" : ""}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.className = "toast"; }, 4200);
}

function button(text, className, handler, disabled = false) {
  const node = document.createElement("button");
  node.type = "button";
  node.textContent = text;
  node.className = className;
  node.disabled = disabled;
  node.addEventListener("click", handler);
  return node;
}

function badge(text, className = "") {
  const node = document.createElement("span");
  node.className = `badge ${className}`;
  node.textContent = text;
  return node;
}

function formatCost(cost) {
  if (!cost || cost.status !== "ok" || cost.total_cost == null) return "不可用";
  return `${String(cost.currency || "").trim()} ${Number(cost.total_cost).toFixed(4)}`.trim();
}

function renderSummary() {
  $("#accountCount").textContent = String(state.accounts.length);
  $("#differenceCount").textContent = String(state.differences.length);
  $("#syncableCount").textContent = String(state.differences.filter((item) => item.sync_supported).length);
  const costs = state.accounts.map((account) => account.cost).filter((cost) => cost?.status === "ok" && cost.total_cost != null);
  const totals = new Map();
  for (const cost of costs) {
    const currency = String(cost.currency || "").trim();
    totals.set(currency, (totals.get(currency) || 0) + Number(cost.total_cost));
  }
  $("#totalCost").textContent = totals.size
    ? [...totals].map(([currency, amount]) => `${currency} ${amount.toFixed(4)}`.trim()).join(" + ")
    : "—";
}

function scanCount(components, name) {
  const component = components?.[name];
  if (!component) return "—";
  if (!["ok", "partial"].includes(component.status)) return "不可用";
  return String(component.count ?? 0);
}

function renderAccounts() {
  const grid = $("#accountsGrid");
  grid.replaceChildren();
  $("#exportAllButton").disabled = state.accounts.length === 0;
  if (!state.accounts.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "尚未添加 OCI 账户。点击“添加账户”并粘贴配置即可。";
    grid.append(empty);
    return;
  }
  for (const account of state.accounts) {
    const card = document.createElement("article");
    card.className = `account-card${account.is_default ? " default" : ""}`;
    const header = document.createElement("header");
    const titleWrap = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = account.display_name;
    const profile = document.createElement("div");
    profile.className = "meta";
    profile.textContent = `Profile: ${account.profile_name}`;
    titleWrap.append(title, profile);
    header.append(titleWrap);
    const badges = document.createElement("div");
    badges.className = "badges";
    if (account.is_default) badges.append(badge("默认账户", "default"));
    badges.append(badge(account.status, account.status === "active" ? "success" : "warning"));
    const details = document.createElement("div");
    details.className = "account-details";
    for (const [label, value] of [
      ["主区域", account.home_region],
      ["订阅区域", `${account.regions.length} 个`],
      ["本月费用", formatCost(account.cost)],
      ["最后扫描", account.last_scan_at ? new Date(account.last_scan_at).toLocaleString() : "未扫描"],
    ]) {
      const cell = document.createElement("div");
      const key = document.createElement("span"); key.textContent = label;
      const val = document.createElement("strong"); val.textContent = value;
      cell.append(key, val); details.append(cell);
    }
    const actions = document.createElement("div");
    actions.className = "card-actions";
    actions.append(button("测试连接", "ghost", () => testAccount(account.id)));
    if (!account.is_default) {
      actions.append(button("设为默认", "ghost", () => setDefault(account.id)));
      actions.append(button("移除", "ghost", () => removeAccount(account.id)));
    }
    const scan = document.createElement("div");
    scan.className = "scan-summary";
    const discovery = account.scan?.components?.resource_discovery;
    const authorizationGaps = (discovery?.details || []).reduce((total, scope) => total + Number(scope.error_counts?.NotAuthorizedOrNotFound || 0) + Number(scope.error_counts?.Forbidden || 0), 0);
    const parseGaps = (discovery?.details || []).reduce((total, scope) => total + Number(scope.parse_errors || 0), 0);
    const gapText = [authorizationGaps ? `授权拒绝 ${authorizationGaps}` : "", parseGaps ? `解析失败 ${parseGaps}` : ""].filter(Boolean).join(" · ");
    scan.textContent = account.scan
      ? discovery
        ? `全面读取 ${scanCount(account.scan.components, "resource_discovery")} 项 · 官方支持 ${discovery.supported_services ?? "—"} 个服务 · ${discovery.scopes ?? "—"} 个范围${discovery.status === "ok" ? "" : `（有缺口${gapText ? `：${gapText}` : ""}）`}`
        : `基础读取：登录策略 ${scanCount(account.scan.components, "authentication_policy")} · 网络安全 ${scanCount(account.scan.components, "network_security")} · 配额 ${scanCount(account.scan.components, "quotas")}`
      : "尚未扫描配置";
    card.append(header, badges, details, scan, actions);
    grid.append(card);
  }
}

function renderDifferences() {
  const body = $("#differencesBody");
  body.replaceChildren();
  const query = state.differenceQuery.trim().toLocaleLowerCase();
  const visibleItems = query
    ? state.differences.filter((item) => [item.target_display_name, item.category, item.resource_type, item.resource_key, item.change_type].join(" ").toLocaleLowerCase().includes(query))
    : state.differences;
  $("#differenceVisibleCount").textContent = `显示 ${visibleItems.length} / ${state.differences.length}`;
  const selectedTarget = state.differences.find((item) => state.selected.has(item.id))?.target_account_id;
  if (!visibleItems.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 6; cell.className = "empty"; cell.textContent = state.differences.length ? "没有匹配的差异。" : "没有差异，或账户尚未完成扫描。";
    row.append(cell); body.append(row);
  }
  for (const item of visibleItems) {
    const row = document.createElement("tr");
    const selectCell = document.createElement("td");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = state.selected.has(item.id);
    checkbox.disabled = !item.sync_supported || Boolean(selectedTarget && selectedTarget !== item.target_account_id);
    checkbox.setAttribute("aria-label", `选择 ${item.resource_key}`);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) state.selected.add(item.id); else state.selected.delete(item.id);
      renderDifferences();
    });
    selectCell.append(checkbox);
    const categoryLabels = { identity_security: "登录安全", network_security: "网络安全", quota: "资源配额" };
    const changeLabels = { changed: "配置不同", missing: "目标缺少资源", extra: "仅目标存在" };
    const values = [item.target_display_name, categoryLabels[item.category] || item.category, item.resource_key, changeLabels[item.change_type] || item.change_type];
    row.append(selectCell);
    values.forEach((value, index) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      if (index === 2) cell.className = "resource-key";
      row.append(cell);
    });
    const status = document.createElement("td");
    status.className = `status-text${item.sync_supported ? " syncable" : ""}`;
    const statusLabel = document.createElement("span");
    statusLabel.textContent = item.sync_supported ? "可同步" : "只读";
    status.append(statusLabel, button("查看", "detail-button", () => showDifference(item)));
    row.append(status); body.append(row);
  }
  $("#previewButton").disabled = state.selected.size === 0;
  renderSummary();
}

function showDifference(item) {
  $("#differenceDetailTitle").textContent = item.resource_key;
  $("#differenceBaseline").textContent = JSON.stringify(item.baseline_value, null, 2) || "目标账户独有";
  $("#differenceTarget").textContent = JSON.stringify(item.target_value, null, 2) || "目标账户缺少";
  $("#differenceDetailDialog").showModal();
}

async function loadAll() {
  if (state.authMode === "token" && !token()) { $("#tokenDialog").showModal(); return; }
  try {
    const accounts = await api("/api/v1/accounts");
    const differences = accounts.items.length
      ? await api("/api/v1/differences").catch((error) => {
        if (["DEFAULT_REQUIRED", "SCAN_REQUIRED"].includes(error.code)) return { items: [] };
        throw error;
      })
      : { items: [] };
    state.accounts = accounts.items;
    state.differences = differences.items;
    state.selected.clear();
    renderAccounts(); renderDifferences(); renderSummary();
  } catch (error) {
    if (state.authMode === "token" && ["AUTH_REQUIRED", "AUTH_INVALID"].includes(error.code)) $("#tokenDialog").showModal();
    toast(error.message, true);
  }
}

function resetCredentialForm() {
  $("#credentialForm").reset();
  const used = new Set(state.accounts.map((account) => account.profile_name));
  let profile = state.accounts.length ? `ACCOUNT_${state.accounts.length + 1}` : "DEFAULT";
  let suffix = state.accounts.length + 1;
  while (used.has(profile)) profile = `ACCOUNT_${++suffix}`;
  $("#credentialProfileInput").value = profile;
}

function showCredentialImport() {
  resetCredentialForm();
  $("#credentialDialog").showModal();
}

async function showExistingImport() {
  try {
    $("#accountForm").reset();
    const data = await api("/api/v1/profiles");
    const select = $("#profileInput");
    select.replaceChildren();
    for (const profile of data.items) {
      const option = document.createElement("option"); option.value = profile; option.textContent = profile; select.append(option);
    }
    if (!data.items.length) throw new Error("挂载的 OCI 配置中没有可用 Profile。");
    $("#credentialDialog").close();
    $("#accountDialog").showModal();
  } catch (error) { toast(error.message, true); }
}

async function importCredentials() {
  const button = $("#saveCredentialButton");
  button.disabled = true;
  button.textContent = "验证并连接中…";
  try {
    await api("/api/v1/accounts/from-credentials", {
      method: "POST",
      body: JSON.stringify({
        profile_name: $("#credentialProfileInput").value.trim(),
        display_name: $("#credentialDisplayNameInput").value.trim() || null,
        config_text: $("#configTextInput").value,
        private_key_pem: $("#privateKeyInput").value,
      }),
    });
    resetCredentialForm();
    $("#credentialDialog").close();
    toast("账户已保存并连接成功。");
    await loadAll();
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = "保存并连接";
  }
}

async function importAccount() {
  try {
    await api("/api/v1/accounts/import", { method: "POST", body: JSON.stringify({ profile_name: $("#profileInput").value, display_name: $("#displayNameInput").value || null }) });
    toast("账户已导入。"); await loadAll();
  } catch (error) { toast(error.message, true); }
}

async function testAccount(id) {
  try { await api(`/api/v1/accounts/${id}/connection-test`, { method: "POST" }); toast("连接测试成功。"); await loadAll(); }
  catch (error) { toast(error.message, true); }
}

async function exportAllCredentials() {
  if (!confirm(`将下载全部 ${state.accounts.length} 个账户的配置和 PEM 私钥，请妥善保存。继续吗？`)) return;
  try {
    const headers = {};
    if (state.authMode === "token") headers.Authorization = `Bearer ${token()}`;
    const response = await fetch("/api/v1/accounts/credentials/export", { headers, cache: "no-store" });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error?.message || `Request failed: ${response.status}`);
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "oci-accounts.zip";
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    toast("全部凭据已导出，请安全保存下载文件。");
  } catch (error) { toast(error.message, true); }
}

async function setDefault(id) {
  try { await api(`/api/v1/accounts/${id}`, { method: "PATCH", body: JSON.stringify({ is_default: true }) }); toast("默认账户已更新。"); await loadAll(); }
  catch (error) { toast(error.message, true); }
}

async function removeAccount(id) {
  if (!confirm("只移除本工具中的账户记录，不会删除 OCI 资源。继续吗？")) return;
  try { await api(`/api/v1/accounts/${id}`, { method: "DELETE" }); toast("账户已移除。"); await loadAll(); }
  catch (error) { toast(error.message, true); }
}

async function scanAll() {
  const node = $("#scanButton"); node.disabled = true; node.textContent = "全面扫描中…";
  try {
    let run = (await api("/api/v1/scans", { method: "POST", body: JSON.stringify({}) })).run;
    toast("全面扫描已开始，可能需要几分钟。");
    while (["queued", "running"].includes(run.status)) {
      await new Promise((resolve) => setTimeout(resolve, 2500));
      run = (await api(`/api/v1/scan-runs/${run.id}`)).run;
      node.textContent = `全面扫描中 ${run.items.length}/${state.accounts.length}`;
    }
    const failed = run.items.filter((item) => item.status !== "ok").length;
    toast(run.status === "failed" ? "全面扫描失败。" : failed ? `扫描完成，${failed} 个账户存在读取缺口。` : "全面扫描完成。", run.status === "failed");
    await loadAll();
  }
  catch (error) { toast(error.message, true); }
  finally { node.disabled = false; node.textContent = "全面扫描"; }
}

async function refreshCosts() {
  const node = $("#refreshCostButton"); node.disabled = true; node.textContent = "读取中…";
  try { await api("/api/v1/costs/current?refresh=true"); toast("费用已更新。OCI 数据可能延迟。"); await loadAll(); }
  catch (error) { toast(error.message, true); }
  finally { node.disabled = false; node.textContent = "读取总费用"; }
}

async function createPreview() {
  try {
    const data = await api("/api/v1/sync-previews", { method: "POST", body: JSON.stringify({ difference_ids: [...state.selected] }) });
    state.preview = data.preview;
    const content = $("#previewContent"); content.replaceChildren();
    for (const item of state.preview.items) {
      const card = document.createElement("article"); card.className = "preview-item";
      const title = document.createElement("h3"); title.textContent = item.resource_key;
      const currentLabel = document.createElement("strong"); currentLabel.textContent = "当前值";
      const current = document.createElement("pre"); current.textContent = JSON.stringify(item.target_value, null, 2);
      const desiredLabel = document.createElement("strong"); desiredLabel.textContent = "同步后";
      const desired = document.createElement("pre"); desired.textContent = JSON.stringify(item.baseline_value, null, 2);
      card.append(title, currentLabel, current, desiredLabel, desired); content.append(card);
    }
    $("#previewDialog").showModal();
  } catch (error) { toast(error.message, true); }
}

async function runSync() {
  const node = $("#runSyncButton"); node.disabled = true; node.textContent = "执行中…";
  try {
    const data = await api("/api/v1/sync-jobs", { method: "POST", body: JSON.stringify({ preview_id: state.preview.id }) });
    $("#previewDialog").close();
    toast(data.job.status === "succeeded" ? "同步并验证成功。" : "同步存在失败项。", data.job.status !== "succeeded");
    await loadAll();
  } catch (error) { toast(error.message, true); }
  finally { node.disabled = false; node.textContent = "执行同步"; }
}

document.querySelectorAll(".tab").forEach((node) => node.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((item) => item.classList.toggle("active", item === node));
  document.querySelectorAll(".view").forEach((item) => item.classList.remove("active"));
  $(`#${node.dataset.view}View`).classList.add("active");
}));

$("#tokenButton").addEventListener("click", () => { $("#tokenInput").value = token(); $("#tokenDialog").showModal(); });
$("#tokenForm").addEventListener("submit", (event) => { event.preventDefault(); sessionStorage.setItem("ociManagerToken", $("#tokenInput").value); $("#tokenDialog").close(); loadAll(); });
$("#profileGuideLink").addEventListener("click", (event) => { event.preventDefault(); $("#profileGuideDialog").showModal(); });
$("#closeProfileGuideButton").addEventListener("click", () => $("#profileGuideDialog").close());
$("#addAccountButton").addEventListener("click", showCredentialImport);
$("#cancelCredentialButton").addEventListener("click", () => {
  resetCredentialForm();
  $("#credentialDialog").close();
});
$("#existingProfileButton").addEventListener("click", showExistingImport);
$("#credentialForm").addEventListener("submit", (event) => { event.preventDefault(); importCredentials(); });
$("#cancelExistingProfileButton").addEventListener("click", () => $("#accountDialog").close());
$("#accountForm").addEventListener("submit", (event) => { event.preventDefault(); $("#accountDialog").close(); importAccount(); });
$("#scanButton").addEventListener("click", scanAll);
$("#refreshCostButton").addEventListener("click", refreshCosts);
$("#exportAllButton").addEventListener("click", exportAllCredentials);
$("#previewButton").addEventListener("click", createPreview);
$("#cancelPreviewButton").addEventListener("click", () => $("#previewDialog").close());
$("#runSyncButton").addEventListener("click", runSync);
$("#closeDifferenceDetailButton").addEventListener("click", () => $("#differenceDetailDialog").close());
$("#differenceSearchInput").addEventListener("input", (event) => { state.differenceQuery = event.target.value; renderDifferences(); });

async function initializeApp() {
  try {
    const response = await fetch("/api/v1/auth-mode");
    if (!response.ok) throw new Error(`Request failed: ${response.status}`);
    const data = await response.json();
    state.authMode = data.mode;
    $("#tokenButton").hidden = state.authMode !== "token";
    await loadAll();
  } catch (error) {
    toast(`无法读取认证配置：${error.message}`, true);
  }
}

initializeApp();
