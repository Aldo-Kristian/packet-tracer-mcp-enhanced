"use strict";

const TOKEN_KEY = "pt_ui_token";
const IOS_CATEGORIES = new Set([
  "router",
  "switch",
  "multilayer_switch",
  "wireless_router",
]);

const state = {
  token: sessionStorage.getItem(TOKEN_KEY) || "",
  devices: [],
  bridgeOk: false,
  busy: false,
  configDirLabel: "",
  confirmCallback: null,
};

const el = (id) => document.getElementById(id);
const tokenInput = el("token");
const tokenStatus = el("token-status");
const bridgeStatus = el("bridge-status");
const bridgeDetail = el("bridge-detail");
const configDirLabel = el("config-dir-label");
const devicesBody = el("devices");
const resultPanel = el("result");
const dryRunInput = el("dry-run");
const writeMemoryInput = el("write-memory");
const pushAllButton = el("push-all");
const refreshButton = el("refresh");
const modal = el("modal");
const modalTitle = el("modal-title");
const modalText = el("modal-text");
const modalConfirm = el("modal-confirm");
const modalCancel = el("modal-cancel");

function setTokenStatus(text, error = false) {
  tokenStatus.textContent = text;
  tokenStatus.className = error ? "muted error-text" : "muted";
}

function setBusy(value) {
  state.busy = value;
  pushAllButton.disabled = value || !state.bridgeOk;
  refreshButton.disabled = value;
  for (const button of document.querySelectorAll("button[data-push]")) {
    button.disabled = value || !state.bridgeOk;
  }
}

function setBridge(kind, text, detail = "") {
  bridgeStatus.textContent = text;
  bridgeStatus.className = `badge ${kind}`;
  bridgeDetail.textContent = detail;
}

function statusText(status) {
  const labels = {
    "belum": "belum",
    "dry-run-ok": "dry-run OK",
    "sukses": "sukses",
    "sukses-peringatan": "sukses + peringatan",
    "error": "error",
    "dilewati": "dilewati",
  };
  return labels[status] || status || "belum";
}

function statusClass(status) {
  if (status === "sukses" || status === "dry-run-ok") return "ok";
  if (status === "sukses-peringatan") return "warn";
  if (status === "error") return "error";
  if (status === "dilewati") return "skip";
  return "";
}

async function api(path, options = {}) {
  const headers = { "X-UI-Token": state.token };
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers });
  let data = {};
  try {
    data = await response.json();
  } catch (_error) {
    data = { error: "Respons bukan JSON." };
  }
  if (response.status === 401) {
    setTokenStatus("Token salah atau belum diisi.", true);
  }
  return { response, data };
}

async function loadHealth() {
  if (!state.token) {
    state.bridgeOk = false;
    setBridge("skip", "token diperlukan", "Isi token dari console server.");
    setBusy(false);
    return null;
  }
  try {
    const { response, data } = await api("/api/health");
    if (!response.ok) {
      state.bridgeOk = false;
      setBridge("error", "error", data.error || `HTTP ${response.status}`);
      setBusy(false);
      return null;
    }
    if (data.ok) {
      state.bridgeOk = true;
      setBridge("ok", "connected", `last_poll_ago=${data.last_poll_ago}s`);
    } else {
      state.bridgeOk = false;
      setBridge(
        data.kind === "slow" ? "warn" : "error",
        data.kind || "disconnected",
        data.message || "Bridge tidak siap."
      );
    }
    setBusy(false);
    return data;
  } catch (error) {
    state.bridgeOk = false;
    setBridge("error", "error", String(error));
    setBusy(false);
    return null;
  }
}

async function loadDevices() {
  if (!state.token) return;
  try {
    const { response, data } = await api("/api/devices");
    if (!response.ok || !data.ok) {
      devicesBody.replaceChildren();
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      cell.className = "muted";
      cell.textContent = data.error || `HTTP ${response.status}`;
      row.appendChild(cell);
      devicesBody.appendChild(row);
      return;
    }
    state.devices = data.devices || [];
    state.configDirLabel = data.config_dir_label || "";
    configDirLabel.textContent = state.configDirLabel
      ? `Config dir (server-side): ${state.configDirLabel}`
      : "";
    renderDevices();
  } catch (error) {
    devicesBody.replaceChildren();
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.className = "muted";
    cell.textContent = String(error);
    row.appendChild(cell);
    devicesBody.appendChild(row);
  }
}

