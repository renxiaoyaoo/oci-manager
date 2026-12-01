const state = { accounts: [], authMode: "token" };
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

function renderSummary() {
  $("#accountCount").textContent = String(state.accounts.length);
  $("#activeCount").textContent = String(state.accounts.filter((account) => account.status === "active").length);
  $("#problemCount").textContent = String(state.accounts.filter((account) => account.status !== "active").length);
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
    if (!account.enabled) badges.append(badge("已停用", "warning"));
    const details = document.createElement("div");
    details.className = "account-details";
    for (const [label, value] of [
      ["主区域", account.home_region],
      ["订阅区域", `${account.regions.length} 个`],
      ["最近状态更新", account.updated_at ? new Date(account.updated_at).toLocaleString() : "—"],
      ["最近错误", account.last_error || "无"],
    ]) {
      const cell = document.createElement("div");
      const key = document.createElement("span"); key.textContent = label;
      const val = document.createElement("strong"); val.textContent = value;
      cell.append(key, val); details.append(cell);
    }
    const actions = document.createElement("div");
    actions.className = "card-actions";
    actions.append(button("测试连接", "ghost", () => testAccount(account.id)));
    actions.append(button("导出凭据", "ghost", () => exportAccountCredentials(account)));
    if (!account.is_default) {
      actions.append(button("设为默认", "ghost", () => setDefault(account.id)));
      actions.append(button("移除", "ghost", () => removeAccount(account.id)));
    }
    card.append(header, badges, details, actions);
    grid.append(card);
  }
}

async function loadAll() {
  if (state.authMode === "token" && !token()) { $("#tokenDialog").showModal(); return; }
  try {
    const accounts = await api("/api/v1/accounts");
    state.accounts = accounts.items;
    renderAccounts(); renderSummary();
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

async function downloadCredentials(path, filename) {
  const headers = {};
  if (state.authMode === "token") headers.Authorization = `Bearer ${token()}`;
  const response = await fetch(path, { headers, cache: "no-store" });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.error?.message || `Request failed: ${response.status}`);
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

async function exportAllCredentials() {
  if (!confirm(`将下载全部 ${state.accounts.length} 个账户的配置和 PEM 私钥，请妥善保存。继续吗？`)) return;
  try {
    await downloadCredentials("/api/v1/accounts/credentials/export", "oci-accounts.zip");
    toast("全部凭据已导出，请安全保存下载文件。");
  } catch (error) { toast(error.message, true); }
}

async function exportAccountCredentials(account) {
  if (!confirm(`将下载账户 ${account.display_name} 的配置和 PEM 私钥，请妥善保存。继续吗？`)) return;
  try {
    await downloadCredentials(`/api/v1/accounts/${account.id}/credentials/export`, `oci-${account.profile_name}.zip`);
    toast("凭据已导出，请安全保存下载文件。");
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
$("#exportAllButton").addEventListener("click", exportAllCredentials);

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