function renderDevices() {
  devicesBody.replaceChildren();
  if (!state.devices.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.className = "muted";
    cell.textContent = "Tidak ada device. Refresh atau periksa bridge.";
    row.appendChild(cell);
    devicesBody.appendChild(row);
    return;
  }

  for (const device of state.devices) {
    const row = document.createElement("tr");

    const nameCell = document.createElement("td");
    nameCell.textContent = device.name;
    row.appendChild(nameCell);

    const modelCell = document.createElement("td");
    modelCell.textContent = device.model || device.category;
    modelCell.title = device.category;
    row.appendChild(modelCell);

    const fileCell = document.createElement("td");
    fileCell.textContent = device.config_file || "-";
    if (!device.config_present) fileCell.className = "muted";
    row.appendChild(fileCell);

    const statusCell = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `badge ${statusClass(device.status)}`;
    badge.textContent = statusText(device.status);
    statusCell.appendChild(badge);
    if (device.skip_reason) {
      const reason = document.createElement("div");
      reason.className = "muted";
      reason.textContent = device.skip_reason;
      statusCell.appendChild(reason);
    }
    row.appendChild(statusCell);

    const actionCell = document.createElement("td");
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.push = device.name;
    button.textContent = "Push";
    const ios = IOS_CATEGORIES.has(String(device.category || "").toLowerCase());
    button.disabled =
      state.busy ||
      !state.bridgeOk ||
      !ios ||
      !device.config_present ||
      device.status === "dilewati";
    button.title = device.skip_reason || "";
    button.addEventListener("click", () => requestPushOne(device.name));
    actionCell.appendChild(button);
    row.appendChild(actionCell);

    devicesBody.appendChild(row);
  }
  setBusy(state.busy);
}

function showResult(text) {
  resultPanel.textContent = text || "(tidak ada output)";
  resultPanel.scrollTop = 0;
}

function showConfirm(title, text, callback) {
  modalTitle.textContent = title;
  modalText.textContent = text;
  state.confirmCallback = callback;
  modal.classList.remove("hidden");
  modalConfirm.focus();
}

function hideConfirm() {
  modal.classList.add("hidden");
  state.confirmCallback = null;
}

async function pushOne(device, dryRun, writeMemory) {
  setBusy(true);
  showResult(`Push ${device}...`);
  try {
    const { response, data } = await api("/api/push", {
      method: "POST",
      body: JSON.stringify({
        device,
        dry_run: dryRun,
        write_memory: writeMemory,
        confirm: !dryRun,
      }),
    });
    if (!response.ok) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    showResult(data.text || "(tidak ada output)");
    await loadDevices();
  } catch (error) {
    showResult(`ERROR: ${error.message || error}`);
  } finally {
    setBusy(false);
  }
}

async function pushAll(dryRun, writeMemory) {
  setBusy(true);
  showResult("Push All...");
  try {
    const { response, data } = await api("/api/push-all", {
      method: "POST",
      body: JSON.stringify({
        dry_run: dryRun,
        write_memory: writeMemory,
        confirm: !dryRun,
      }),
    });
    if (!response.ok) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    showResult(data.text || "(tidak ada output)");
    await loadDevices();
  } catch (error) {
    showResult(`ERROR: ${error.message || error}`);
  } finally {
    setBusy(false);
  }
}

function requestPushOne(device) {
  const dryRun = dryRunInput.checked;
  const writeMemory = !dryRun && writeMemoryInput.checked;
  if (dryRun) {
    pushOne(device, true, false);
    return;
  }
  showConfirm(
    "Konfirmasi push nyata",
    `Push nyata ke ${device}? dry_run=false, write_memory=${
      writeMemory ? "AKTIF" : "nonaktif"
    }. first=0 hanya berarti perintah diterima.`,
    () => pushOne(device, false, writeMemory)
  );
}

function requestPushAll() {
  const dryRun = dryRunInput.checked;
  const writeMemory = !dryRun && writeMemoryInput.checked;
  if (dryRun) {
    pushAll(true, false);
    return;
  }
  showConfirm(
    "Konfirmasi Push All nyata",
    `Push nyata ke semua device IOS? dry_run=false, write_memory=${
      writeMemory ? "AKTIF" : "nonaktif"
    }. PC/server akan dilewati.`,
    () => pushAll(false, writeMemory)
  );
}

function syncWriteMemoryToggle() {
  if (dryRunInput.checked) {
    writeMemoryInput.checked = false;
    writeMemoryInput.disabled = true;
    writeMemoryInput.title = "write_memory hanya untuk push nyata.";
  } else {
    writeMemoryInput.disabled = false;
    writeMemoryInput.title = "";
  }
}

async function loadAll() {
  const health = await loadHealth();
  if (health && health.ok) {
    await loadDevices();
  }
}

el("save-token").addEventListener("click", async () => {
  const value = tokenInput.value.trim();
  if (!value) {
    sessionStorage.removeItem(TOKEN_KEY);
    state.token = "";
    setTokenStatus("Token kosong. Isi token dari console server.", true);
    state.bridgeOk = false;
    state.devices = [];
    renderDevices();
    setBridge("skip", "token diperlukan", "");
    return;
  }
  sessionStorage.setItem(TOKEN_KEY, value);
  state.token = value;
  setTokenStatus("Token disimpan di sessionStorage.");
  await loadAll();
});

refreshButton.addEventListener("click", loadAll);
pushAllButton.addEventListener("click", requestPushAll);
dryRunInput.addEventListener("change", syncWriteMemoryToggle);
modalCancel.addEventListener("click", hideConfirm);
modalConfirm.addEventListener("click", () => {
  const callback = state.confirmCallback;
  hideConfirm();
  if (callback) callback();
});

tokenInput.value = state.token;
syncWriteMemoryToggle();
if (state.token) {
  loadAll();
} else {
  setBridge("skip", "token diperlukan", "Isi token dari console server.");
}
setInterval(() => {
  if (state.token && !state.busy) {
    loadHealth();
  }
}, 2000);
